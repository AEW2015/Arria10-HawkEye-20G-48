# Gidel HawkEye-20G-480 Quartus reference designs

The board target is **HawkEye-20G-480 PCB 5B23**, with an **Arria 10 GX
`10AX048E4F29E3SG`**. These projects exercise board clocks, both 10G SFP+
cages, both DDR4 banks and the Gen3 ×8 PCIe slot.

## Test a used card with Run All

[Open the executed notebook](bringup/HawkEye.ipynb) for the 5B23 board's
JTAG readings, DDR4 coverage and timing, PCIe link and host checks, and
optional SFP+ loopbacks. Each result is attached to a release file.
The notebook distinguishes live measurements, historical comparisons,
calculated bandwidth and RTL simulation.

[Download v1.4.0](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/tag/bringup-v1.4.0)
and follow the [installation and test guide](bringup/README.md).
The ZIP, RPM and DEB each contain **eight SOFs, two SVFs**, scripts,
the notebook and the [Farm](bringup/farm_dma/) and [Pi 5](bringup/pi_dma/)
Linux DMA driver sources. Drivers are built on demand for the
running kernel. GitHub's automatic source archives omit bitfiles.

| Machine | Package | First check after installation |
| --- | --- | --- |
| Farm PCIe host, AlmaLinux 9.8 x86-64 | RPM | `hawkeye-pcie --profile native` |
| USB-Blaster I station, Raspberry Pi OS 13 Trixie, 32-bit or 64-bit | DEB | `hawkeye-check` |
| Either system without package installation | ZIP | `python3 hawkeye.py` or `python3 pcie.py --profile native` |

The first JTAG check preserves the current design. The two SVF designs
use openFPGALoader alone. The full **Run All** sequence also needs
Quartus Programmer and Signal Tap on the JTAG station. Other systems
can use the Python host checks locally or over SSH.

**Confirm only on an idle 5B23 with the reference SO-DIMM.** Run All
replaces volatile SRAM, interrupts PCIe and overwrites both DDR banks.
It checks the available interfaces and attempts to finish on native
scatter PCIe. DDR4-2400T exceeds the fitted memory rating and requires
an explicit opt-in. SFP+ is optional and comes last.

Gen3 ×1, ×2, ×4 and ×8 pass the default link check. Use
`--link gen3x8` to require all eight lanes. Data transfer has separate
prerequisites. For a Pi 5 with Gen3 ×1 already enabled, see
[Pi DMA setup](bringup/README.md#raspberry-pi-dma).
[Validation and limits](bringup/VALIDATION.md)

## Open in Quartus

Install Quartus Prime Pro 26.3, Arria 10 device support, and an Arria 10-capable
Quartus license. The preparation scripts require Bash, Python 3 and the
Quartus command-line tools on PATH. From the repository root, run the command
for the example you want. Open the printed **.qpf** with **File → Open Project**
in Quartus, choose the named revision if applicable, and use
**Processing → Start Compilation**. Generated designs live under `build/`.

| Example | Prepare | Quartus project |
| --- | --- | --- |
| [Si5338 programming](clockchip_probe/README.md) | `./scripts/prepare.sh clock` | [clockchip_probe.qpf](clockchip_probe/clockchip_probe.qpf) |
| [Dual-bank DDR4-1600 full-span stress](ddr4_probe/README.md) | `./scripts/prepare.sh ddr4-1600` | Generated **ed_synth.qpf** |
| [Dual-bank DDR4-2400T full-span stress](ddr4_probe/README.md) | `./scripts/prepare.sh ddr4-2400t` | Generated **ed_synth.qpf**, seed 3 |
| [Gen3 ×8 PCIe DMA with on-chip memory](pcie_probe/README.md#dma-smoke-test) | `./scripts/prepare.sh pcie-dma` | Generated **hawkeye_pcie.qpf**, with **hawkeye_dma.qsys** for Platform Designer |
| [Gen3 ×8 PCIe native DMA smoke test](pcie_native/README.md) | `./scripts/prepare.sh pcie-native` | Generated **hawkeye_pcie_native.qpf** |
| [Gen3 PCIe scatter DMA benchmark](pcie_native/README.md#scatter-dma-benchmark) | `./scripts/prepare.sh pcie-native-sg` | Generated **hawkeye_pcie_native.qpf** with the scatter engine |
| [Gen3 ×8 PCIe BAR2 PIO diagnostic](pcie_probe/README.md#pio-diagnostic) | `./scripts/prepare.sh pcie-pio` | Generated **hawkeye_pcie.qpf**, with **hawkeye_pio.qsys** for Platform Designer |
| [Optional two-cage SFP+ electrical loopback](sfp_fabric_probe/README.md) | `./scripts/prepare.sh sfp` | [sfp_fabric_probe.qpf](sfp_fabric_probe/sfp_fabric_probe.qpf), revision **sfp_gck0_156** |

For a new Platform Designer project, add the `board/` directory to its IP
search path and select **Gidel HawkEye-20G-480 (5B23)** in **IP Catalog →
Board**. Enable **Show All IPs** if the catalog filters the board entry.
The [board XML](board/hawkeye_5b23_board.xml) identifies the part. The example
QSFs, the [board net locations](board/hawkeye_5b23_locations.qsf), and the
[DDR4 fitted pin map](ddr4_probe/2400t-reference-pins.csv) provide the physical
assignments. [Altera Board Catalog documentation](https://docs.altera.com/r/docs/683609/26.1/quartus-prime-pro-edition-user-guide-platform-designer/creating-a-new-board-file)

## Board clock paths

```mermaid
flowchart LR
    IN3["25 MHz reference at IN3"] --> SI["Si5338A"]
    SI -->|"CLK1 · 156.25 MHz"| GCK["Arria 10 Gck0<br/>W24/W23"]
    GCK --> PHY["ATX PLL and 10GBASE-R PHYs"]
    PHY --> SFP["SFP+ loopbacks<br/>J17 and J18"]
    SI -->|"CLK3 · 200 or 300 MHz"| L3["Arria 10 L3<br/>Bank B EMIF reference"]
    L3 --> B["DDR4 Bank B<br/>SO-DIMM"]
    AA16["125 MHz board clock<br/>Arria 10 AA16"] --> PLL["FPGA I/O PLL"]
    PLL -->|"200 or 300 MHz"| FB["PCB feedback<br/>E15 output to D15 input"]
    FB --> A["DDR4 Bank A<br/>Onboard memory"]
```

The DDR4-1600 profile uses 200 MHz at the EMIF reference inputs. The
DDR4-2400T profile uses 300 MHz. These are FPGA reference frequencies. The
EMIF PHYs drive the corresponding DRAM CK signals. See the
[5B23 clock and pin references](board/README.md) for destination checks.

## Run the tests

Use Quartus Programmer over JTAG to load each example's generated SOF into
FPGA SRAM. With several cables visible, set `HAWKEYE_JTAG_CABLE` to the exact
name shown by `jtagconfig`. A bench chain with one cable and one Arria 10 GX
480 works without that variable.

### Si5338

The 125 MHz board clock enters at AA16. The Si5338A responds at I²C `0x71`
on H20/H21 and locks to the 25 MHz source at IN3. CLK1 feeds Gck0 at W24/W23.
CLK3 feeds the Bank B reference at L3. CLK0 reached the U24 transceiver input
during the [clock-input sweep](board/clock-input-sweep.csv).
CLK2's destination is unresolved. The supplied
profiles leave CLK0 and CLK2 disabled.

Load the standalone clock SOF and read identity and status.

```sh
quartus_stp -t clockchip_probe/read_clockchip.tcl
```

### DDR4

Bank A is the onboard **1 GiB ×32 single-rank** memory. Bank B is configured
for the tested **4 GiB ×64 single-rank non-ECC SO-DIMM** with ×16 components.
Check the module SPD against this geometry. The test writes both banks.

Load the prepared dual-bank SOF and run the matching pair from the repository
root. Bank A supplies its own reference from AA16 through the E15-to-D15
feedback route. The script locks Si5338 CLK3 and verifies L3 before releasing
Bank B.

```sh
# DDR4-1600, 200 MHz references
quartus_stp -t ddr4_probe/setup_bank_b_clock.tcl dual-stress
quartus_stp -t ddr4_probe/read_memory_stress.tcl 1600

# DDR4-2400T, 300 MHz references
quartus_stp -t ddr4_probe/setup_bank_b_clock.tcl dual-2400-stress
quartus_stp -t ddr4_probe/read_memory_stress.tcl 2400t
```

Expect `HAWKEYE_FULL_SPAN_PASS`, 4,096 MiB verified on Bank A and 16,384 MiB
on Bank B across four patterns per bank. The 2400T CL17/CWL12 profile passed
functional stress on the 5B23 bench. Its 1,200 MHz memory clock exceeds the
published onboard memory rating. External read/write timing margins remain
open. See [validation](evidence/VALIDATION.md) for the bench results.

### PCIe

Run the [PCIe guide](pcie_probe/README.md) from a Linux root complex. The PIO
image reports `1172:a148` and has a 4 KiB BAR2 scratch window. The DMA image
reports `1172:e001`, uses the Altera integrated Avalon-MM DMA controller
and connects it to on-chip RAM. A userspace VFIO tester checks host-to-card,
card-to-host and overlapping traffic. The DMA project is the vendor baseline
for this board. The [native DMA example](pcie_native/README.md) keeps the
Gen3 ×8 Hard IP and exercises a custom application over Avalon-ST.
The native smoke and scatter images both enumerated as `1172:a149` at
8 GT/s ×8 with 4 KiB assigned to BAR0. The Farm exposed no IOMMU
groups. On the trusted bench we used the [kernel driver procedure](bringup/README.md#attended-farm-benchmark).

The live Gen3 ×8 test verified all nine integrated DMA trials. Median
payload rates were **3.141 GB/s host to card**, **3.546 GB/s card to
host** and **6.184 GB/s combined duplex**. The integrated image uses
on-chip RAM and has a −63 ps setup violation in the build report.
The separate native scatter test passed data checks but missed the
6.302 GB/s speed target. [Hardware measurements](bringup/VALIDATION.md)
· [Earlier tests and simulation](evidence/VALIDATION.md)

### Optional SFP+ electrical loopback

Skip this test if you do not have two loopbacks. The preceding tests
have no SFP+ requirement. Before replacing a PCIe image, stop any active
driver and DMA traffic.

1. Reload the standalone clock SOF and set the SFP+ profile.

   ```sh
   quartus_stp -t clockchip_probe/program_profile.tcl sfp
   ```

2. Insert electrical loopback modules in both cages, J17 and J18.
   After the Si5338 reports lock and output-enable readback, program the
   **sfp_gck0_156** SOF. The profile sets CLK1 to 156.25 MHz and CLK3
   to 200 MHz. The volatile clock settings persist through an SRAM
   reconfiguration and need reapplying after board power loss.

   ```sh
   quartus_stp -t sfp_fabric_probe/read_status.tcl
   ```

   Expect W24 near 156.25 MHz and `SIMULTANEOUS_LINK_GOOD_SAMPLES 50/50`.
   Both testers check 10GBASE-R link and Ethernet frame data including FCS.
   The [SFP+ guide](sfp_fabric_probe/README.md) also covers initializing
   the clocks from the SFP+ image itself.

## QuartusIQ MCP and skills

Install the [QuartusIQ MCP and Programmer MCP packages](https://docs.altera.com/r/docs/m530666/current/altera-quartusiq-expert-companion-user-guide/how-to-get-quartusiq-packages)
for an external agent, or use QuartusIQ inside Quartus Prime Pro. Use
`search_altera_docs` for device/IP documentation, `get_project_info` for the
openable project and `get_compilation_report` for fitted utilization and
timing. Use Programmer MCP to identify the JTAG part before programming.
See the [standalone MCP tool list](https://docs.altera.com/r/docs/m530666/current/altera-quartusiq-expert-companion-user-guide/standalone-mcp-tool-calls).

This repository includes [HawkEye development](.agents/skills/hawkeye-arria10-dev/SKILL.md)
and [HawkEye hardware testing](.agents/skills/hawkeye-arria10-test/SKILL.md)
skills. Codex can discover them under `.agents/skills/`. The preparation script installs both skills in `skills/` beside each QPF
for QuartusIQ inside the IDE.
The [Altera skills guide](https://docs.altera.com/r/docs/m530666/current/altera-quartusiq-expert-companion-user-guide/quartusiq-skills)
covers installation of the general Quartus MCP, IP generation, timing and
other skills.

Vendor IP is generated from the installed Quartus distribution. The PCB
net names and package locations were transcribed from the legacy board shell
and checked against fitted examples. See [validation](evidence/VALIDATION.md)
for the distinction between prior 5B23 hardware evidence and package builds.
