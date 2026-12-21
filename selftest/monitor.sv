// Read-only diagnostics. All test engines run without any JTAG commands.
// The sole SLD client has a four bit instruction and 32 bit data register.
module hawkeye_monitor (
    input wire ready, failed,
    input wire [7:0] stage, reg2, error,
    input wire [7:0] a_status, b_status,
    input wire [16:0] a_rate, b_rate, a_progress, b_progress,
    input wire [31:0] a_address, b_address, a_words, b_words,
    input wire [14:0] pcie
);
    wire tck, tdi, capture_dr, shift_dr;
    wire [3:0] instruction;
    logic [31:0] response = '0;

    // Status and failure fields are sticky through the end of a run. Progress
    // crosses in Gray code. Read the terminal values twice for a stable sample.
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [14:0] pcie_meta = '0, pcie_sync = '0;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [15:0] meta [1:15], stable [1:15];
    wire [15:0] view_word [1:15];
    assign view_word[1] = {a_progress[16], b_progress[16], a_rate[16], b_rate[16],
                           2'b0, failed, ready, reg2};
    assign view_word[2] = {a_status, b_status};
    assign view_word[3] = a_progress[15:0];
    assign view_word[4] = b_progress[15:0];
    assign view_word[5] = 16'b0;
    assign view_word[6] = a_rate[15:0];
    assign view_word[7] = b_rate[15:0];
    assign view_word[8] = {stage, error};
    assign view_word[9] = a_address[15:0];
    assign view_word[10] = a_address[31:16];
    assign view_word[11] = b_address[15:0];
    assign view_word[12] = b_address[31:16];
    assign view_word[13] = a_words[15:0];
    assign view_word[14] = b_words[15:0];
    assign view_word[15] = b_words[31:16];

    // Force a nonzero high nibble on each byte. USB-Blaster SVF mismatch
    // diagnostics on older openFPGALoader builds omit leading zeroes.
    function automatic logic [31:0] framed(input logic [15:0] data);
        return {4'hA,data[15:12],4'hA,data[11:8],4'hA,data[7:4],4'hA,data[3:0]};
    endfunction
    always_ff @(posedge tck) begin
        pcie_meta <= pcie;
        pcie_sync <= pcie_meta;
        for (int i=1; i<=15; i++) begin
            meta[i] <= view_word[i];
            stable[i] <= meta[i];
        end
        if (capture_dr) begin
            case (instruction)
                4'd0: response <= 32'h48454231; // HEB1
                4'd5: response <= framed({1'b0,pcie_sync});
                default: response <= framed(stable[instruction]);
            endcase
        end else if (shift_dr)
            response <= {tdi,response[31:1]};
    end
    sld_virtual_jtag #(.sld_auto_instance_index("NO"), .sld_instance_index(0), .sld_ir_width(4)) monitor (
        .tck(tck), .tdi(tdi), .tdo(response[0]), .ir_in(instruction), .ir_out(4'b0),
        .virtual_state_cdr(capture_dr), .virtual_state_sdr(shift_dr)
    );
endmodule
