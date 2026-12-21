// From the repository root:
//   env verilator --binary --timing --timescale 1ns/1ps --top-module clock_init_tb \
//     clockchip_probe/i2c_read_byte.sv selftest/clock_init.sv selftest/sim/clock_init_tb.sv
//   for mode in {0..10}; do obj_dir/Vclock_init_tb +CASE=$mode || exit 1; done
// This model sees only the two open-drain I2C pins and public outputs.
// The real byte engine runs at its normal speed. Shorten only the ms delays.
module clock_init_tb;
    logic clk = 0;
    always #4 clk = ~clk;
    tri1 scl, sda;
    logic drive_low = 0;
    assign sda = drive_low ? 1'b0 : 1'bz;
    wire ready, failed;
    wire [7:0] stage, reg2, error;
    clock_init #(.CYCLES_PER_MS(10)) dut (
        .clk_125m(clk), .clock_scl(scl), .clock_sda(sda),
        .ready(ready), .failed(failed), .stage(stage), .reg2(reg2), .error(error)
    );

    // Management address 0x71. No writes outside this volatile profile.
    localparam logic [7:0] WRITE_ORDER [0:41] = '{
        230,241,6,28,29,34,35,39,42,48,49,50,51,
        86,87,88,89,90,91,92,93,94,95,97,98,99,100,101,102,103,104,105,106,
        116,122,246,241,45,46,47,49,230
    };
    typedef enum {IDLE, ADDR, OFFSET, RX, TX} phase_t;
    phase_t phase = IDLE;
    logic last_scl = 1, last_sda = 1;
    logic [7:0] regs [0:255];
    logic [7:0] incoming = 0, outgoing = 0, ptr = 0;
    integer n = 0, starts = 0, writes = 0, polls = 0, mode;

    always @(negedge clk) begin
        if (scl && last_sda && !sda) begin
            starts = starts + 1;
            phase = ADDR;
            n = 0;
            incoming = 0;
        end else if (scl && !last_sda && sda) begin
            phase = IDLE;
        end else if (!last_scl && scl && phase != IDLE) begin
            if (n < 8) incoming = {incoming[6:0], sda};
            if (n == 8 && phase == TX && !sda) $fatal(1, "Expected master NACK");
            n = n + 1;
        end else if (last_scl && !scl) begin
            if (n == 9) begin
                case (phase)
                    ADDR: begin
                        if (incoming[7:1] != 7'h71) $fatal(1, "Address %x", incoming);
                        if (!incoming[0]) phase = OFFSET;
                        else begin
                            phase = TX;
                            outgoing = regs[ptr];
                            if (ptr == 218 && regs[241] == 8'h65) begin
                                polls = polls + 1;
                                if (polls <= 2 || mode == 5 || (mode == 7 && polls == 4))
                                    outgoing = 8'h10;
                            end
                        end
                    end
                    OFFSET: begin
                        ptr = incoming;
                        phase = RX;
                    end
                    RX: begin
                        if (writes >= 42 || ptr != WRITE_ORDER[writes])
                            $fatal(1, "Unexpected write #%0d to R%0d", writes, ptr);
                        if ((writes == 0 && incoming != 8'hbf) ||
                            (writes == 1 && incoming != 8'he5) ||
                            (writes == 35 && incoming != 8'h02) ||
                            (writes == 36 && incoming != 8'h65))
                            $fatal(1, "Incorrect control value %x for R%0d", incoming, ptr);
                        writes = writes + 1;
                        if (mode != 4 || ptr != 87) regs[ptr] = incoming;
                        phase = IDLE;
                    end
                    default: phase = IDLE;
                endcase
                n = 0;
                incoming = 0;
            end
            drive_low = (phase == TX && n < 8 && !outgoing[7-n]) ||
                        (phase != TX && phase != IDLE && n == 8 && mode != 6);
        end
        last_scl = scl;
        last_sda = sda;
    end

    integer expected_writes = 42;
    integer last_starts;
    logic [7:0] expected_stage = 57, expected_error = 0;
    initial begin
        if (!$value$plusargs("CASE=%d", mode)) mode = 0;
        for (integer i = 0; i < 256; i++) regs[i] = 8'haa;
        regs[255] = 0;
        regs[2] = 8'h26;
        regs[3] = 8'h0b;
        regs[36] = 8'hf8;
        regs[38] = 8'hf8;
        regs[37] = 7;
        regs[230] = 8'ha0;
        regs[235] = 8'hab;
        regs[236] = 8'hcd;
        regs[237] = 8'hfe;
        regs[218] = 0;
        case (mode)
            0: ; // Active CLK1 preserved
            1: regs[37] = 0; // Unconfigured CLK1 must be disabled
            2: begin regs[2] = 0; expected_stage = 1; expected_error = 8'h10; expected_writes = 0; end
            3: begin regs[38] = 1; expected_stage = 4; expected_error = 8'h10; expected_writes = 0; end
            4: begin expected_stage = 21; expected_error = 8'h11; expected_writes = 15; end
            5: begin expected_stage = 45; expected_error = 8'h12; expected_writes = 37; end
            6: begin expected_stage = 0; expected_error = 2; expected_writes = 0; end
            7: begin expected_stage = 54; expected_error = 8'h14; end
            8: begin regs[218] = 4; expected_stage = 42; expected_error = 8'h13; expected_writes = 35; end
            9: regs[230] = 8'ha2; // Preserve the prior CLK1 disable
            10: begin regs[255] = 1; expected_stage = 0; expected_error = 8'h10; expected_writes = 0; end
            default: $fatal(1, "Unknown case %0d", mode);
        endcase
    end

    // Compare registered samples taken after the terminal state. This also
    // avoids constant propagation of initial port values in Verilator 5.020.
    logic [7:0] end_stage, end_error, end_id;
    always_ff @(posedge clk)
        {end_stage, end_error, end_id} <= {stage, error, reg2};
    initial begin
        wait (ready || failed);
        last_starts = starts;
        repeat (1000) @(posedge clk);
        if (starts != last_starts || !scl || !sda) $fatal(1, "I2C did not stop");
        if (ready != (expected_error == 0) || failed != (expected_error != 0) ||
            end_error != expected_error || end_stage != expected_stage || writes != expected_writes)
            $fatal(1, "Case %0d: stage=%0d error=%02x writes=%0d", mode, stage, error, writes);
        if (end_id != (expected_stage == 0 ? 0 : regs[2])) $fatal(1, "Wrong ID");
        if (mode == 5 && polls != 30) $fatal(1, "PLL poll count %0d", polls);
        if (ready && (polls != 4 || regs[230] != (mode == 0 ? 8'ha5 : 8'ha7) ||
            regs[6] != 8'h08 || regs[39] != 8'ha7 || regs[49] != 8'h90 ||
            regs[45] != 8'hab || regs[46] != 8'hcd || regs[47] != 8'h16 ||
            regs[87] != 4 || regs[92] != 1 || regs[98] != 8'h2e || regs[103] != 1))
            $fatal(1, "Profile mismatch");
        $display("PASS case %0d stage=%0d error=%02x writes=%0d polls=%0d",mode,stage,error,writes,polls);
        $finish;
    end
    initial begin
        repeat (24000000) @(posedge clk);
        $fatal(1, "Sequencer timed out at stage %0d", stage);
    end
endmodule
