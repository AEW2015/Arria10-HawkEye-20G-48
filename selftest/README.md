# HawkEye quick hardware check

[Download HawkEye-Selftest.zip](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v2.0.0/HawkEye-Selftest.zip).
Extract it and keep `check.pyz` and `hawkeye.svf` together. The included
[expected-output.txt](expected-output.txt) shows both commands running
on the reference board, including progress and the Linux warning.

1. Fit the HawkEye-20G-480 **5B23** in a Gen3-capable slot with its matching
   single-rank, non-ECC 4 GiB ×64 DDR4 SO-DIMM. Use the 1Rx16 module geometry
   in the [memory project](../ddr4_probe/README.md). The board has 1 GiB of
   soldered memory on bank A. There is no automatic SPD check.
2. Power the board. Connect **one USB-Blaster I** (`09fb:6001`) to JTAG.
   Close other JTAG clients and stop all PCIe users. Use this only on a
   dedicated idle card, including when the cable is on a different computer.
3. From the extracted folder, run the command below.

```sh
python3 check.pyz
```

**The command replaces the FPGA SRAM image, interrupts the PCIe link,
changes the Si5338 volatile profile and overwrites both memory banks.**
It leaves the self-test running. It never writes configuration flash or
clock-chip NVM. Power cycling returns the board to its normal startup state.

## One-time system setup

Use Python 3.9 or newer on Linux and openFPGALoader 0.13.1 with USB-Blaster
support. The Python archive uses only the standard library. The check needs no
Quartus installation, custom kernel module or pip packages. Use a normal account with USB access.

* On Raspberry Pi OS 13 Trixie, run `sudo apt install python3 openfpgaloader`.
  This assumes a Pi 5 with its PCIe port already working at Gen3 ×1.
* On AlmaLinux 9 x86-64, check `openFPGALoader -V`. If missing, follow
  the [loader and USB permissions instructions](../bringup/README.md#optional-usb-jtag-on-almalinux-98).
* If USB access is denied, check the installed udev rule for `09fb:6001`.
  Reconnect the idle cable after installing the rule and log in again
  after adding yourself to the appropriate group.

## What the screen means

The loader prints elapsed time every 15 seconds. The FPGA starts all
engines once it is configured. The script prints memory progress in
MiB and a final verdict. To save a report use `python3 check.pyz --json run.json`
with a new filename. Use `python3 check.pyz --status` to reread the resident
test without programming or restarting the memory engines.

| Check | Pass condition |
| --- | --- |
| JTAG | One TAP, ID `02E240DD`, capture-IR, three BYPASS patterns, matching image USERCODE and monitor signature |
| CLK | Si5338A at `0x71`, ID `0x26`, verified profile and PLL lock at startup. Both DDR reference counters measure 200 MHz within 1% against the board's 125 MHz clock. |
| DDR A | Onboard DDR4-1600 trains and verifies four passes over 1 GiB for 4,096 MiB total |
| DDR B | SO-DIMM DDR4-1600 trains and verifies four passes over 4 GiB for 16,384 MiB total |
| PCIe | Link up in L0 at Gen3 ×1, ×2, ×4 or ×8 with 30 consecutive matching samples |
| Linux | Matching local endpoint and upstream speed and width, live and cached `1172:a149`, matching assigned 4 KiB BAR0 and idle function |

The [memory engine](../ddr4_probe/native_memory_test.sv) writes and reads
alternating patterns and their inverse, then an address and lane pattern
and its inverse. Cumulative MiB counts reflect four passes over each bank.
The BIST reports the first failing burst and word mask where available.

**A Linux WARNING is separate from the FPGA link result.** Linux can cache
the old ID or BARs after an SRAM load. Do not start transfers on an unverified
endpoint. On a dedicated host, a controlled warm reboot with the FPGA
still configured can refresh enumeration. Then run `python3 check.pyz --status`.
If the board lost power, run the full command again. On a separate USB
computer, check enumeration on the actual PCIe host. This script never
rescans the bus, forces a reboot or changes driver bindings. It tests the
link and configuration, without measuring DMA throughput.

Exit code 0 means all four FPGA checks passed. Automation that requires
host access should also require `host.status == "PASS"` in the JSON.
Exit code 1 means failure or a stopped run, 2 means invalid arguments,
and 130 means interrupted. If an active card, driver, recovery hold or
unreadable endpoint blocks programming, verify that the card is idle
and the previous operation has finished before retrying.

## Build and test from source

For the offline Python tests run `python3 -B -m unittest discover -s selftest/sim`.
With Verilator and a C++ compiler installed, `selftest/sim/run.sh` also exercises
the clock sequencer at the I²C pins and all 16 virtual JTAG instructions.

Use licensed Quartus Prime Pro 26.3 with Arria 10 support to rebuild.
From the repository root, run these commands in Bash.

```sh
set -eo pipefail
root=$PWD
./scripts/prepare.sh selftest | tee prepare-selftest.log
project=$(sed -n 's/^Open //p' prepare-selftest.log | tail -n 1)
test -f "$project"
cd "$(dirname "$project")"
quartus_sh --flow compile ed_synth -c ed_synth 2>&1 | tee compile.log
python3 "$root/selftest/audit.py" . compile.log
```

Review the routed timing, DDR margins, I/O standards, asynchronous
PERST input and transceiver warnings. Convert only a reviewed build.

```sh
quartus_cpf -c -q 24.0MHz -g 1.8 -n p output_files/ed_synth.sof raw.svf
python3 "$root/selftest/package.py" raw.svf release
(cd release && sha256sum -c SHA256SUMS)
```

The builder checks the programming sequence, strips build paths,
unwraps the configuration shift and adds an IDCODE guard and TAP reset.
It embeds the resulting SHA-256 and USERCODE into the launcher.
The script sends short read-only JTAG scans after the single programming
operation. openFPGALoader 0.13.1 prints captured TDO on a comparison mismatch.
Only a dedicated register read accepts that exact diagnostic format with
the expected four framed bytes. Final pass flags, coverage and link state
require successful comparisons. [See hardware results](RESULTS.md).
