#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
project=$("$root/scripts/prepare.sh" "pcie-${1:-dma}")
printf '%s\n' "$project"
cd "$(dirname "${project#Open }")"
quartus_sh --flow compile hawkeye_pcie
