# Dual-bank DDR4 stress test

The 5B23 reference image exercises the onboard **1 GiB ×32 Bank A** and the
**4 GiB ×64 Bank B** non-ECC SO-DIMM. Both are single-rank in this design.
Check the installed SO-DIMM's SPD for capacity, width and rank count before
using the example. An 8 GiB module can be single-rank or dual-rank. Match
the EMIF geometry to the module. The test overwrites both banks.

## GX480 memory clocks

Bank A supports up to 933 MHz DRAM CK. Bank B defaults to 800 MHz.
Older Bank B EMIF flows had a timing analysis limitation above 800 MHz,
including at 933 MHz. Its applicability to Quartus Pro 26.3 is unverified.
Keep all reported timing violations open until resolved.

DDR4-1600 uses 800 MHz DRAM CK. The experimental DDR4-2400T profile
uses 1200 MHz DRAM CK on both banks, above the documented 933 MHz
range. The 200 and 300 MHz clocks below are EMIF reference inputs.

## Hard IP and custom logic

The Arria 10 EMIF implements the DDR4 controller and PHY, including
calibration, command timing, refresh and data capture. The
[custom stress engine](native_memory_test.sv) drives each bank's native
Avalon-MM interface, generates the test patterns and compares read data.
The [native wrapper generator](prepare_native_test.py) connects the engine
to each EMIF, and the [dual-bank wrapper generator](prepare_dual_traffic_test.py)
combines both interfaces in one Quartus project.
The [controller generation script](build_traffic_test.sh) configures the
hard EMIF for the board's geometry and reference-clock profile.

From the repository root, run `./scripts/prepare.sh ddr4-1600` or
`./scripts/prepare.sh ddr4-2400t`. Open the printed **ed_synth.qpf** in
Quartus Prime Pro 26.3, compile it, and load the generated SOF through
Quartus Programmer.

| Profile | Bank A EMIF reference | Bank B EMIF reference |
| --- | --- | --- |
| DDR4-1600 | 200 MHz via AA16 → FPGA I/O PLL → E15 → D15 | 200 MHz from Si5338 CLK3 → L3 |
| DDR4-2400T | 300 MHz via the same PLL and feedback path | 300 MHz from Si5338 CLK3 → L3 |

Run the pair of commands that matches the loaded image.

```sh
# DDR4-1600
quartus_stp -t ddr4_probe/setup_bank_b_clock.tcl dual-stress
quartus_stp -t ddr4_probe/read_memory_stress.tcl 1600

# DDR4-2400T
quartus_stp -t ddr4_probe/setup_bank_b_clock.tcl dual-2400-stress
quartus_stp -t ddr4_probe/read_memory_stress.tcl 2400t
```

Expect `HAWKEYE_FULL_SPAN_PASS` with four patterns verified across each bank.
The totals are 4,096 MiB for Bank A and 16,384 MiB for Bank B. DDR4-2400T
passed full-capacity testing on the reference board. Its modeled external
timing has negative margins, and physical read/write windows remain
unmeasured. See the [clock diagram](../README.md#board-clock-paths),
[fitted pin map](2400t-reference-pins.csv), and
[validation results](../evidence/VALIDATION.md).
