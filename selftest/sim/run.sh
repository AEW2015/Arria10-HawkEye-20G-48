#!/usr/bin/env bash
# Offline tests. No board, JTAG service or Quartus project is required.
set -euo pipefail
cd "$(dirname "$0")/../.."
python3 -B -m unittest discover -s selftest/sim
mkdir -p build
tmp=$(mktemp -d build/selftest-sim.XXXXXXXX)
verilator --binary --timing --timescale 1ns/1ps --top-module clock_init_tb \
    --Mdir "$tmp/clock" clockchip_probe/i2c_read_byte.sv selftest/clock_init.sv selftest/sim/clock_init_tb.sv
for mode in {0..10}; do "$tmp/clock/Vclock_init_tb" +CASE="$mode"; done
verilator --binary --timing --timescale 1ns/1ps --top-module monitor_tb \
    --Mdir "$tmp/monitor" selftest/monitor.sv selftest/sim/monitor_tb.sv
"$tmp/monitor/Vmonitor_tb"
