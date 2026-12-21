// One-shot Si5338A setup on the 5B23 board. No NVM commands or automatic
// restoration. Power-cycling the board reloads the original clock profile.
// Also include clockchip_probe/i2c_read_byte.sv in the project.
module clock_init #(
    parameter integer CYCLES_PER_MS = 125000
) (
    input wire clk_125m,
    inout wire clock_scl, clock_sda,
    output logic ready, failed,
    output logic [7:0] stage, reg2, error
);
    initial begin
        ready = 0;
        failed = 0;
        stage = 0;
        reg2 = 0;
        error = 0;
    end
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] pin_meta = '1, pin_sync = '1;
    always_ff @(posedge clk_125m) begin
        pin_meta <= {clock_scl,clock_sda};
        pin_sync <= pin_meta;
    end

    typedef enum logic [2:0] {STEP, ISSUE, RESPONSE, SETTLE, HALT} state_t;
    state_t state = STEP;
    localparam logic [1:0] READ = 0, MERGE = 1, WRITE = 2, VERIFY = 3;
    logic [1:0] action = READ;
    logic [7:0] write_data = 0, saved = 0, oe_disable = 8'h07;
    logic [4:0] polls = 0;
    logic [31:0] delay_cycles = 50 * CYCLES_PER_MS;
    logic [25:0] op;
    wire [7:0] offset = op[23:16];
    wire [7:0] value = op[15:8];
    wire [7:0] mask = op[7:0];
    wire scl_low, sda_low, busy;
    wire [2:0] result;
    wire [7:0] data;
    assign clock_scl = scl_low ? 1'b0 : 1'bz;
    assign clock_sda = sda_low ? 1'b0 : 1'bz;
    i2c_read_byte #(.ALLOW_WRITE(1'b1)) reader (
        .clk(clk_125m), .start(state == ISSUE), .address(7'h71), .offset(offset),
        .write_register(action == WRITE), .write_data(write_data),
        .scl(pin_sync[1]), .sda(pin_sync[0]), .scl_low(scl_low), .sda_low(sda_low),
        .busy(busy), .result(result), .data(data)
    );

    // {operation, register, expected or programmed value, mask}
    // Mirror setup_bank_b_clock.tcl at 200 MHz. Read-modify-write preserves
    // unrelated fields. Direct writes use the mask only for readback.
    always_comb begin
        case (stage)
            8'd0 : op = {READ, 8'd255, 8'h00, 8'hff}; // Page zero
            8'd1 : op = {READ, 8'd2,   8'h26, 8'hff}; // Device ID
            8'd2 : op = {READ, 8'd3,   8'h08, 8'hf8}; // Si5338A
            8'd3 : op = {READ, 8'd36,  8'h00, 8'h07}; // CLK0 and CLK2 parked
            8'd4 : op = {READ, 8'd38,  8'h00, 8'h07};
            8'd5 : op = {READ, 8'd230, 8'h00, 8'h00}; // Retain CLK1 disable
            8'd6 : op = {READ, 8'd37,  8'h00, 8'h00}; // Disable if unconfigured
            8'd7 : op = {MERGE,8'd230, 8'h1f, 8'h1f}; // Disable outputs
            8'd8 : op = {WRITE,8'd241, 8'he5, 8'h80}; // Pause loss-of-lock monitor
            // IN3 25 MHz, 2.4 GHz VCO, MS3 divide by 12, output divide by 1.
            8'd9 : op = {MERGE, 8'd6  , 8'h00, 8'he2};
            8'd10: op = {MERGE, 8'd28 , 8'h08, 8'hdc};
            8'd11: op = {MERGE, 8'd29 , 8'h08, 8'hff};
            8'd12: op = {MERGE, 8'd34 , 8'hc0, 8'hff};
            8'd13: op = {MERGE, 8'd35 , 8'h80, 8'hc0};
            8'd14: op = {MERGE, 8'd39 , 8'h07, 8'h1f};
            8'd15: op = {MERGE, 8'd42 , 8'h27, 8'h3f};
            8'd16: op = {MERGE, 8'd48 , 8'h2f, 8'hff};
            8'd17: op = {MERGE, 8'd49 , 8'h10, 8'hff};
            8'd18: op = {MERGE, 8'd50 , 8'hc5, 8'hff};
            8'd19: op = {MERGE, 8'd51 , 8'h07, 8'hff};
            8'd20: op = {MERGE, 8'd86 , 8'h00, 8'hff};
            8'd21: op = {MERGE, 8'd87 , 8'h04, 8'hff};
            8'd22: op = {MERGE, 8'd88 , 8'h00, 8'hff};
            8'd23: op = {MERGE, 8'd89 , 8'h00, 8'hff};
            8'd24: op = {MERGE, 8'd90 , 8'h00, 8'hff};
            8'd25: op = {MERGE, 8'd91 , 8'h00, 8'hff};
            8'd26: op = {MERGE, 8'd92 , 8'h01, 8'hff};
            8'd27: op = {MERGE, 8'd93 , 8'h00, 8'hff};
            8'd28: op = {MERGE, 8'd94 , 8'h00, 8'hff};
            8'd29: op = {MERGE, 8'd95 , 8'h00, 8'h3f};
            8'd30: op = {MERGE, 8'd97 , 8'h00, 8'hff};
            8'd31: op = {MERGE, 8'd98 , 8'h2e, 8'hff};
            8'd32: op = {MERGE, 8'd99 , 8'h00, 8'hff};
            8'd33: op = {MERGE, 8'd100, 8'h00, 8'hff};
            8'd34: op = {MERGE, 8'd101, 8'h00, 8'hff};
            8'd35: op = {MERGE, 8'd102, 8'h00, 8'hff};
            8'd36: op = {MERGE, 8'd103, 8'h01, 8'hff};
            8'd37: op = {MERGE, 8'd104, 8'h00, 8'hff};
            8'd38: op = {MERGE, 8'd105, 8'h00, 8'hff};
            8'd39: op = {MERGE, 8'd106, 8'h80, 8'hbf};
            8'd40: op = {MERGE, 8'd116, 8'h80, 8'h80};
            8'd41: op = {MERGE, 8'd122, 8'h00, 8'hc0};
            8'd42: op = {READ, 8'd218, 8'h00, 8'h04}; // Check IN3
            8'd43: op = {WRITE,8'd246, 8'h02, 8'h02}; // Soft reset
            8'd44: op = {WRITE,8'd241, 8'h65, 8'h80}; // Resume monitoring
            8'd45: op = {READ, 8'd218, 8'h00, 8'h15}; // Wait for PLL lock
            8'd46: op = {READ, 8'd235, 8'h00, 8'h00};
            8'd47: op = {WRITE,8'd45,  saved, 8'hff};
            8'd48: op = {READ, 8'd236, 8'h00, 8'h00};
            8'd49: op = {WRITE,8'd46,  saved, 8'hff};
            8'd50: op = {READ, 8'd237, 8'h00, 8'h00};
            8'd51: op = {WRITE,8'd47,  8'h14 | (saved & 8'h03), 8'hff};
            8'd52: op = {MERGE,8'd49,  8'h80, 8'h80}; // Use FCAL values
            8'd53: op = {MERGE,8'd230, oe_disable, 8'h1f};
            // Confirm lock, divider, driver and identity after settling.
            8'd54: op = {READ, 8'd218, 8'h00, 8'h15};
            8'd55: op = {READ, 8'd87,  8'h04, 8'hff};
            8'd56: op = {READ, 8'd39,  8'h07, 8'h1f};
            default: op = {READ, 8'd2, 8'h26, 8'hff}; // 57
        endcase
    end

    // The byte engine has its own 4 ms watchdog. A nonzero bus result
    // (1..5) is sticky. A stopped sequencer never issues another transfer.
    always_ff @(posedge clk_125m) begin
        case (state)
            STEP, SETTLE: begin
                if (delay_cycles != 0)
                    delay_cycles <= delay_cycles - 1'b1;
                else begin
                    if (state == STEP) begin
                        action <= op[25:24];
                        write_data <= value;
                    end else
                        action <= VERIFY;
                    state <= ISSUE;
                end
            end
            ISSUE: state <= RESPONSE;
            RESPONSE: if (!busy) begin
                if (stage == 1 && result == 0)
                    reg2 <= data;
                if (result != 0) begin
                    error <= {5'd0, result};
                    failed <= 1'b1;
                    state <= HALT;
                end else if (action == MERGE) begin
                    write_data <= (data & ~mask) | (value & mask);
                    action <= WRITE;
                    state <= ISSUE;
                end else if (action == WRITE) begin
                    delay_cycles <= 5 * CYCLES_PER_MS;
                    state <= SETTLE;
                end else if (((data ^ write_data) & mask) != 0) begin
                    if (stage == 45 && polls < 29) begin
                        polls <= polls + 1'b1;
                        delay_cycles <= 25 * CYCLES_PER_MS;
                        state <= STEP;
                    end else begin
                        failed <= 1'b1;
                        state <= HALT;
                        if (action == VERIFY) error <= 8'h11;
                        else if (stage == 45) error <= 8'h12;
                        else if (stage == 42) error <= 8'h13;
                        else if (stage >= 54) error <= 8'h14;
                        else error <= 8'h10;
                    end
                end else if (stage == 57) begin
                    ready <= 1'b1;
                    state <= HALT;
                end else begin
                    case (stage)
                        5: oe_disable <= 8'h05 | (data & 8'h02);
                        6: if (data[2:0] == 0) oe_disable <= 8'h07;
                        41: delay_cycles <= 50 * CYCLES_PER_MS;
                        43: delay_cycles <= 30 * CYCLES_PER_MS;
                        46,48,50: saved <= data;
                        53: delay_cycles <= 350 * CYCLES_PER_MS;
                        default: ;
                    endcase
                    stage <= stage + 1'b1;
                    state <= STEP;
                end
            end
            default: state <= HALT;
        endcase
    end
endmodule
