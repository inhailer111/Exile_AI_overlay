#!/usr/bin/env bash
# Toggle/Focus PoB Redux cleanly over GeForce Now (or launch it tuned if not running yet).
set -euo pipefail

export DISPLAY="${DISPLAY:-:0}"
export PATH="/usr/local/bin:/usr/bin:/bin:${PATH}"

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if command -v wmctrl >/dev/null 2>&1 && command -v xdotool >/dev/null 2>&1; then
  WIN_HEX="$(wmctrl -lx 2>/dev/null | awk 'tolower($3) ~ /pob-redux|pobredux/ || tolower($0) ~ /pob redux/ {print $1; exit}')"
  if [[ -n "${WIN_HEX}" ]]; then
    WIN_DEC=$((WIN_HEX))
    ACTIVE_DEC="$(xdotool getactivewindow 2>/dev/null || echo 0)"
    if [[ "${ACTIVE_DEC}" == "${WIN_DEC}" ]]; then
      xdotool windowminimize "${WIN_DEC}" || true
    else
      wmctrl -i -r "${WIN_HEX}" -b add,above 2>/dev/null || true
      xdotool windowactivate --sync "${WIN_DEC}" 2>/dev/null || wmctrl -i -a "${WIN_HEX}" 2>/dev/null || true
    fi
    exit 0
  fi
fi

# Not running yet -> launch hardware-tuned PoB Redux
exec "${DIR}/scripts/launch-pob-tuned.sh" "$@"
