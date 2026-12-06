# Si5338 clock programming

This project uses a Virtual JTAG bridge and an open-drain I²C master to read
and program the Si5338A at address `0x71`. On PCB 5B23, FPGA pins H20 and
H21 carry SCL and SDA. The Si5338 locks to the 25 MHz source at IN3.

From the repository root, run `./scripts/prepare.sh clock`. Open
[clockchip_probe.qpf](clockchip_probe.qpf), compile it in Quartus Prime Pro
26.3, and load its SOF into FPGA SRAM. Then run the identity check and apply
one profile from the repository root.

```sh
quartus_stp -t clockchip_probe/read_clockchip.tcl
quartus_stp -t clockchip_probe/program_profile.tcl sfp
```

| Profile | CLK1 to Gck0 and SFP+ | CLK3 to DDR4 Bank B |
| --- | --- | --- |
| `sfp` | 156.25 MHz | 200 MHz |
| `ddr1600` | Disabled | 200 MHz |
| `ddr2400t` | Disabled | 300 MHz |

Expect `CLOCKCHIP_RESULT: PASS` for identification and
`SI5338_PROFILE_PASS` after the PLL lock and output-enable readback.
The settings are volatile and must be reapplied after board power loss.
Use the destination tester to measure the clock at W24 or L3. See the
[board clock diagram](../README.md#board-clock-paths),
[SFP+ test](../sfp_fabric_probe/README.md), and [DDR4 test](../ddr4_probe/README.md).
