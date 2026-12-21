# Internal placement and routing on HawkEye 5B23

Start with **seed 3**. Use **4** to expose placement sensitivity in the
combined DDR and PCIe design and **5** as a second candidate for Bank B.
These are Quartus Pro 26.3 results on the GX480. A different netlist can
reverse the ranking.

## Reproduce the fitter settings

Copy [fitter.tcl](fitter.tcl) beside the QSF of a separate project copy.
Replace overlapping assignments with `source fitter.tcl`. The file sets
seed 3, all-path hold optimization, placement effort 1.5 and maximum router
timing optimization. It leaves regions, register locations and SDC alone.

The dual DDR generator already sets seed 3 in the final `ed_synth.qsf`.
The DDR and PCIe examples already request all-path hold optimization.
For a seed-only test, keep the original effort settings and change just
`set_global_assignment -name SEED 3` in the final QSF, adding it if absent.
Compare against [fitter.tcl](fitter.tcl) at the **same seed** separately.

The four settings were present in the passing trial 24 (Gen3 ×8, 250 MHz
application clock) and trial 35 (Gen3 ×1, 125 MHz). Trial 35 had just
+2 ps worst hold slack. The trials also changed RTL and register locations.
They establish a working combination, without isolating the gain from effort
or router settings individually.

## Same synthesis snapshot, different placement

Each pair reused its own synthesized design and constraints. Slack is in ps.
Trial 23 counts setup failures at slow 100 °C. Trial 24 counts failing
physical setup endpoints. Compare seeds within each trial.

| Trial | Seed | PCIe setup | Bank A setup | Codec setup | Worst hold | Failures |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 23 | 3 | −29 | +190 | +346 | +15 | 2 |
| 23 | 4 | +66 | −324 | +322 | +14 | 126 |
| 24 | 3 | +103 | +106 | +207 | +14 | 0 |
| 24 | 4 | −157 | −171 | +351 | +14 | 177 |

In trial 23 seed 4 recovered 95 ps on PCIe while losing 514 ps on Bank A.
In trial 24 just two launch registers accounted for all 177 failing
endpoints. Group failures by launch before placing individual receivers.

## Standalone Bank B

| Profile | Seed | Fabric setup (ps) | Fabric hold (ps) |
| --- | ---: | ---: | ---: |
| DDR4-2400 CL18 | 2 | −104 | +16 |
| DDR4-2400 CL18 | 3 | +78 | +18 |
| DDR4-2400T CL17 | 1 | −104 | +18 |
| DDR4-2400T CL17 | 3 | +44 | +16 |
| DDR4-2400T CL17 | 5 | +93 | +15 |

Seed 5 gained 49 ps of setup over seed 3 in the CL17 fit. The recorded
Bank B hardware pass used seed 3. Check Report DDR separately for each
DQS group. The seed 3 CL17 model still had −46 ps read and −9 ps write
margin. Leave the Bank B internal reset site free unless the fitted path
shows a repeated problem.

## What to constrain first

- **Bank A** — Inspect the route between ownership logic, address arithmetic
  and the AW/AR queue heads. A long round trip can dominate the delay even
  when the last LUT and register are adjacent. Check the reset launch to
  the hard controller and to every local queue after moving it.
- **PCIe** — Place the first HIP status captures near the hard IP, then
  inspect their replicas and downstream credit counters. In trial 24 the
  sampler stayed at `FF_X15_Y45_N8` while a counter copy moved. Routing
  consumed 3.629 ns of a 4.168 ns path. Fixing the sampler alone could
  not control the return route. See the [register sites](README.md#optional-internal-placement-experiments).
- **RAM and FIFOs** — Check the read pointer, empty flag and RAM address
  inputs together. In the other trial 24 failure, routing consumed 3.905 ns
  of 5.343 ns. Keep unrelated CDC synchronizers outside that placement group.

### Region experiment

Trial 11 used these two nonexclusive regions alongside two other regions.
Use one at a time with the synthesized hierarchy of your own design.

```tcl
set_instance_assignment -name PLACE_REGION "X56 Y55 X69 Y70" -to {p4_v2.codec_bank_commands|buffer_read_address.ar_pipe}
set_instance_assignment -name PLACE_REGION "X19 Y29 X39 Y52" -to {p4_v2.payload_dma|upload_cdc|writes|memory_rtl_0}
```

All 81 Bank A address registers and eight upload RAMs were inside their
regions. The Fitter ignored none of the four regions. Across the full
design, 44 old failures cleared, six persisted and 53 new ones appeared.
Distinct failing endpoints rose from 50 to 59. Placement effort and router
settings changed in the same run. Trial 12 dropped the regions and kept
the higher effort settings.

For each fit, verify the effective seed and effort in the Fitter report,
check ignored assignments and read back physical sites. Compare setup,
hold, recovery and removal at both slow and fast 0 °C and 100 °C corners.
Keep clock periods and exceptions fixed. Retain a region only if the full
design benefits across the comparison runs.
