# HawkEye 5B23 placement examples

See [internal placement, routing and seed comparisons](fitter.md) for the
optional fitter settings and measured timing tradeoffs.

These examples target the GX480 `10AX048E4F29E3SG`. The standard builds
already generate the I/O assignments. For a new project with matching port
names, copy this directory beside the QSF and source the files you need.
For example, a dual-bank design with a Gen3 ×8 endpoint would use

```tcl
source placement/common.tcl
source placement/ddr_a.tcl
source placement/ddr_b.tcl
source placement/pcie_x8.tcl
```

Include the shared AA16 clock once. Keep the generated EMIF and HIP constraints
and the design's SDC. Remove overlapping board assignments before importing.
The DDR and PCIe examples were validated separately.

| File | What to preserve |
| --- | --- |
| [DDR A](ddr_a.tcl) | ×32 onboard DDR4. The I/O PLL drives E15 through PCB feedback to D15. Keep the SSTL-12 output termination and B20 RZQ. The outer `a_` prefix identifies Bank A even where the generated IP name contains `bank_b_emif`. |
| [DDR B](ddr_b.tcl) | ×64 single-rank SO-DIMM. Use L3 for the single-ended CLK3B reference and K2 for RZQ. H20/H21 belong to the clock controller. Map them once if sharing that controller. |
| [PCIe ×8](pcie_x8.tcl) | Preserve RX/TX lane order, R24 HCSL reference, AB11 PERST and the transceiver termination settings. |

The DDR4-1600 and 2400T projects used identical locations and passed
full-span tests. Start at 1600. The 2400T build has negative modeled DDR
margins. The PIO, integrated DMA, native smoke and scatter projects shared
the PCIe assignments and negotiated Gen3 ×8. See [recorded results](../../evidence/VALIDATION.md).

Run `python3 -B board/placement/check.py` from the repository root with
`tclsh` on PATH to compare the package pins and PCIe electrical settings
against the reference files without running Quartus.

## Optional internal placement experiments

These commands come from separate, larger designs. Match each target to the
actual synthesized hierarchy before copying a line into your QSF. The examples
above leave internal placement automatic.

**Bank A PHY reset.** The following launch site fed the HMC at
`TILECTRL_X78_Y114_N2`. Routed setup slack at slow 900 mV, 100 °C was
+0.461 ns and +0.389 ns in two local control variants, +0.095 ns in a PCIe
revision and −0.277 ns in a retimed build. The same site can still fail.

```tcl
set_location_assignment FF_X31_Y45_N56 -to {ddr|bank_a_emif|bank_b_emif|arch|arch_inst|non_hps.core_clks_rsts_inst|reset_sync_pri_sdc_anchor}
```

**Bank B.** Keep the DQ, DQS and DBI groups in [the fitted map](../../ddr4_probe/2400t-reference-pins.csv).
The repeated results support the package placements above. Leave the Bank B
reset register free until its own routed paths justify a site.

**PCIe first captures.** These sites placed the link and replicated status
registers near the HIP in the Gen3 ×8 design. The BAR and native replicas
moved from X37/Y37 and X35/Y37 in trial 14 to the sites below in trials
15–17. The HIP-side paths passed in trial 15. In trial 17 the BAR replica
had at least +0.501 ns setup and +0.863 ns hold across four corners.
Downstream PCIe fabric still missed setup by 0.055 ns in that trial.

```tcl
set_location_assignment FF_X13_Y45_N25 -to {pcie|link_up_sync}
set_location_assignment FF_X15_Y45_N19 -to {pcie|sampled_m6_bar_up}
set_location_assignment FF_X15_Y45_N44 -to {pcie|sampled_m6_bar_up~SynDup}
set_location_assignment FF_X14_Y45_N41 -to {pcie|sampled_m6_native_up}
set_location_assignment FF_X14_Y45_N37 -to {pcie|sampled_m6_native_up~SynDup}
set_location_assignment FF_X15_Y45_N8 -to {pcie|sampled_m6_h2c_up}
```

Compare against an unconstrained fit with the same RTL, seed and clocks.
Confirm the Fitter applied every assignment, including any replica names.
Check both incoming and outgoing paths for setup and hold at all corners,
then repeat with another seed. Review Report DDR per DQS group separately.
