source [file join [file dirname [info script]] .. scripts jtag_cable.tcl]
package require ::quartus::jtag

proc read_register {instruction width} {
    device_virtual_ir_shift -instance_index 0 -ir_value $instruction -no_captured_ir_value
    return [device_virtual_dr_shift -instance_index 0 -length $width -value_in_hex]
}

proc read_word {instruction} {
    set word [read_register $instruction 32]
    if {[scan $word %x value] != 1} {error "Invalid probe response $word"}
    return $value
}

proc verify_gck0_reference {} {
    set data [expr "0x[read_register 0 80]"]
    set frequency [expr {(($data >> 32) & 0xffffff) * 2560}]
    puts "SFP_GCK0_REFERENCE pin=W24 frequency_hz=$frequency"
    if {$frequency < 154687500 || $frequency > 157812500} {
        error "W24 is outside the expected 156.25 MHz range"
    }
}

proc run_sfp_test {} {
    set cable [hawkeye_cable]
    set devices [get_device_names -hardware_name $cable]
    if {[llength $devices] != 1 || ![string match {*10AX048*} [lindex $devices 0]]} {
        error "HawkEye device not found on $cable"
    }
    open_device -hardware_name $cable -device_name [lindex $devices 0]
    try {
        device_lock -timeout 10000
        try {
            set build [read_word 0]
            if {$build != 0x48455332 && $build != 0x48455333 && $build != 0x48455334} {
                error "Unexpected SFP probe build ID"
            }
            if {$build == 0x48455334} {verify_gck0_reference}
            set mask 0xb370
            set good 0
            for {set sample 0} {$sample < 50} {incr sample} {
                set status [read_word 1]
                set b [expr {$status & 0xffff}]
                set c [expr {($status >> 16) & 0xffff}]
                puts [format "SFP_STATUS %02d J17=0x%04X J18=0x%04X" $sample $b $c]
                if {($b & $mask) == $mask && ($c & $mask) == $mask && ($status & 0x440f440f) == 0} {
                    incr good
                }
                after 100
            }
            if {$build == 0x48455333 || $build == 0x48455334} {
                puts "SFP_FIRST_ERROR J17=[read_register 2 80] J18=[read_register 3 80]"
            }
            puts "SIMULTANEOUS_LINK_GOOD_SAMPLES $good/50"
            if {$good != 50} {error "Both SFP+ paths did not sustain checked Ethernet frames for the full sample window"}
        } finally {
            device_unlock
        }
    } finally {
        close_device
    }
}

if {![info exists ::sfp_status_library]} {run_sfp_test}
