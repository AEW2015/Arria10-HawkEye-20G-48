`timescale 1ns/1ps
module native_sg_tb;
    logic clk = 0;
    always #2 clk = !clk;

    logic reset = 1, tx_ready = 0, rx_valid = 0, stress_ready = 1;
    logic [255:0] rx_data = 0;
    wire tx_valid, tx_sop, tx_eop;
    wire [255:0] tx_data;
    wire [1:0] tx_empty;
    localparam logic [15:0] CARD = 16'h0200, HOST = 16'h0008;
    localparam logic [31:0] SEED = 32'hd3002222;
    localparam logic [63:0] FIRST = 64'h1_ffff_f000;
    localparam logic [63:0] SECOND = 64'h2_0100_0000;
    localparam logic [63:0] MARKER = 64'h2_0200_0000;

    native_dma dut (
        .clk(clk), .reset(reset), .link_up(1'b1), .bus_master(1'b1),
        .config_valid(1'b1), .requester_id(CARD),
        .rx_valid(rx_valid), .rx_sop(rx_valid), .rx_eop(rx_valid), .rx_error(1'b0),
        .rx_bar(8'h01), .rx_data(rx_data), .tx_ready(tx_ready), .tx_valid(tx_valid),
        .tx_data(tx_data), .tx_empty(tx_empty), .tx_sop(tx_sop), .tx_eop(tx_eop)
    );

    int cycle;
    logic [1:0] ready_history = '0;
    always @(negedge clk) begin
        cycle <= cycle + 1;
        tx_ready <= !reset && (!stress_ready || (cycle % 11 != 0 && cycle % 13 != 0));
    end
    always @(posedge clk) begin
        ready_history <= reset ? 2'b00 : {ready_history[0], tx_ready};
        if (!reset && tx_valid && !ready_history[1])
            $fatal(1, "TX valid violated the two-cycle ready latency");
    end

    task automatic bar_write(input logic [31:0] addr, val);
        @(negedge clk);
        rx_data = {96'b0, val, 32'b0, addr, HOST, 8'h45, 8'h0f, 32'h40000001};
        rx_valid = 1;
        @(negedge clk);
        rx_valid = 0;
    endtask

    task automatic descriptor(input int slot, input logic [63:0] address, input int size);
        bar_write('h100, address[31:0]);
        bar_write('h108, address[63:32]);
        bar_write('h110, size);
        bar_write('h118, slot);
    endtask

    task automatic next_beat(input logic start, last, input logic [1:0] empty);
        do @(posedge clk); while (!tx_valid);
        if ({tx_sop, tx_eop, tx_empty} !== {start, last, empty})
            $fatal(1, "Unexpected stream framing on beat %h", tx_data);
    endtask

    task automatic segment(input int slot, sweep, input logic [63:0] address, input int size, bytes);
        for (int offset = 0; offset < size; offset += bytes) begin
            logic [63:0] packet_address;
            int checked;
            packet_address = address + 64'(offset);
            next_beat(1, 0, 0);
            if (tx_data[127:0] !== {packet_address[31:0], packet_address[63:32],
                                     CARD, 16'h00ff, 32'h60000000 | 32'(bytes / 4)})
                $fatal(1, "Bad scatter TLP header slot=%0d offset=%0d data=%h", slot, offset, tx_data);
            checked = 0;
            for (int lane = 4; lane < 8; lane++) begin
                if (tx_data[lane*32 +: 32] !== (SEED ^ (slot << 24) ^ (sweep << 16) ^ (offset/4 + checked)))
                    $fatal(1, "Incorrect first-beat payload slot=%0d offset=%0d", slot, offset);
                checked++;
            end
            while (checked < bytes / 4) begin
                int words;
                words = (bytes / 4 - checked == 4) ? 4 : 8;
                next_beat(0, words == 4, words == 4 ? 2 : 0);
                for (int lane = 0; lane < words; lane++) begin
                    if (tx_data[lane*32 +: 32] !== (SEED ^ (slot << 24) ^ (sweep << 16) ^ (offset/4 + checked)))
                        $fatal(1, "Incorrect streamed payload slot=%0d offset=%0d word=%0d", slot, offset, checked);
                    checked++;
                end
            end
        end
    endtask

    initial begin
        cycle = 0;
        repeat (4) @(negedge clk);
        reset = 0;
        descriptor(0, FIRST, 8192);
        descriptor(1, SECOND, 4096);
        bar_write('h120, MARKER[31:0]);
        bar_write('h128, MARKER[63:32]);
        bar_write('h130, SEED);
        for (int mode = 0; mode < 3; mode++) begin
            int started;
            stress_ready = mode < 2;
            bar_write('h138, (2 << 16) | (mode ? 'h100 : 0) | 2);
            started = cycle;
            for (int sweep = 0; sweep < 2; sweep++) begin
                segment(0, sweep, FIRST, 8192, mode ? 256 : 128);
                segment(1, sweep, SECOND, 4096, mode ? 256 : 128);
            end
            next_beat(1, 1, 1);
            if (tx_data[159:0] !== {SEED ^ 32'h5b23a149, MARKER[31:0], MARKER[63:32],
                                     CARD, 16'h000f, 32'h60000001})
                $fatal(1, "Bad scatter completion marker");
            if (mode == 2) begin
                // Ideal HIP model at 250 MHz, including descriptor and marker beats.
                if (24576.0 / (4 * (cycle - started)) < 6.301538)
                    $fatal(1, "Always-ready scatter schedule cannot sustain the target");
                $display("HAWKEYE_SG_IDEAL_AVALON_ST_GBPS %.3f", 24576.0 / (4 * (cycle - started)));
            end
            repeat (5) @(negedge clk);
            if (dut.sg_status !== 2 || dut.sg_completed !== 4)
                $fatal(1, "Scatter engine failed to finish");
        end
        $display("HAWKEYE_SG_RTL_PASS");
        $finish;
    end
    initial #20000 $fatal(1, "Simulation timed out");
endmodule
