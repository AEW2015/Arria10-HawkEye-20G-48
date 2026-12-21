#!/usr/bin/env bash
# Create the design sources needed by each openable Quartus project.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
pins="$root/board/hawkeye_5b23_locations.qsf"
build="$root/build"

open_project() {
    local project=$1 skills
    skills="$(dirname "$project")/skills"
    mkdir -p "$skills"
    cp -R "$root/.agents/skills/." "$skills/"
    printf 'Open %s%s\n' "$project" "${2:-}"
}

prepare_ddr4() {
    local profile=$1 seed=3 bank a b work
    work=$(mktemp -d "$build/ddr4-$profile.XXXXXXXX")
    for bank in a b; do
        local log="$work/bank-$bank.log"
        if ! TMPDIR="$work" HAWKEYE_PREPARE_ONLY=1 "$root/ddr4_probe/build_traffic_test.sh" \
            "$bank" "$pins" "$profile" --stress > "$log" 2>&1; then
            cat "$log" >&2
            echo "Inspect the generated logs under $work" >&2
            return 1
        fi
        local project
        project=$(sed -n 's/^HAWKEYE_PROJECT=//p' "$log")
        test -f "$project"
        if [[ $bank == a ]]; then a=$(dirname "$project"); else b=$(dirname "$project"); fi
    done
    python3 "$root/ddr4_probe/prepare_dual_traffic_test.py" "$a" "$b" "$work/project"
    printf 'set_global_assignment -name SEED %s\n' "$seed" >> "$work/project/ed_synth.qsf"
    if [[ $# == 2 ]]; then
        printf -v "$2" '%s' "$work/project"
    else
        open_project "$work/project/ed_synth.qpf"
    fi
}

prepare_native() {
    local sg_args work
    mkdir -p "$build"
    work=$(mktemp -d "$build/$1.XXXXXXXX")
    sg_args=()
    if [[ $1 == pcie-native-sg ]]; then sg_args+=(--sg); fi
    if ! "$root/pcie_native/generate_ip.sh" "$work" "${sg_args[@]}"; then
        echo "Inspect the generation logs under $work" >&2
        exit 1
    fi
    python3 "$root/pcie_native/prepare_project.py" "$work" "$pins" "${sg_args[@]}"
    if [[ $# == 2 ]]; then
        printf -v "$2" '%s' "$work"
    else
        open_project "$work/hawkeye_pcie_native.qpf"
    fi
}

case "${1:-}" in
    selftest)
        mkdir -p "$build"
        work=$(mktemp -d "$build/selftest.XXXXXXXX")
        prepare_ddr4 1600 ddr
        prepare_native pcie-native-sg pcie
        python3 -B "$root/selftest/prepare.py" "$ddr" "$pcie" "$work/project"
        open_project "$work/project/ed_synth.qpf"
        ;;
    clock) open_project "$root/clockchip_probe/clockchip_probe.qpf" ;;
    sfp)
        "$root/sfp_fabric_probe/generate_ip.sh" fabric
        "$root/sfp_fabric_probe/generate_ip.sh" gck0-156
        open_project "$root/sfp_fabric_probe/sfp_fabric_probe.qpf" " and select revision sfp_gck0_156"
        ;;
    ddr4-1600|ddr4-2400t)
        mkdir -p "$build"
        prepare_ddr4 "${1#ddr4-}"
        ;;
    pcie-native|pcie-native-sg)
        prepare_native "$1"
        ;;
    pcie-pio|pcie-dma)
        mode=${1#pcie-}
        mkdir -p "$build"
        work=$(mktemp -d "$build/pcie-$mode.XXXXXXXX")
        if ! "$root/pcie_probe/prepare_ip.sh" "$mode" "$work"; then
            echo "Inspect the generation logs under $work" >&2
            exit 1
        fi
        python3 "$root/pcie_probe/prepare_project.py" "$work" "$pins" --mode "$mode"
        open_project "$work/hawkeye_pcie.qpf"
        ;;
    *) echo "Usage: prepare.sh selftest|clock|sfp|ddr4-1600|ddr4-2400t|pcie-pio|pcie-dma|pcie-native|pcie-native-sg" >&2; exit 2 ;;
esac
