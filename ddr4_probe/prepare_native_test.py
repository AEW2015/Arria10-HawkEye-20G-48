#!/usr/bin/env python3
"""Replace the vendor example traffic generator with a native DDR test."""
import argparse
from pathlib import Path
import re

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("example", type=Path)
parser.add_argument("--stress-ref-mhz", type=int, choices=(200, 300),
                    help="Enable the full-span retention test at this EMIF reference")
args = parser.parse_args()

system_file = args.example / "ed_synth/synth/ed_synth.v"
system = system_file.read_text()
ports = {
    name: (int(width), wire)
    for name, wire, width in re.findall(
        r"\.(amm_\w+_0)\s*\(\s*(\w+)\s*\)\s*,?\s*//\s*(?:input|output),\s*width\s*=\s*(\d+)",
        system,
    )
    if wire.startswith("mm_interconnect_0_bank_b_emif_ctrl_amm_0_")
}
if set(ports) != {
    "amm_ready_0", "amm_address_0", "amm_read_0", "amm_write_0", "amm_readdata_0",
    "amm_writedata_0", "amm_byteenable_0", "amm_burstcount_0", "amm_readdatavalid_0",
}:
    raise ValueError(f"Unexpected EMIF example interface: {list(ports)}")

def bus(name):
    return ports[f"amm_{name}_0"][1]

connections = ",\n".join(
    f"        .amm_{signal}({bus(signal)})"
    for signal in ("ready", "address", "read", "write", "writedata", "readdata", "readdatavalid")
)
stress_ports = ""
stress_params = ""
if args.stress_ref_mhz:
    system, header_count = re.subn(r"(\bmodule ed_synth\s*\()", r"""\1
    output wire [16:0] verified_regions_gray,
    output wire [31:0] failure_address,
    output wire [31:0] failure_words,""", system, count=1)
    if header_count != 1:
        raise ValueError("Could not add the stress test result ports")
    stress_params = (f", .FULL_SPAN(1'b1), "
                     f".RETENTION_CYCLES({args.stress_ref_mhz * 250_000})")
    stress_ports = """,
        .verified_regions_gray(verified_regions_gray),
        .failure_address(failure_address),
        .failure_words(failure_words)"""
native = f"""
    assign {bus('burstcount')} = 1;
    assign {bus('byteenable')} = {{{ports['amm_byteenable_0'][0]}{{1'b1}}}};
    native_memory_test #(.ADDR_WIDTH({ports['amm_address_0'][0]}),
                         .DATA_WIDTH({ports['amm_writedata_0'][0]}){stress_params}) tg (
        .clk(bank_b_emif_emif_usr_clk_clk),
        .reset_n(bank_b_emif_emif_usr_reset_n_reset),
        .calibrated(bank_b_emif_status_local_cal_success),
{connections},
        .pass(bank_b_emif_tg_0_traffic_gen_pass),
        .fail(bank_b_emif_tg_0_traffic_gen_fail),
        .timeout(bank_b_emif_tg_0_traffic_gen_timeout){stress_ports}
    );"""
system, instances = re.subn(
    r"(?ms)^\s*ed_synth_tg tg \(.*?^\s*\);\s*"
    r"ed_synth_altera_mm_interconnect_\w+ mm_interconnect_0 \(.*?^\s*\);",
    lambda _: native,
    system,
)
if instances != 1:
    raise ValueError("Could not locate one traffic generator and its interconnect")
system_file.write_text(system)
if args.stress_ref_mhz:
    top_file = args.example / "hawkeye_memory_test.sv"
    top = top_file.read_text()
    top = top.replace("    ed_synth test (", """    wire [16:0] verified_regions_gray;
    wire [31:0] failure_address, failure_words;
    ed_synth test (
        .verified_regions_gray(verified_regions_gray),
        .failure_address(failure_address),
        .failure_words(failure_words),""", 1)
    top = top.replace("wire [1:0] instruction;", "wire [2:0] instruction;")
    top = top.replace(".sld_ir_width(2)", ".sld_ir_width(3)")
    top = top.replace(".ir_out(2'b00)", ".ir_out(3'b000)")
    top = top.replace("    always_ff @(posedge tck) begin", """    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \\"FORCED IF ASYNCHRONOUS\\"" *)
    logic [16:0] progress_meta = '0, progress_sync = '0;
    logic [31:0] address_meta = '0, address_sync = '0;
    logic [31:0] words_meta = '0, words_sync = '0;
    always_ff @(posedge tck) begin
        progress_meta <= verified_regions_gray;
        progress_sync <= progress_meta;
        address_meta <= failure_address;
        address_sync <= address_meta;
        words_meta <= failure_words;
        words_sync <= words_meta;""", 1)
    top, replaced = re.subn(
        r"response <= instruction == 0 \? (32'h[0-9a-f]+) : .*?;", r"""case (instruction)
                0: response <= \1;
                1: response <= {24'b0, state_sync};
                2: response <= {15'b0, rate_sync};
                3: response <= {15'b0, progress_sync};
                4: response <= address_sync;
                5: response <= words_sync;
                6: response <= 32'h53545253;
                default: response <= 0;
            endcase""", top, count=1,
    )
    if replaced != 1 or ".verified_regions_gray(" not in top:
        raise ValueError("Could not add the stress test debug registers")
    top_file.write_text(top)
qsf = args.example / "ed_synth.qsf"
assignments = qsf.read_text()
source = Path(__file__).resolve().with_name("native_memory_test.sv")
assignments += f'set_global_assignment -name SYSTEMVERILOG_FILE "{source}"\n'
qsf.write_text(assignments)
