"""Bind a generated Arria 10 EMIF example to one HawkEye memory bank."""

import argparse
import re
from pathlib import Path


def preparation(example, vendor_qsf, bank, reference, reference_mhz):
    pin_assignments = re.findall(
        r"set_location_assignment\s+PIN_(\w+)\s+-to\s+(\S+)",
        vendor_qsf.read_text(),
    )
    pins = {net: pin for pin, net in pin_assignments}
    alpha = f"_{bank}"
    feedback = reference in ("feedback", "crossbank")
    external = reference != "direct"
    clock_control = bank == "b" and reference == "external"
    route_bank = "a" if reference == "crossbank" else bank
    ref_port = "memory_ref_clock" if external else "clk_125m"
    sys_port = "clk_125m"
    outputs = {
        "status_local_cal_success": "cal_success",
        "status_local_cal_fail": "cal_fail",
        "traffic_gen_pass": "test_pass",
        "traffic_gen_fail": "test_fail",
        "traffic_gen_timeout": "test_timeout",
    }
    port_map = {
        "mem_ck": "ck", "mem_ck_n": "ckn", "mem_a": "addr",
        "mem_act_n": "actn", "mem_ba": "ba", "mem_bg": "bg", "mem_cke": "cke",
        "mem_cs_n": "cs", "mem_odt": "odt", "mem_reset_n": "resetn",
        "mem_dqs": "dqs", "mem_dqs_n": "dqsn", "mem_dq": "dq",
        "mem_dbi_n": "dbi", "mem_par": "parity", "mem_alert_n": "alertn",
    }

    def location(pin, net):
        return f"set_location_assignment PIN_{pin} -to {net}"

    top_ports = [f"input wire {sys_port}"]
    if external:
        top_ports.append(f"input wire {ref_port}")
    if feedback:
        top_ports.append("output wire clock_feedback")
    assigns = [
        location(pins[sys_port], sys_port),
        f'set_instance_assignment -name IO_STANDARD "{1.8 if external else 1.2} V" -to {sys_port}',
    ]
    if external:
        assigns.extend([
            location(pins[f"mem_ref_clk_{route_bank}"], ref_port),
            f'set_instance_assignment -name IO_STANDARD "1.2 V" -to {ref_port}',
        ])
    if feedback:
        assigns += [
            location(pins[f"g_reserved[{6 if route_bank == 'a' else 7}]"], "clock_feedback"),
            'set_instance_assignment -name IO_STANDARD "SSTL-12" -to clock_feedback',
            'set_instance_assignment -name OUTPUT_TERMINATION "SERIES 40 OHM WITHOUT CALIBRATION" -to clock_feedback',
        ]
    if clock_control:
        for pin, port in (("H20", "clock_scl"), ("H21", "clock_sda")):
            top_ports.append(f"inout wire {port}")
            assigns.append(location(pin, port))
            assigns.append(f'set_instance_assignment -name IO_STANDARD "3.0-V LVTTL" -to {port}')
    bindings = []
    found_feedback = False
    memory = (example / "ed_synth/synth/ed_synth.v").read_text().split(");", 1)[0]
    for mode, width, port in re.findall(
        r"\b(input|inout|output)\s+wire\s*(\[\d+:0\])?\s+(\w+)", memory
    ):
        output_signal = next((value for key, value in outputs.items() if port.endswith(key)), None)
        if port.endswith("pll_ref_clk_clk"):
            signal = ref_port
            found_feedback = True
        elif port == "global_reset_reset_n":
            signal = "memory_reset_n"
        elif output_signal:
            signal = output_signal
        else:
            memory_port = "mem_" + port.split("_mem_mem_", 1)[1] if "_mem_mem_" in port else ""
            if port.endswith("oct_oct_rzqin"):
                board_group = "rzq" + alpha
            elif memory_port in port_map:
                board_group = port_map[memory_port] + alpha
            else:
                raise ValueError(f"Unexpected traffic test port {port}")
            signal = port
            top_ports.append(f"{mode} wire {width + ' ' if width else ''}{signal}")
            for bit in range(int(width[1:-3]) + 1 if width else 1):
                board_pin = pins.get(f"{board_group}[{bit}]")
                if board_pin is None and bit == 0:
                    board_pin = pins.get(board_group)
                if not board_pin:
                    raise ValueError(f"No HawkEye pin for {board_group}[{bit}]")
                assigns.append(location(board_pin, f"{signal}[{bit}]" if width else signal))
        bindings.append(f"        .{port}({signal})")
    assigned_pins = [line.split()[1] for line in assigns if line.startswith("set_location_assignment")]
    if not found_feedback or len(set(assigned_pins)) != len(assigned_pins):
        raise ValueError("Missing reference input or duplicate HawkEye pin")

    (example / "hawkeye_assignments.tcl").write_text("\n".join(assigns) + "\n")

    pll = """    wire reference_pll_locked;
    logic [16:0] pll_startup = '0;
    always_ff @(posedge clk_125m)
        if (!(&pll_startup)) pll_startup <= pll_startup + 1'b1;
    memory_ref_iopll pll (
        .refclk(clk_125m), .rst(!(&pll_startup)), .outclk_0(clock_feedback),
        .locked(reference_pll_locked)
    );
""" if feedback else "    wire reference_pll_locked = 1'b1;\n"
    top = """module hawkeye_memory_test (
""" + ",\n".join("    " + port for port in top_ports) + """
);
    wire cal_success, cal_fail, test_pass, test_fail, test_timeout;
""" + pll + """
    logic [7:0] ref_divider = '0;
    always_ff @(posedge REFERENCE_PORT) ref_divider <= ref_divider + 1'b1;

    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \\"FORCED IF ASYNCHRONOUS\\"" *)
    logic [1:0] ready_meta = '0, ready_sync = '0;
    logic previous_ref = 1'b0;
    logic [18:0] startup = '0;
    logic [23:0] window_ticks = '0;
    logic [16:0] ref_edges = '0, measured_edges = '0;
    wire ref_rate_ok = measured_edges >= LOWER_LIMIT && measured_edges <= UPPER_LIMIT;
    wire memory_reset_n = (&startup) && ready_sync[1] && ref_rate_ok;
    always_ff @(posedge clk_125m) begin
        ready_meta <= {reference_pll_locked, ref_divider[7]};
        ready_sync <= ready_meta;
        previous_ref <= ready_sync[0];
        if (!ready_sync[1]) begin
            startup <= '0;
            ref_edges <= '0;
            window_ticks <= '0;
            measured_edges <= '0;
        end else begin
            if (!(&startup)) startup <= startup + 1'b1;
            if (window_ticks == 24'd12499999) begin
                window_ticks <= '0;
                measured_edges <= ref_edges;
                ref_edges <= '0;
            end else begin
                window_ticks <= window_ticks + 1'b1;
                if (ready_sync[0] && !previous_ref && !(&ref_edges)) ref_edges <= ref_edges + 1'b1;
            end
        end
    end

    ed_synth test (
""" + ",\n".join(bindings) + """
    );

    wire tck, tdi, capture_dr, shift_dr;
    wire [1:0] instruction;
    logic [31:0] response = '0;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \\"FORCED IF ASYNCHRONOUS\\"" *)
    logic [7:0] state_meta = '0, state_sync = '0;
    logic [16:0] rate_meta = '0, rate_sync = '0;
    always_ff @(posedge tck) begin
        rate_meta <= measured_edges;
        rate_sync <= rate_meta;
        state_meta <= {ready_sync[1], ref_rate_ok, memory_reset_n, test_timeout, test_fail, test_pass, cal_fail, cal_success};
        state_sync <= state_meta;
        if (capture_dr)
            response <= instruction == 0 ? BUILD_ID : instruction == 1 ? {24'b0, state_sync} : {15'b0, rate_sync};
        else if (shift_dr)
            response <= {tdi, response[31:1]};
    end

    sld_virtual_jtag #(.sld_auto_instance_index("NO"), .sld_instance_index(7), .sld_ir_width(2)) jtag (
        .tck(tck), .tdi(tdi), .tdo(response[0]), .ir_in(instruction), .ir_out(2'b00),
        .virtual_state_cdr(capture_dr), .virtual_state_sdr(shift_dr)
    );
endmodule
"""
    top = top.replace("REFERENCE_PORT", ref_port).replace("BUILD_ID", f"32'h48454d{ord(bank.upper()):02x}")
    expected_hz = round(reference_mhz * 1_000_000) if external else 125_000_000
    expected_edges = round(expected_hz / 2560)
    top = top.replace("LOWER_LIMIT", f"17'd{expected_edges * 99 // 100}")
    top = top.replace("UPPER_LIMIT", f"17'd{expected_edges * 101 // 100}")
    if clock_control:
        top = top.replace("    ed_synth test (", """    clockchip_probe #(.ALLOW_WRITE(1'b1), .ALLOW_PLL_SETUP(1'b1)) clock_setup (
        .clk_125m(clk_125m), .clock_scl(clock_scl), .clock_sda(clock_sda)
    );

    ed_synth test (""")
    (example / "hawkeye_memory_test.sv").write_text(top)
    qsf = example / "ed_synth.qsf"
    original = qsf.read_text()
    original = re.sub(
        r"(?m)^.*-name TOP_LEVEL_ENTITY .*\n",
        "set_global_assignment -name TOP_LEVEL_ENTITY hawkeye_memory_test\n",
        original,
    )
    original = re.sub(r"(?m)^set_global_assignment -name (?:QSYS_FILE|IP_FILE) .*\n", "", original)
    original += """
set_global_assignment -name QIP_FILE ed_synth/ed_synth.qip
set_global_assignment -name QIP_FILE ip/ed_synth/ed_synth_bank_b_emif/ed_synth_bank_b_emif.qip
set_global_assignment -name QIP_FILE ip/ed_synth/ed_synth_global_reset_n_splitter/ed_synth_global_reset_n_splitter.qip
set_global_assignment -name QIP_FILE ip/ed_synth/ed_synth_tg/ed_synth_tg.qip
set_global_assignment -name SYSTEMVERILOG_FILE hawkeye_memory_test.sv
set_global_assignment -name SDC_FILE hawkeye_clocks.sdc
set_global_assignment -name RESERVE_ALL_UNUSED_PINS_WEAK_PULLUP "AS INPUT TRI-STATED"
set_global_assignment -name OPTIMIZE_HOLD_TIMING "ALL PATHS"
set_global_assignment -name NUM_PARALLEL_PROCESSORS 2
source hawkeye_assignments.tcl
"""
    if feedback:
        original += "set_global_assignment -name QIP_FILE memory_ref_iopll/memory_ref_iopll.qip\n"
    if clock_control:
        board_root = Path(__file__).resolve().parent.parent
        for rtl in ("clockchip_probe.sv", "i2c_read_byte.sv"):
            original += f'set_global_assignment -name SYSTEMVERILOG_FILE "{board_root / "clockchip_probe" / rtl}"\n'
    qsf.write_text(original)
    if external:
        emif_qip = example / "ip/ed_synth/ed_synth_bank_b_emif/ed_synth_bank_b_emif.qip"
        assignments = emif_qip.read_text()
        emif_qip.write_text(re.sub(
            r'(?m)^.*-name INPUT_TERMINATION "DIFFERENTIAL" -to "pll_ref_clk".*\n',
            "",
            assignments,
        ))
    if external:
        # Group the reference clock created by the generated EMIF SDC.
        sdc = """create_clock -name hawkeye_board_125m -period 8.000 [get_ports clk_125m]
derive_pll_clocks
set_clock_groups -asynchronous \
    -group [get_clocks -include_generated_clocks hawkeye_board_125m] \
    -group [get_clocks -include_generated_clocks {*|bank_b_emif_ref_clock}] \
    -group [get_clocks -include_generated_clocks altera_reserved_tck]
"""
        if feedback:
            sdc += "set_false_path -to [get_ports clock_feedback]\n"
    else:
        sdc = """create_clock -name hawkeye_board_125m -period 8.000 [get_ports clk_125m]
derive_pll_clocks
set_clock_groups -asynchronous \
    -group [get_clocks -include_generated_clocks hawkeye_board_125m] \
    -group [get_clocks -include_generated_clocks altera_reserved_tck]
"""
    if clock_control:
        sdc += "set_false_path -from [get_ports {clock_scl clock_sda}]\n"
        sdc += "set_false_path -to [get_ports {clock_scl clock_sda}]\n"
    (example / "hawkeye_clocks.sdc").write_text(sdc)


parser = argparse.ArgumentParser()
parser.add_argument("example", type=Path)
parser.add_argument("vendor_qsf", type=Path)
parser.add_argument("bank", choices=("a", "b"))
parser.add_argument("reference", choices=("feedback", "direct", "crossbank", "external"))
parser.add_argument("--ref-mhz", type=float, default=200.0)
arguments = parser.parse_args()
if not 0 < arguments.ref_mhz <= 332:
    parser.error("Reference must fit the 17-bit frequency counter")
preparation(
    arguments.example, arguments.vendor_qsf, arguments.bank,
    arguments.reference, arguments.ref_mhz,
)
