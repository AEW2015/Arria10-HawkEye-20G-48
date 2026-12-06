source [file join [file dirname [info script]] .. scripts jtag_cable.tcl]
# Retain CLK3 at 200 MHz and enable CLK1 at 156.25 MHz.
if {$argv ni {{} clock-only}} {error "Usage: setup_gck0_clock.tcl ?clock-only?"}
set ::clockchip_jtag_index 5
set ::si5338_profile_library 1
set ::sfp_status_library 1
set root [file dirname [info script]]
source [file join $root .. ddr4_probe setup_bank_b_clock.tcl]
source [file join $root read_status.tcl]

set cable [hawkeye_cable]
set devices [get_device_names -hardware_name $cable]
if {[llength $devices] != 1 || ![string match {*10AX048*} [lindex $devices 0]]} {
    error "Expected one HawkEye FPGA on $cable"
}
open_device -hardware_name $cable -device_name [lindex $devices 0]
try {
    device_lock -timeout 10000
    try {
        if {[read_word 0] != 0x48455334} {error "Expected the Gck0 SFP+ test image"}
        setup_sfp_clocks verify_gck0_reference
    } finally {
        device_unlock
    }
} finally {
    close_device
}
if {$argv eq {}} {run_sfp_test}
