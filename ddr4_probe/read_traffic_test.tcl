source [file join [file dirname [info script]] .. scripts jtag_cable.tcl]
package require ::quartus::jtag

proc traffic_word {instruction {index 7}} {
    device_virtual_ir_shift -instance_index $index -ir_value $instruction -no_captured_ir_value
    set result [device_virtual_dr_shift -instance_index $index -length 32 -value_in_hex]
    if {[scan $result %x value] != 1} {error "Invalid memory-test response $result"}
    return $value
}

proc run_traffic_test {bank {index 7}} {
    scan $bank %c bank_code
    set cable [hawkeye_cable]
    set devices [get_device_names -hardware_name $cable]
    if {[llength $devices] != 1 || ![string match {*10AX048*} [lindex $devices 0]]} {
        error "Expected one HawkEye FPGA on $cable"
    }

    open_device -hardware_name $cable -device_name [lindex $devices 0]
    try {
        device_lock -timeout 10000
        try {
            if {[traffic_word 0 $index] != (0x48454d00 | $bank_code)} {error "Unexpected memory-test build ID"}
            set previous -1
            for {set sample 0} {$sample < 150} {incr sample} {
                set result [traffic_word 1 $index]
                if {$result != $previous || $sample % 25 == 0} {
                    set status [format {BANK_%s status=0x%02X source_ready=%d ref=%d reset_n=%d cal_ok=%d cal_fail=%d traffic_pass=%d traffic_fail=%d timeout=%d} \
                        $bank $result [expr {($result >> 7) & 1}] [expr {($result >> 6) & 1}] \
                        [expr {($result >> 5) & 1}] [expr {$result & 1}] [expr {($result >> 1) & 1}] \
                        [expr {($result >> 2) & 1}] [expr {($result >> 3) & 1}] [expr {($result >> 4) & 1}]]
                    set frequency [expr {[traffic_word 2 $index] * 2560}]
                    puts "$status reference_hz=$frequency"
                    flush stdout
                }
                if {($result & 0x1a) != 0} {error "Bank $bank calibration or traffic test failed"}
                if {($result & 0xe5) == 0xe5} {
                    puts "BANK_${bank}_MEMORY_TEST_PASS"
                    break
                }
                set previous $result
                after 200
            }
            if {$sample == 150} {error "Bank $bank did not complete the memory test"}
        } finally {
            device_unlock
        }
    } finally {
        close_device
    }
}

if {![info exists ::hawkeye_traffic_library]} {
    if {$argv eq {dual}} {
        run_traffic_test A
        run_traffic_test B 8
    } elseif {[llength $argv] == 1 && [lindex $argv 0] in {A B}} {
        run_traffic_test [lindex $argv 0]
    } else {
        error "Usage: read_traffic_test.tcl A|B|dual"
    }
}
