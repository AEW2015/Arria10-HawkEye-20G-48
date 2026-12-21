#!/usr/bin/env python3
"""Check a trusted HawkEye image on a Raspberry Pi and optionally run kernel DMA.

Run from the extracted kit or /usr/share/hawkeye-bringup as a normal user.
Only insmod and rmmod use sudo. The FPGA must already contain the named image.
"""

import argparse
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from . import hawkeye, interfaces, pcie, scatter_log
else:
    import hawkeye
    import interfaces
    import pcie
    import scatter_log


KIT = Path(__file__).resolve().parent
COMPATIBLE = Path("/sys/firmware/devicetree/base/compatible")
MODULES = Path("/sys/module")
HEADERS = Path("/lib/modules") / os.uname().release / "build"
WORK = Path("/var/tmp")
IMAGES = {"native.sof": hawkeye.SOF_SHA256["native"], "native.svf": hawkeye.SHA256["native"],
          "pcie-native.sof": interfaces.SOF_SHA256["pcie-native"],
          "pcie-dma.sof": interfaces.SOF_SHA256["pcie-dma"]}
VENDOR, NATIVE = "hawkeye_pi_vendor", "hawkeye_pi_scatter"


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def inspect(bdf, upstream, profile, link, active=None):
    require(pcie.BDF.fullmatch(bdf) and pcie.BDF.fullmatch(upstream) and link in pcie.LINKS,
            "Supply exact lowercase PCI addresses and a link width")
    compatible = COMPATIBLE.read_bytes().split(b"\0")
    require(os.uname().machine == "aarch64" and compatible[0].startswith(b"raspberrypi,"),
            "A Raspberry Pi device tree and arm64 kernel are required")
    state = pcie.check(bdf, upstream, profile, link)
    require(state["status"] == "PASS", " ".join(state["problems"]))
    device, port = pcie.PCI / bdf, pcie.PCI / upstream
    ident = pcie.header(port)[:4]
    root_id = f"{int.from_bytes(ident[:2], 'little'):04x}:{int.from_bytes(ident[2:], 'little'):04x}"
    require(root_id == pcie.cached_id(port) and root_id in ("14e4:2711", "14e4:2712") and
            ("brcm,bcm" + root_id[-4:]).encode() in compatible and
            device.resolve(strict=True).parent == port.resolve(strict=True), "Unexpected Pi root port")
    state["root_id"] = root_id
    require(state["pci_id"] == state["live_id"] == pcie.PROFILES[profile][0] and
            state["link_actual"] == link and state["driver"] in (None, active) and
            not int(state["command"], 16) & 5 and
            int((device / "enable").read_text()) == 0, "HawkEye is in use or its PCI state changed")
    loaded = {p.name for p in MODULES.iterdir() if p.name.startswith("hawkeye")}
    require(loaded == ({active} if active else set()), "Unexpected HawkEye module. Check its retirement status.")
    return state


def build(module, directory):
    """Preserve the installed relative includes without modifying the kit."""
    profile = "vendor" if module == VENDOR else "native"
    farm_name = "hawkeye_vendor.c" if module == VENDOR else "hawkeye_scatter.c"
    paths = ["pi_dma/pi_host.h", f"pi_dma/{profile}/Makefile", f"pi_dma/{profile}/{module}.c",
             f"farm_dma/{profile}/{farm_name}"]
    if module == VENDOR:
        paths.append("vendor_bandwidth.h")
    digest = hashlib.sha256()
    for name in paths:
        source = KIT / name
        if name == "vendor_bandwidth.h" and not source.is_file():
            source = KIT.parent / "pcie_probe" / name
        data = source.read_bytes()
        digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    src = directory / "pi_dma" / profile
    require(HEADERS.is_dir(), "Install matching kernel headers for the running Pi kernel")
    result = subprocess.run(["/usr/bin/make", "-s", "-C", str(src), f"KDIR={HEADERS}"],
                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, timeout=180,
                            stdout=sys.stderr, stdin=subprocess.DEVNULL)
    require(not result.returncode, "Pi driver build failed. Check the compiler and kernel headers.")
    binary = src / (module + ".ko")
    require(not binary.is_symlink() and binary.is_file() and binary.read_bytes().startswith(b"\x7fELF"),
            "Expected a compiled Linux module")
    return binary, digest.hexdigest()


def vendor_evidence(data, ceiling):
    require(type(data["rc"]) is int and data["status"] in ("PASS", "FAIL", "HOLD"),
            "Invalid vendor DMA result")
    if data["status"] != "PASS":
        require(data["rc"] < 0 and data["stage"], "Missing vendor failure details")
        require(data["status"] == "HOLD" or data["rc"] != -errno.ETIMEDOUT, "Unconfirmed vendor timeout")
        return data
    size = 16 * 1024 * 1024
    require(data["rc"] == 0 and data["bytes_per_direction"] == size, "Incorrect vendor workload")
    phases = []
    for name in ("H2C", "C2H", "DUPLEX"):
        require(len(data[name]) == 3, "Incomplete vendor DMA trials")
        for trial, (elapsed, wall) in enumerate(data[name], 1):
            require(type(elapsed) is int and type(wall) is int and 0 < elapsed < wall and
                    size / elapsed <= ceiling, "Invalid vendor transfer duration")
            total = size * (2 if name == "DUPLEX" else 1)
            phases.append(dict(phase=name, trial=trial, batches=1024, descriptors_per_batch=8,
                               bytes_per_direction=size, elapsed_ns=elapsed, wall_ns=wall,
                               gb_s=total / elapsed, direction_gb_s=size / elapsed, wall_gb_s=total / wall))
    require(sum(row["wall_ns"] for row in phases) <= 30_000_000_000, "Vendor time limit exceeded")
    return dict(data, phases=phases)


def evidence(module, scatter, before):
    params = MODULES / module / "parameters"

    def read(name):
        return (params / name).read_text().strip()

    require(read("bdf") == before["bdf"] and read("upstream") == before["upstream"],
            "Module PCI addresses do not match")
    gen, lanes = int(read("gen")), int(read("lanes"))
    ceiling = 0.5 if gen == 2 else scatter_log.GB_S_PER_LANE * lanes
    if module == VENDOR:
        data = vendor_evidence(json.loads(read("result")), ceiling)
    else:
        require(read("scatter") == ("Y" if scatter else "N"), "Unexpected native DMA mode")
        rc, hold, smoke = int(read("result")), read("hold"), read("smoke_pass")
        require(hold in ("Y", "N") and smoke in ("Y", "N") and rc <= 0, "Malformed native result")
        require(hold == "Y" or rc != -errno.ETIMEDOUT, "Unconfirmed native timeout")
        data = dict(status="HOLD" if hold == "Y" else "FAIL", rc=rc, mps=int(read("payload")))
        if hold == "N" and (rc == 0 or (rc == -errno.ERANGE and scatter and smoke == "Y")):
            require(smoke == "Y" and data["mps"] in (128, 256, 512, 1024, 2048, 4096),
                    "Missing native smoke check or invalid MPS")
            data.update(status="PASS", smoke_bytes_each=4)
            if scatter:
                ns = [int(x) for x in read("elapsed_ns").split(",")]
                size = scatter_log.PAYLOAD
                require(len(ns) == 3 and all(0 < t < 2_000_000_000 and size / t <= ceiling for t in ns),
                        "Incomplete scatter times or impossible link rate")
                target = 400_000_000 if gen == 2 else (102_400_000_000 * lanes + 129) // 130
                # Compare exact 80% times before rounding the displayed bytes/s.
                limit = size * 5 // 2 if gen == 2 else size * 650 // (512 * lanes)
                met = max(ns) <= limit
                require(int(read("target_Bps")) == target and met == (rc == 0),
                        "Inconsistent scatter rate gate")
                data.update(elapsed_ns=ns, bytes_per_trial=size, target_Bps=target, max_ns=limit,
                            rate_gate="PASS" if met else "FAIL",
                            trials=[dict(trial=i, elapsed_ns=t, gb_s=size / t,
                                         efficiency_pct=100 * size / t / ceiling) for i, t in enumerate(ns, 1)])
    if data["status"] == "PASS":
        require(f"gen{gen}x{lanes}" == before["link_actual"], "Driver observed a different PCIe link")
    return dict(data, gen=gen, lanes=lanes)


def run(name, bdf, upstream, link="gen3x1", transfer=False):
    report = dict(name=name, start=utc(), status="BLOCKED", idle=False, evidence={})
    module = VENDOR if name == "pcie-dma.sof" else NATIVE
    profile = "dma" if module == VENDOR else "native"
    scatter = name in ("native.sof", "native.svf")
    uncertain = False
    try:
        require(name in IMAGES, "Choose a supported trusted HawkEye image")
        digest = hashlib.sha256((KIT / "images" / name).read_bytes()).hexdigest()
        require(digest == IMAGES[name], "Image SHA-256 does not match the release")
        before = inspect(bdf, upstream, profile, link)
        report.update(sha256=digest, pcie={k: v for k, v in before.items() if k != "boot_id"}, idle=True)
        if not transfer:
            report.update(status="NOT_RUN", reason="Preflight passed. No transfer requested.")
            return report
        require(os.geteuid() != 0 and sys.stdin.isatty() and sys.stderr.isatty(),
                "Run as an unprivileged sudo user in a terminal")

        def recheck(active=None):
            after = inspect(bdf, upstream, profile, link, active)
            for key in ("boot_id", "kernel", "root_id", "live_id", "bars", "command", "link_actual"):
                require(after[key] == before[key], f"PCIe state changed at {key}")
            return after

        with hawkeye.reserve(), tempfile.TemporaryDirectory(dir=WORK) as tmp:
            binary, source_sha = build(module, Path(tmp))
            report.update(module=module, source_sha256=source_sha,
                          module_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
            phrase = f"TRUST {name} {bdf}"
            print(f"Release {name} SHA-256 {digest}\nDriver SHA-256 {report['module_sha256']}\n"
                  "PCI IDs cannot authenticate SRAM. Only continue on an exclusively reserved board "
                  "freshly programmed with this trusted image. DMA can access host memory.\n"
                  f"Type {phrase} to run DMA. ", end="", file=sys.stderr, flush=True)
            if input() != phrase:
                report.update(status="CANCELLED", reason="Cancelled before insertion")
                return report
            report["idle"] = False
            recheck()
            require(hashlib.sha256(binary.read_bytes()).hexdigest() == report["module_sha256"],
                    "Module changed before insertion")
            args = [f"bdf={bdf}", f"upstream={upstream}"]
            if module == NATIVE:
                args.append(f"scatter={int(scatter)}")
            uncertain = True
            sudo = ["/usr/bin/sudo", "--"]
            inserted = subprocess.run([*sudo, "/usr/sbin/insmod", str(binary), *args], stdout=sys.stderr)
            if inserted.returncode:
                require(not (MODULES / module).exists(), "Insertion failed with the module still loaded")
                recheck()
                uncertain = False
                report["idle"] = True
                raise RuntimeError("Driver insertion failed. Check sudo, kernel compatibility and signing.")
            data = report["evidence"] = evidence(module, scatter, before)
            require(data["status"] in ("PASS", "FAIL"), "DMA retirement unconfirmed")
            bound = recheck(module)
            require(data["status"] == "FAIL" or bound["driver"] == module,
                    "Expected Pi driver no longer owns the endpoint")
            removed = subprocess.run([*sudo, "/usr/sbin/rmmod", module], stdout=sys.stderr)
            require(not removed.returncode and not (MODULES / module).exists(), "Module removal unconfirmed")
            after = recheck()
            uncertain = False
            report.update(status=data["status"], aer_after=after["aer"], idle=True)
            if data.get("rate_gate") == "FAIL":
                report.update(status="FAIL", reason="Integrity passed but scatter missed the 80% rate target")
            elif data["status"] == "FAIL":
                report["reason"] = f"Driver reported {errno.errorcode.get(-data['rc'], data['rc'])}"
    except (OSError, RuntimeError, KeyError, ValueError, TypeError, subprocess.SubprocessError,
            KeyboardInterrupt, EOFError) as error:
        report["reason"] = str(error) or "Interrupted"
        if uncertain:
            report.update(status="HOLD", idle=False,
                          reason=report["reason"] + ". Keep board idle and reserved. Do not unload or reprogram.")
    finally:
        report["end"] = utc()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("image", choices=IMAGES)
    parser.add_argument("--bdf", required=True)
    parser.add_argument("--upstream", required=True)
    parser.add_argument("--link", choices=pcie.LINKS, default="gen3x1",
                        help="default gen3x1, use gen2x1 for stock Pi 5 link speed")
    parser.add_argument("--transfer", action="store_true", help="confirm the loaded image and run DMA")
    parser.add_argument("--json", action="store_true", help="print the full JSON report")
    parser.add_argument("--output", type=Path, help="write JSON to a new file")
    args = parser.parse_args()
    try:
        out = args.output.open("x", encoding="utf-8") if args.output else None
    except OSError as error:
        parser.error(str(error))
    report = run(args.image, args.bdf, args.upstream, args.link, args.transfer)
    text = json.dumps(report, indent=2)
    if args.json:
        print(text)
    else:
        print(report["status"], report["name"], report.get("reason", ""))
        data = report["evidence"]
        for row in data.get("phases", data.get("trials", [])):
            print(f"{row.get('phase', 'C2H')} trial {row['trial']}  {row['elapsed_ns']} ns  "
                  f"{row['gb_s']:.6f} GB/s" + (" aggregate" if row.get("phase") == "DUPLEX" else ""))
        if data.get("smoke_bytes_each"):
            print("Native smoke passed, 4 bytes per direction")
    if out:
        with out:
            out.write(text + "\n")
    return {"PASS": 0, "NOT_RUN": 0, "HOLD": 2}.get(report["status"], 1)


if __name__ == "__main__":
    sys.exit(main())
