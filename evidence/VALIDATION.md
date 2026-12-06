# HawkEye 5B23 validation

The board under test used an Arria 10 GX 480 and a 4 GiB non-ECC SO-DIMM.
The December 6, 2026 validation used separate clean checkouts for each
example and loaded each rebuilt SOF into FPGA SRAM. The six original
examples were tested at `b65774d`, and the two native PCIe examples at
`2de69ca`. The table also retains observations from the initial clock
routing and DDR4 restart tests.

## Recorded hardware results

| Test | Observation |
| --- | --- |
| Clock routes | Si5338A at I²C `0x71`, locked to IN3. CLK1 reached W24, CLK3 reached L3, and CLK0 reached U24 during a routing sweep. CLK2 destination remains unresolved. |
| Dual SFP+ loopback | W24 measured 156.252160 MHz. J17 and J18 both passed all 50 simultaneous samples with checked frames and zero captured errors. |
| DDR4-1600 full span | Both banks calibrated and completed four patterns over the full configured capacities. The prior build met the modeled DDR timing requirements. |
| DDR4-2400T full span | Bank A verified 4,096 MiB and Bank B verified 16,384 MiB across four passes each. Both calibrated at approximately 300 MHz reference. Three Bank B clock restarts repeated the full-span pass. |
| PCIe PIO | The Linux root complex negotiated Gen3 ×8 and assigned the 4 KiB BAR2 after warm reboot. Two sweeps verified four write/read locations and restored their original values. JTAG observed L0 on 30 out of 30 postboot samples. |
| PCIe integrated DMA | Linux enumerated `1172:e001` at 8 GT/s ×8 and assigned 512 B to BAR0 and 32 KiB to BAR4 after a warm reboot. JTAG recorded L0 in 30/30 postboot samples. |
| PCIe native DMA smoke | Linux enumerated `1172:a149` at 8 GT/s ×8 and assigned 4 KiB to BAR0 after a warm reboot. All 30 JTAG samples showed L0, eight active lanes and the application out of reset. |
| PCIe native scatter DMA | The scatter SOF independently reproduced the smoke image’s PCI ID, Gen3 ×8 link and 4 KiB BAR0. All 30 JTAG samples showed L0, eight active lanes and the application out of reset. |

Both native SOFs returned the JTAG status word `0x00007f0f`. The native
reader mode decodes its lane field as 8 and its Gen3 flag as 1, matching
Linux. The vendor LED decoder maps the same lane field to ×4 and uses the
opposite polarity for the Gen3 flag. Select `native` when reading these
SOFs. [JTAG readout command](../pcie_native/README.md#run-the-linux-smoke-test)

The Linux host exposed zero IOMMU groups. The integrated DMA tester and
the native `--native` and `--sg-write` modes each exited with status 1 at
`Read PCI IOMMU group: No such file or directory`, before issuing DMA.
Hardware transfer integrity in all three modes and the scatter benchmark’s
6.301538 GB/s acceptance threshold remain unverified. Completing these
tests requires an enabled host IOMMU and access to the endpoint’s group
through `vfio-pci`.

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
  5B23 wrappers and assignments, and both produced SOFs. Their reported
  setup/hold slacks were +0.720/+0.009 ns and +0.209/+0.016 ns respectively.
- The Gen3 ×8 PCIe DMA project ran through Fitter and Assembler and emitted
  a SOF. It used 12,940 of 183,590 ALMs, 23,416 registers and 51 M20Ks.
  TimeQuest reported −0.063 ns setup slack on the core clock and +0.018 ns
  hold slack. The generated PCIe SDC also reported unmatched clock
  assignments. The `pcie_perst` input was partially constrained in both
  vendor PCIe projects, with 38 affected input path pairs in DMA and 40 in PIO.
- The checked-in SFP frame testbench passed in Icarus Verilog. The native DDR4
  stress testbench passed at 256-bit and 512-bit widths with clean data and
  detected the injected data corruption at each width.
- The Linux VFIO smoke tester compiled with `-Wall -Wextra -Werror`. A
  software VFIO/descriptor mock exercised all three phases, rejected injected
  C2H corruption, and observed bus mastering cleared on exit. The mock
  validates the host program and does not emulate the Arria 10 PHY.

## Native PCIe build and simulation

Both native PCIe examples produced SOFs with Quartus Prime Pro 26.3
build 114. Each reported zero errors and 14 warnings.

| Example | ALMs | Registers | M20Ks | Setup / hold (ns) |
| --- | ---: | ---: | ---: | ---: |
| Native DMA smoke | 325 | 740 | 0 | +0.202 / +0.021 |
| Native scatter DMA | 727 | 1,278 | 2 | +0.166 / +0.015 |

Both fits used zero DSPs. The generated PCIe SDC ignored a false-path
exception to `reset_status_1sync`. TimeQuest reported partial coverage of
`pcie_perst` across 38 input path pairs in smoke and 40 in scatter.

Both checked-in native RTL testbenches passed. An additional 250 MHz
Avalon-ST simulation ran the full 96 MiB scatter workload with three seeds
per configuration. It checked every TLP address and payload word, the
completed descriptor count and the final marker. All nine trials passed.

| Simulated maximum payload | Simulated receiver readiness | Application rate (GB/s) |
| --- | --- | ---: |
| 128 B | Always ready | 6.393 |
| 256 B | Always ready | 7.103 |
| 256 B | Periodic backpressure | 5.962 |

The hardware benchmark measures elapsed time from the host doorbell to
the completion marker and verifies the final host buffers and guard pages.
The native guide gives the commands for the RTL and hardware tests.
[Native PCIe test guide](../pcie_native/README.md)
