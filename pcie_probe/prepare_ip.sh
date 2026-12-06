#!/usr/bin/env bash
# Migrate locally installed Altera PCIe reference IP to Quartus Pro.
set -euo pipefail
if [[ $# != 2 || ( $1 != pio && $1 != dma ) ]]; then
    echo "Usage: prepare_ip.sh pio|dma OUTPUT_DIRECTORY" >&2
    exit 2
fi
mode=$1
mkdir -p "$2"
work=$(cd "$2" && pwd)
quartus=$(dirname "$(dirname "$(realpath "$(command -v quartus_sh)")")")
examples="$quartus/../ip/altera/altera_pcie/altera_pcie_a10_ed/example_design/a10"
part=10AX048E4F29E3SG
cd "$work"
case "$mode" in
    pio)
        system=hawkeye_pio
        sed 's/name="device_id_hwtcl" value="0"/name="device_id_hwtcl" value="41288"/' \
            "$examples/ep_g3x8_ast_pio.qsys" > legacy.qsys
        ;;
    dma)
        system=hawkeye_dma
        cp "$examples/ep_g3x8_avmm256_integrated.qsys" legacy.qsys
        ;;
esac
cat > convert.tcl <<TCL
package require qsys
set_project_property DEVICE $part
set_project_property DEVICE_FAMILY {Arria 10}
save_system $system.qsys
TCL
qsys-script --system-file=legacy.qsys --script=convert.tcl > convert.log 2>&1
qsys-generate "$system.qsys" --synthesis=SYSTEM_VERILOG --part="$part" \
    --bypass-quartus-project > generate.log 2>&1
test -s "$system/synth/$system.v"
