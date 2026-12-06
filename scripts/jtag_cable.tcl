package require ::quartus::jtag

proc hawkeye_cable {} {
    set available [get_hardware_names]
    if {[info exists ::env(HAWKEYE_JTAG_CABLE)]} {
        set cable $::env(HAWKEYE_JTAG_CABLE)
        if {$cable ni $available} {
            error "HAWKEYE_JTAG_CABLE does not match a Quartus cable: $available"
        }
        return $cable
    }
    if {[llength $available] != 1} {
        error "Select one Quartus cable with HAWKEYE_JTAG_CABLE. Available: $available"
    }
    return [lindex $available 0]
}
