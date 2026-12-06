# HawkEye 5B23 board files

The [board definition](hawkeye_5b23_board.xml) identifies the HawkEye-20G-480
and its Arria 10 GX `10AX048E4F29E3SG` part in Platform Designer. The
[location file](hawkeye_5b23_locations.qsf) lists board nets and package pins.
Each example applies the pins and I/O standards it uses.

The [clock diagram](../README.md#board-clock-paths) shows the two verified
Si5338 paths used by the reference designs and the independent Bank A PLL
feedback. For the candidate pins covered during bring-up, see the
[clock-input sweep](clock-input-sweep.csv). For DDR DQ, DQS, address and
control signals, use the [fitted DDR4 pin map](../ddr4_probe/2400t-reference-pins.csv).
