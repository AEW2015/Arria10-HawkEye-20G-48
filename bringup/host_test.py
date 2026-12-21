#!/usr/bin/env python3
"""Check the selected Linux PCIe function and optionally run its transfer test."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import tempfile

if __package__:
    from . import pcie, pio, scatter_log
else:
    import pcie, pio, scatter_log

PROFILES = {"pcie-pio": "pio", "pcie-dma": "dma", "pcie-native": "native", "native": "native"}
MODES = {"pcie-dma": ["--vendor-bandwidth"], "pcie-native": ["--native"], "native": ["--sg-write"]}
VFIO = Path("/dev/vfio")
HERE = Path(__file__).resolve().parent


class Blocked(Exception):
    """A required transfer prerequisite is absent."""


def prerequisites(profile, host):
    device = pcie.PCI / host["bdf"]
    if int(host["command"], 16) & 5:
        raise Blocked("PCI I/O or bus mastering is already enabled")
    if profile == "pcie-pio":
        if host["driver"]:
            raise Blocked("PIO needs the unbound 1172:a148 scratch function")
        return
    if profile == "native" and not host["link_actual"].startswith("gen3"):
        raise Blocked("Scatter DMA requires a Gen3 link")
    group = device / "iommu_group"
    if not group.is_symlink() or not group.resolve().name.isdecimal() or not group.is_dir():
        raise Blocked("DMA requires a hardware IOMMU group and vfio-pci")
    if host["driver"] != "vfio-pci":
        raise Blocked("DMA requires the selected function to be bound to vfio-pci")
    if not all((VFIO / name).is_char_device() for name in ("vfio", group.resolve().name)):
        raise Blocked("VFIO container or IOMMU group device is missing")


def dma_source():
    """Assemble the exact C compiler input before dropping privileges."""
    source = HERE / "dma_smoke.c"
    if not source.is_file():
        source = HERE.parent / "pcie_probe" / "dma_smoke.c"
    header = source.with_name("vendor_bandwidth.h")
    if not source.is_file() or not header.is_file():
        raise Blocked("Missing packaged dma_smoke.c or vendor_bandwidth.h")
    data = source.read_bytes()
    include = b'#include "vendor_bandwidth.h"'
    if data.count(include) != 1:
        raise Blocked("Incompatible DMA tester sources")
    return data.replace(include, header.read_bytes())


def run_dma(profile, host):
    options = dict(env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, capture_output=True)
    # Never run a user-built binary as root. The original user needs VFIO access.
    if os.geteuid() == 0:
        uid = int(os.environ.get("SUDO_UID", "0"))
        if uid <= 0:
            raise Blocked("Run DMA as an unprivileged VFIO user or via that user's sudo session")
        user = pwd.getpwuid(uid)
        options.update(user=uid, group=user.pw_gid, extra_groups=os.getgrouplist(user.pw_name, user.pw_gid))
    data = dma_source()
    with tempfile.TemporaryDirectory() as tmp:
        if "user" in options:
            os.chown(tmp, options["user"], options["group"])
        binary = str(Path(tmp) / "dma_smoke")
        try:
            compile_run = subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                                          "-x", "c", "-", "-o", binary],
                                         input=data, timeout=60, cwd=tmp, **options)
        except FileNotFoundError:
            raise Blocked("Install a C compiler and Linux VFIO development headers")
        if compile_run.returncode:
            raise Blocked("Could not compile dma_smoke.c with the host compiler and Linux headers")
        # Recheck the exact slot and assignment after compilation.
        live = pcie.check(host["bdf"], host["upstream"], PROFILES[profile], host["link_actual"])
        if live["status"] != "PASS" or live["bars"] != host["bars"]:
            raise Blocked("PCIe identity, link or BAR assignment changed before DMA")
        prerequisites(profile, live)
        result = subprocess.run([binary, *MODES[profile], host["bdf"]], cwd=tmp,
                                stdin=subprocess.DEVNULL, **options)
    return result, hashlib.sha256(data).hexdigest()


def vendor_results(stdout, width, link_actual):
    lines = stdout.splitlines()
    if len(lines) != 10 or lines[-1] != "HAWKEYE_VENDOR_BANDWIDTH_PASS":
        raise ValueError("Missing complete vendor DMA bandwidth result")
    if link_actual not in pcie.LINKS or pcie.LINKS[link_actual][1] != width:
        raise ValueError("Unexpected vendor DMA link")
    ceiling = 0.5 if link_actual == "gen2x1" else scatter_log.GB_S_PER_LANE * width
    phases = []
    for i, line in enumerate(lines[:-1]):
        name, trial = ("H2C", "C2H", "DUPLEX")[i // 3], i % 3 + 1
        row = re.fullmatch(
            rf"HAWKEYE_VENDOR_{name} trial={trial} batches=1024 descriptors_per_batch=8 "
            r"bytes_per_direction=16777216 elapsed_ns=([1-9][0-9]{0,10}) wall_ns=([1-9][0-9]{0,10}) "
            r"GB_s=([0-9]+\.[0-9]{6}) integrity=PASS", line)
        if not row:
            raise ValueError(f"Invalid vendor {name} bandwidth trial {trial}")
        elapsed, wall = int(row[1]), int(row[2])
        payload = 16 * 1024 * 1024
        total = payload * (2 if name == "DUPLEX" else 1)
        if (wall <= elapsed or payload / elapsed > ceiling or row[3] != f"{total / elapsed:.6f}"):
            raise ValueError(f"Inconsistent vendor {name} timing or rate in trial {trial}")
        phases.append(dict(phase=name, trial=trial, batches=1024, descriptors_per_batch=8,
                           bytes_per_direction=payload, elapsed_ns=elapsed, wall_ns=wall,
                           gb_s=total / elapsed, direction_gb_s=payload / elapsed, wall_gb_s=total / wall))
    if sum(row["wall_ns"] for row in phases) > 30_000_000_000:
        raise ValueError("Vendor DMA test exceeded its overall time limit")
    return {"status": "PASS", "source": "Live dma_smoke --vendor-bandwidth", "phases": phases}


def decode(profile, result, width, link_actual=None):
    stdout = result.stdout.decode("ascii", "replace").strip()
    stderr = result.stderr.decode("ascii", "replace").strip()
    if profile == "native" and stderr in ("", scatter_log.MISS):
        summary = scatter_log.parse(stdout)
        if (summary["lanes"] != width or (summary["status"] == "PASS") != (result.returncode == 0)
                or (stderr and summary["status"] == "PASS")):
            raise ValueError("Scatter result disagrees with the link or exit status")
        summary["source"] = "Live dma_smoke --sg-write"
        return summary
    if result.returncode or stderr:
        if stderr.startswith(("Open VFIO", "Read PCI IOMMU group", "Map VFIO", "Initialize VFIO",
                              "Bind the endpoint", "Open VFIO PCI", "VFIO_GROUP", "The Linux VFIO")):
            raise Blocked("VFIO access, IOMMU isolation or locked memory requirement failed")
        if "signature" in stderr:
            raise ValueError("DMA register signature mismatch")
        if "clear PCI bus mastering" in stderr:
            raise ValueError("PCI bus-master cleanup failed. Check the endpoint before reuse.")
        raise ValueError("DMA tester failed. Check the image, queue state and transfer integrity.")
    if profile == "pcie-native":
        if stdout != "HAWKEYE_NATIVE_DMA_PASS":
            raise ValueError("Missing native DMA pass marker")
        return {"status": "PASS", "bytes_per_direction": 4, "pattern": "0x5b23a149",
                "check": "Posted write and ordered readback"}
    if profile == "pcie-dma":
        return vendor_results(stdout, width, link_actual)
    raise ValueError("Unexpected DMA profile or transfer result")


def run(profile, bdf=None, upstream=None, link="gen3", transfer=False):
    host = pcie.check(bdf, upstream, PROFILES[profile], link)
    boot = host.pop("boot_id", None)
    report = dict(profile=profile, pcie=host, status=host["status"], transfer="NOT_RUN",
                  reason="Enumeration only", evidence={})
    if host["status"] != "PASS":
        report.update(transfer="BLOCKED" if transfer else "NOT_RUN",
                      reason=" ".join(host["problems"]) if host["status"] == "FAIL" else "Cannot read PCIe state")
        return report
    if not transfer:
        return report
    try:
        prerequisites(profile, host)
        if profile == "pcie-pio":
            evidence = pio.run(host["bdf"], write_restore=True, upstream=host["upstream"], link=host["link_actual"])
            evidence.pop("pcie", None)
        else:
            result, digest = run_dma(profile, host)
            after = pcie.check(host["bdf"], host["upstream"], PROFILES[profile], host["link_actual"])
            restored = (after["status"] == "PASS" and after.get("boot_id") == boot
                        and all(after.get(key) == host[key] for key in ("command", "driver", "bars")))
            report["postflight"] = {"state_restored": restored, "aer": after.get("aer")}
            if not restored:
                raise ValueError("DMA endpoint changed after the run. Check PCI settings before reuse.")
            evidence = decode(profile, result, host["width"], host["link_actual"])
            evidence["source_sha256"] = digest
        outcome = evidence["status"]
        reason = evidence.get("reason") or ("Transfer verified" if outcome == "PASS" else "Scatter target missed")
        report.update(transfer=outcome, status=outcome, reason=reason, evidence=evidence)
    except Blocked as error:
        report.update(status="BLOCKED", transfer="BLOCKED", reason=str(error))
    except ValueError as error:
        report.update(status="FAIL", transfer="FAIL", reason=str(error))
    except (KeyError, OSError, subprocess.SubprocessError):
        report.update(status="ERROR", transfer="ERROR", reason="Host access, compiler or test execution failed")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("profile", choices=PROFILES)
    cli.add_argument("--bdf", type=str.lower)
    cli.add_argument("--upstream", type=str.lower)
    cli.add_argument("--link", choices=pcie.TARGETS, default="gen3")
    cli.add_argument("--transfer", action="store_true",
                     help="run transfers only on an exclusively held, freshly loaded matching image")
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args()
    report = run(args.profile, args.bdf, args.upstream, args.link, args.transfer)
    print(json.dumps(report, indent=2) if args.json else report["status"] + "  " + report["reason"])
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
