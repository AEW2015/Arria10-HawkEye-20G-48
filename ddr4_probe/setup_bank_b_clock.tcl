source [file join [file dirname [info script]] .. scripts jtag_cable.tcl]
# Volatile CLK3 profile for the HawkEye 5B23 SO-DIMM reference.
source [file join [file dirname [info script]] .. clockchip_probe si5338_io.tcl]
set ::hawkeye_traffic_library 1
source [file join [file dirname [info script]] read_traffic_test.tcl]

proc merge_write {reg value mask} {
    set merged [expr {([read_si5338 $reg] & ~$mask) | ($value & $mask)}]
    write_si5338 $reg $merged $mask
}

proc setup_bank_b_clock {index {frequency 200000000}} {
    if {[traffic_word 0 $index] != 0x48454d42} {error "Expected the Bank B test image"}
    set profile {}
    if {$frequency == 300000000} {
        # For a 2.4 GHz VCO, divide by 8: P1=0x0200, P2=0, P3=1.
        set profile {87 0x02 0xff}
    }
    set output_disable [expr {0x05 | ([read_si5338 230] & 2)}]
    if {([read_si5338 37] & 7) == 0} {set output_disable 0x07}
    apply_si5338_profile $profile $output_disable {36 38} [list verify_bank_b_reference $index $frequency]
}

proc check_si5338 {} {
    if {[shift_word 1 0] != 0x48454350 || [read_si5338 255] != 0 ||
        [read_si5338 2] != 0x26 || ([read_si5338 3] >> 3) != 1} {
        error "Expected the Si5338A on page zero and the writable FPGA bridge"
    }
}

proc si5338_profile {extra_settings} {
    # Reference at IN3 is 25 MHz. A feedback divide of 96 gives a 2.4 GHz
    # VCO. MS3 divides by 12, followed by a divide-by-one output stage.
    set profile {
        6   0x00 0xe2
        28  0x08 0xdc
        29  0x08 0xff
        34  0xc0 0xff
        35  0x80 0xc0
        39  0x07 0x1f
        42  0x27 0x3f
        48  0x2f 0xff
        49  0x10 0xff
        50  0xc5 0xff
        51  0x07 0xff
        86  0x00 0xff   87  0x04 0xff   88  0x00 0xff   89  0x00 0xff
        90  0x00 0xff   91  0x00 0xff   92  0x01 0xff   93  0x00 0xff
        94  0x00 0xff   95  0x00 0x3f
        97  0x00 0xff   98  0x2e 0xff   99  0x00 0xff  100  0x00 0xff
        101 0x00 0xff  102  0x00 0xff  103  0x01 0xff  104  0x00 0xff
        105 0x00 0xff  106  0x80 0xbf
        116 0x80 0x80
        122 0x00 0xc0
    }
    return [concat $profile $extra_settings]
}

proc si5338_masks {profile} {
    set masks {}
    foreach {reg value mask} [concat $profile {45 0 0xff 46 0 0xff 47 0 0xff 241 0 0xff 230 0 0x1f}] {
        if {[dict exists $masks $reg]} {set mask [expr {$mask | [dict get $masks $reg]}]}
        dict set masks $reg $mask
    }
    return $masks
}

proc restore_si5338_profile {saved} {
    check_si5338
    merge_write 230 0x1f 0x1f
    dict for {reg setting} $saved {
        if {$reg ni {230 241}} {
            lassign $setting old mask
            merge_write $reg $old $mask
        }
    }
    write_si5338 246 0x02 0x02
    after 30
    foreach reg {241 230} {
        lassign [dict get $saved $reg] old mask
        merge_write $reg $old $mask
    }
    # Verify again after the reset and re-enable sequence.
    dict for {reg setting} $saved {
        lassign $setting old mask
        if {([read_si5338 $reg] & $mask) != ($old & $mask)} {
            error "Si5338 restore mismatch at R$reg"
        }
    }
    puts "SI5338_ORIGINAL_PROFILE_RESTORED"
}

proc apply_si5338_profile {extra_settings output_disable parked_drivers verify} {
    check_si5338
    set profile [si5338_profile $extra_settings]
    set saved {}
    dict for {reg mask} [si5338_masks $profile] {
        dict set saved $reg [list [read_si5338 $reg] $mask]
    }
    foreach reg $parked_drivers {
        if {([read_si5338 $reg] & 7) != 0} {
            error "Another Si5338 output driver is already configured (R$reg)"
        }
    }
    if {[info exists ::si5338_snapshot]} {
        # Publish a complete private snapshot before the first volatile write.
        set fd [open "$::si5338_snapshot.tmp" {WRONLY CREAT EXCL} 0600]
        try {puts $fd $saved} finally {close $fd}
        file rename "$::si5338_snapshot.tmp" $::si5338_snapshot
    }
    puts "SI5338_PROFILE_SAVED $saved"
    flush stdout
    try {
        merge_write 230 0x1f 0x1f
        write_si5338 241 0xe5 0x80
        foreach {reg value mask} $profile {
            merge_write $reg $value $mask
        }
        after 50
        if {([read_si5338 218] & 4) != 0} {error "Si5338 did not detect IN3"}
        write_si5338 246 0x02 0x02
        after 30
        write_si5338 241 0x65 0x80
        for {set check 0} {$check < 30} {incr check} {
            set live [read_si5338 218]
            if {($live & 0x15) == 0} {break}
            after 25
        }
        puts [format "SI5338_PLL_LOCK R218=0x%02X" $live]
        if {($live & 0x15) != 0} {error "Si5338 PLL failed to lock to IN3"}
        write_si5338 45 [read_si5338 235] 0xff
        write_si5338 46 [read_si5338 236] 0xff
        write_si5338 47 [expr {0x14 | ([read_si5338 237] & 3)}] 0xff
        merge_write 49 0x80 0x80
        merge_write 230 $output_disable 0x1f
        after 350
        {*}$verify
    } on error {reason options} {
        restore_si5338_profile $saved
        return -options $options $reason
    }
}

proc sfp_clock_settings {} {
    # MS1 divides the 2.4 GHz VCO by 15 + 9/25. P1=0x5ae, P2=2, P3=25.
    # Use the HCSL setting that reached W24 during the board's routing sweep.
    return {
        32 0xc0 0xff
        35 0x08 0x0c
        37 0x07 0x1f
        40 0xe0 0xe0
        41 0x00 0x03
        64 0xae 0xff  65 0x05 0xff  66 0x08 0xff
        67 0x00 0xff  68 0x00 0xff  69 0x00 0xff
        70 0x19 0xff  71 0x00 0xff  72 0x00 0xff  73 0x00 0x3f
        114 0x00 0xc0
    }
}

proc setup_sfp_clocks {verify} {
    apply_si5338_profile [sfp_clock_settings] 0x05 {36 38} $verify
}

proc verify_bank_b_reference {index expected_hz} {
    set frequency [expr {[traffic_word 2 $index] * 2560}]
    puts "SI5338_BANK_B_REFERENCE pin=L3 frequency_hz=$frequency expected_hz=$expected_hz"
    if {abs($frequency - $expected_hz) * 100 > $expected_hz} {
        error "L3 is outside the expected reference range"
    }
}

if {[info exists ::si5338_profile_library]} {return}

if {$argv ni {{} dual 2400 dual-2400 dual-stress dual-2400-stress}} {
    error "Usage: setup_bank_b_clock.tcl ?dual|2400|dual-2400|dual-stress|dual-2400-stress?"
}
set stress [expr {$argv in {dual-stress dual-2400-stress}}]
set dual [expr {$stress || $argv in {dual dual-2400}}]
set frequency [expr {$argv in {2400 dual-2400 dual-2400-stress} ? 300000000 : 200000000}]
set index [expr {$dual ? 8 : 7}]
set cable [hawkeye_cable]
set devices [get_device_names -hardware_name $cable]
if {[llength $devices] != 1 || ![string match {*10AX048*} [lindex $devices 0]]} {
    error "Expected one HawkEye FPGA on $cable"
}
open_device -hardware_name $cable -device_name [lindex $devices 0]
try {
    device_lock -timeout 10000
    try {
        setup_bank_b_clock $index $frequency
    } finally {
        device_unlock
    }
} finally {
    close_device
}
if {$stress} {return}
if {$dual} {run_traffic_test A}
run_traffic_test B $index
