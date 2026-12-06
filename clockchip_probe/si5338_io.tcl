# Read and write the Si5338 through the HawkEye Virtual JTAG bridge.
package require ::quartus::jtag
set ::clockchip_batch 1
source [file join [file dirname [info script]] read_probe.tcl]

proc read_si5338 {register} {
    return [read_i2c_byte 0 0x71 $register]
}

proc write_si5338 {register value mask} {
    set prior [expr {([shift_word 2 0] >> 16) & 1}]
    shift_word 3 [expr {(1 << 24) | ($value << 16) | (0x71 << 8) | $register}]
    for {set attempt 0} {$attempt < 25} {incr attempt} {
        after 5
        set result [shift_word 2 0]
        if {(($result >> 16) & 1) == $prior} {continue}
        set result [shift_word 2 0]
        if {(($result >> 8) & 255) != 0 || ([read_si5338 $register] & $mask) != ($value & $mask)} {
            error [format "I2C write or readback failed for register %d (status 0x%08X)" $register $result]
        }
        return
    }
    error "Si5338 I2C write did not complete"
}
