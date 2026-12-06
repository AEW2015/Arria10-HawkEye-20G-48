# HawkEye 5B23 SFP+ loopback

The `sfp_gck0_156` revision uses Si5338 CLK1 at 156.25 MHz for both
10GBASE-R ports. CLK1 reaches the Arria 10 dedicated reference pair at
W24/W23, and the ATX FREF tap feeds the XGMII clock and reference counter.
See the [board clock diagram](../README.md#board-clock-paths) and the
[standalone Si5338 project](../clockchip_probe/README.md).

Run `./scripts/prepare.sh sfp` from the repository root. Open
`sfp_fabric_probe.qpf`, choose revision **sfp_gck0_156** and compile.

The transceivers calibrate during FPGA configuration. Start CLK1 before
loading the image that will run the test. The standalone Si5338 project
can apply the `sfp` profile. You can also load the SFP+ image, use
`quartus_stp -t sfp_fabric_probe/setup_gck0_clock.tcl clock-only` to apply the
profile, and reload the same SOF.

With electrical loopback modules installed in J17 and J18, run
`quartus_stp -t sfp_fabric_probe/read_status.tcl` from the repository root.
Require W24 near 156.25 MHz and 50 out of 50 good samples with zero captured
frame errors on both cages. The tested image measured 156.252160 MHz.
