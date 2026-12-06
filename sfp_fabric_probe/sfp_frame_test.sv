module sfp_frame_test #(parameter bit PORT = 1'b0) (
    input wire tx_clk, tx_enable,
    output logic [63:0] tx_data,
    output logic [7:0] tx_ctrl,
    input wire rx_clk, rx_valid, rx_link,
    input wire [63:0] rx_data,
    input wire [7:0] rx_ctrl,
    output logic frames_ok,
    output logic frame_error,
    output logic [79:0] first_error
);
    initial begin
        frames_ok = 1'b0;
        frame_error = 1'b0;
        first_error = '0;
    end

    // Each port sends a distinct minimum-length Ethernet frame, including FCS.
    function automatic logic [63:0] word_data(input logic [3:0] index);
        case (index)
            4'd0: word_data = 64'hd5555555555555fb;
            4'd1: word_data = 64'h0002010000000002;
            4'd2: word_data = PORT ? 64'h3635b58811000000 : 64'h0100b58810000000;
            4'd3: word_data = PORT ? 64'h3e3d3c3b3a393837 : 64'h0908070605040302;
            4'd4: word_data = PORT ? 64'h464544434241403f : 64'h11100f0e0d0c0b0a;
            4'd5: word_data = PORT ? 64'h4e4d4c4b4a494847 : 64'h1918171615141312;
            4'd6: word_data = PORT ? 64'h565554535251504f : 64'h21201f1e1d1c1b1a;
            4'd7: word_data = PORT ? 64'h5e5d5c5b5a595857 : 64'h2928272625242322;
            4'd8: word_data = PORT ? 64'h7baf88266261605f : 64'hc56c6cdc2d2c2b2a;
            4'd9: word_data = 64'h07070707070707fd;
            default: word_data = 64'h0707070707070707;
        endcase
    endfunction

    function automatic logic [7:0] word_ctrl(input logic [3:0] index);
        if (index == 0) return 8'h01;
        if (index < 9) return 8'h00;
        return 8'hff;
    endfunction

    logic [6:0] tx_position = '0;
    always_ff @(posedge tx_clk) begin
        if (tx_enable) tx_position <= tx_position + 1'b1;
        else tx_position <= '0;
        if (tx_enable && tx_position <= 7'd9) begin
            tx_data <= word_data(tx_position[3:0]);
            tx_ctrl <= word_ctrl(tx_position[3:0]);
        end else begin
            tx_data <= 64'h0707070707070707;
            tx_ctrl <= 8'hff;
        end
    end

    // XGMII may present frame starts on lane 0 or lane 4.
    logic track_frame = 1'b0, shifted = 1'b0;
    logic [3:0] rx_position = '0;
    logic [63:0] previous_data = '0;
    logic [7:0] previous_ctrl = '0;
    logic [9:0] good_frames = '0;
    logic [9:0] cycles_without_frame = '0;
    wire [63:0] aligned_data = shifted ? {rx_data[31:0], previous_data[63:32]} : rx_data;
    wire [7:0] aligned_ctrl = shifted ? {rx_ctrl[3:0], previous_ctrl[7:4]} : rx_ctrl;
    logic [79:0] compared_word = '0;
    logic capture_error = 1'b0;

    always_ff @(posedge rx_clk)
        if (capture_error && first_error[79:77] == 0)
            first_error <= compared_word;

    always_ff @(posedge rx_clk) begin
        capture_error <= 1'b0;
        if (!rx_link) begin
            if (frames_ok) frame_error <= 1'b1;
            track_frame <= 1'b0;
            frames_ok <= 1'b0;
            good_frames <= '0;
            cycles_without_frame <= '0;
        end else begin
            if (!(&cycles_without_frame))
                cycles_without_frame <= cycles_without_frame + 1'b1;
            else if (frames_ok) begin
                frames_ok <= 1'b0;
                frame_error <= 1'b1;
                good_frames <= '0;
            end
            if (rx_valid) begin
                previous_data <= rx_data;
                previous_ctrl <= rx_ctrl;
                if (track_frame) begin
                    if (aligned_data != word_data(rx_position) || aligned_ctrl != word_ctrl(rx_position)) begin
                        track_frame <= 1'b0;
                        frame_error <= 1'b1;
                        capture_error <= 1'b1;
                    end else if (rx_position == 9) begin
                        track_frame <= 1'b0;
                        cycles_without_frame <= '0;
                        if (!frames_ok) begin
                            good_frames <= good_frames + 1'b1;
                            if (&good_frames) frames_ok <= 1'b1;
                        end
                    end else
                        rx_position <= rx_position + 1'b1;
                end else if (rx_ctrl[0] && rx_data[7:0] == 8'hfb) begin
                    track_frame <= 1'b1;
                    shifted <= 1'b0;
                    rx_position <= 4'd1;
                    if (rx_data != word_data(0) || rx_ctrl != word_ctrl(0)) begin
                        frame_error <= 1'b1;
                        capture_error <= 1'b1;
                    end
                end else if (rx_ctrl[4] && rx_data[39:32] == 8'hfb) begin
                    track_frame <= 1'b1;
                    shifted <= 1'b1;
                    rx_position <= '0;
                end
            end
        end
    end

    always_ff @(posedge rx_clk) begin
        if (rx_link && rx_valid && track_frame)
            compared_word <= {3'd1, shifted, rx_position, aligned_ctrl, aligned_data};
        else if (rx_link && rx_valid && rx_ctrl[0] && rx_data[7:0] == 8'hfb)
            compared_word <= {3'd2, 5'd0, rx_ctrl, rx_data};
    end
endmodule
