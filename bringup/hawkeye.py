#!/usr/bin/env python3
"""Check a HawkEye-20G-480 (5B23) with openFPGALoader and a USB-Blaster I."""

import argparse
import contextlib
import fcntl
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

VERSION = "1.4.0"
IDCODE = 0x02E240DD
LOADER = ["openFPGALoader", "-c", "usb-blaster", "--misc-device", "02e240dd,10,HawkEye"]
USB = Path("/sys/bus/usb/devices")
IMAGES = Path(__file__).resolve().parent / "images"
SHA256 = {
    "clock": "96747a765d7719cc6cfa0480115acd4d3513e39dfaded9f612ad025d81aec76a",
    "native": "90414f44a67155e3f2bc8b79db421f605e08224a4142f698384a481a398fc192",
}
SOF_SHA256 = {
    "clock": "5bcee8b239f30b8d31e400e685d33c209ef39a00d6c973b455dcee1b15dc06ce",
    "native": "09e36359a15b78931f86d10afa7df67ea8441f85c68e274f9e423f3d15454c67",
}
USERCODE = {"clock": 0x153B8566, "native": 0x15407939}
SIGNATURE = {"clock": 0x48454350, "native": 0x48455043}
BYPASS_PATTERNS = ("A5A55A5A", "5A5AA5A5", "00FF55AA96C33C69" * 16)
REG2_LOW6 = 0x26
READ_TOGGLES = (1, 0)
NATIVE_SAMPLES = 30
# Native monitor layout from hawkeye_pcie_native.sv.in. PERST_N, link_up,
# Gen3, !reset, speed[1:0], lane_count[3:0], LTSSM[4:0] must all agree.
LINKS = {"gen3x1": 0x7E2F, "gen3x2": 0x7E4F, "gen3x4": 0x7E8F, "gen3x8": 0x7F0F, "gen2x1": 0x6C2F}
START = "STATE RESET;\nSDR 32 TDI (FFFFFFFF) TDO (02E240DD) MASK (FFFFFFFF);\n"
END = "STATE RESET;\nRUNTEST RESET 6 TCK;\n"


class CheckFailed(Exception):
    """A measurement failed or the expected response was missing."""


@contextlib.contextmanager
def reserve():
    locks = Path.home() / ".cache" / "quartus-jtag"
    locks.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (locks / "arria10.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OSError("The Arria 10 cable is in use. Retry when the bench is idle.")
        if (locks / "arria10.payload-hold").exists():
            raise OSError("An active hardware test has reserved the FPGA. Leave it undisturbed.")
        yield handle.fileno()


def cable():
    # The USB-Blaster I backend opens the first VID:PID it finds.
    found = []
    for vendor in USB.glob("*/idVendor"):
        path = vendor.parent
        if vendor.read_text().strip() == "09fb" and (path / "idProduct").read_text().strip() == "6001":
            found.append((path.name, int((path / "devnum").read_text())))
    if len(found) != 1:
        raise OSError(f"Found {len(found)} USB-Blaster I cables. Connect exactly one 09fb:6001.")
    return found[0]


def run(args, timeout=20, pass_fds=()):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                            pass_fds=pass_fds)
    output = result.stdout.strip()
    # Some USB transfer errors are logged without a nonzero exit status.
    if result.returncode or re.search(r"(?i)\berror\b|\btimeout\b|problem -?\d+ written", output):
        raise CheckFailed(f"{args[0]} exit {result.returncode}\n{output[-1200:]}")
    return output


def identify(output):
    ids = re.findall(r"(?im)^\s*idcode\s+(0x[0-9a-f]+)\s*$", output)
    indices = re.findall(r"(?im)^\s*index\s+(\d+):\s*$", output)
    if indices != ["0"] or [int(i, 16) for i in ids] != [IDCODE]:
        raise CheckFailed(f"Expected one 0x{IDCODE:08X} TAP. Check power and wiring.\n{output[-800:]}")


def bypass():
    # BYPASS captures zero, then returns TDI one bit later. Exercise both
    # short scans and transfers longer than one USB packet.
    text = START + "SIR 10 TDI (3FF) TDO (001) MASK (003);\n"
    for pattern in BYPASS_PATTERNS:
        bits = len(pattern) * 4
        mask = (1 << bits) - 1
        expected = (int(pattern, 16) << 1) & mask
        text += f"SDR {bits} TDI ({pattern}) TDO ({expected:0{len(pattern)}X}) MASK ({mask:X});\n"
    return text + END


def virtual(instruction, data=0, expected=None, mask=0xFFFFFFFF):
    # Single SLD node, one select bit above the four-bit instruction.
    text = f"SIR 10 TDI (00E);\nSDR 5 TDI ({16 + instruction:02X});\nSIR 10 TDI (00C);\n"
    text += f"SDR 32 TDI ({data:08X})"
    if expected is not None:
        text += f" TDO ({expected:08X}) MASK ({mask:08X})"
    return text + ";\n"


def functional(profile, link="gen3x8", samples=NATIVE_SAMPLES):
    # Check USERCODE before selecting anything inside the configured FPGA.
    text = START + f"SIR 10 TDI (007);\nSDR 32 TDI (FFFFFFFF) TDO ({USERCODE[profile]:08X}) MASK (FFFFFFFF);\n"
    if profile == "clock":
        text += virtual(1, expected=SIGNATURE[profile])
        # Two read commands, bit 24 clear. Require a completion toggle,
        # zero error byte and the Si5338 ID in register 2 on each read.
        for toggle in READ_TOGGLES:
            text += virtual(3, data=0x7102) + "RUNTEST IDLE 0.020 SEC;\n"
            text += virtual(2, expected=(toggle << 16) | REG2_LOW6, mask=0x1FF3F)
    else:
        text += virtual(0, expected=SIGNATURE[profile])
        for _ in range(samples):
            text += "RUNTEST IDLE 0.100 SEC;\n" + virtual(1, expected=LINKS[link])
    return text + END


def play(path, selected, timeout=30, pass_fds=()):
    if cable() != selected:
        raise OSError("USB-Blaster changed during the check. Start again.")
    output = run([*LOADER, "--index-chain", "0", str(path)], timeout, pass_fds)
    if "end of SVF file" not in output.splitlines():
        raise CheckFailed(f"Missing SVF completion message.\n{output[-800:]}")


def detect_gen3(path, selected, lock_fd):
    """Select a width for the subsequent 30 full-word comparisons."""
    # openFPGALoader 0.13.1 reports SVF readback only on mismatch, printing
    # bytes without leading zeroes. Recognize only supported narrower Gen3
    # responses to this one x8 probe. Never retry a failed stability test.
    path.write_text(functional("native", "gen3x8", samples=1), encoding="ascii")
    try:
        play(path, selected, pass_fds=(lock_fd,))
    except CheckFailed as exc:
        header, _, output = str(exc).partition("\n")
        prefix, marker, tail = output.partition("TDO value ")
        match = re.fullmatch(r"(?:00|0000)([0-9A-F]{4}) isn't the one expected: 00007F0F\n"
                             r"Cannot proceed because of error\(s\) at line [0-9A-Fa-f]+", tail)
        if (marker and header == "openFPGALoader exit 1" and match
                and not re.search(r"(?i)error|timeout|problem", prefix)):
            for link in ("gen3x1", "gen3x2", "gen3x4"):
                if int(match[1], 16) == LINKS[link]:
                    return link
        raise
    return "gen3x8"


def image(profile, directory=None, fmt="svf"):
    hashes = {"svf": SHA256, "sof": SOF_SHA256}[fmt]
    path = (directory or IMAGES) / f"{profile}.{fmt}"
    if not path.is_file():
        raise OSError(f"Missing {path.name}. Extract the complete bring-up kit from GitHub Releases.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != hashes[profile]:
        raise OSError(f"Wrong SHA-256 for {path.name}. Download a fresh kit before programming.")
    return data


def quartus_cable(selected, lock_fd):
    """Require one USB-Blaster I and one FPGA on the same port as openFPGALoader."""
    if cable() != selected:
        raise OSError("USB-Blaster changed before Quartus discovery")
    chain = run(["jtagconfig"], pass_fds=(lock_fd,))
    rows = [s.strip() for s in chain.splitlines() if s.strip()]
    name = f"USB-Blaster [{selected[0]}]"
    if (len(rows) != 2 or not re.fullmatch(r"1\)\s+" + re.escape(name), rows[0])
            or not re.fullmatch(rf"{IDCODE:08X}(?:\s+.*)?", rows[1], re.I)):
        raise CheckFailed(f"Expected only {name} with one 0x{IDCODE:08X} TAP.\n{chain[-800:]}")
    return name


def program_sof(path, name, selected, lock_fd):
    if cable() != selected:
        raise OSError("USB-Blaster changed after Quartus discovery")
    output = run(["quartus_pgm", "-m", "jtag", "-c", name, "-o", f"p;{path}@1"],
                 timeout=1200, pass_fds=(lock_fd,))
    ids = re.findall(r"JTAG ID code 0x([0-9A-Fa-f]+)\b", output)
    confirmed = re.search(r"JTAG ID code .*?Configuration succeeded.*?Successfully performed operation\(s\)",
                          output, re.S)
    failed = re.search(r"\b(?:unsuccessful|failed|[1-9][0-9]* errors?)\b", output, re.I)
    if len(ids) != 1 or ids[0].upper() != f"{IDCODE:08X}" or not confirmed or failed:
        raise CheckFailed(f"Quartus did not confirm SRAM configuration.\n{output[-1200:]}")


def check(args, report):
    started = time.monotonic()
    report["measurements"] = {}
    try:
        profile = args.load or ("native" if args.check_native else None)
        if profile == "native":
            report["link_target"] = args.link or "gen3"
        report["stage"] = "setup"
        fmt = getattr(args, "format", None) or "svf"
        data = image(args.load, fmt=fmt) if args.load else None
        report["loader"] = run(["openFPGALoader", "-V"])
        with reserve() as lock_fd:
            check_locked(profile, data, report, lock_fd, fmt=fmt)
    finally:
        report["elapsed_s"] = round(time.monotonic() - started, 6)


def check_locked(profile, data, report, lock_fd, fmt="svf"):
    # Successful SVF comparisons establish only the bits selected by each mask.
    measurements = report.setdefault("measurements", {})
    # Inherit the lock so an interrupted parent cannot leave the loader
    # running on a cable that another process believes to be available.
    with tempfile.TemporaryDirectory(prefix="hawkeye-") as directory:
        selected = cable()
        report["usb_port"] = selected[0]
        report["stage"] = "detect"
        identify(run([*LOADER, "--detect"], pass_fds=(lock_fd,)))
        measurements["idcode"] = f"0x{IDCODE:08X}"
        path = Path(directory) / "probe.svf"
        report["stage"] = "IDCODE, instruction capture and BYPASS"
        path.write_text(bypass(), encoding="ascii")
        play(path, selected, pass_fds=(lock_fd,))
        measurements.update(capture_ir="01", bypass_bits=[4 * len(p) for p in BYPASS_PATTERNS])
        report["passed"].append(f"JTAG 0x{IDCODE:08X}, capture-IR and 3 BYPASS patterns")
        if data is not None:
            # Pass exactly the bytes that were hashed, in a private directory.
            if fmt == "sof":
                report["stage"] = "Quartus cable and chain"
                name = quartus_cable(selected, lock_fd)
                sof = Path(directory) / f"{profile}.sof"
                if any(c in str(sof) for c in ";@"):
                    raise OSError("Choose a TMPDIR without Quartus operation delimiters")
                sof.write_bytes(data)
                report["sof_sha256"] = SOF_SHA256[profile]
            else:
                path.write_bytes(data)
                report["svf_sha256"] = SHA256[profile]
            report["stage"] = f"load {profile} into SRAM"
            print(f"Replacing FPGA SRAM with {profile}. Leave power and JTAG connected. "
                  "This can take several minutes.", file=sys.stderr, flush=True)
            if fmt == "sof":
                program_sof(sof, name, selected, lock_fd)
            else:
                play(path, selected, timeout=1200, pass_fds=(lock_fd,))
            time.sleep(2)  # Allow PCIe link training and fabric startup.
            report["passed"].append(f"{profile} SRAM programming and configuration status")
        if profile:
            report["stage"] = f"{profile} USERCODE and functional test"
            link = report.get("link_target", "gen3")
            if profile == "native" and link == "gen3":
                link = detect_gen3(path, selected, lock_fd)
            path.write_text(functional(profile, link), encoding="ascii")
            play(path, selected, pass_fds=(lock_fd,))
            measurements.update(usercode=f"0x{USERCODE[profile]:08X}", signature=f"0x{SIGNATURE[profile]:08X}")
            if profile == "native":
                report["link_actual"] = link
                measurements.update(status_word=f"0x{LINKS[link]:08X}", samples=NATIVE_SAMPLES)
            else:
                measurements.update(reg2_low6=f"0x{REG2_LOW6:02X}", reads=len(READ_TOGGLES))
            report["passed"].append("Si5338 at 0x71, register 2 ID and two fresh I2C completions"
                                    if profile == "clock" else f"Native PCIe monitor, {link} L0, 30/30 samples")
    report["stage"] = "complete"


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--version", action="version", version=VERSION)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--check-native", action="store_true", help="read the kit's running native PCIe monitor")
    mode.add_argument("--load", choices=SHA256, help="load the kit image and check its function")
    cli.add_argument("--format", choices=("svf", "sof"),
                     help="program with openFPGALoader (svf, default) or Quartus (sof). Both require openFPGALoader")
    cli.add_argument("--link", choices=("gen3", *LINKS),
                     help="gen3 accepts x1, x2, x4 or x8 (default). Specify a width to require an exact link")
    cli.add_argument("--replace-sram", action="store_true",
                     help="acknowledge loss of the current FPGA design and PCIe link. Required with --load")
    cli.add_argument("--json", action="store_true", help="print the report as JSON")
    args = cli.parse_args()
    if args.format and not args.load:
        cli.error("--format applies only to --load clock or --load native")
    if args.link and not (args.load == "native" or args.check_native):
        cli.error("--link applies only to --check-native or --load native")
    if bool(args.load) != args.replace_sram:
        cli.error("--load and --replace-sram must be given together on an idle 5B23 board")
    report = {"version": VERSION, "utc": datetime.now(timezone.utc).isoformat(),
              "mode": args.load or ("check-native" if args.check_native else "jtag"), "passed": []}
    try:
        check(args, report)
        report["status"] = "PASS"
    except CheckFailed as error:
        report.update(status="FAIL", problem=str(error))
    except (OSError, subprocess.TimeoutExpired) as error:
        report.update(status="ERROR", problem=str(error))
    if "problem" in report and ("svf_sha256" in report or "sof_sha256" in report):
        report["problem"] += "\nSRAM may have changed. Leave the board idle until you restore or recheck the design."
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for item in report["passed"]:
            print(f"PASS  {item}", flush=True)
        if "problem" in report:
            print(f"{report['status']}  {report['stage']}\n{report['problem']}", file=sys.stderr)
        elif report["mode"] == "jtag":
            print("JTAG only. Fabric, clocks, PCIe, memory and SFP+ are still untested.")
    return {"PASS": 0, "FAIL": 1, "ERROR": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
