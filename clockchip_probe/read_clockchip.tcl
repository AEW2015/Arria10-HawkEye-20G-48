source [file join [file dirname [info script]] .. scripts jtag_cable.tcl]
set ::clockchip_batch 1
source [file join [file dirname [info script]] read_probe.tcl]
set cable [hawkeye_cable]
set found 0
foreach address {0x71 0x70} {
    if {[catch {probe [list $cable 10AX048 clock $address 0 8]} registers]} {
        puts "CLOCK_ID_READ $address $registers"
        continue
    }
    set id [lindex $registers 2]
    if {($id & 0x3f) != 0x26} {
        error [format "Unexpected ID 0x%02X at address %s" $id $address]
    }
    foreach offset {218 230} {
        probe [list $cable 10AX048 clock $address $offset 1]
    }
    set found 1
    break
}
if {!$found} {error "Neither documented Si5338 address responded on H20/H21"}
puts "CLOCKCHIP_RESULT: PASS"
