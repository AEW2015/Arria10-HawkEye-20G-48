"""Shared electrical and package assignments for the HawkEye PCIe connector."""


def pcie_locations(pins):
    qsf = []
    for port in ["clk_125m", "pcie_perst", "pcie_refclk",
                 *(f"pcie_{side}[{lane}]" for side in ("rx", "tx") for lane in range(8))]:
        qsf.append(f"set_location_assignment PIN_{pins[port]} -to {port}")
    qsf.extend([
        'set_instance_assignment -name IO_STANDARD "1.8 V" -to clk_125m',
        'set_instance_assignment -name IO_STANDARD "1.8 V" -to pcie_perst',
        'set_instance_assignment -name IO_STANDARD HCSL -to pcie_refclk',
        'set_instance_assignment -name XCVR_A10_REFCLK_TERM_TRISTATE TRISTATE_ON -to pcie_refclk',
        'set_instance_assignment -name IO_STANDARD "CURRENT MODE LOGIC (CML)" -to pcie_rx',
        'set_instance_assignment -name IO_STANDARD "HSSI DIFFERENTIAL I/O" -to pcie_tx',
        'set_instance_assignment -name XCVR_A10_RX_TERM_SEL R_R1 -to pcie_rx',
        'set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to pcie_rx',
        'set_instance_assignment -name XCVR_VCCR_VCCT_VOLTAGE 0_9V -to pcie_tx',
    ])
    return qsf
