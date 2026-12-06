#!/usr/bin/env bash
# Run inside Quartus Prime Pro 26.3 with the Arria 10 device files and license.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 4 || ( $1 != a && $1 != b ) || ( $# == 4 && $4 != --stress ) ]]; then
    echo "Usage: build_traffic_test.sh a|b /path/to/he20g_480_empty.qsf [1600|2400|2400t|2400t-margin] [--stress]" >&2
    exit 2
fi

bank=$1
profile=${3:-1600}
stress=${4:-}
timing_args=()
case "$profile" in
    1600) memory_mhz=800; ref_mhz=200; speed_bin=1600; default_ref=false ;;
    2400|2400t|2400t-margin) memory_mhz=1200; ref_mhz=300; speed_bin=2400; default_ref=true ;;
    *) echo "Unsupported test profile $profile" >&2; exit 2 ;;
esac
if [[ "$profile" == 2400t* ]]; then
    timing_args=(
        --component-parameter=MEM_DDR4_READ_DBI=false
        --component-parameter=MEM_DDR4_TCL=17
        --component-parameter=MEM_DDR4_TRCD_NS=14.16
        --component-parameter=MEM_DDR4_TRP_NS=14.16
        --component-parameter=MEM_DDR4_TRAS_NS=32
    )
fi
if [[ "$profile" == 2400t-margin ]]; then
    interface_id=0
    if [[ "$bank" == b ]]; then interface_id=1; fi
    timing_args+=(
        --component-parameter=DIAG_DDR4_EXPORT_SEQ_AVALON_SLAVE=CAL_DEBUG_EXPORT_MODE_JTAG
        --component-parameter=DIAG_DDR4_INTERFACE_ID="$interface_id"
    )
fi
default_seed=1
if [[ "$bank" == b && "$profile" != 1600 ]]; then
    default_seed=3
fi
seed=${HAWKEYE_DDR4_FIT_SEED:-$default_seed}
if [[ "$seed" != +([0-9]) ]]; then
    echo "HAWKEYE_DDR4_FIT_SEED must be an integer" >&2
    exit 2
fi
vendor_qsf=$(realpath "$2")
source_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
part=10AX048E4F29E3SG
work=$(mktemp -d "${TMPDIR:-/tmp}/hawkeye-ddr4-$bank.XXXXXXXX")
echo "HawkEye Bank $bank build directory $work"

case "$bank" in
    a) form=DISCRETE; width=32; rows=15; reference=feedback ;;
    b) form=SODIMM; width=64; rows=16; reference=external ;;
esac

ip-deploy --part="$part" --component-name=altera_emif \
    --output-directory="$work" --output-name=bank_b_emif \
    --component-parameter=PROTOCOL_ENUM=PROTOCOL_DDR4 \
    --component-parameter=PHY_DDR4_MEM_CLK_FREQ_MHZ="$memory_mhz" \
    --component-parameter=PHY_DDR4_DEFAULT_REF_CLK_FREQ="$default_ref" \
    --component-parameter=PHY_DDR4_USER_REF_CLK_FREQ_MHZ="$ref_mhz" \
    --component-parameter=PHY_DDR4_USER_PLL_REF_CLK_IO_STD_ENUM=IO_STD_CMOS_12 \
    --component-parameter=MEM_DDR4_FORMAT_ENUM="MEM_FORMAT_$form" \
    --component-parameter=MEM_DDR4_DQ_WIDTH="$width" \
    --component-parameter=MEM_DDR4_DQ_PER_DQS=8 \
    --component-parameter=MEM_DDR4_RANKS_PER_DIMM=1 \
    --component-parameter=MEM_DDR4_CK_WIDTH=1 \
    --component-parameter=MEM_DDR4_CKE_PER_DIMM=1 \
    --component-parameter=MEM_DDR4_ROW_ADDR_WIDTH="$rows" \
    --component-parameter=MEM_DDR4_COL_ADDR_WIDTH=10 \
    --component-parameter=MEM_DDR4_BANK_ADDR_WIDTH=2 \
    --component-parameter=MEM_DDR4_BANK_GROUP_WIDTH=1 \
    --component-parameter=MEM_DDR4_ALERT_PAR_EN=false \
    --component-parameter=MEM_DDR4_MIRROR_ADDRESSING_EN=false \
    --component-parameter=MEM_DDR4_SPEEDBIN_ENUM="DDR4_SPEEDBIN_$speed_bin" \
    --component-parameter=MEM_DDR4_TRFC_NS=350 \
    --component-parameter=BOARD_DDR4_BRD_SKEW_WITHIN_DQS_NS=0.010 \
    --component-parameter=BOARD_DDR4_BRD_SKEW_WITHIN_AC_NS=0.045 \
    --component-parameter=BOARD_DDR4_SKEW_BETWEEN_DQS_NS=0.070 \
    --component-parameter=CTRL_DDR4_ECC_EN=false \
    "${timing_args[@]}" > "$work/deploy.log" 2>&1
qsys-generate "$work/bank_b_emif.ip" --example-design --part="$part" \
    --bypass-quartus-project > "$work/example.log" 2>&1

cd "$work/bank_b_emif_example_design/bank_b_emif_example_design/qii"
python3 "$source_dir/prepare_traffic_test.py" "$PWD" "$vendor_qsf" "$bank" "$reference" --ref-mhz "$ref_mhz"
if [[ -n "$stress" ]]; then
    python3 "$source_dir/prepare_native_test.py" "$PWD" --stress-ref-mhz "$ref_mhz"
elif [[ "$profile" != 1600 ]]; then
    python3 "$source_dir/prepare_native_test.py" "$PWD"
fi
if [[ "$bank" == a ]]; then
    ip-deploy --part="$part" --component-name=altera_iopll --output-directory="$PWD" \
        --output-name=memory_ref_iopll --component-parameter=gui_reference_clock_frequency=125.0 \
        --component-parameter=gui_output_clock_frequency0="$ref_mhz" > "$work/clock-ip.log" 2>&1
    qsys-generate "$PWD/memory_ref_iopll.ip" --synthesis=SYSTEM_VERILOG --part="$part" \
        --bypass-quartus-project >> "$work/clock-ip.log" 2>&1
fi

if [[ "$seed" != 1 ]]; then
    printf 'set_global_assignment -name SEED %s\n' "$seed" >> ed_synth.qsf
fi
if [[ ${HAWKEYE_PREPARE_ONLY:-0} == 1 ]]; then
    printf 'HAWKEYE_PROJECT=%s/ed_synth.qpf\n' "$PWD"
    exit 0
fi
quartus_sh --flow compile ed_synth -c ed_synth > "$work/compile.log" 2>&1
if [[ "$profile" != 1600 || -n "$stress" ]]; then
    timing_log="$work/compile.log"
    if [[ $(grep -c 'Worst-case .* slack is ' "$timing_log") -lt 5 ]] ||
       grep -Eq 'Worst-case .* slack is -|Ignored create_clock|could not be matched|contains zero objects|332049|332174' "$timing_log"; then
        echo "Fabric timing failed or could not be verified. See $timing_log" >&2
        exit 1
    fi
    if grep -q 'DDR Timing requirements not met' "$timing_log"; then
        echo "Modeled external DDR timing has violations. See $timing_log" >&2
    fi
fi
sof=ed_synth.sof
if [[ ! -s "$sof" ]]; then
    sof=output_files/ed_synth.sof
fi
test -s "$sof"
if [[ -n "$stress" ]]; then
    profile="$profile-stress"
elif [[ "$profile" == 1600 ]]; then
    profile="$reference"
else
    profile="$profile-native"
fi
install -m 644 "$sof" "$source_dir/hawkeye-memory-bank-$bank-$profile.sof"
