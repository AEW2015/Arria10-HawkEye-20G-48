module sfp_fabric_probe (
    input  wire clk_125m,
    input  wire sfp_rd_b, sfp_rd_c,
    output wire sfp_td_b, sfp_td_c,
    input  wire sfp_mod_abs_b, sfp_mod_abs_c,
    input  wire sfp_rx_los_b, sfp_rx_los_c,
    input  wire sfp_tx_fault_b, sfp_tx_fault_c,
    output wire sfp_tx_disable_b, sfp_tx_disable_c
`ifdef HAWKEYE_GCK0_156
    , input wire Gck0
    , inout wire clock_scl, clock_sda
`elsif HAWKEYE_GCK0_644
    , input wire Gck0
`endif
);
    logic [15:0] reset_delay = '0;
    always_ff @(posedge clk_125m)
        if (!(&reset_delay)) reset_delay <= reset_delay + 1'b1;
    wire source_reset = !(&reset_delay);
    wire transceiver_ref;
`ifdef HAWKEYE_GCK0_156
    wire gck0_fabric;
    logic [7:0] reference_divider = '0;
    always_ff @(posedge gck0_fabric) reference_divider <= reference_divider + 1'b1;

    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] ref_sync = '0;
    logic previous_ref = 1'b0;
    logic [23:0] ref_window = '0, reference_edges = '0, reference_count = '0;
    always_ff @(posedge clk_125m) begin
        ref_sync <= {ref_sync[0], reference_divider[7]};
        previous_ref <= ref_sync[1];
        if (ref_window == 24'd12499999) begin
            ref_window <= '0;
            reference_count <= reference_edges;
            reference_edges <= '0;
        end else begin
            ref_window <= ref_window + 1'b1;
            if (ref_sync[1] && !previous_ref) reference_edges <= reference_edges + 1'b1;
        end
    end
    wire reference_ready = reference_count >= 24'd60425 && reference_count <= 24'd61648;
    // Keep the reference buffer running while the channel reset controller waits.
    wire reset = source_reset || !reference_ready;
    wire pll_powerdown = source_reset;
    wire phy_core_clk = gck0_fabric;
    assign transceiver_ref = Gck0;

    clockchip_probe #(.ALLOW_WRITE(1'b1), .ALLOW_PLL_SETUP(1'b1), .JTAG_INDEX(5)) clock_setup (
        .clk_125m(clk_125m), .clock_scl(clock_scl), .clock_sda(clock_sda)
    );
`elsif HAWKEYE_GCK0_644
    wire reset = source_reset;
    assign transceiver_ref = Gck0;
    wire reference_ready = !source_reset;
`else
    wire ref_156m25_raw, source_locked;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] source_lock_sync = '0;
    always_ff @(posedge clk_125m) source_lock_sync <= {source_lock_sync[0], source_locked};
    wire reset = source_reset || !source_lock_sync[1];
    board_ref_iopll ref_pll (
        .refclk(clk_125m), .rst(source_reset), .outclk_0(ref_156m25_raw), .locked(source_locked)
    );

    altclkctrl #(
        .clock_type("Global Clock"),
        .ena_register_mode("none"),
        .intended_device_family("Arria 10")
    ) sfp_ref_global (
        .inclk({3'b000, ref_156m25_raw}), .clkselect(2'b00), .ena(1'b1), .outclk(transceiver_ref)
    );
    wire reference_ready = source_lock_sync[1];
`endif
`ifndef HAWKEYE_GCK0_156
    wire pll_powerdown = reset;
    wire phy_core_clk = transceiver_ref;
`endif
    wire [15:0] status_b, status_c;
    wire [79:0] first_error_b, first_error_c;
    wire serial_clk, pll_locked, pll_busy;
    loopback_atx tx_pll (
        .pll_powerdown(pll_powerdown), .pll_refclk0(transceiver_ref), .tx_serial_clk(serial_clk),
        .pll_locked(pll_locked), .pll_cal_busy(pll_busy)
`ifdef HAWKEYE_GCK0_156
        , .fref(gck0_fabric), .clklow()
`endif
    );

    sfp_probe_lane #(.PORT(1'b0)) port_b (
        .mgmt_clk(clk_125m), .ref_clk(transceiver_ref), .core_clk(phy_core_clk), .reset(reset),
        .serial_clk(serial_clk), .pll_locked(pll_locked), .pll_busy(pll_busy),
        .rx(sfp_rd_b), .tx(sfp_td_b), .module_absent(sfp_mod_abs_b),
        .rx_los(sfp_rx_los_b), .tx_fault(sfp_tx_fault_b),
        .tx_disable(sfp_tx_disable_b), .status(status_b), .first_error(first_error_b)
    );
    sfp_probe_lane #(.PORT(1'b1)) port_c (
        .mgmt_clk(clk_125m), .ref_clk(transceiver_ref), .core_clk(phy_core_clk), .reset(reset),
        .serial_clk(serial_clk), .pll_locked(pll_locked), .pll_busy(pll_busy),
        .rx(sfp_rd_c), .tx(sfp_td_c), .module_absent(sfp_mod_abs_c),
        .rx_los(sfp_rx_los_c), .tx_fault(sfp_tx_fault_c),
        .tx_disable(sfp_tx_disable_c), .status(status_c), .first_error(first_error_c)
    );

    wire tck, tdi, capture_dr, shift_dr;
    wire [1:0] ir;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [31:0] status_meta = '0, status_sync = '0;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [159:0] error_meta = '0, error_sync = '0;
    logic [79:0] response = '0;
`ifdef HAWKEYE_GCK0_156
    logic [23:0] count_meta = '0, count_sync = '0;
    always_ff @(posedge tck) begin
        count_meta <= reference_count;
        count_sync <= count_meta;
    end
    wire [79:0] identification = {24'b0, count_sync, 32'h48455334};
`else
    wire [79:0] identification = {48'b0, 32'h48455333};
`endif
    always_ff @(posedge tck) begin
        status_meta <= {reference_ready, status_c[14:0], reference_ready, status_b[14:0]};
        status_sync <= status_meta;
        error_meta <= {first_error_c, first_error_b};
        error_sync <= error_meta;
        if (capture_dr) begin
            case (ir)
                2'd0: response <= identification;
                2'd1: response <= {48'b0, status_sync};
                2'd2: response <= error_sync[79:0];
                2'd3: response <= error_sync[159:80];
            endcase
        end else if (shift_dr)
            response <= {tdi, response[79:1]};
    end
    sld_virtual_jtag #(.sld_auto_instance_index("NO"), .sld_instance_index(0), .sld_ir_width(2)) jtag (
        .tck(tck), .tdi(tdi), .tdo(response[0]), .ir_in(ir), .ir_out(2'b00),
        .virtual_state_cdr(capture_dr), .virtual_state_sdr(shift_dr)
    );
endmodule

module sfp_probe_lane #(parameter bit PORT = 1'b0) (
    input wire mgmt_clk, ref_clk, core_clk, reset, rx, module_absent, rx_los, tx_fault,
    input wire serial_clk, pll_locked, pll_busy,
    output wire tx, tx_disable,
    output wire [15:0] status,
    output wire [79:0] first_error
);
    localparam logic [63:0] IDLE_WORD = 64'h0707070707070707;
    wire tx_analogreset, tx_digitalreset, rx_analogreset, rx_digitalreset;
    wire tx_ready, rx_ready, tx_busy, rx_busy, rx_locked_to_ref, rx_locked_to_data;
    wire tx_clk, rx_clk, rx_valid, rx_block_lock, rx_high_ber;
    wire tx_pcs_clk, rx_pcs_clk;
`ifdef HAWKEYE_GCK0_644
    assign tx_clk = tx_pcs_clk;
    assign rx_clk = rx_pcs_clk;
`else
    // The regular 10GBASE-R preset uses the hard XGMII FIFOs at 156.25 MHz.
    assign tx_clk = core_clk;
    assign rx_clk = core_clk;
`endif
    wire [63:0] rx_data;
    wire [7:0] rx_ctrl;
    logic [63:0] rx_data_sample;
    logic [7:0] rx_ctrl_sample;
    logic rx_valid_sample = 1'b0;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic rx_block_lock_meta = 1'b0, rx_block_lock_sample = 1'b0;
    logic idle_received = 1'b0;
    wire [63:0] tx_data;
    wire [7:0] tx_ctrl;
    wire frames_ok, frame_error;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic tx_enable_meta = 1'b0, tx_enable_sync = 1'b0;
    always_ff @(posedge tx_clk) begin
        tx_enable_meta <= !tx_disable;
        tx_enable_sync <= tx_enable_meta;
    end

    always_ff @(posedge rx_clk) begin
        rx_data_sample <= rx_data;
        rx_ctrl_sample <= rx_ctrl;
        rx_valid_sample <= rx_valid;
        rx_block_lock_meta <= rx_block_lock;
        rx_block_lock_sample <= rx_block_lock_meta;
    end

    sfp_frame_test #(.PORT(PORT)) frames (
        .tx_clk(tx_clk), .tx_enable(tx_enable_sync), .tx_data(tx_data), .tx_ctrl(tx_ctrl),
        .rx_clk(rx_clk), .rx_valid(rx_valid_sample), .rx_link(rx_block_lock_sample),
        .rx_data(rx_data_sample), .rx_ctrl(rx_ctrl_sample), .frames_ok(frames_ok),
        .frame_error(frame_error), .first_error(first_error)
    );

    assign tx_disable = reset || module_absent || !tx_ready;
    assign status = {1'b0, frame_error, frames_ok, idle_received, rx_valid, rx_high_ber, rx_block_lock,
                     rx_locked_to_data, rx_locked_to_ref, rx_ready, tx_ready, pll_locked,
                     tx_disable, tx_fault, rx_los, module_absent};

    always_ff @(posedge rx_clk)
        if (!rx_block_lock_sample)
            idle_received <= 1'b0;
        else if (rx_valid_sample && rx_data_sample == IDLE_WORD && rx_ctrl_sample == 8'hff)
            idle_received <= 1'b1;

    loopback_reset reset_control (
        .clock(mgmt_clk), .reset(reset), .pll_powerdown(),
        .tx_analogreset(tx_analogreset), .tx_digitalreset(tx_digitalreset),
        .tx_ready(tx_ready), .pll_locked(pll_locked), .pll_select(1'b0),
        .tx_cal_busy(tx_busy || pll_busy), .rx_analogreset(rx_analogreset),
        .rx_digitalreset(rx_digitalreset), .rx_ready(rx_ready),
        .rx_is_lockedtodata(rx_locked_to_data), .rx_cal_busy(rx_busy)
    );
    loopback_phy phy (
        .tx_analogreset(tx_analogreset), .tx_digitalreset(tx_digitalreset),
        .rx_analogreset(rx_analogreset), .rx_digitalreset(rx_digitalreset),
        .tx_cal_busy(tx_busy), .rx_cal_busy(rx_busy), .tx_serial_clk0(serial_clk),
        .rx_cdr_refclk0(ref_clk), .tx_serial_data(tx), .rx_serial_data(rx),
        .rx_is_lockedtoref(rx_locked_to_ref), .rx_is_lockedtodata(rx_locked_to_data),
        .tx_coreclkin(tx_clk), .rx_coreclkin(rx_clk), .tx_clkout(tx_pcs_clk), .rx_clkout(rx_pcs_clk),
        .tx_parallel_data(tx_data), .tx_control(tx_ctrl), .tx_err_ins(1'b0),
        .unused_tx_parallel_data('0), .unused_tx_control('0), .tx_enh_data_valid(1'b1),
        .rx_parallel_data(rx_data), .rx_control(rx_ctrl), .rx_enh_data_valid(rx_valid),
        .rx_enh_highber(rx_high_ber), .rx_enh_blk_lock(rx_block_lock),
        .reconfig_clk(mgmt_clk), .reconfig_reset(reset), .reconfig_read(1'b0),
        .reconfig_write(1'b0), .reconfig_address('0), .reconfig_writedata('0)
    );
endmodule
