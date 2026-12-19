# Live results for the single-image test

[Read the full terminal output for both commands](expected-output.txt).

The [program run](results/first-run.json) used the release `check.pyz` and
`hawkeye.svf` on the same Linux x86-64 host as the PCIe slot. The board
was a 5B23 with the 4 GiB SO-DIMM. The USB-Blaster I was driven by
openFPGALoader 0.13.1. The run started on 19 December 2026 at 00:25:35 UTC
and ended at 00:29:24 UTC. **One load took 188.3 seconds. The full run
took 3 minutes 49 seconds.**

| Check | Result | Measurement |
| --- | --- | --- |
| JTAG | PASS | `02E240DD`, capture-IR `01` and BYPASS lengths 32, 32 and 1,024 bits |
| CLK | PASS | Si5338 ID `0x26`, locked at setup |
| DDR A | PASS | 200.000 MHz reference, calibrated, 4,096 MiB verified in four passes |
| DDR B | PASS | 200.000 MHz reference, calibrated, 16,384 MiB verified in four passes |
| PCIe link | PASS | Gen3 ×8 in L0, 30/30 samples, monitor `0x7F0F` |
| Linux enumeration | WARNING | Live `1172:a149`, Linux retained the prior PIO ID `1172:a148` |

The [status recheck](results/recheck.json) returned the same measurements
and warning without reprogramming. The idle function had no driver and
command register `0x0`. A Linux warning means that the current BAR mapping
has not been verified. Leave host transfers stopped until enumeration
has been refreshed and checked. No BAR traffic or DMA bandwidth was
measured in this test.

## Image and timing

The kit contains one SRAM configuration with USERCODE `153C949B` and
monitor signature `48454231`. Both JSON files identify the same SVF by
SHA-256. Quartus Prime Pro 26.3 build 114 fitted the design to
`10AX048E4F29E3SG`. The routed timing report contains 130 clocks, zero
illegal clocks and zero unconstrained clocks. Minimum slack on analyzed
paths was +0.192 ns setup, +0.019 ns hold, +2.110 ns recovery,
+0.155 ns removal and +0.124 ns pulse width. The asynchronous PERST
input is partially constrained. The two memory reference pins used
the board override of 1.2 V on D15 and L3. Eight of twelve transceiver
channels are used in each direction.

## Platform coverage

The live test ran on AlmaLinux 9.8 x86-64 with Python 3.9.
The ARM64 and ARM32 Trixie checks used emulated Python 3.13.5 and
openFPGALoader 0.13.1. On each architecture the release launcher opened,
the loader listed USB-Blaster I, and 17 offline checker and Linux
enumeration tests passed. Gen3 ×1, ×2 and ×4 were covered by simulation.
A physical Raspberry Pi and narrower PCIe links remain untested with
this image.
