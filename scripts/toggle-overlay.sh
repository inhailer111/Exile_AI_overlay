#!/usr/bin/env bash
# Bind this script to a Zorin OS / GNOME keyboard shortcut (e.g. Super+Z or Ctrl+Alt+Z):
#   bash "$HOME/Exile_AI_overlay/scripts/toggle-overlay.sh"
set -euo pipefail

export DISPLAY="${DISPLAY:-:0}"
export PATH="/usr/local/bin:/usr/bin:/bin:${PATH}"

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "${DIR}/data"
exec 2>>"${DIR}/data/toggle.log"

# Native GTK overlay toggle via SIGUSR1
if [[ -f "${DIR}/data/overlay.pid" ]]; then
  PID="$(cat "${DIR}/data/overlay.pid" || true)"
  if [[ -n "${PID}" ]] && kill -0 "${PID}" 2>/dev/null; then
    kill -USR1 "${PID}"
    exit 0
  fi
fi

# Chrome/Chromium fallback toggle via xdotool
if command -v xdotool >/dev/null 2>&1; then
  WIN_ID="$(xdotool search --name "Exile AI Overlay" 2>/dev/null | head -n1 || true)"
  if [[ -n "${WIN_ID}" ]]; then
    ACTIVE_ID="$(xdotool getactivewindow 2>/dev/null || true)"
    if [[ "${ACTIVE_ID}" == "${WIN_ID}" ]]; then
      xdotool windowminimize "${WIN_ID}" || true
    else
      xdotool windowactivate "${WIN_ID}" || true
    fi
    exit 0
  fi
fi

# Not running yet -> launch it
exec "${DIR}/launch-gfn-overlay.sh"
