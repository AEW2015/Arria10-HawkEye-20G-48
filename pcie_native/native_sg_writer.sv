// Scatter DMA benchmark. Descriptor addresses and the ordered completion
// marker are 64-bit IOVAs in the host's VFIO mapping.
module native_sg_writer (
    input  wire         clk, reset, enable,
    input  wire [15:0]  requester_id,
    input  wire         bar_write,
    input  wire [11:0]  offset,
    input  wire [31:0]  value,
    input  wire         stalled_by_smoke, tx_issue,
    output wire         busy, pending, sop, eop,
    output logic [255:0] data,
    output wire [1:0]   empty,
    output wire [31:0]  status, completed
);
    typedef enum logic [2:0] {IDLE, FETCH, LOAD, STREAM, MARKER, DONE, FAILED} state_t;
    state_t state;

    logic [31:0] desc_low, desc_high, seed;
    logic [11:0] desc_pages;
    logic [63:0] marker_address;
    logic [63:0] initialized;
    logic [63:0] descriptors [0:63];
    logic [63:0] descriptor;
    logic [5:0] head;
    logic [6:0] descriptors_left, ring_size;
    logic [7:0] sweeps_left, sweep_index;
    logic [13:0] completed_desc;

    logic payload_256;
    logic [31:0] address_high;
    logic [19:0] address_page;
    logic [11:0] pages_left, page_index;
    logic [4:0] packet_index;
    logic [3:0] beat;

    assign busy = state == FETCH || state == LOAD || state == STREAM || state == MARKER;
    assign pending = enable && (state == STREAM || state == MARKER);
    assign sop = beat == 0;
    assign eop = state == MARKER || beat == (payload_256 ? 4'd8 : 4'd4);
    assign empty = state == MARKER ? 2'd1 : eop ? 2'd2 : 2'd0;
    assign status = {29'b0, state == FAILED, state == DONE, busy};
    assign completed = {18'b0, completed_desc};

    wire write_desc = bar_write && !busy && offset == 12'h118;
    wire valid_desc = desc_low[11:0] == 0 && desc_pages != 0 &&
                      {desc_high, desc_low} != 0;
    wire [11:0] packet_offset = payload_256 ? {packet_index[3:0], 8'b0} :
                                                             {packet_index, 7'b0};
    wire [5:0] beat_word = beat == 0 ? 6'd0 : {beat[2:0], 3'b0} - 6'd4;
    wire [5:0] packet_word = payload_256 ? beat_word : {1'b0, beat_word[4:0]};
    wire [31:0] pattern = seed ^ {2'b0, head, sweep_index, 16'b0};

    function automatic logic [31:0] payload_word(input logic [5:0] word_index);
        logic [9:0] page_word;
        page_word = packet_offset[11:2] | {4'b0, word_index};
        return pattern ^ {10'b0, page_index, page_word};
    endfunction

    always_ff @(posedge clk) begin
        if (write_desc && valid_desc)
            descriptors[value[5:0]] <= {desc_high, desc_low[31:12], desc_pages};
        descriptor <= descriptors[head];
    end

    always_comb begin
        for (int lane = 0; lane < 8; lane++)
            data[32*lane +: 32] = payload_word(packet_word + 6'(lane));
        if (sop) begin
            data[255:128] = data[127:0];
            data[127:0] = {address_page, packet_offset, address_high, requester_id,
                          8'b0, 8'hff, 32'h60000000 | (payload_256 ? 32'd64 : 32'd32)};
        end
        if (state == MARKER) begin
            data = {96'b0, seed ^ 32'h5b23_a149, marker_address[31:0], marker_address[63:32],
                    requester_id, 8'b0, 8'h0f, 32'h60000001};
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            head <= 0;
            descriptors_left <= 0;
            completed_desc <= 0;
            desc_low <= 0;
            desc_high <= 0;
            desc_pages <= 0;
            initialized <= 0;
            marker_address <= 0;
            seed <= 0;
            beat <= 0;
        end else if (busy && !enable) begin
            state <= FAILED;
            beat <= 0;
        end else begin
            if (bar_write && !busy) begin
                case (offset)
                    12'h100: desc_low <= value;
                    12'h108: desc_high <= value;
                    12'h110: desc_pages <= {value[31:24], value[11:0]} == 0 ? value[23:12] : 12'b0;
                    12'h118: initialized[value[5:0]] <= valid_desc;
                    12'h120: marker_address[31:0] <= value;
                    12'h128: marker_address[63:32] <= value;
                    12'h130: seed <= value;
                    12'h138: if (state != FAILED && enable && !stalled_by_smoke &&
                                 marker_address != 0 && marker_address[2:0] == 0 &&
                                 value[6:0] != 0 && value[6:0] <= 64 && value[23:16] != 0) begin
                        head <= 0;
                        ring_size <= value[6:0];
                        descriptors_left <= value[6:0];
                        sweeps_left <= value[23:16];
                        sweep_index <= 0;
                        completed_desc <= 0;
                        payload_256 <= value[8];
                        state <= FETCH;
                    end else state <= FAILED;
                    default: begin end
                endcase
            end
            case (state)
                FETCH: state <= LOAD;
                LOAD: begin
                    state <= initialized[head] ? STREAM : FAILED;
                    {address_high, address_page, pages_left} <= descriptor;
                    page_index <= 0;
                    packet_index <= 0;
                    beat <= 0;
                end
                STREAM: if (tx_issue) begin
                    beat <= beat + 1'b1;
                    if (eop) begin
                        beat <= 0;
                        packet_index <= packet_index + 1'b1;
                        if (packet_index == (payload_256 ? 5'd15 : 5'd31)) begin
                            packet_index <= 0;
                            address_page <= address_page + 1'b1;
                            if (&address_page)
                                address_high <= address_high + 1'b1;
                            page_index <= page_index + 1'b1;
                            pages_left <= pages_left - 1'b1;
                            if (pages_left == 1) begin
                                state <= FETCH;
                                head <= head + 1'b1;
                                descriptors_left <= descriptors_left - 1'b1;
                                completed_desc <= completed_desc + 1'b1;
                                if (descriptors_left == 1) begin
                                    state <= sweeps_left == 1 ? MARKER : FETCH;
                                    sweeps_left <= sweeps_left - 1'b1;
                                    sweep_index <= sweep_index + 1'b1;
                                    head <= 0;
                                    descriptors_left <= ring_size;
                                end
                            end
                        end
                    end
                end
                MARKER: if (tx_issue) state <= DONE;
                default: begin end
            endcase
        end
    end
endmodule
