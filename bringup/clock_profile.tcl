# Called by ddr_test.py under the cable lock. Only the test image is in SRAM.
if {[llength $argv] != 3 || [lindex $argv 0] ni {apply restore} ||
    [lindex $argv 1] ni {ddr1600 ddr2400t sfp}} {
    error "Expected apply|restore ddr1600|ddr2400t|sfp SNAPSHOT"
}
lassign $argv action profile snapshot
set here [file dirname [info script]]
set projects [file join $here projects]
if {![file isdirectory $projects]} {set projects [file join $here ..]}
set ::clockchip_jtag_index [expr {$profile eq "sfp" ? 5 : 0}]
set ::si5338_profile_library 1
source [file join $projects ddr4_probe setup_bank_b_clock.tcl]
if {$profile eq "sfp"} {
    set ::sfp_status_library 1
    source [file join $projects sfp_fabric_probe read_status.tcl]
}

proc read_snapshot {path profile} {
    set fd [open $path r]
    try {set saved [read $fd]} finally {close $fd}
    # Treat the snapshot as data only. Register addresses and masks must
    # match the original profile, including the combined masks for R35/R87.
    set extra {}
    if {$profile eq "sfp"} {set extra [sfp_clock_settings]}
    set masks [si5338_masks [si5338_profile $extra]]
    if {[dict keys $saved] ne [dict keys $masks] ||
        [llength $saved] != 2 * [dict size $masks]} {
        error "Unexpected Si5338 snapshot registers"
    }
    dict for {reg expected} $masks {
        set setting [dict get $saved $reg]
        lassign $setting old mask
        if {[llength $setting] != 2 || ![string is integer -strict $old] ||
            $old < 0 || $old > 255 || ![string is integer -strict $mask] || $mask != $expected} {
            error "Invalid Si5338 snapshot at R$reg"
        }
    }
    return $saved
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
        if {$profile eq "sfp"} {
            if {[read_word 0] != 0x48455334} {error "Expected the Gck0 SFP+ image"}
        } else {
            foreach {index signature} {7 0x48454d41 8 0x48454d42} {
                if {[traffic_word 0 $index] != $signature || [traffic_word 6 $index] != 0x53545253} {
                    error "Expected the dual-bank full-span DDR4 stress image"
                }
            }
        }
        if {$action eq "restore"} {
            restore_si5338_profile [read_snapshot $snapshot $profile]
        } else {
            set ::si5338_snapshot $snapshot
            if {$profile eq "sfp"} {
                setup_sfp_clocks verify_gck0_reference
            } else {
                set hz [expr {$profile eq "ddr1600" ? 200000000 : 300000000}]
                # Bank A's independent reference identifies the fitted rate.
                if {abs([traffic_word 2 7] * 2560 - $hz) * 100 > $hz} {
                    error "Bank A reference does not match $profile"
                }
                setup_bank_b_clock 8 $hz
            }
            puts "SI5338_PROFILE_APPLIED $profile"
        }
    } finally {
        device_unlock
    }
} finally {
    close_device
}
