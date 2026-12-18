#!/usr/bin/env python3
"""Load a pinned HawkEye 5B23 SOF on an idle board and check its JTAG monitor."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time

if __package__:
    from . import ddr_test, hawkeye as hw, sfp_log
else:
    import ddr_test
    import hawkeye as hw
    import sfp_log


SOF_SHA256 = {
    "pcie-pio": "691214470eea32c4e89047cec9461352af624599dc96b0557a3e05cfd47df958",
    "pcie-dma": "b5c70a162ed6f0b1a2d765f25749be5db860d68cd2139cf9cbe156bf47c26c3a",
    "pcie-native": "5e20e507a20ee18531db2f90f3fc451cd09eb36cc1c43d5a9913efbdfb1e538f",
    "sfp": "702a05806ce0c1c9d5bc54effb4666b3d7df89570e074db19acd38ba03abd00c",
}


def image(profile, directory=None):
    data = ((directory or hw.IMAGES) / f"{profile}.sof").read_bytes()
    if hashlib.sha256(data).hexdigest() != SOF_SHA256[profile]:
        raise OSError(f"Wrong SHA-256 for {profile}.sof. Extract a fresh release.")
    return data


def parse_link(text, native, target="gen3"):
    """Require 30 consistent samples. The Tcl script alone accepts a single L0 sample."""
    rows = []
    for line in map(str.strip, text.splitlines()):
        if not line:
            continue
        if re.match(r"(Info|Warning)( \([0-9]+\))?:", line):
            if re.search(r"\b(unsuccessful|failed|[1-9][0-9]* errors?)\b", line, re.I):
                raise ValueError("Quartus reported a failure")
            continue
        rows.append(line)
    if len(rows) != 31 or rows[-1] != "PCIE_L0_SAMPLES 30/30":
        raise ValueError("Expected one complete 30/30 PCIe L0 capture")
    # The vendor heartbeat can be high or low. Native images expose two
    # readiness bits instead. read_link.tcl also decodes lane and speed polarity.
    ready = "dlup=1 out_of_reset=1" if native else "alive=[01]"
    pattern = re.compile(r"PCIE sample=([0-9]{2}) PERST_N=1 L0=1 GEN3=([01]) "
                         + ready + r" pipe_rate=([23]) width=([1248]) LTSSM=0x0F")
    previous = None
    for i, line in enumerate(rows[:-1]):
        match = pattern.fullmatch(line)
        if not match or int(match[1]) != i:
            raise ValueError(f"Invalid PCIe sample {i:02d}. {line[:160]}")
        generation, rate, width = map(int, match.group(2, 3, 4))
        link = f"gen{rate}x{width}"
        if generation != int(rate == 3) or link not in hw.LINKS or target not in (link, f"gen{rate}"):
            raise ValueError(f"Expected {target} at PCIe sample {i:02d}. {line}")
        if previous and link != previous:
            raise ValueError(f"PCIe link changed from {previous} to {link} at sample {i:02d}")
        previous = link
    return {"samples": 30, "width": width, "generation": rate, "signature": "0x48455043"}


def check(profile, target, report):
    data = image(profile)
    for tool in ("openFPGALoader", "jtagconfig", "quartus_pgm", "quartus_stp"):
        if not shutil.which(tool):
            raise OSError(f"Missing {tool} on PATH")
    script = ddr_test.PROJECTS / "pcie_probe/read_link.tcl"
    if profile == "sfp":
        ddr_test.preflight("sfp")
    else:
        for required in (script, ddr_test.PROJECTS / "scripts/jtag_cable.tcl"):
            if not required.is_file():
                raise OSError(f"Missing {required}. Extract the complete release.")
    report["loader"] = hw.run(["openFPGALoader", "-V"])
    with hw.reserve() as fd:
        report["stage"] = "program SRAM"
        report["sof_sha256"] = SOF_SHA256[profile]
        selected = ddr_test.program_locked(profile, data, fd, report)
        if profile == "sfp":
            report["stage"] = "SFP+ reference setup"
            report["clock_restored"] = None
            with ddr_test.clock_profile("sfp", selected, fd) as read:
                # Both transceivers need CLK1 present during configuration.
                report["stage"] = "SFP+ calibration"
                ddr_test.program_locked(profile, data, fd, report, selected)
                report["stage"] = "SFP+ electrical loopback"
                output = read()
            report["clock_restored"] = True
            result = sfp_log.parse(output)
            report["measurements"].update({k: v for k, v in result.items() if k != "status"})
            report["passed"].append("J17 and J18 electrical loopback, 50/50 paired samples")
        else:
            report["stage"] = "PCIe link monitor"
            report["link_target"] = target
            native = profile == "pcie-native"
            output = ddr_test.quartus_stp(script, ["native"] if native else [], selected, fd)
            result = parse_link(output, native, target)
            report["measurements"].update(result)
            report["link_actual"] = f"gen{result['generation']}x{result['width']}"
            report["passed"].append(f"PCIe {report['link_actual']} L0, 30/30 samples")
    report["stage"] = "complete"


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("profile", choices=SOF_SHA256)
    cli.add_argument("--replace-sram", action="store_true", required=True,
                     help="acknowledge loss of the current FPGA design and PCIe link")
    cli.add_argument("--link", choices=("gen3", *hw.LINKS), help="PCIe target (default gen3)")
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args()
    if args.profile == "sfp" and args.link:
        cli.error("--link is only for PCIe monitors")
    scope = ("Electrical loopbacks required in J17 and J18. Temporarily changes the Si5338 profile."
             if args.profile == "sfp" else "JTAG link check only. Host enumeration, BAR access and DMA are untested.")
    report = {"utc": datetime.now(timezone.utc).isoformat(), "version": hw.VERSION, "profile": args.profile,
              "stage": "setup", "scope": scope, "measurements": {}, "passed": []}
    started = time.monotonic()
    try:
        check(args.profile, args.link or "gen3", report)
        report["status"] = "PASS"
    except (hw.CheckFailed, ValueError) as error:
        report.update(status="FAIL", problem=str(error))
    except (OSError, subprocess.TimeoutExpired) as error:
        report.update(status="ERROR", problem=str(error))
    report["elapsed_s"] = round(time.monotonic() - started, 6)
    if "problem" in report and "sof_sha256" in report:
        report["problem"] += "\nSRAM may have changed. Leave the board idle until restored or rechecked."
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['status']}  {args.profile}  {scope}")
        for item in report["passed"]:
            print(f"PASS  {item}")
        if "problem" in report:
            print(f"{report['stage']}\n{report['problem']}", file=sys.stderr)
    return {"PASS": 0, "FAIL": 1, "ERROR": 2}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
