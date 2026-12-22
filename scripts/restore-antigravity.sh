#!/usr/bin/env bash
# Restore Antigravity back to normal opaque, non-pinned desktop window mode.
set -euo pipefail

WIN_HEX="$(wmctrl -lx 2>/dev/null | awk 'tolower($3) ~ /antigravity/ && tolower($0) !~ /exile ai overlay/ {print $1; exit}')"
if [[ -z "${WIN_HEX}" ]]; then
  WIN_HEX="$(wmctrl -lx 2>/dev/null | awk 'tolower($0) ~ /exile ai/ && tolower($3) !~ /terminal|chrome|firefox|brave/ && tolower($0) !~ /exile ai overlay/ {print $1; exit}')"
fi

if [[ -z "${WIN_HEX}" ]]; then
  echo "Antigravity window not found." >&2
  exit 1
fi

wmctrl -i -r "${WIN_HEX}" -b remove,above,sticky 2>/dev/null || true
if command -v xprop >/dev/null 2>&1; then
  xprop -id "${WIN_HEX}" -f _MOTIF_WM_HINTS 32c -set _MOTIF_WM_HINTS "0x2, 0x0, 0x1, 0x0, 0x0" 2>/dev/null || true
  xprop -id "${WIN_HEX}" -remove _NET_WM_WINDOW_OPACITY 2>/dev/null || true
fi
wmctrl -i -r "${WIN_HEX}" -b add,maximized_vert,maximized_horz 2>/dev/null || true
wmctrl -i -a "${WIN_HEX}" 2>/dev/null || true
echo "Restored Antigravity to normal window mode."
