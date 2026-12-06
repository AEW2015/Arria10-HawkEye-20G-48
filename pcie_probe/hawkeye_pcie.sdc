# The Arria 10 Hard IP SDC derives the 100 MHz port and the internal PCIe clocks.
create_clock -name altera_reserved_tck -period 33.333 [get_ports altera_reserved_tck]
set_clock_groups -asynchronous -group [get_clocks altera_reserved_tck]
set_false_path -from [get_ports pcie_perst] -to [get_registers {status_meta[*]}]
foreach port {altera_reserved_tdi altera_reserved_tms} {
    set_input_delay -clock altera_reserved_tck -clock_fall -add_delay -max 0.550 [get_ports $port]
    set_input_delay -clock altera_reserved_tck -clock_fall -add_delay -min -0.550 [get_ports $port]
}
set_output_delay -clock altera_reserved_tck -clock_fall -add_delay -max 0.550 [get_ports altera_reserved_tdo]
set_output_delay -clock altera_reserved_tck -clock_fall -add_delay -min -0.550 [get_ports altera_reserved_tdo]
