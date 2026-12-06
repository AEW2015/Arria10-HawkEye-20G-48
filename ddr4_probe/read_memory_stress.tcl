source [file join [file dirname [info script]] .. scripts jtag_cable.tcl]
set ::hawkeye_traffic_library 1
source [file join [file dirname [info script]] read_traffic_test.tcl]

proc decode_gray {value} {
    set decoded 0
    while {$value != 0} {
        set decoded [expr {$decoded ^ $value}]
        set value [expr {$value >> 1}]
    }
    return $decoded
}

if {[llength $argv] != 1 || [lindex $argv 0] ni {1600 2400t}} {
    error "Usage: read_memory_stress.tcl 1600|2400t"
}
set rate [lindex $argv 0]
set expected_ref [expr {$rate eq "1600" ? 200000000 : 300000000}]
set cable [hawkeye_cable]
set devices [get_device_names -hardware_name $cable]
if {[llength $devices] != 1 || ![string match {*10AX048*} [lindex $devices 0]]} {
    error "Expected one HawkEye FPGA on $cable"
}

open_device -hardware_name $cable -device_name [lindex $devices 0]
try {
    device_lock -timeout 10000
    try {
        set bank_specs {{A 7 4096 0x48454d41} {B 8 16384 0x48454d42}}
        foreach spec $bank_specs {
            lassign $spec bank index target build
            if {[traffic_word 0 $index] != $build || [traffic_word 6 $index] != 0x53545253} {
                error "Expected the Bank $bank full-span stress image"
            }
        }
        set previous [dict create A 0 B 0]
        set ready [dict create A 0 B 0]
        set start [clock milliseconds]
        set deadline [expr {$start + 900000}]
        while {[clock milliseconds] < $deadline} {
            set complete 1
            foreach spec $bank_specs {
                lassign $spec bank index target build
                set status [traffic_word 1 $index]
                set mib [decode_gray [traffic_word 3 $index]]
                set reference [expr {[traffic_word 2 $index] * 2560}]
                puts [format {BANK_%s_STRESS rate=%s elapsed_ms=%d verified_mib=%d expected_mib=%d status=0x%02X reference_hz=%d} \
                    $bank $rate [expr {[clock milliseconds] - $start}] $mib $target $status $reference]
                flush stdout
                if {$status & 0x1a} {
                    puts [format {BANK_%s_STRESS_ERROR burst_address=0x%08X failed_words=0x%08X} \
                        $bank [traffic_word 4 $index] [traffic_word 5 $index]]
                    error "Bank $bank reported calibration failure, a data error, or a timeout"
                }
                if {$mib < [dict get $previous $bank] || $mib > $target} {
                    error "Bank $bank reported invalid progress $mib"
                }
                dict set previous $bank $mib
                if {($status & 0xe1) == 0xe1} {
                    dict set ready $bank 1
                } elseif {[dict get $ready $bank]} {
                    error "Bank $bank lost its reference, reset, or calibration during stress"
                }
                if {$status & 4} {
                    if {$mib != $target || ($status & 0xe1) != 0xe1 ||
                        abs($reference - $expected_ref) * 100 > $expected_ref} {
                        error "Bank $bank signaled pass without the expected coverage or reference"
                    }
                } else {
                    set complete 0
                }
            }
            if {$complete} {
                puts "HAWKEYE_FULL_SPAN_PASS $rate"
                break
            }
            after 3000
        }
        if {!$complete} {error "Timed out waiting for both banks to complete the full-span stress test"}
    } finally {
        device_unlock
    }
} finally {
    close_device
}
