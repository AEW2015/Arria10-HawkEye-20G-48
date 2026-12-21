#!/usr/bin/env python3
"""Check the combined 26.3 build before converting the SOF for release."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re


def require(condition, why):
    if not condition:
        raise ValueError(why)


def audit(project, log):
    out = project / "output_files"
    frozen = json.loads((project / "inputs.json").read_text())
    for name, digest in frozen.items():
        require(sha256((project / name).read_bytes()).hexdigest() == digest,
                f"Build input changed: {name}")

    fit = (out / "ed_synth.fit.summary").read_text()
    require(all(key in fit for key in ["Fitter Status : Successful",
            "Top-level Entity Name : hawkeye_dual_memory", "Device : 10AX048E4F29E3SG",
            "Total HSSI RX channels : 8 / 12", "Total HSSI TX channels : 8 / 12"]),
            "Wrong top, device, channel count or unsuccessful fit")
    require((out / "ed_synth.sof").is_file(), "Missing SOF")

    messages = log.read_text()
    for msg in ("Quartus Prime Full Compilation was successful. 0 errors",
                "n_nodes=1,n_sel_bits=1,n_node_ir_bits=4", "Found 130 clocks",
                "create_clock -period 10.000 -waveform {0.000 5.000} -name pcie_refclk"):
        require(msg in messages, f"Missing compile evidence for {msg}")
    for line in messages.splitlines():
        if line.startswith("Critical Warning"):
            require(re.match(r'Critical Warning \((16643|17951|18655)\)', line),
                    f"Review critical warning: {line}")
            if "(16643)" in line:
                require(re.search(r'"[ab]_memory_ref_clock".*Using value: "1.2 V"', line),
                        "Unexpected reference clock I/O standard")
    require(not re.search(r"Warning \((332087|332189)\)", messages),
            "Missing derived clock or conflicting PLL constraints")
    for field in ("Read Capture", "Write"):
        samples = re.findall(rf"Info: {field} \([^)]+\)\s+\|\s+([-\d.]+)\s+([-\d.]+)", messages)
        require(len(samples) >= 8, f"Missing {field} DDR margin results")
        margin = min(float(value) for row in samples for value in row)
        require(margin >= 0, f"Negative DDR {field} margin")
        print(f"DDR {field} minimum {margin:.3f} ns")

    sta = (out / "ed_synth.sta.rpt").read_text()
    for field, count in (("Illegal Clocks", 0), ("Unconstrained Clocks", 0),
                         ("Unconstrained Output Ports", 0), ("Unconstrained Input Ports", 1)):
        require(re.search(rf"; {field}\s+; {count}\s+; {count}\s+;", sta), f"Review {field}")
    require("; pcie_perst ; Partially constrained ;" in sta, "Check the asynchronous PCIe reset")
    summary = (out / "ed_synth.sta.summary").read_text()
    for clock in ("pcie_block|", "bank_a|", "bank_b|", "hawkeye_board_125m", "altera_reserved_tck"):
        require("Setup '" + clock in summary, f"Missing setup check on {clock}")
    for check in ("Setup", "Hold", "Recovery", "Removal", "Minimum Pulse Width"):
        values = re.findall(rf"Type\s+: {check} .*?\nSlack : ([-\d.]+)\nTNS   : ([-\d.]+)", summary)
        require(values and all(float(s) >= 0 and float(t) == 0 for s, t in values),
                f"Missing or failing {check} analysis")
        print(f"{check} minimum {min(float(s) for s, _ in values):.3f} ns")
    print("Review the asynchronous PERST input and the board I/O and unused transceiver warnings.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("log", type=Path, help="Complete quartus_sh --flow compile log")
    args = parser.parse_args()
    try:
        audit(args.project, args.log)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
