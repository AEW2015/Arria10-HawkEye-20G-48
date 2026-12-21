#!/usr/bin/env python3
"""Combine the two prepared 5B23 designs into one RTL project before synthesis."""
from pathlib import Path
import argparse
import hashlib
import json
import re
import shutil

import prepare_ddr
import prepare_pcie

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORTS = """    input wire pcie_refclk, pcie_perst,
    input wire [7:0] pcie_rx,
    output wire [7:0] pcie_tx,
"""
APPLICATION = """
    wire clock_failed;
    wire [7:0] stage, reg2, clock_error;
    wire [14:0] link_status;
    clock_init clocks (
        .clk_125m(clk_125m), .clock_scl(b_clock_scl), .clock_sda(b_clock_sda),
        .ready(clock_ready), .failed(clock_failed), .stage(stage), .reg2(reg2), .error(clock_error)
    );
    hawkeye_pcie_native pcie_block (
        .clk_125m(clk_125m), .pcie_refclk(pcie_refclk), .pcie_perst(pcie_perst),
        .pcie_rx(pcie_rx), .pcie_tx(pcie_tx), .link_status(link_status)
    );
    hawkeye_monitor diagnostics (
        .ready(clock_ready), .failed(clock_failed), .stage(stage), .reg2(reg2), .error(clock_error),
        .a_status(a_status), .a_rate(a_rate), .a_progress(a_progress),
        .a_address(a_address), .a_words(a_words),
        .b_status(b_status), .b_rate(b_rate), .b_progress(b_progress),
        .b_address(b_address), .b_words(b_words), .pcie(link_status)
    );
"""


def prepare(ddr, pcie, output):
    output = output.resolve()
    prepare_ddr.prepare(ddr, output)
    prepare_pcie.prepare(pcie, output)
    wrap = output / "hawkeye_dual_memory.sv"
    body = wrap.read_text()
    anchor = "module hawkeye_dual_memory (\n"
    if body.count(anchor) != 1 or "sld_virtual_jtag" in body:
        raise ValueError("Expected a single dual-memory wrapper without standalone JTAG nodes")
    wrap.write_text(body.replace(anchor, anchor + PORTS).replace("endmodule", APPLICATION + "endmodule", 1))
    qsf = output / "ed_synth.qsf"
    settings = qsf.read_text()
    settings = re.sub(r"(?m)^.*ALTERA_EMIF_ENABLE_ISSP.*\n", "", settings)
    # Freeze the hand-authored input files so a build cannot change under the fitter.
    sources = (ROOT / "ddr4_probe/native_memory_test.sv",
               ROOT / "clockchip_probe/i2c_read_byte.sv", HERE / "clock_init.sv", HERE / "monitor.sv")
    settings = re.sub(r"(?m)^.*SYSTEMVERILOG_FILE .*native_memory_test.sv.*\n", "", settings)
    for path in sources:
        shutil.copyfile(path, output / path.name)
        settings += f"set_global_assignment -name SYSTEMVERILOG_FILE {path.name}\n"
    # Give the HIP sole ownership of derive_pll_clocks -create_base_clocks.
    # The DDR-only invocation otherwise suppresses all PCIe generated clocks.
    early = output / "hawkeye_clocks.sdc"
    late = output / "pcie.sdc"
    board, split, groups = early.read_text().partition("derive_pll_clocks\n")
    if not split or "hawkeye_board_125m" not in board or "set_clock_groups" not in groups:
        raise ValueError("Unexpected DDR clock constraints")
    early.write_text(board)
    late.write_text(groups + late.read_text())
    settings += (output / "pcie.qsf").read_text()
    settings += "set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files\n"
    settings = settings.replace("NUM_PARALLEL_PROCESSORS 2", "NUM_PARALLEL_PROCESSORS 4")
    pins = re.findall(r"(?m)^set_location_assignment (PIN_\w+)", settings + (output / "hawkeye_assignments.tcl").read_text())
    if len(pins) != 212 or len(set(pins)) != len(pins):
        raise ValueError("Expected 212 distinct 5B23 board pins")
    qsf.write_text(settings)
    hashes = {str(p.relative_to(output)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(output.rglob("*")) if p.is_file()}
    (output / "inputs.json").write_text(json.dumps(hashes, indent=2))
    print("Prepared", len(hashes), "files and", len(pins), "pin locations at", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ddr", type=Path, help="Prepared dual DDR4-1600 project")
    parser.add_argument("pcie", type=Path, help="Prepared PCIe native scatter project")
    parser.add_argument("output", type=Path, help="New combined project directory")
    args = parser.parse_args()
    prepare(args.ddr, args.pcie, args.output)
