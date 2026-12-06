`timescale 1ns/1ps
module native_dma_tb;
    logic clk = 0;
    always #2 clk = !clk;

    logic reset = 1, bus_master = 1, tx_ready = 0, rx_valid = 0;
    logic [7:0] rx_bar = 0;
    logic [255:0] rx_data = 0;
    wire tx_valid;
    wire [255:0] tx_data;
    wire [1:0] tx_empty;
    localparam logic [15:0] CARD = 16'h0200, HOST = 16'h0008;
    localparam logic [31:0] PATTERN = 32'h5b23a149;

    native_dma dut (
        .clk(clk), .reset(reset), .link_up(1'b1), .bus_master(bus_master),
        .config_valid(1'b1), .requester_id(CARD),
        .rx_valid(rx_valid), .rx_sop(rx_valid), .rx_eop(rx_valid), .rx_error(1'b0),
        .rx_bar(rx_bar), .rx_data(rx_data), .tx_ready(tx_ready),
        .tx_valid(tx_valid), .tx_data(tx_data), .tx_empty(tx_empty)
    );

    logic [1:0] ready_history = '0;
    always @(posedge clk) begin
        ready_history <= reset ? 2'b00 : {ready_history[0], tx_ready};
        if (!reset && tx_valid && !ready_history[1])
            $fatal(1, "TX valid violated the two-cycle Avalon-ST ready latency");
    end

    task automatic receive(input logic [255:0] data, input logic bar0);
        @(negedge clk);
        rx_data = data;
        rx_bar = {7'b0, bar0};
        rx_valid = 1;
        @(negedge clk);
        rx_valid = 0;
    endtask

    task automatic bar_write(input logic [31:0] offset, input logic [31:0] data);
        receive({96'b0, data, 32'b0, offset, HOST, 8'h45, 8'h0f, 32'h40000001}, 1);
    endtask

    task automatic expect_tx(
        input logic [31:0] d0, d1, d2, d3, d4,
        input logic [1:0] empty
    );
        do @(posedge clk); while (!tx_valid);
        if (tx_data !== {96'b0, d4, d3, d2, d1, d0} || tx_empty !== empty)
            $fatal(1, "Unexpected TX beat %h empty=%d", tx_data, tx_empty);
        @(negedge clk);
    endtask

    task automatic bar_read(input logic [31:0] offset, input logic [31:0] expected);
        receive({160'b0, offset, HOST, 8'h67, 8'h0f, 32'h00000001}, 1);
        expect_tx(32'h4a000001, {CARD, 16'h0004}, {HOST, 8'h67, offset[7:0]},
                  0, expected, 1);
    endtask

    task automatic run_test(input logic corrupt);
        bar_write(16, 32'h0100_0000);
        bar_write(24, 32'h0000_0001);
        bar_write(32, PATTERN);
        @(negedge clk);
        tx_ready = 0;
        repeat (4) @(negedge clk);
        bar_write(40, 1);
        repeat (4) begin
            @(negedge clk);
            if (tx_valid) $fatal(1, "Transmitted without a delayed ready");
        end
        tx_ready = 1;
        expect_tx(32'h60000001, {CARD, 16'h000f}, 32'h0000_0001, 32'h0100_0000, PATTERN, 1);
        expect_tx(32'h20000001, {CARD, 16'h000f}, 32'h0000_0001, 32'h0100_0000, 0, 2);
        receive({96'b0, PATTERN ^ {31'b0, corrupt}, 32'b0, CARD, 16'h0000,
                 HOST, 16'h0004, 32'h4a000001}, 0);
        bar_read(8, corrupt ? 4 : 2);
    endtask

    initial begin
        repeat (3) @(negedge clk);
        reset = 0;
        tx_ready = 1;
        bar_read(0, 32'h48454e44);
        run_test(0);
        run_test(1);
        bar_write(40, 1);
        repeat (4) begin
            @(negedge clk);
            if (tx_valid) $fatal(1, "Faulted DMA reissued a request");
        end
        @(negedge clk);
        reset = 1;
        repeat (3) @(negedge clk);
        reset = 0;
        bus_master = 0;
        bar_write(16, 32'h0100_0000);
        bar_write(24, 32'h0000_0001);
        bar_write(32, PATTERN);
        bar_write(40, 1);
        repeat (4) begin
            @(negedge clk);
            if (tx_valid) $fatal(1, "DMA transmitted with Bus Master Enable clear");
        end
        bar_read(8, 4);
        $display("NATIVE_DMA_PASS");
        $finish;
    end
    initial begin
        #4000;
        $fatal(1, "Simulation timed out");
    end
endmodule
