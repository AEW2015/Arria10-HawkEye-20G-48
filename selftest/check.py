#!/usr/bin/env python3
"""Program the 5B23 SRAM once and check the clock, both DDR4 banks and PCIe."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone

if __package__ and __package__ != "__main__":
    from . import host
else:
    import host
import hawkeye as hw

# The release builder embeds the hash and physical USERCODE of this one image.
try:
    from image_info import DIGEST, USERCODE
except ImportError:
    DIGEST = USERCODE = None

SIGNATURE = 0x48454231
TARGETS = {"A": 4096, "B": 16384}
GEN3 = {value: key for key, value in hw.LINKS.items() if key.startswith("gen3")}


def say(message):
    print(message, flush=True)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def framed(value):
    return int("".join("A" + c for c in f"{value:04X}"), 16)


def binary(gray):
    result = 0
    while gray:
        result ^= gray
        gray >>= 1
    return result


def payload(name):
    if not DIGEST or not USERCODE:
        raise RuntimeError("Run the release check.pyz beside hawkeye.svf, or build a kit first.")
    if not name.is_file():
        raise RuntimeError("Place hawkeye.svf beside check.pyz.")
    data = name.read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise RuntimeError("Wrong hawkeye.svf checksum. Use both files from the same release.")
    return data


@contextmanager
def reservation():
    cache = Path.home()/".cache/quartus-jtag"
    cache.mkdir(exist_ok=True, parents=True, mode=0o700)
    with (cache/"farm-hawkeye.lock").open("a") as bench:
        try:
            fcntl.flock(bench, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another test owns this board. Wait for it to finish.") from None
        if (cache/"farm-bringup.hold").exists():
            raise RuntimeError("An earlier transfer or clock change needs recovery. Keep the FPGA undisturbed.")
        with hw.reserve() as fd:
            yield fd


def progress(done, start):
    while not done.wait(15):
        say(f"    Programming • {round(time.monotonic()-start)} s elapsed")


class Cable:
    def __init__(self, folder, fd, selected):
        self.folder, self.fd, self.selected = Path(folder), fd, selected

    def program(self, data):
        path = self.folder/"hawkeye.svf"
        path.write_bytes(data)
        start = time.monotonic()
        done = threading.Event()
        worker = threading.Thread(target=progress, args=(done,start), daemon=True)
        worker.start()
        try:
            hw.play(path, self.selected, timeout=1200, pass_fds=(self.fd,))
        finally:
            done.set()
            worker.join()
        if hw.cable() != self.selected:
            raise RuntimeError("USB-Blaster changed during programming")
        return round(time.monotonic()-start, 2)

    def scan(self, body=""):
        # Physical ID, immutable release USERCODE and design signature precede
        # every read. This temporary scan has no FPGA configuration instruction.
        commands = (hw.START + "SIR 10 TDI (007);\n"
                    f"SDR 32 TDI (FFFFFFFF) TDO ({USERCODE}) MASK (FFFFFFFF);\n"
                    + hw.virtual(0, expected=SIGNATURE) + body + hw.END)
        path = self.folder/"read.svf"
        path.write_text(commands, encoding="ascii")
        hw.play(path, self.selected, pass_fds=(self.fd,))

    def read(self, ir):
        # openFPGALoader 0.13.1 only prints captured TDO on a failed comparison.
        # An impossible data frame requests readback. Never accept a failed
        # programming operation or a mismatched identity as a register value.
        try:
            self.scan(hw.virtual(ir, expected=0xFFFFFFFF))
        except hw.CheckFailed as exc:
            first, _, output = str(exc).partition("\n")
            prefix, marker, suffix = output.partition("TDO value ")
            match = re.fullmatch(r"((?:A[0-9A-F]){4}) isn't the one expected: FFFFFFFF\n"
                                 r"Cannot proceed because of error\(s\) at line [0-9a-fA-F]+", suffix, re.I)
            if (first == f"{hw.LOADER[0]} exit 1" and marker and match
                    and not re.search(r"error|timeout|problem",prefix,re.I)):
                return int(match[1][1::2],16)
            raise
        raise hw.CheckFailed("Missing self-test data frame. Verify the image and loader version.")

    def confirm_masked(self, ir, expected, mask):
        self.scan(hw.virtual(ir, expected=framed(expected), mask=framed(mask) | 0xF0F0F0F0))

    def confirm(self, ir, expected, count=1):
        vector = hw.virtual(ir, expected=framed(expected))
        if count > 1:
            vector = "RUNTEST IDLE 0.100 SEC;\n" + vector
        self.scan(vector * count)


def snapshot(cable):
    ctl = cable.read(1)
    flags = cable.read(2)
    banks = {}
    for i, name in enumerate(TARGETS):
        gray = cable.read(3+i) | ((ctl >> (15-i)) & 1) << 16
        edges = cable.read(6+i) | ((ctl >> (13-i)) & 1) << 16
        banks[name] = dict(verified_mib=binary(gray), reference_hz=edges*2560,
                           flags=(flags >> (8-8*i)) & 255)
    return dict(id=ctl & 255, locked=bool(ctl & 256), failed=bool(ctl & 512), banks=banks)


def bank_problem(cable, name, row, target, previous, calibrated):
    count, flags, hz = row["verified_mib"], row["flags"], row["reference_hz"]
    if flags & 0x1A:
        index = 9 if name == "A" else 11
        address = cable.read(index) | (cable.read(index + 1) << 16)
        words = cable.read(13) if name == "A" else (cable.read(14) | (cable.read(15) << 16))
        row.update(failed_address=address, failed_words=words)
        reason = "calibration" if flags & 2 else ("timeout" if flags & 16 else "data mismatch")
        return f"DDR {name} {reason}, flags 0x{flags:02X}, burst 0x{address:X}, word mask 0x{words:X}"
    if not previous[name] <= count <= target:
        return f"DDR {name} invalid progress {count}/{target} MiB"
    previous[name] = count
    if flags & 0xE1 == 0xE1:
        calibrated.add(name)
    elif name in calibrated:
        return f"DDR {name} lost calibration or reference"
    if flags & 4 and (flags != 0xE5 or count != target or abs(hz - 200000000) > 2000000):
        return f"DDR {name} inconsistent final coverage, calibration or clock"


def check_memory(cable, report, timeout=120):
    deadline = time.monotonic() + timeout
    previous = dict(A=0, B=0)
    calibrated, faults, finished = set(), {}, {}
    while True:
        sample = snapshot(cable)
        report["clock"] = {k: sample[k] for k in ("id", "locked", "failed")}
        report["banks"] = sample["banks"]
        if sample["failed"] or (sample["locked"] and sample["id"] != 0x26):
            detail = cable.read(8)
            report["clock"].update(step=detail >> 8, error=detail & 255)
            raise hw.CheckFailed(f"Si5338 ID 0x{sample['id']:02X} at step {detail >> 8}, error 0x{detail & 255:02X}")

        fields = []
        for name, target in TARGETS.items():
            row = sample["banks"][name]
            if name in faults:
                sample["banks"][name] = finished[name]
            else:
                problem = bank_problem(cable, name, row, target, previous, calibrated)
                if problem:
                    faults[name] = problem
                    finished[name] = row
            count = sample["banks"][name]["verified_mib"]
            fields.append(f"DDR {name} FAIL" if name in faults else f"DDR {name} {count:,}/{target:,} MiB")
        say("    " + "    ".join(fields))

        pending = [name for name, row in sample["banks"].items()
                   if name not in faults and row["flags"] != 0xE5]
        if sample["locked"] and not pending:
            break
        if time.monotonic() >= deadline:
            if not sample["locked"]:
                faults["CLK"] = "Si5338 setup did not complete"
            for name in pending:
                faults[name] = f"DDR {name} timed out. Check the reference clock and installed memory."
            break
        time.sleep(2)

    # Recheck terminal results with positive TDO comparisons. A bad DIMM
    # must not prevent a valid result for the onboard bank or the link.
    if not faults:
        cable.confirm(1, 0x3126)
        cable.confirm(2, 0xE5E5)
    else:
        if "CLK" not in faults:
            cable.confirm_masked(1, 0x0126, 0x03FF)
        for name, mask in (("A", 0xFF00), ("B", 0x00FF)):
            if name not in faults:
                cable.confirm_masked(2, 0xE5E5, mask)
    if "CLK" not in faults:
        say("PASS  CLK     Si5338 ID 0x26 and PLL lock")
    for i, (name, target) in enumerate(TARGETS.items()):
        if name not in faults:
            cable.confirm(3 + i, target ^ (target >> 1))
            row = report["banks"][name]
            say(f"PASS  DDR {name}   {target:,} MiB across four passes • {row['reference_hz']/1e6:.6f} MHz")
    if faults:
        raise hw.CheckFailed(" | ".join(faults.values()))


def check_link(cable, report):
    word = cable.read(5)
    if word not in GEN3:
        raise hw.CheckFailed(f"PCIe monitor 0x{word:04X}. Check slot power, reference clock and Gen3 support.")
    cable.confirm(5, word, 30)
    link = GEN3[word]
    report["pcie"] = dict(link=link, samples=30, word=hex(word))
    return link


def run(args, report):
    here = Path(sys.argv[0]).resolve().parent
    tool = shutil.which("openFPGALoader")
    if not tool:
        raise RuntimeError("Install openFPGALoader with USB-Blaster support and put it on PATH.")
    hw.LOADER[0] = tool
    report["loader"] = hw.run([tool,"-V"]).strip()
    data = payload(here/"hawkeye.svf") if not args.status else None
    report["image_sha256"] = DIGEST
    if not USERCODE:
        raise RuntimeError("Use the check.pyz release script.")
    say("[1/4] Checking USB-Blaster, Arria 10 and the idle PCIe slot")
    with reservation() as fd, tempfile.TemporaryDirectory(prefix="hawkeye-") as folder:
        before = host.preflight()
        selected = hw.cable()
        node = Path("/dev/bus/usb") / f"{int((hw.USB/selected[0]/'busnum').read_text()):03d}" / f"{selected[1]:03d}"
        if not os.access(node, os.R_OK | os.W_OK):
            raise RuntimeError(f"USB-Blaster access required at {node}. Install the USB permissions rule.")
        chain = dict(passed=[])
        hw.check_locked(None, None, chain, fd)
        report["jtag"] = chain["measurements"]
        cable = Cable(folder, fd, selected)
        if data is not None:
            say("[2/4] Loading hawkeye.svf once • SRAM only • both DDR banks will be overwritten")
            report["load_seconds"] = cable.program(data)
            say(f"    Programmed in {report['load_seconds']:.1f} s")
            time.sleep(2)
        else:
            say("[2/4] Reading the resident design without reprogramming")
        cable.scan()
        say("[3/4] Checking the Si5338 and DDR4-1600 on banks A and B")
        failures = []
        try:
            check_memory(cable, report)
        except hw.CheckFailed as exc:
            failures.append(str(exc))
            say(f"FAIL  {exc}")
        say("[4/4] Checking PCIe link and Linux enumeration")
        link = None
        try:
            link = check_link(cable, report)
            say(f"PASS  PCIe    Gen3 ×{link[-1]} • 30/30 L0 samples")
        except hw.CheckFailed as exc:
            failures.append(str(exc))
            say(f"FAIL  {exc}")
        enumeration = host.postflight(before, link)
        enumeration.get("state", {}).pop("boot_id", None)
        report["host"] = enumeration
        say(f"{enumeration['status']}  Linux   {enumeration['message']}")
        if failures:
            raise hw.CheckFailed(" | ".join(failures))
        report["status"] = "PASS"
        say("PASS  CLK • DDR A • DDR B • PCIe link")
        if enumeration["status"] != "PASS":
            say("      Host enumeration unverified. Do not start host transfers.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="Requires an idle 5B23 and the 4 GiB test SO-DIMM. "
        "Default operation overwrites SRAM and both DDR banks, interrupts PCIe and sets the volatile Si5338 profile.")
    parser.add_argument("--status", action="store_true", help="only re-read the running test image")
    parser.add_argument("--json", type=Path, help="save a new result file")
    args = parser.parse_args()
    if args.json and args.json.exists():
        parser.error("Choose a new output file.")
    record = dict(start=utc(),status="FAIL",mode="status" if args.status else "program")
    try:
        run(args, record)
    except (OSError, RuntimeError, hw.CheckFailed, ValueError, subprocess.TimeoutExpired) as exc:
        record["problem"] = str(exc)
        print(f"STOP  {exc}",file=sys.stderr)
    except KeyboardInterrupt:
        print("Interrupted. Verify the board state before retrying.", file=sys.stderr)
        return 130
    record["end"] = utc()
    if args.json:
        try:
            with args.json.open("x") as out:
                json.dump(record, out, indent=2)
                out.write("\n")
        except OSError as exc:
            print(f"Cannot write report. {exc}", file=sys.stderr)
            return 1
    return 0 if record["status"]=="PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
