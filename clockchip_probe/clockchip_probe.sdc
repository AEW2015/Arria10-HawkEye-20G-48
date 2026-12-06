create_clock -name board_125m -period 8.000 [get_ports clk_125m]
create_clock -name altera_reserved_tck -period 33.333 [get_ports altera_reserved_tck]

set_clock_groups -asynchronous -group [get_clocks board_125m] -group [get_clocks altera_reserved_tck]
foreach port {altera_reserved_tdi altera_reserved_tms} {
    set_input_delay -clock altera_reserved_tck -clock_fall -add_delay -max 0.550 [get_ports $port]
    set_input_delay -clock altera_reserved_tck -clock_fall -add_delay -min -0.550 [get_ports $port]
}
set_output_delay -clock altera_reserved_tck -clock_fall -add_delay -max 0.550 [get_ports altera_reserved_tdo]
set_output_delay -clock altera_reserved_tck -clock_fall -add_delay -min -0.550 [get_ports altera_reserved_tdo]

set i2c_ports [get_ports {clock_scl clock_sda}]
set_false_path -from $i2c_ports
set asynchronous_outputs $i2c_ports
create_clock -name asynchronous_io -period 100.000
set_clock_latency -source 0 [get_clocks asynchronous_io]
set_output_delay -clock asynchronous_io -max 0 $asynchronous_outputs
set_output_delay -clock asynchronous_io -min 0 $asynchronous_outputs
set_false_path -to $asynchronous_outputs
