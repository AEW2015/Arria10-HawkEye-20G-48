// Single-outstanding, native Avalon-MM memory test. Every issued command is
// one complete DDR burst. The data comparison is pipelined by 32-bit lanes.
module native_memory_test #(
    parameter int DATA_WIDTH = 256,
    parameter int ADDR_WIDTH = 25,
    parameter bit FULL_SPAN = 1'b0,
    parameter int RETENTION_CYCLES = 0,
    parameter int REGION_BYTES_LOG2 = 20
) (
    input  wire                   clk, reset_n, calibrated,
    input  wire                   amm_ready, amm_readdatavalid,
    input  wire [DATA_WIDTH-1:0]  amm_readdata,
    output wire                   amm_read, amm_write,
    output logic [ADDR_WIDTH-1:0] amm_address = '0,
    output logic [DATA_WIDTH-1:0] amm_writedata = '0,
    output logic                  pass = 1'b0, fail = 1'b0, timeout = 1'b0,
    output logic [16:0]           verified_regions_gray = '0,
    output wire [31:0]            failure_address,
    output wire [31:0]            failure_words
);
    localparam int LOW_INDEX_WIDTH = REGION_BYTES_LOG2 - $clog2(DATA_WIDTH / 8);
    localparam int INDEX_WIDTH = FULL_SPAN ? ADDR_WIDTH : LOW_INDEX_WIDTH;
    localparam int RETENTION_WIDTH = RETENTION_CYCLES > 0 ? $clog2(RETENTION_CYCLES + 1) : 1;
    localparam int WORDS_PER_BEAT = DATA_WIDTH / 32;
    localparam int SPARSE_INDEX_WIDTH = 6;
    typedef enum logic [3:0] {WAIT_CAL, SELECT_ADDR, PACK_DATA, ISSUE_CMD,
                              RECEIVE, CHECK, ADVANCE, RETAIN, DONE} state_t;
    state_t state = WAIT_CAL;
    logic calibrated_meta = 1'b0, calibrated_sync = 1'b0;
    logic [INDEX_WIDTH-1:0] index = '0;
    logic sparse = 1'b0, reading = 1'b0;
    logic [1:0] pattern_index = '0;
    logic [DATA_WIDTH-1:0] captured = '0;
    logic captured_valid = 1'b0;
    logic [WORDS_PER_BEAT-1:0] mismatch = '0;
    logic [WORDS_PER_BEAT-1:0] first_mismatch = '0;
    logic [21:0] watchdog = '0;
    logic [RETENTION_WIDTH-1:0] retain_ticks = '0;
    logic [16:0] verified_regions = '0;
    wire [16:0] next_verified = verified_regions + 1'b1;
    wire last_address = (!FULL_SPAN && sparse) ? (&index[SPARSE_INDEX_WIDTH-1:0]) : (&index);
    wire [ADDR_WIDTH-1:0] address_mask = FULL_SPAN && pattern_index[0]
        ? {ADDR_WIDTH{1'b1}} : '0;

    assign amm_write = state == ISSUE_CMD && !reading;
    assign amm_read = state == ISSUE_CMD && reading;
    assign failure_address = 32'(amm_address);
    assign failure_words = 32'(first_mismatch);

    function automatic logic [31:0] word_pattern(
        input logic [1:0] kind,
        input logic [ADDR_WIDTH-1:0] address,
        input logic [31:0] lane
    );
        logic [31:0] address_mix;
        address_mix = 32'(address) ^ (32'(address) << 13);
        address_mix = address_mix ^ (address_mix >> 17);
        address_mix = address_mix ^ (address_mix << 5);
        if (FULL_SPAN) begin
            case (kind)
                0: return 32'h55aa55aa ^ {32{lane[0]}};
                1: return 32'haa55aa55 ^ {32{lane[0]}};
                2: return address_mix ^ (32'h193b74e2 + 32'h01010101 * lane);
                3: return ~(address_mix ^ (32'h193b74e2 + 32'h01010101 * lane));
            endcase
        end
        case (kind)
            0: return 32'h00000000;
            1: return 32'hffffffff;
            2: return 32'h55aa55aa ^ {32{lane[0]}};
            3: return 32'h193b74e2 ^ 32'(address) ^ (32'h01010101 * lane);
        endcase
    endfunction

    always_ff @(posedge clk) begin
        calibrated_meta <= calibrated;
        calibrated_sync <= calibrated_meta;
        captured <= amm_readdata;
        captured_valid <= amm_readdatavalid;
        for (int word_in_beat = 0; word_in_beat < WORDS_PER_BEAT; word_in_beat++)
            mismatch[word_in_beat] <= captured[32 * word_in_beat +: 32] !=
                                     amm_writedata[32 * word_in_beat +: 32];

        if (!reset_n) begin
            state <= WAIT_CAL;
            index <= '0;
            sparse <= 1'b0;
            reading <= 1'b0;
            pattern_index <= '0;
            watchdog <= '0;
            retain_ticks <= '0;
            verified_regions <= '0;
            verified_regions_gray <= '0;
            first_mismatch <= '0;
            pass <= 1'b0;
            fail <= 1'b0;
            timeout <= 1'b0;
        end else begin
            if (state == ISSUE_CMD || state == RECEIVE)
                watchdog <= watchdog + 1'b1;
            else
                watchdog <= '0;
            case (state)
                WAIT_CAL: if (calibrated_sync) state <= SELECT_ADDR;
                SELECT_ADDR: begin
                    amm_address <= FULL_SPAN ? (ADDR_WIDTH'(index) ^ address_mask) : sparse ?
                        {index[SPARSE_INDEX_WIDTH-1:0], {(ADDR_WIDTH-SPARSE_INDEX_WIDTH){1'b0}}} :
                        ADDR_WIDTH'(index);
                    state <= PACK_DATA;
                end
                PACK_DATA: begin
                    for (int word_in_beat = 0; word_in_beat < WORDS_PER_BEAT; word_in_beat++)
                        amm_writedata[32 * word_in_beat +: 32] <=
                            word_pattern(pattern_index, amm_address, word_in_beat);
                    state <= ISSUE_CMD;
                end
                ISSUE_CMD: if (amm_ready) state <= reading ? RECEIVE : ADVANCE;
                RECEIVE: if (captured_valid) state <= CHECK;
                CHECK: begin
                    if (|mismatch) begin
                        fail <= 1'b1;
                        first_mismatch <= mismatch;
                        state <= DONE;
                    end else begin
                        if (FULL_SPAN && (&index[LOW_INDEX_WIDTH-1:0])) begin
                            verified_regions <= next_verified;
                            verified_regions_gray <= next_verified ^ (next_verified >> 1);
                        end
                        state <= ADVANCE;
                    end
                end
                ADVANCE: begin
                    state <= SELECT_ADDR;
                    index <= index + 1'b1;
                    if (last_address) begin
                        index <= '0;
                        if (!reading) begin
                            reading <= 1'b1;
                            if (FULL_SPAN && RETENTION_CYCLES > 0) begin
                                retain_ticks <= RETENTION_WIDTH'(RETENTION_CYCLES - 1);
                                state <= RETAIN;
                            end
                        end else begin
                            reading <= 1'b0;
                            if (pattern_index != 3) begin
                                pattern_index <= pattern_index + 1'b1;
                            end else if (!FULL_SPAN && !sparse) begin
                                sparse <= 1'b1;
                                pattern_index <= '0;
                            end else begin
                                pass <= 1'b1;
                                state <= DONE;
                            end
                        end
                    end
                end
                RETAIN: begin
                    if (retain_ticks == 0) state <= SELECT_ADDR;
                    else retain_ticks <= retain_ticks - 1'b1;
                end
                DONE: begin end
            endcase
            if (&watchdog) begin
                timeout <= 1'b1;
                state <= DONE;
            end
        end
    end
endmodule
