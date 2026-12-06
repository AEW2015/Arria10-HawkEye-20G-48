# Use quartus_sh -t on the isolated HawkEye JTAG route.
if {[llength $argv] != 3 || [lindex $argv 2] ni {calib eye}} {
    error "Usage: read_emif_windows.tcl PROJECT_DIR OUTPUT_DIR calib|eye"
}
lassign $argv project_dir output_dir mode
set project_dir [file normalize $project_dir]
set output_dir [file normalize $output_dir]
file mkdir $output_dir

load_package ::quartus::external_memif_toolkit
project_open [file join $project_dir ed_synth.qpf]
try {
    initialize_connections
    try {
        set hardware [get_hardware_names]
        puts "EMIF_JTAG_HARDWARE $hardware"
        if {[llength $hardware] != 1 || ![string match -nocase {*USB-Blaster*} [lindex $hardware 0]]} {
            error "Expected one isolated HawkEye cable, got $hardware"
        }
        set cable [lindex $hardware 0]
        set devices [get_device_names -hardware_name $cable]
        puts "EMIF_JTAG_DEVICES $devices"
        if {[llength $devices] != 1 || ![string match -nocase {*10AX048*} [lindex $devices 0]]} {
            error "Expected a single HawkEye FPGA on $cable"
        }
        link_project_to_device -device_name [lindex $devices 0] -hardware_name $cable \
            -sof_file [file join $project_dir ed_synth.sof]

        set connections [get_connections -type emif]
        if {[llength $connections] != 2} {error "Expected two EMIF connections, got $connections"}
        set measured {}
        foreach id $connections {
            set hierarchy [get_connection_info -id $id -hpath]
            if {![regexp {(^|[|:])(bank_[ab])([|:]|$)} $hierarchy _ prefix bank]} {
                error "Cannot identify HawkEye bank for EMIF $id ($hierarchy)"
            }
            if {$bank in $measured} {error "Duplicate EMIF connection for $bank"}
            establish_connection -id $id
            try {
                puts "EMIF_CONNECTION bank=$bank id=$id path=$hierarchy"
                puts "EMIF_REPORT_TYPES [get_connection_report_types -id $id]"
                puts "EMIF_COMMANDS [get_connection_commands -id $id]"
                create_connection_report -id $id -report_type summary
                create_connection_report -id $id -report_type calib
                if {$mode eq "eye"} {generate_eye_diagram -id $id}
                set report_file [file join $output_dir "${bank}_${mode}.rpt"]
                write_connection_target_report -id $id -file $report_file
                if {![file exists $report_file] || [file size $report_file] == 0} {
                    error "Missing EMIF report for $bank"
                }
                lappend measured $bank
            } finally {
                terminate_connection -id $id
            }
        }
        if {[lsort $measured] ne {bank_a bank_b}} {error "Missing EMIF measurement"}
    } finally {
        terminate_connections
    }
} finally {
    project_close
}
puts "HAWKEYE_EMIF_REPORTS_COMPLETE $mode"
