#!/usr/bin/env python3
"""Bind a converted Gen3 x8 PCIe example to the HawkEye-480 edge connector."""
import argparse
from pathlib import Path
import re

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("project", type=Path)
parser.add_argument("vendor_qsf", type=Path)
parser.add_argument("--mode", choices=("pio", "dma"), default="pio")
args = parser.parse_args()
project = args.project
system = "hawkeye_" + args.mode
devkit = "devkit_0_dk_board" if args.mode == "pio" else "dk_board"
vendor = args.vendor_qsf.read_text()
pins = dict((port, pin) for pin, port in re.findall(
    r"set_location_assignment\s+PIN_(\w+)\s+-to\s+(\S+)", vendor))

connections = {
    "refclk_clk": "pcie_refclk",
    "npor_npor": "pcie_perst",
    "npor_pin_perst": "pcie_perst",
    f"{devkit}_free_clk": "clk_125m",
    f"{devkit}_req_compliance_pb": "1'b1",
    f"{devkit}_set_compliance_mode": "1'b0",
    f"{devkit}_L0_led": "link_l0",
    f"{devkit}_gen3_led": "link_gen3",
    f"{devkit}_alive_led": "alive",
    f"{devkit}_lane_active_led": "lane_count",
    "hip_ctrl_test_in": "32'h00000188",
    "hip_ctrl_simu_mode_pipe": "1'b0",
    "hip_pipe_sim_ltssmstate": "ltssm",
    "hip_pipe_sim_pipe_rate": "pipe_rate",
}
if args.mode == "dma":
    # The vendor example exports an unused reconfiguration clock/reset source.
    connections.update(
        reconfig_xcvr_clk_clk="clk_125m",
        reconfig_xcvr_reset_reset_n="pcie_perst",
    )
for lane in range(8):
    connections[f"hip_serial_rx_in{lane}"] = f"pcie_rx[{lane}]"
    connections[f"hip_serial_tx_out{lane}"] = f"pcie_tx[{lane}]"

header = (project / system / "synth" / f"{system}.v").read_text().split(");", 1)[0]
ports = re.findall(r"\b(input|output)\s+wire\s*(?:\[\d+:0\])?\s+(\w+)", header)
bindings = []
for direction, port in ports:
    if port in connections:
        value = connections[port]
    elif direction == "input" and port.startswith("hip_pipe_"):
        value = "'0"
    elif direction == "output":
        continue
    else:
        raise ValueError(f"Unmapped vendor PCIe input {port}")
    bindings.append(f"        .{port}({value})")
if not set(connections).issubset({name for _, name in ports}):
    raise ValueError("The generated PCIe system is missing required interface signals")

template = Path(__file__).with_name("hawkeye_pcie.sv.in").read_text()
(project / "hawkeye_pcie.sv").write_text(template.replace("@SYSTEM@", system).replace("@PORTS@", ",\n".join(bindings)))

qsf = [
    'set_global_assignment -name FAMILY "Arria 10"',
    'set_global_assignment -name DEVICE 10AX048E4F29E3SG',
    'set_global_assignment -name TOP_LEVEL_ENTITY hawkeye_pcie',
    'set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files',
    'set_global_assignment -name NUM_PARALLEL_PROCESSORS 2',
    'set_global_assignment -name OPTIMIZE_HOLD_TIMING "ALL PATHS"',
    'set_global_assignment -name RESERVE_ALL_UNUSED_PINS_WEAK_PULLUP "AS INPUT TRI-STATED"',
    'set_global_assignment -name SYSTEMVERILOG_FILE hawkeye_pcie.sv',
]
for path in [project / system / f"{system}.qip",
             *sorted((project / "ip" / system).glob("*/*.qip"))]:
    qsf.append(f"set_global_assignment -name QIP_FILE {path.relative_to(project)}")
qsf.append("set_global_assignment -name SDC_FILE hawkeye_pcie.sdc")

for port in ["clk_125m", "pcie_perst", "pcie_refclk",
             *(f"pcie_{side}[{lane}]" for side in ("rx", "tx") for lane in range(8))]:
    qsf.append(f"set_location_assignment PIN_{pins[port]} -to {port}")
qsf.extend([
    'set_instance_assignment -name IO_STANDARD "1.8 V" -to clk_125m',
    'set_instance_assignment -name IO_STANDARD "1.8 V" -to pcie_perst',
    'set_instance_assignment -name IO_STANDARD HCSL -to pcie_refclk',
    'set_instance_assignment -name XCVR_A10_REFCLK_TERM_TRISTATE TRISTATE_ON -to pcie_refclk',
    'set_instance_assignment -name IO_STANDARD "CURRENT MODE LOGIC (CML)" -to pcie_rx',
    'set_instance_assignment -name IO_STANDARD "HSSI DIFFERENTIAL I/O" -to pcie_tx',
    'set_instance_assignment -name XCVR_A10_RX_TERM_SEL R_R1 -to pcie_rx',
    'set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to pcie_rx',
    'set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to pcie_tx',
])
(project / "hawkeye_pcie.qsf").write_text("\n".join(qsf) + "\n")
(project / "hawkeye_pcie.qpf").write_text('QUARTUS_VERSION = "26.3"\nPROJECT_REVISION = "hawkeye_pcie"\n')
(project / "hawkeye_pcie.sdc").write_text(Path(__file__).with_name("hawkeye_pcie.sdc").read_text())
