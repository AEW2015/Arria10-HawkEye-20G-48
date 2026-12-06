module sfp_frame_test_tb;
    logic clk = 0;
    always #3.2 clk = ~clk;
    logic enable = 0, link = 1, corrupt = 0;
    wire [63:0] tx_data;
    wire [7:0] tx_ctrl;
    logic [31:0] prior_data = 32'h07070707;
    logic [3:0] prior_ctrl = 4'hf;
    wire lane0_ok, lane0_error, lane4_ok, lane4_error;
    wire [79:0] first_lane0_error, first_lane4_error;

    always_ff @(posedge clk) begin
        prior_data <= tx_data[63:32];
        prior_ctrl <= tx_ctrl[7:4];
    end

    sfp_frame_test origin (
        .tx_clk(clk), .tx_enable(enable), .tx_data(tx_data), .tx_ctrl(tx_ctrl),
        .rx_clk(clk), .rx_valid(1'b1), .rx_link(link),
        .rx_data(tx_data ^ {63'b0, corrupt && (tx_ctrl == 8'h00)}), .rx_ctrl(tx_ctrl),
        .frames_ok(lane0_ok), .frame_error(lane0_error), .first_error(first_lane0_error)
    );
    sfp_frame_test offset_four (
        .tx_clk(clk), .tx_enable(1'b0), .tx_data(), .tx_ctrl(),
        .rx_clk(clk), .rx_valid(1'b1), .rx_link(link),
        .rx_data({tx_data[31:0], prior_data}), .rx_ctrl({tx_ctrl[3:0], prior_ctrl}),
        .frames_ok(lane4_ok), .frame_error(lane4_error), .first_error(first_lane4_error)
    );

    initial begin
        repeat (10) @(negedge clk);
        enable = 1;
        repeat (1024 * 128 + 32) @(negedge clk);
        if (!lane0_ok || lane0_error || !lane4_ok || lane4_error)
            $fatal(1, "Frame check failed for one or both XGMII alignments");
        corrupt = 1;
        repeat (140) @(negedge clk);
        if (!lane0_error || lane4_error)
            $fatal(1, "Expected only the modified lane-0 stream to fail");
        if (first_lane0_error != {3'd1, 1'b0, 4'd1, 8'h00, 64'h0002010000000003} ||
            first_lane4_error != '0)
            $fatal(1, "Unexpected first error capture");
        enable = 0;
        repeat (1200) @(negedge clk);
        if (lane0_ok || lane4_ok || !lane4_error)
            $fatal(1, "Missing frames on a previously qualified link were not detected");
        $display("FRAME_TEST: PASS");
        $finish;
    end
endmodule
