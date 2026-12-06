# HawkEye 5B23 validation

The board under test used an Arria 10 GX 480 and a 4 GiB non-ECC SO-DIMM.
The physical measurements below come from the initial bench characterization.
Quartus build and simulation results are listed separately.

## Recorded hardware results

| Test | Observation |
| --- | --- |
| Clock routes | Si5338A at I²C `0x71`, locked to IN3. CLK1 reached W24, CLK3 reached L3, and CLK0 reached U24 during a routing sweep. CLK2 destination remains unresolved. |
| Dual SFP+ loopback | W24 measured 156.252160 MHz. J17 and J18 both passed all 50 simultaneous samples with checked frames and zero captured errors. |
| DDR4-1600 full span | Both banks calibrated and completed four patterns over the full configured capacities. The prior build met the modeled DDR timing requirements. |
| DDR4-2400T full span | Bank A verified 4,096 MiB and Bank B verified 16,384 MiB across four passes each. Both calibrated at approximately 300 MHz reference. Three Bank B clock restarts repeated the full-span pass. |
| PCIe PIO | The Linux root complex negotiated Gen3 ×8 and assigned the 4 KiB BAR2 after warm reboot. Two sweeps verified four write/read locations and restored their original values. JTAG observed L0 on 30 out of 30 postboot samples. |
| PCIe DMA | Physical enumeration, transfer integrity and throughput remain to be measured with the DMA image. |

The DDR4-2400T reference used CL17/CWL12 and layout seed 3. Quartus
reported modeled per-edge read margins of −23 ps for A and −46 ps for B,
and modeled write margins of +11 ps and −9 ps respectively. These values
are from Report DDR. Attempts to read physical eye windows through the
EMIF Toolkit did not return measurements. The 2400T functional pass
applies to the tested board, memory geometry and conditions.

## Repository build and simulation

- Quartus Prime Pro 26.3 build 114 emitted SOFs for the standalone Si5338,
  `sfp_gck0_156`, and DDR4-2400T projects. Worst setup/hold slack was
  +5.264/+0.022 ns, +0.918/+0.016 ns, and +0.057/+0.017 ns respectively.
  The DDR4-2400T rebuild retained the Report DDR external timing violations.
- The DDR4-1600 project and PCIe BAR2 PIO project regenerated with their
  5B23 wrappers and assignments.
- The Gen3 ×8 PCIe DMA project ran through Fitter and Assembler and emitted
  a SOF. It used 12,940 of 183,590 ALMs, 23,416 registers and 51 M20Ks.
  TimeQuest reported −0.063 ns setup slack on the core clock and +0.018 ns
  hold slack. The generated PCIe SDC also reported unmatched clock
  assignments. Physical DMA testing and timing closure are pending.
- The checked-in SFP frame testbench passed in Icarus Verilog. The native DDR4
  stress testbench passed at 256-bit and 512-bit widths with clean data and
  detected the injected data corruption at each width.
- The Linux VFIO smoke tester compiled with `-Wall -Wextra -Werror`. A
  software VFIO/descriptor mock exercised all three phases, rejected injected
  C2H corruption, and observed bus mastering cleared on exit. The mock
  validates the host program and does not emulate the Arria 10 PHY.
