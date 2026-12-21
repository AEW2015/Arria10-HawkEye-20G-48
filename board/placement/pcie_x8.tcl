# HawkEye 5B23. Match the reference top-level port names before sourcing.
set_location_assignment PIN_AB11 -to {pcie_perst}
set_location_assignment PIN_R24 -to {pcie_refclk}
set_location_assignment PIN_V26 -to {pcie_rx[0]}
set_location_assignment PIN_T26 -to {pcie_rx[1]}
set_location_assignment PIN_P26 -to {pcie_rx[2]}
set_location_assignment PIN_M26 -to {pcie_rx[3]}
set_location_assignment PIN_K26 -to {pcie_rx[4]}
set_location_assignment PIN_H26 -to {pcie_rx[5]}
set_location_assignment PIN_F26 -to {pcie_rx[6]}
set_location_assignment PIN_D26 -to {pcie_rx[7]}
set_location_assignment PIN_W28 -to {pcie_tx[0]}
set_location_assignment PIN_U28 -to {pcie_tx[1]}
set_location_assignment PIN_R28 -to {pcie_tx[2]}
set_location_assignment PIN_N28 -to {pcie_tx[3]}
set_location_assignment PIN_L28 -to {pcie_tx[4]}
set_location_assignment PIN_J28 -to {pcie_tx[5]}
set_location_assignment PIN_G28 -to {pcie_tx[6]}
set_location_assignment PIN_E28 -to {pcie_tx[7]}
set_instance_assignment -name IO_STANDARD "1.8 V" -to {pcie_perst}
set_instance_assignment -name IO_STANDARD HCSL -to {pcie_refclk}
set_instance_assignment -name XCVR_A10_REFCLK_TERM_TRISTATE TRISTATE_ON -to {pcie_refclk}
set_instance_assignment -name IO_STANDARD "CURRENT MODE LOGIC (CML)" -to {pcie_rx}
set_instance_assignment -name IO_STANDARD "HSSI DIFFERENTIAL I/O" -to {pcie_tx}
set_instance_assignment -name XCVR_A10_RX_TERM_SEL R_R1 -to {pcie_rx}
set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to {pcie_rx}
set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to {pcie_tx}
