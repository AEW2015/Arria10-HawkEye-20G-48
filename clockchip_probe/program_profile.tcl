# Applies a documented volatile clock profile through the standalone bridge.
if {$argv ni {sfp ddr1600 ddr2400t}} {
    error "Usage: program_profile.tcl sfp|ddr1600|ddr2400t"
}
set profile [lindex $argv 0]
set ::si5338_profile_library 1
source [file join [file dirname [info script]] .. ddr4_probe setup_bank_b_clock.tcl]

proc verify_output_enable {mask} {
    set actual [expr {[read_si5338 230] & 0x1f}]
    if {$actual != $mask} {error "Si5338 output-enable readback mismatch"}
    puts [format "SI5338_PROFILE_PASS R230=0x%02X" $actual]
}

set cable [hawkeye_cable]
set devices [get_device_names -hardware_name $cable]
if {[llength $devices] != 1 || ![string match {*10AX048*} [lindex $devices 0]]} {
    error "Expected one HawkEye FPGA on $cable"
}
open_device -hardware_name $cable -device_name [lindex $devices 0]
try {
    device_lock -timeout 10000
    try {
        switch -- $profile {
            sfp {setup_sfp_clocks {verify_output_enable 0x05}}
            ddr1600 {apply_si5338_profile {} 0x07 {36 38} {verify_output_enable 0x07}}
            ddr2400t {apply_si5338_profile {87 0x02 0xff} 0x07 {36 38} {verify_output_enable 0x07}}
        }
    } finally {
        device_unlock
    }
} finally {
    close_device
}
