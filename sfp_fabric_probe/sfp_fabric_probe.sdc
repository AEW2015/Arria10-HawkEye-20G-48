create_clock -name board_125m -period 8.000 [get_ports clk_125m]
create_clock -name altera_reserved_tck -period 33.333 [get_ports altera_reserved_tck]
set gck0 [get_ports -nowarn Gck0]
if {[get_collection_size $gck0] != 0} {
    set is_si5338 [expr {[get_collection_size [get_ports -nowarn clock_scl]] != 0}]
    if {$is_si5338} {
        create_clock -name sfp_gck0 -period 6.400 $gck0
        # TimeQuest does not propagate the port clock through the ATX FREF tap.
        set ref_tap [get_nodes -nowarn {*_fpll_lc_fref}]
        if {[get_collection_size $ref_tap] == 1} {
            create_generated_clock -name sfp_gck0_fabric -source $gck0 -divide_by 1 $ref_tap
        }
    } else {
        create_clock -name sfp_gck0 -period 1.551515 $gck0
    }
}
derive_pll_clocks

set timing_groups [list -group [get_clocks -include_generated_clocks board_125m] -group [get_clocks altera_reserved_tck]]
if {[get_collection_size $gck0] != 0} {
    lappend timing_groups -group [get_clocks -include_generated_clocks sfp_gck0]
}
set_clock_groups -asynchronous {*}$timing_groups

set tx_enable_capture [get_registers {*|tx_enable_meta}]
if {[get_collection_size $tx_enable_capture] != 2} {
    post_message -type critical_warning "Expected two first-stage TX enable synchronizer registers"
}
set_false_path -from [get_clocks board_125m] -to $tx_enable_capture

if {[get_collection_size $gck0] == 0 || $is_si5338} {
    # Block lock is driven by the recovered RX PCS clock.
    set rx_lock_capture [get_registers {*|rx_block_lock_meta}]
    if {[get_collection_size $rx_lock_capture] != 2} {
        post_message -type critical_warning "Expected two first-stage RX block-lock synchronizer registers"
    }
    set_false_path -to $rx_lock_capture
}
foreach port {altera_reserved_tdi altera_reserved_tms} {
    set_input_delay -clock altera_reserved_tck -clock_fall -add_delay -max 0.550 [get_ports $port]
    set_input_delay -clock altera_reserved_tck -clock_fall -add_delay -min -0.550 [get_ports $port]
}
set_output_delay -clock altera_reserved_tck -clock_fall -add_delay -max 0.550 [get_ports altera_reserved_tdo]
set_output_delay -clock altera_reserved_tck -clock_fall -add_delay -min -0.550 [get_ports altera_reserved_tdo]

set control_inputs [get_ports {sfp_mod_abs_b sfp_mod_abs_c sfp_rx_los_b sfp_rx_los_c sfp_tx_fault_b sfp_tx_fault_c}]
set_false_path -from $control_inputs
set control_outputs [get_ports {sfp_tx_disable_b sfp_tx_disable_c}]
create_clock -name sfp_static_outputs -period 100.000
set_clock_latency -source 0 [get_clocks sfp_static_outputs]
set_output_delay -clock sfp_static_outputs -max 0 $control_outputs
set_output_delay -clock sfp_static_outputs -min 0 $control_outputs
set_false_path -to $control_outputs

set clock_i2c [get_ports -nowarn {clock_scl clock_sda}]
if {[get_collection_size $clock_i2c] != 0} {
    set_false_path -from $clock_i2c
    set_false_path -to $clock_i2c
}
