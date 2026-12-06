#!/usr/bin/env bash
# Standalone Arria 10 protocol Hard IP with a custom Avalon-ST application.
set -euo pipefail
part=10AX048E4F29E3SG
mkdir -p "${1:?Supply the project directory}"
work=$(cd "$1" && pwd)
cd "$work"
payload=128
if [[ ${2:-} == --sg ]]; then payload=256; fi
ip-deploy --part="$part" --component-name=altera_pcie_a10_hip \
    --output-directory="$work" --output-name=native_hip \
    --component-parameter=interface_type_hwtcl=Avalon-ST \
    --component-parameter=wrala_hwtcl=0 \
    '--component-parameter=port_type_hwtcl=Native endpoint' \
    '--component-parameter=pll_refclk_freq_hwtcl=100 MHz' \
    --component-parameter=multiple_packets_per_cycle_hwtcl=0 \
    --component-parameter=enable_devkit_conduit_hwtcl=0 \
    --component-parameter=enable_avst_reset_hwtcl=1 \
    --component-parameter=maximum_payload_size_hwtcl="$payload" \
    --component-parameter=device_id_hwtcl=41289 \
    '--component-parameter=bar0_type_hwtcl=32-bit non-prefetchable memory' \
    --component-parameter=bar0_address_width_hwtcl=12 \
    --component-parameter=bar2_address_width_hwtcl=0 \
    --component-parameter=bar2_type_hwtcl=Disabled > ip-deploy.log 2>&1
qsys-generate native_hip.ip --synthesis=SYSTEM_VERILOG --part="$part" \
    --bypass-quartus-project > qsys-generate.log 2>&1
test -s native_hip/native_hip.qip
