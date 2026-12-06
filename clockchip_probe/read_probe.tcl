# Read-only Si5338 identification/status probe on the candidate HawkEye clock bus.
package require ::quartus::jtag

if {![info exists ::clockchip_jtag_index]} {set ::clockchip_jtag_index 0}

proc shift_word {instruction value} {
    device_virtual_ir_shift -instance_index $::clockchip_jtag_index -ir_value $instruction         -no_captured_ir_value
    set captured [device_virtual_dr_shift -instance_index $::clockchip_jtag_index -length 32         -value_in_hex -dr_value [format %08x $value]]
    if {[scan $captured %x word] != 1} {
        error "invalid JTAG response '$captured'"
    }
    return $word
}

proc read_i2c_byte {bus address offset} {
    set prior [expr {([shift_word 2 0] >> 16) & 1}]
    set command [expr {($bus << 15) | ($address << 8) | $offset}]
    shift_word 3 $command

    for {set attempt 0} {$attempt < 25} {incr attempt} {
        after 5
        set result [shift_word 2 0]
        if {(($result >> 16) & 1) == $prior} {
            continue
        }
        set result [shift_word 2 0]
        set error_code [expr {($result >> 8) & 255}]
        if {$error_code != 0} {
            set reason [lindex {ok {bus not idle} {address-write NACK} {offset NACK}                 {address-read NACK} {clock or bus timeout} {unsupported bus/address}} $error_code]
            error [format "I2C bus %d address 0x%02X offset 0x%02X failed (%d %s)"                 $bus $address $offset $error_code $reason]
        }
        return [expr {$result & 255}]
    }
    error "I2C request did not complete or FPGA clock is stopped"
}

proc probe {arguments} {
    if {[llength $arguments] != 6} {
        error "usage: quartus_stp -t read_probe.tcl CABLE DEVICE_SUBSTRING BUS ADDRESS OFFSET COUNT"
    }
    lassign $arguments cable device_filter bus_name address offset count
    set bus_map {clock 0}
    if {![dict exists $bus_map $bus_name]} {
        error "bus must be clock"
    }
    foreach text [list $address $offset $count] {
        if {![string is integer -strict $text]} {
            error "ADDRESS, OFFSET, and COUNT must be integers"
        }
    }
    if {$address < 0 || $address > 127 || $offset < 0 || $count < 1 || $offset + $count > 256} {
        error "invalid 7-bit address or byte range"
    }
    set matching {}
    foreach device [get_device_names -hardware_name $cable] {
        if {[string first $device_filter $device] != -1} {
            lappend matching $device
        }
    }
    if {[llength $matching] != 1} {
        error "expected exactly one device matching '$device_filter' on '$cable'"
    }
    set values {}
    open_device -hardware_name $cable -device_name [lindex $matching 0]
    try {
        device_lock -timeout 10000
        try {
            set id [shift_word 1 0]
            if {$id != 0x48454347 && $id != 0x48454350} {
                error [format "unexpected JTAG probe build ID 0x%08X" $id]
            }
            set bus [dict get $bus_map $bus_name]
            for {set i 0} {$i < $count} {incr i} {
                set byte_offset [expr {$offset + $i}]
                set data [read_i2c_byte $bus $address $byte_offset]
                lappend values $data
                puts [format "%s 0x%02X 0x%02X 0x%02X" $bus_name $address $byte_offset $data]
            }
        } finally {
            device_unlock
        }
    } finally {
        close_device
    }
    puts "I2C_PROBE_RESULT: PASS"
    return $values
}

if {![info exists ::clockchip_batch]} {probe $argv}
