module i2c_read_byte #(parameter bit ALLOW_WRITE = 1'b0) (
    input  logic clk,
    input  logic start,
    input  logic [6:0] address,
    input  logic [7:0] offset,
    input  logic write_register,
    input  logic [7:0] write_data,
    input  logic scl,
    input  logic sda,
    output wire scl_low,
    output wire sda_low,
    output wire busy,
    output wire [2:0] result,
    output wire [7:0] data
);
    typedef enum logic [3:0] {
        IDLE, START_HOLD, BIT_LOW, BIT_HIGH, BIT_FINISH, BIT_FALL, BIT_ADVANCE,
        RESTART_LOW, RESTART_HIGH, RESTART_WAIT, RESTART_HOLD,
        STOP_LOW, STOP_HIGH, STOP_RELEASE, STOP_HOLD
    } state_t;
    state_t state = IDLE;
    logic [9:0] divider = 10'd0;
    logic [9:0] watchdog = 10'd0;
    logic [3:0] bit_index = 4'd0;
    logic [1:0] phase = 2'd0;
    logic [7:0] transmit = 8'd0;
    logic [7:0] receive = 8'd0;
    logic sample = 1'b1;
    logic transmit_low;

    logic scl_drive = 1'b0;
    logic sda_drive = 1'b0;
    logic [2:0] result_code = 3'd0;
    logic [7:0] data_out = 8'd0;

    assign scl_low = scl_drive;
    assign sda_low = sda_drive;
    assign result = result_code;
    assign data = data_out;
    assign busy = state != IDLE;
    assign transmit_low = phase != 2'd3 && bit_index < 4'd8 &&
                          !transmit[3'd7 - bit_index[2:0]];

    always_ff @(posedge clk) begin
        if (state == IDLE) begin
            divider <= 10'd0;
            watchdog <= 10'd0;
            if (start) begin
                data_out <= 8'd0;
                if (scl && sda) begin
                    result_code <= 3'd0;
                    transmit <= {address, 1'b0};
                    phase <= 2'd0;
                    bit_index <= 4'd0;
                    sda_drive <= 1'b1;
                    state <= START_HOLD;
                end else begin
                    result_code <= 3'd1;
                end
            end
        end else if (divider == 10'd624) begin
            divider <= 10'd0;
            watchdog <= watchdog + 1'b1;
            if (watchdog == 10'd799) begin
                scl_drive <= 1'b0;
                sda_drive <= 1'b0;
                result_code <= 3'd5;
                state <= IDLE;
            end else begin
                case (state)
                    START_HOLD, RESTART_HOLD: begin
                        scl_drive <= 1'b1;
                        state <= BIT_LOW;
                    end
                    BIT_LOW: begin
                        sda_drive <= transmit_low;
                        state <= BIT_HIGH;
                    end
                    BIT_HIGH: begin
                        scl_drive <= 1'b0;
                        state <= BIT_FINISH;
                    end
                    BIT_FINISH: if (scl) begin
                        sample <= sda;
                        state <= BIT_FALL;
                    end
                    BIT_FALL: begin
                        scl_drive <= 1'b1;
                        state <= BIT_ADVANCE;
                    end
                    BIT_ADVANCE: begin
                        if (bit_index < 4'd8) begin
                            if (phase == 2'd3)
                                receive <= {receive[6:0], sample};
                            bit_index <= bit_index + 1'b1;
                            state <= BIT_LOW;
                        end else if (phase == 2'd3) begin
                            data_out <= receive;
                            state <= STOP_LOW;
                        end else if (sample) begin
                            result_code <= 3'd2 + {1'b0, phase};
                            state <= STOP_LOW;
                        end else if (ALLOW_WRITE && write_register && phase == 2'd2) begin
                            state <= STOP_LOW;
                        end else begin
                            bit_index <= 4'd0;
                            phase <= phase + 1'b1;
                            case (phase)
                                2'd0: begin
                                    transmit <= offset;
                                    state <= BIT_LOW;
                                end
                                2'd1: begin
                                    if (ALLOW_WRITE && write_register) begin
                                        transmit <= write_data;
                                        state <= BIT_LOW;
                                    end else begin
                                        transmit <= {address, 1'b1};
                                        state <= RESTART_LOW;
                                    end
                                end
                                default: state <= BIT_LOW;
                            endcase
                        end
                    end
                    RESTART_LOW: begin
                        sda_drive <= 1'b0;
                        state <= RESTART_HIGH;
                    end
                    RESTART_HIGH: begin
                        scl_drive <= 1'b0;
                        state <= RESTART_WAIT;
                    end
                    RESTART_WAIT: if (scl && sda) begin
                        sda_drive <= 1'b1;
                        state <= RESTART_HOLD;
                    end
                    STOP_LOW: begin
                        sda_drive <= 1'b1;
                        state <= STOP_HIGH;
                    end
                    STOP_HIGH: begin
                        scl_drive <= 1'b0;
                        state <= STOP_RELEASE;
                    end
                    STOP_RELEASE: if (scl) begin
                        sda_drive <= 1'b0;
                        state <= STOP_HOLD;
                    end
                    STOP_HOLD: state <= IDLE;
                    default: state <= IDLE;
                endcase
            end
        end else begin
            divider <= divider + 1'b1;
        end
    end
endmodule
