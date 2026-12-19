// From the repository root, run without Quartus libraries:
//   env verilator --binary --timing --timescale 1ns/1ps --top-module monitor_tb \
//     selftest/monitor.sv selftest/sim/monitor_tb.sv
//   obj_dir/Vmonitor_tb
// Model the virtual client boundary only. No physical TAP or SLD hub is needed.
package monitor_sim;
    integer clients = 0;
endpackage

module sld_virtual_jtag #(
    parameter sld_auto_instance_index = "YES",
    parameter integer sld_instance_index = -1,
    parameter integer sld_ir_width = 1
) (
    output logic tck, tdi, virtual_state_cdr, virtual_state_sdr,
    output logic [sld_ir_width-1:0] ir_in,
    input wire [sld_ir_width-1:0] ir_out,
    input wire tdo
);
    initial begin
        monitor_sim::clients = monitor_sim::clients + 1;
        if (sld_auto_instance_index != "NO" || sld_instance_index != 0 || sld_ir_width != 4)
            $fatal(1, "Expected just SLD index 0 with a fixed four-bit IR");
        tck = 0;
        tdi = 0;
        virtual_state_cdr = 0;
        virtual_state_sdr = 0;
        ir_in = 0;
    end

    task automatic tick;
        #5 tck = 1;
        #5 tck = 0;
    endtask

    // Shift the single node select and instruction LSB first as in
    // hawkeye.virtual(). The client sees only the updated four-bit IR.
    task automatic capture(input logic [4:0] select_ir);
        logic [4:0] ir;
        if (ir_out !== 4'b0) $fatal(1, "Unexpected IR output");
        ir = {1'b0, ir_out};
        for (int i = 0; i < 5; i++) begin
            tdi = select_ir[i];
            tick();
            ir = {tdi, ir[4:1]};
        end
        if (ir[4] !== 1'b1) $fatal(1, "SLD node zero was not selected");
        ir_in = ir[3:0];
        tick();
        virtual_state_cdr = 1;
        tick();
        virtual_state_cdr = 0;
    endtask

    task automatic shift(input logic [31:0] tx, output logic [31:0] rx);
        virtual_state_sdr = 1;
        for (int i = 0; i < 32; i++) begin
            tdi = tx[i];
            rx[i] = tdo;  // Sample before the active shift edge.
            tick();
        end
        virtual_state_sdr = 0;
        tick();
    endtask
endmodule

module monitor_tb;
    logic ready, failed;
    logic [7:0] stage, reg2, error, a_status, b_status;
    logic [16:0] a_rate, b_rate, a_progress, b_progress;
    logic [31:0] a_address, b_address, a_words, b_words;
    logic [14:0] pcie;
    hawkeye_monitor dut (.*);

    function automatic logic [16:0] decode_gray(input logic [16:0] gray);
        logic [16:0] value;
        for (int i = 0; i < 17; i++) value[i] = ^(gray >> i);
        return value;
    endfunction

    localparam logic [31:0] MARKER = 32'hc1935af0;
    logic [15:0] words [1:15];
    logic [31:0] packet, echo;
    logic [16:0] a_mib, b_mib;
    logic [15:0] link;
    logic [3:0] lanes;
    initial begin
        #1;
        if (monitor_sim::clients != 1)
            $fatal(1, "Found %0d virtual clients", monitor_sim::clients);
        for (int sample = 0; sample < 6; sample++) begin
            ready = sample != 0;
            failed = !ready;
            reg2 = 8'h26;
            stage = ready ? 8'd57 : 8'd45;
            error = ready ? 0 : 8'h12;
            a_status = 8'he5;
            b_status = sample == 4 ? 8'he5 : 8'he9;
            a_address = 32'h01234567;
            b_address = 32'h89abcdef;
            a_words = 32'h0000005a;  // Bank A has eight 32-bit lanes.
            b_words = 32'h2a63ec04;  // Exercise both halves of the transport.
            a_rate = sample == 0 ? 17'd0 : 17'd78125;
            b_rate = sample == 1 ? 17'd65535 : 17'd78126;

            // Include the physical full-span totals, the Gray MSB boundary
            // and unequal top bits for each bank's split progress field.
            a_mib = 17'd4096;
            b_mib = 17'd16384;
            case (sample)
                0: begin a_mib = 0; b_mib = 1; end
                1: begin a_mib = 17'd65535; b_mib = 17'd65536; end
                2: begin a_mib = 17'd65537; b_mib = 17'd65534; end
                3: begin a_mib = 17'd131071; b_mib = 17'd98765; end
                default: ;
            endcase
            a_progress = a_mib ^ (a_mib >> 1);
            b_progress = b_mib ^ (b_mib >> 1);

            // Generate the native HIP fields independently of the expected
            // register values used by bringup/hawkeye.py.
            case (sample)
                0: begin lanes = 0; link = 16'h0000; end
                1: begin lanes = 1; link = 16'h7e2f; end
                2: begin lanes = 2; link = 16'h7e4f; end
                3: begin lanes = 4; link = 16'h7e8f; end
                4: begin lanes = 8; link = 16'h7f0f; end
                default: begin lanes = 1; link = 16'h6c2f; end
            endcase
            pcie = {4'b1111, 2'b11, lanes, 5'h0f};
            if (sample == 0) pcie = 0;
            if (sample == 5) pcie = {4'b1101, 2'b10, lanes, 5'h0f};

            for (int op = 0; op < 16; op++) begin
                dut.monitor.capture(5'h10 + op[4:0]);
                // Refreshing the synchronizers must not alter the captured DR.
                if (op == 2) a_status = ~a_status;
                dut.monitor.shift(MARKER, packet);
                dut.monitor.shift(0, echo);
                if (op == 2) a_status = ~a_status;
                if (echo !== MARKER) $fatal(1, "IR %0d DR shift/hold %08x", op, echo);
                if (op == 0) begin
                    if (packet !== 32'h48454231) $fatal(1, "HEB1 signature %08x", packet);
                end else begin
                    if ((packet & 32'hf0f0f0f0) !== 32'ha0a0a0a0)
                        $fatal(1, "IR %0d malformed frame %08x", op, packet);
                    for (int i = 0; i < 4; i++)
                        words[op][4*i +: 4] = packet[8*i +: 4];
                end
            end

            if (words[1][11:0] !== {2'b00, failed, ready, reg2} || words[8] !== {stage, error})
                $fatal(1, "Clock status %04x %04x", words[1], words[8]);
            if (words[2] !== {a_status, b_status}) $fatal(1, "DDR status %04x", words[2]);
            if (sample == 4 && (words[1] !== 16'h3126 || words[2] !== 16'he5e5 ||
                                words[3] !== 16'h1800 || words[4] !== 16'h6000))
                $fatal(1, "Full-span terminal response mismatch");
            if (decode_gray({words[1][15], words[3]}) !== a_mib ||
                decode_gray({words[1][14], words[4]}) !== b_mib)
                $fatal(1, "Gray progress sample %0d", sample);
            if (words[5] !== link) $fatal(1, "Link %04x expected %04x", words[5], link);
            if ({words[1][13], words[6]} !== a_rate || {words[1][12], words[7]} !== b_rate)
                $fatal(1, "Reference counters sample %0d", sample);
            if ({words[10], words[9]} !== a_address || {words[12], words[11]} !== b_address)
                $fatal(1, "DDR address registers");
            if (words[13] !== a_words[15:0] || {words[15], words[14]} !== b_words)
                $fatal(1, "DDR mismatch masks");
        end
        $display("PASS SLD index 0, all 16 IRs, framing, Gray progress, Gen3 x1/x2/x4/x8, Gen2 and link down");
        $finish;
    end
endmodule
