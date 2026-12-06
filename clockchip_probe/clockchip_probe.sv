module clockchip_probe #(
    parameter bit ALLOW_WRITE = 1'b0,
    parameter bit ALLOW_PLL_SETUP = 1'b0,
    parameter integer JTAG_INDEX = 0
) (
    input logic clk_125m,
    inout wire clock_scl, clock_sda
);
    // Restrict transactions to the two documented Si5338 addresses.
    localparam logic [31:0] BUILD_ID = ALLOW_WRITE ? 32'h48454350 : 32'h48454347;

    wire tck, tdi;
    logic tdo;
    wire [1:0] instruction;
    wire capture_dr, shift_dr, update_dr;
    logic [31:0] shift_register = '0;
    logic [24:0] request = '0;
    logic request_toggle = 1'b0;
    logic response_toggle = 1'b0;
    logic [15:0] response = '0;

    sld_virtual_jtag #(
        .sld_auto_instance_index("NO"),
        .sld_instance_index(JTAG_INDEX),
        .sld_ir_width(2)
    ) jtag (
        .tck(tck), .tdi(tdi), .tdo(tdo), .ir_in(instruction), .ir_out(2'b00),
        .virtual_state_cdr(capture_dr), .virtual_state_sdr(shift_dr),
        .virtual_state_udr(update_dr)
    );

    assign tdo = shift_register[0];

    // The result remains stable through capture and shifting until the next request.
    always_ff @(posedge tck) begin
        if (capture_dr) begin
            case (instruction)
                2'd1: shift_register <= BUILD_ID;
                2'd2: shift_register <= {15'd0, response_toggle, response};
                default: shift_register <= '0;
            endcase
        end else if (shift_dr) begin
            shift_register <= {tdi, shift_register[31:1]};
        end
        if (update_dr && instruction == 2'd3) begin
            request <= shift_register[24:0];
            request_toggle <= ~request_toggle;
        end
    end

    // The command bus stays stable while the toggle traverses these registers.
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [2:0] request_sync = '0;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] pin_meta = '1, pin_sync = '1;
    logic [6:0] address = '0;
    logic [7:0] offset = '0;
    logic write_register = 1'b0;
    logic [7:0] write_data = '0;
    logic start = 1'b0;
    logic [1:0] dispatch = '0;
    wire busy;
    wire [2:0] result;
    wire [7:0] data;
    wire scl_low, sda_low;
    assign clock_scl = scl_low ? 1'b0 : 1'bz;
    assign clock_sda = sda_low ? 1'b0 : 1'bz;

    i2c_read_byte #(.ALLOW_WRITE(ALLOW_WRITE)) reader (
        .clk(clk_125m), .start(start), .address(address), .offset(offset),
        .write_register(write_register), .write_data(write_data),
        .scl(pin_sync[1]), .sda(pin_sync[0]), .scl_low(scl_low),
        .sda_low(sda_low), .busy(busy), .result(result), .data(data)
    );

    always_ff @(posedge clk_125m) begin
        request_sync <= {request_sync[1:0], request_toggle};
        pin_meta <= {clock_scl, clock_sda};
        pin_sync <= pin_meta;
        start <= 1'b0;
        case (dispatch)
            2'd0: if (request_sync[2] != response_toggle) begin
                address <= request[14:8];
                offset <= request[7:0];
                write_register <= ALLOW_WRITE && request[24];
                write_data <= request[23:16];
                if ((!request[24] && (request[14:8] == 7'h70 || request[14:8] == 7'h71)) ||
                    (ALLOW_WRITE && request[24] && request[14:8] == 7'h71 &&
                    (request[7:0] == 8'd28 || request[7:0] == 8'd29 ||
                     request[7:0] == 8'd30 ||
                     (request[7:0] >= 8'd31 && request[7:0] <= 8'd42) ||
                     request[7:0] == 8'd110 || request[7:0] == 8'd114 ||
                     request[7:0] == 8'd118 || request[7:0] == 8'd122 ||
                     request[7:0] == 8'd230 ||
                     (ALLOW_PLL_SETUP &&
                      (request[7:0] == 8'd6 ||
                       (request[7:0] >= 8'd45 && request[7:0] <= 8'd51) ||
                       (request[7:0] >= 8'd64 && request[7:0] <= 8'd73) ||
                       (request[7:0] >= 8'd86 && request[7:0] <= 8'd106) ||
                       request[7:0] == 8'd116 || request[7:0] == 8'd241 ||
                       request[7:0] == 8'd246))))) begin
                    start <= 1'b1;
                    dispatch <= 2'd1;
                end else begin
                    response <= 16'h0600;
                    response_toggle <= request_sync[2];
                end
            end
            2'd1: dispatch <= 2'd2;
            2'd2: if (!busy) begin
                response <= {5'd0, result, data};
                response_toggle <= request_sync[2];
                dispatch <= 2'd0;
            end
            default: dispatch <= 2'd0;
        endcase
    end
endmodule
