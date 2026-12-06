if {$argv ni {{} vendor native}} {
    error "Usage: quartus_stp -t pcie_probe/read_link.tcl ?vendor|native?"
}
# Both wrappers return the same monitor ID. Select the layout of the loaded SOF.
set native [expr {$argv eq "native"}]
if {$native} {
    set widths {1 1 2 2 4 4 8 8}
    set gen3_level 1
} else {
    # The vendor devkit encodes lane count and Gen3 on active-low LEDs.
    set widths {14 1 12 2 8 4 0 8}
    set gen3_level 0
}
source [file join [file dirname [info script]] .. scripts jtag_cable.tcl]
package require ::quartus::jtag
proc read_word {instruction} {
    device_virtual_ir_shift -instance_index 0 -ir_value $instruction -no_captured_ir_value
    set word [device_virtual_dr_shift -instance_index 0 -length 32 -value_in_hex]
    if {[scan $word %x value] != 1} {error "Invalid JTAG response $word"}
    return $value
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
        if {[read_word 0] != 0x48455043} {error "Unexpected PCIe image"}
        set l0_samples 0
        for {set i 0} {$i < 30} {incr i} {
            set data [read_word 1]
            set ltssm [expr {$data & 31}]
            set in_l0 [expr {$ltssm == 0x0f}]
            set gen3 [expr {$in_l0 && (($data >> 12) & 1) == $gen3_level}]
            set lane_code [expr {($data >> 5) & 15}]
            set width [expr {$in_l0 && [dict exists $widths $lane_code] ? [dict get $widths $lane_code] : 0}]
            if {$native} {
                set status [format "dlup=%d out_of_reset=%d" [expr {($data >> 13) & 1}] [expr {($data >> 11) & 1}]]
            } else {
                set status [format "alive=%d" [expr {($data >> 11) & 1}]]
            }
            puts [format "PCIE sample=%02d PERST_N=%d L0=%d GEN3=%d %s pipe_rate=%d width=%d LTSSM=0x%02X" \
                $i [expr {($data >> 14) & 1}] $in_l0 $gen3 \
                $status [expr {($data >> 9) & 3}] $width $ltssm]
            flush stdout
            if {$in_l0} {incr l0_samples}
            after 100
        }
        puts "PCIE_L0_SAMPLES $l0_samples/30"
        if {$l0_samples == 0} {error "PCIe link never reached L0"}
    } finally {
        device_unlock
    }
} finally {
    close_device
}
