"""Bind the generated native Hard IP and the custom RTL to the board connector."""
import argparse
from pathlib import Path
import re
import sys

source = Path(__file__).resolve().parent
sys.path.insert(0, str(source.parent / "pcie_probe"))
from board_assignments import pcie_locations

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("project", type=Path)
parser.add_argument("board_pins", type=Path)
parser.add_argument("--sg", action="store_true")
args = parser.parse_args()
project = args.project
pins = {net: pin for pin, net in re.findall(
    r"set_location_assignment\s+PIN_(\w+)\s+-to\s+(\S+)", args.board_pins.read_text()
)}

bindings = {
    "pld_clk": "core_clk", "coreclkout_hip": "core_clk",
    "refclk": "pcie_refclk", "npor": "pcie_perst", "pin_perst": "pcie_perst",
    "pld_core_ready": "phy_locked", "serdes_pll_locked": "phy_locked",
    "reset_status": "hip_reset", "test_in": "32'h00000188",
    "simu_mode_pipe": "1'b0", "dlup": "link_up", "ltssmstate": "ltssm",
    "lane_act": "lane_count", "sim_pipe_rate": "pipe_rate", "clr_st": "clear_stream",
    "rx_st_ready": "1'b1", "rx_st_mask": "1'b0",
    "tx_st_valid": "tx_valid", "tx_st_sop": "tx_sop", "tx_st_eop": "tx_eop",
    "tx_st_err": "1'b0", "tx_st_data": "tx_data",
    "tx_st_empty": "tx_empty", "tx_st_ready": "tx_ready",
    "rx_st_valid": "rx_valid", "rx_st_sop": "rx_sop", "rx_st_eop": "rx_eop",
    "rx_st_err": "rx_error", "rx_st_bar": "rx_bar", "rx_st_data": "rx_data",
    "tl_cfg_add": "cfg_address", "tl_cfg_ctl": "cfg_value",
    "tx_cred_fc_sel": "2'b00",
}
for lane in range(8):
    bindings[f"rx_in{lane}"] = f"pcie_rx[{lane}]"
    bindings[f"tx_out{lane}"] = f"pcie_tx[{lane}]"

header = (project / "native_hip/synth/native_hip.v").read_text().split(");", 1)[0]
entries = []
group = ""
ports = {}
for line in header.splitlines():
    match = re.search(
        r"\b(input|output)\s+wire\s*(?:\[(\d+):0\])?\s+(\w+),?\s*//\s*(\w*)\.", line
    )
    if not match:
        continue
    mode, msb, name, interface = match.groups()
    if interface:
        group = interface
    ports[name] = int(msb) + 1 if msb else 1
    if name in bindings:
        entries.append(f"        .{name}({bindings[name]})")
    elif mode == "input":
        if group not in ("hip_pipe", "int_msi", "power_mgnt", "config_tl"):
            raise ValueError(f"Unbound input {group}.{name}")
        entries.append(f"        .{name}('0)")
if bindings.keys() - ports.keys() or any(ports.get(name) != width for name, width in (
        ("tx_st_data", 256), ("rx_st_data", 256), ("tx_st_valid", 1), ("rx_st_sop", 1))):
    raise ValueError("Expected the eight-lane, single-segment 256-bit Native Endpoint ports")

template = (source / "hawkeye_pcie_native.sv.in").read_text()
(project / "hawkeye_pcie_native.sv").write_text(template.replace("@PORTS@", ",\n".join(entries)))
(project / "hawkeye_pcie_native.qpf").write_text(
    'QUARTUS_VERSION = "26.3"\nPROJECT_REVISION = "hawkeye_pcie_native"\n'
)
(project / "native_dma.sv").write_text((source / "native_dma.sv").read_text())
(project / "hawkeye_pcie.sdc").write_text((source.parent / "pcie_probe/hawkeye_pcie.sdc").read_text())
qsf = [
    'set_global_assignment -name FAMILY "Arria 10"',
    'set_global_assignment -name DEVICE 10AX048E4F29E3SG',
    'set_global_assignment -name TOP_LEVEL_ENTITY hawkeye_pcie_native',
    'set_global_assignment -name PROJECT_OUTPUT_DIRECTORY output_files',
    'set_global_assignment -name NUM_PARALLEL_PROCESSORS 4',
    'set_global_assignment -name OPTIMIZE_HOLD_TIMING "ALL PATHS"',
    'set_global_assignment -name RESERVE_ALL_UNUSED_PINS_WEAK_PULLUP "AS INPUT TRI-STATED"',
    'set_global_assignment -name SYSTEMVERILOG_FILE hawkeye_pcie_native.sv',
    'set_global_assignment -name SYSTEMVERILOG_FILE native_dma.sv',
    'set_global_assignment -name QIP_FILE native_hip/native_hip.qip',
    'set_global_assignment -name SDC_FILE hawkeye_pcie.sdc',
]
if args.sg:
    (project / "native_sg_writer.sv").write_text((source / "native_sg_writer.sv").read_text())
    qsf += [
        'set_global_assignment -name VERILOG_MACRO "HAWKEYE_DMA_SG=1"',
        'set_global_assignment -name SYSTEMVERILOG_FILE native_sg_writer.sv',
    ]
(project / "hawkeye_pcie_native.qsf").write_text("\n".join(qsf + pcie_locations(pins)) + "\n")
