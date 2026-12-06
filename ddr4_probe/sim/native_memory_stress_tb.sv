`timescale 1ns/1ps
module stress_tb;
    parameter int DATA_WIDTH = 256;
    parameter bit INJECT = 0;
    localparam int ADDR_WIDTH = 8;
    localparam int TOTAL = 1 << ADDR_WIDTH;
    localparam int REGION_BYTES_LOG2 = 8;
    localparam int TOTAL_REGIONS = 4 * TOTAL * (DATA_WIDTH / 8) / (1 << REGION_BYTES_LOG2);
    localparam int RETAIN = 32;
    logic clk = 0, reset_n = 0;
    always #5 clk = ~clk;
    logic [31:0] cycle = 0;
    wire ready = cycle % 5 != 1;
    wire rd, wr, pass, fail, timeout;
    logic valid = 0;
    logic [DATA_WIDTH-1:0] read_data = 0;
    wire [ADDR_WIDTH-1:0] address;
    wire [DATA_WIDTH-1:0] write_data;
    wire [16:0] gray;
    wire [31:0] failure_address, failure_words;
    logic [DATA_WIDTH-1:0] memory [TOTAL];
    int reads = 0, writes = 0, last_write = 0;
    native_memory_test #(
        .DATA_WIDTH(DATA_WIDTH), .ADDR_WIDTH(ADDR_WIDTH), .FULL_SPAN(1),
        .RETENTION_CYCLES(RETAIN), .REGION_BYTES_LOG2(REGION_BYTES_LOG2)
    ) dut (
        .clk, .reset_n, .calibrated(reset_n), .amm_ready(ready),
        .amm_readdatavalid(valid), .amm_readdata(read_data),
        .amm_read(rd), .amm_write(wr), .amm_address(address), .amm_writedata(write_data),
        .pass, .fail, .timeout, .verified_regions_gray(gray), .failure_address, .failure_words
    );

    function automatic int expected_address(input int commands);
        int offset;
        offset = commands % TOTAL;
        return (commands / TOTAL) % 2 ? TOTAL - 1 - offset : offset;
    endfunction

    always @(posedge clk) begin
        cycle <= cycle + 1;
        valid <= 0;
        if (ready && wr) begin
            if (address != expected_address(writes)) $fatal(1, "write address order");
            if (writes / TOTAL != reads / TOTAL) $fatal(1, "overlapping sweeps");
            memory[address] <= write_data;
            writes <= writes + 1;
            last_write <= cycle;
        end
        if (ready && rd) begin
            if (address != expected_address(reads)) $fatal(1, "read address order");
            if (reads % TOTAL == 0 && (cycle - last_write <= RETAIN || writes - reads != TOTAL))
                $fatal(1, "retention or coverage");
            valid <= 1;
            read_data <= memory[address] ^ ((INJECT && reads == 17) ? (DATA_WIDTH'(1) << 37) : 0);
            reads <= reads + 1;
        end
        if (timeout || cycle > 30000) $fatal(1, "timeout");
        if (pass || fail) begin
            if (INJECT) begin
                if (!fail || pass || failure_address != 17 || failure_words != 2)
                    $fatal(1, "fault telemetry");
            end else begin
                if (!pass || fail || reads != 4 * TOTAL || writes != 4 * TOTAL ||
                    gray != (TOTAL_REGIONS ^ (TOTAL_REGIONS >> 1)))
                    $fatal(1, "completion or coverage");
            end
            $display("STRESS_SIM_PASS width=%0d inject=%0d reads=%0d writes=%0d gray=%0d",
                     DATA_WIDTH, INJECT, reads, writes, gray);
            $finish;
        end
    end
    initial begin
        repeat (4) @(negedge clk);
        reset_n = 1;
    end
endmodule
