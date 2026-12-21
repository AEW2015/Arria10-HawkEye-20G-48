#!/usr/bin/env python3
"""Overwrite and verify both DDR4 banks on an idle 5B23 with the 4 GiB reference SO-DIMM."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

if __package__:
    from . import ddr_log, hawkeye as hw
else:
    import ddr_log
    import hawkeye as hw


HERE = Path(__file__).resolve().parent
PROJECTS = HERE / "projects" if (HERE / "projects").is_dir() else HERE.parent
CLOCK = HERE / "clock_profile.tcl"
STRESS = PROJECTS / "ddr4_probe/read_memory_stress.tcl"
SFP = PROJECTS / "sfp_fabric_probe/read_status.tcl"
SOF_SHA256 = {
    "ddr1600": "cff86f99e7f1570cef9ca6d77e52873526883ec83c88f76ece8a1a3d986bdc2e",
    "ddr2400t": "d3141cb3264cf13b95d4c8a98f87d917acf379007aaa03e656144d60e7945bc8",
}


def image(profile, directory=None):
    data = ((directory or hw.IMAGES) / f"{profile}.sof").read_bytes()
    if hashlib.sha256(data).hexdigest() != SOF_SHA256[profile]:
        raise OSError(f"Wrong SHA-256 for {profile}.sof. Extract a fresh release.")
    return data


def preflight(profile):
    if profile not in (*SOF_SHA256, "sfp"):
        raise ValueError("Unknown clock profile")
    for tool in ("openFPGALoader", "jtagconfig", "quartus_pgm", "quartus_stp"):
        if not shutil.which(tool):
            raise OSError(f"Missing {tool} on PATH")
    for required in (CLOCK, SFP if profile == "sfp" else STRESS, PROJECTS / "scripts/jtag_cable.tcl",
                     PROJECTS / "ddr4_probe/setup_bank_b_clock.tcl", PROJECTS / "ddr4_probe/read_traffic_test.tcl",
                     PROJECTS / "clockchip_probe/si5338_io.tcl", PROJECTS / "clockchip_probe/read_probe.tcl"):
        if not required.is_file():
            raise OSError(f"Missing {required}. Extract the complete release.")


def program_locked(profile, data, lock_fd, report, selected=None):
    """Program verified SOF bytes under hw.reserve(), keeping the same physical cable."""
    report.setdefault("passed", [])
    if selected is None:
        selected = hw.cable()
        hw.check_locked(None, None, report, lock_fd)
    report["stage"] = f"load {profile} into SRAM"
    with tempfile.TemporaryDirectory(prefix="hawkeye-") as directory:
        path = Path(directory) / "image.sof"
        if any(c in str(path) for c in ";@"):
            raise OSError("Choose a TMPDIR without Quartus operation delimiters")
        path.write_bytes(data)
        name = hw.quartus_cable(selected, lock_fd)
        print(f"Replacing FPGA SRAM with {profile}. Leave power and JTAG connected.", file=sys.stderr, flush=True)
        hw.program_sof(path, name, selected, lock_fd)
    time.sleep(2)
    report["passed"].append(f"{profile} SRAM programming and configuration status")
    return selected


def quartus_stp(script, args, selected, lock_fd, timeout=120, on_line=None):
    name = hw.quartus_cable(selected, lock_fd)
    cmd = ["quartus_stp", "-t", str(script), *args]
    opts = dict(env=dict(os.environ, HAWKEYE_JTAG_CABLE=name), pass_fds=(lock_fd,),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, errors="replace")
    if on_line is None:
        process = subprocess.run(cmd, timeout=timeout, **opts)
        output = process.stdout
    else:
        # Drain stdout while the Tcl script is polling both hardware counters.
        # Always wait for the reader before the clock context can unwind.
        lines = []
        errors = []
        def observe():
            for line in process.stdout:
                lines.append(line)
                if not errors:
                    try:
                        on_line(line)
                    except Exception as exc:
                        errors.append(exc)
        with subprocess.Popen(cmd, **opts) as process:
            reader = threading.Thread(target=observe)
            reader.start()
            try:
                process.wait(timeout=timeout)
            finally:
                if process.poll() is None:
                    process.kill()
                reader.join()
        if errors:
            raise errors[0]
        output = "".join(lines)
    if hw.cable() != selected:
        raise OSError("USB-Blaster changed during the test")
    if (process.returncode or "Quartus Prime Signal Tap was successful. 0 errors" not in output
            or re.search(r"(?im)^\s*Error\b|\b(unsuccessful|failed|[1-9][0-9]* errors?)\b", output)):
        first = re.search(r"(?m)^BANK_[AB]_STRESS_ERROR .*", output)
        detail = first.group() if first else output[-1200:]
        raise hw.CheckFailed(f"{script.name} exit {process.returncode}\n{detail}")
    return output


@contextmanager
def clock_profile(profile, selected, lock_fd, report=None, on_line=None):
    """Save before the first clock write. Never release the cable between setup and recovery."""
    if profile not in (*SOF_SHA256, "sfp"):
        raise ValueError("Unknown clock profile")

    def read():
        options = {"on_line": on_line} if on_line else {}
        if profile == "sfp":
            return quartus_stp(SFP, [], selected, lock_fd, **options)
        return quartus_stp(STRESS, [profile[3:]], selected, lock_fd, timeout=960, **options)

    # Treat a normal shell hangup or termination like Ctrl+C, so Python
    # unwinds the context before exiting. Preserve application handlers.
    handlers = {}
    try:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGHUP):
                if signal.getsignal(sig) == signal.SIG_DFL:
                    handlers[sig] = signal.signal(sig, signal.default_int_handler)
        with _temporary_clocks(profile, selected, lock_fd, report if report is not None else {}):
            yield read
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


@contextmanager
def _temporary_clocks(profile, selected, lock_fd, report):
    directory = Path(tempfile.mkdtemp(prefix="hawkeye-"))
    snapshot = directory / "clock.dict"
    applied = False
    try:
        report["clock_restored"] = False
        text = quartus_stp(CLOCK, ["apply", profile, str(snapshot)], selected, lock_fd)
        applied = True
        if not snapshot.is_file() or f"SI5338_PROFILE_APPLIED {profile}" not in text.splitlines():
            raise hw.CheckFailed("Clock setup or original register snapshot was not confirmed")
        yield
    finally:
        # Leave the private snapshot in place on failure. Defer interrupts
        # during restoration, including in the child holding the cable lock.
        previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM, signal.SIGHUP})
        try:
            if snapshot.is_file():
                text = quartus_stp(CLOCK, ["restore", profile, str(snapshot)], selected, lock_fd)
                if "SI5338_ORIGINAL_PROFILE_RESTORED" not in text.splitlines():
                    raise hw.CheckFailed("Missing clock restoration confirmation")
                report["clock_restored"] = True
            elif applied:
                raise hw.CheckFailed("Missing original Si5338 snapshot")
            else:
                report["clock_restored"] = None
            shutil.rmtree(directory)
        except (OSError, hw.CheckFailed, subprocess.TimeoutExpired) as exc:
            raise hw.CheckFailed(f"Clock restoration unconfirmed. Keep the board idle. "
                                 f"Check {profile} snapshot path {snapshot}\n{exc}") from exc
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def run(rate="1600", images=None, *, allow_overclock=False, report=None):
    """Destructive test. Leave DDR SRAM active and restore the original volatile clock settings."""
    if rate not in ("1600", "2400t") or (rate == "2400t") != allow_overclock:
        raise ValueError("Use 1600 or explicitly authorize the 2400t overclock")
    profile = "ddr" + rate
    started = time.monotonic()
    if report is None:
        report = {}
    report.update(utc=datetime.now(timezone.utc).isoformat(), profile=profile, version=hw.VERSION,
                  rate=rate, sof_sha256=SOF_SHA256[profile], passed=[], clock_restored=None, stage="setup")
    data = image(profile, images)
    preflight(profile)
    print(f"DDR4-{rate.upper()} overwrites both banks and drops the current PCIe link.", file=sys.stderr)
    if allow_overclock:
        print("WARNING: 2400T exceeds the reference rating and has negative modeled timing margins.", file=sys.stderr)
    with hw.reserve() as fd:
        selected = program_locked(profile, data, fd, report)
        report["stage"] = "DDR4 reference setup"
        with clock_profile(profile, selected, fd, report) as read:
            report["stage"] = "DDR4 full-span stress"
            output = read()
    result = ddr_log.parse(output)
    if result["rate"] != rate:
        raise hw.CheckFailed("DDR capture rate does not match the programmed image")
    samples = []
    for line in output.splitlines():
        match = ddr_log.SAMPLE.fullmatch(line.strip())
        if match:
            bank, _, elapsed, mib, target, status, hz = match.groups()
            samples.append(dict(bank=bank, elapsed_ms=int(elapsed), verified_mib=int(mib),
                                expected_mib=int(target), status=int(status, 16), reference_hz=int(hz)))
    report["samples"] = samples
    report.update(result, stage="complete", elapsed_s=round(time.monotonic() - started, 6))
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--rate", choices=("1600", "2400t"), default="1600")
    cli.add_argument("--replace-sram", action="store_true", required=True,
                     help="acknowledge loss of the current FPGA design and PCIe link")
    cli.add_argument("--overwrite-ddr", action="store_true", required=True,
                     help="confirm 1 GiB onboard + 4 GiB single-rank non-ECC SO-DIMM and loss of contents")
    cli.add_argument("--allow-overclock", action="store_true", help="authorize only the experimental 2400T profile")
    cli.add_argument("--images", type=Path)
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args()
    if (args.rate == "2400t") != args.allow_overclock:
        cli.error("--rate 2400t and --allow-overclock must be given together")
    report = {}
    try:
        run(args.rate, args.images, allow_overclock=args.allow_overclock, report=report)
    except (hw.CheckFailed, ValueError) as error:
        report.update(status="FAIL", problem=str(error))
    except (OSError, subprocess.TimeoutExpired) as error:
        report.update(status="ERROR", problem=str(error))
    if args.json:
        print(json.dumps(report, indent=2))
    elif "problem" in report:
        print(f"{report['status']}  {report['problem']}", file=sys.stderr)
        restored = {True: "verified", False: "unconfirmed", None: "no setup recorded"}
        print(f"Clock restoration {restored[report['clock_restored']]}", file=sys.stderr)
    else:
        for name, bank in report["banks"].items():
            print(f"PASS  Bank {name}  {bank['verified_mib']} MiB verified  {bank['reference_hz']} Hz")
        print("PASS  Original Si5338 register settings restored. DDR4 test remains in FPGA SRAM.")
    return {"PASS": 0, "FAIL": 1, "ERROR": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
