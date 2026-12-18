# Read a physical USERCODE, or verify the clock or native monitor.
if {!([llength $argv] == 1 && [lindex $argv 0] eq "usercode") &&
    !([llength $argv] == 3 && [lindex $argv 0] in {clock native})} {
    error "Expected usercode or clock|native USERCODE SIGNATURE"
}
lassign $argv profile expected_user expected_sig
set here [file dirname [info script]]
set projects [file join $here projects]
if {![file isdirectory $projects]} {set projects [file join $here ..]}
source [file join $projects scripts jtag_cable.tcl]
if {$profile ne "usercode"} {
    set ::clockchip_batch 1
    source [file join $projects clockchip_probe read_probe.tcl]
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
        device_ir_shift -ir_value 7 -no_captured_ir_value
        set raw [device_dr_shift -length 32 -value_in_hex]
        if {![regexp {^[0-9a-fA-F]{8}$} $raw] || [scan $raw %x user] != 1} {
            error "Invalid HawkEye USERCODE $raw"
        }
        if {$profile eq "usercode"} {
            puts [format "HAWKEYE_USERCODE %08X" $user]
            return
        }
        if {$user != $expected_user} {
            error "Unexpected HawkEye USERCODE $raw"
        }
        set signature [shift_word [expr {$profile eq "clock" ? 1 : 0}] 0]
        if {$signature != $expected_sig} {
            error [format "Unexpected HawkEye signature %08X" $signature]
        }
        puts [format "HAWKEYE_ID %08X %08X" $user $signature]
        if {$profile eq "clock"} {
            # read_i2c_byte waits for a new completion toggle and checks errors.
            for {set i 0} {$i < 2} {incr i} {
                puts [format "HAWKEYE_REG2 %d %02X" $i [read_i2c_byte 0 0x71 2]]
            }
        } else {
            for {set i 0} {$i < 30} {incr i} {
                after 100
                puts [format "HAWKEYE_LINK %d %08X" $i [shift_word 1 0]]
            }
        }
    } finally {
        device_unlock
    }
} finally {
    close_device
}
