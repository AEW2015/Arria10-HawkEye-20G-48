#!/usr/bin/env bash
# Run with Quartus Prime Pro 26.3 and an Arria 10-capable license.
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ip_dir=$project_dir/ip
part=10AX048E4F29E3SG
variant=${1:-fabric}
case "$variant" in
    fabric)
        ref_freq=156.25
        phy_preset=10GBASE-R
        names=(board_ref_iopll loopback_phy loopback_atx loopback_reset)
        ;;
    gck0-156)
        ref_freq=156.25
        ip_dir=$ip_dir/gck0_156
        names=(loopback_atx)
        ;;
    gck0-644)
        ref_freq=644.53125
        phy_preset="10GBASE-R Low Latency"
        ip_dir=$ip_dir/gck0_644
        names=(loopback_phy loopback_atx)
        ;;
    *) echo "Usage: $0 [fabric|gck0-156|gck0-644]" >&2; exit 2 ;;
esac
mkdir -p "$ip_dir"

if [[ $variant == fabric ]]; then
    ip-deploy --part="$part" --component-name=altera_iopll \
        --output-directory="$ip_dir" --output-name=board_ref_iopll \
        --component-parameter=gui_reference_clock_frequency=125.0 \
        --component-parameter=gui_output_clock_frequency0="$ref_freq"

    ip-deploy --part="$part" --component-name=altera_xcvr_reset_control \
        --output-directory="$ip_dir" --output-name=loopback_reset \
        --component-parameter=SYS_CLK_IN_MHZ=125 \
        --component-parameter=T_TX_ANALOGRESET=70000 \
        --component-parameter=T_TX_DIGITALRESET=70000 \
        --component-parameter=T_RX_ANALOGRESET=70000
fi
if [[ $variant != gck0-156 ]]; then
    ip-deploy --part="$part" --component-name=altera_xcvr_native_a10 \
        --output-directory="$ip_dir" --output-name=loopback_phy \
        --preset="$phy_preset" \
        --component-parameter=set_cdr_refclk_freq="$ref_freq" \
        --component-parameter=rcfg_enable=1
fi

atx_options=()
if [[ $variant == gck0-156 ]]; then
    atx_options+=(--component-parameter=enable_ext_lockdetect_ports=1)
fi
ip-deploy --part="$part" --component-name=altera_xcvr_atx_pll_a10 \
    --output-directory="$ip_dir" --output-name=loopback_atx \
    --component-parameter=set_output_clock_frequency=5156.25 \
    --component-parameter=set_auto_reference_clock_frequency="$ref_freq" "${atx_options[@]}"

for name in "${names[@]}"; do
    qsys-generate "$ip_dir/$name.ip" --synthesis=SYSTEM_VERILOG \
        --part="$part" --bypass-quartus-project
    for output in "$ip_dir/$name/$name.qip" "$ip_dir/$name/synth/$name.v"; do
        test -s "$output"
    done
done
