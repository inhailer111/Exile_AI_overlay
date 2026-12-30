#!/usr/bin/env bash
# Toggle THIS Antigravity window as a compact, always-on-top, translucent popup over GeForce Now.
# Bind this script to a Zorin OS / GNOME keyboard shortcut (e.g. Super+X or Ctrl+Alt+X):
#   bash "$HOME/Exile_AI_overlay/scripts/toggle-antigravity-popup.sh"
set -euo pipefail

export DISPLAY="${DISPLAY:-:0}"
export PATH="/usr/local/bin:/usr/bin:/bin:${PATH}"

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "${DIR}/data"
exec 2>>"${DIR}/data/toggle.log"

POPUP_WIDTH="${EXILE_POPUP_WIDTH:-560}"
POPUP_OPACITY="${EXILE_POPUP_OPACITY:-0.94}"
FRAMELESS="${EXILE_POPUP_FRAMELESS:-1}"

for tool in wmctrl xdotool; do
  if ! command -v "${tool}" >/dev/null 2>&1; then
    echo "Missing '${tool}'. Install with: sudo apt install wmctrl xdotool x11-utils" >&2
    exit 1
  fi
done

find_antigravity_win() {
  # 1. Prefer matching WM_CLASS containing antigravity (exact app match)
  local hex_id
  hex_id="$(wmctrl -lx 2>/dev/null | awk 'tolower($3) ~ /antigravity/ && tolower($0) !~ /exile ai overlay/ {print $1; exit}')"
  if [[ -n "${hex_id}" ]]; then
    echo $((hex_id))
    return 0
  fi

  # 2. Fallback: match window title containing Antigravity (excluding our HUD overlay & terminals)
  hex_id="$(wmctrl -lx 2>/dev/null | awk 'tolower($0) ~ /antigravity/ && tolower($3) !~ /terminal|chrome|firefox|brave/ && tolower($0) !~ /exile ai overlay/ {print $1; exit}')"
  if [[ -n "${hex_id}" ]]; then
    echo $((hex_id))
    return 0
  fi

  # 3. Fallback: match workspace title "Exile AI" in Electron/Code-style window
  hex_id="$(wmctrl -lx 2>/dev/null | awk 'tolower($0) ~ /exile ai/ && tolower($3) !~ /terminal|chrome|firefox|brave/ && tolower($0) !~ /exile ai overlay/ {print $1; exit}')"
  if [[ -n "${hex_id}" ]]; then
    echo $((hex_id))
    return 0
  fi

  return 1
}

WIN_DEC="$(find_antigravity_win || true)"
if [[ -z "${WIN_DEC}" ]]; then
  echo "Could not find an open Antigravity window." >&2
  echo "Tip: check window names with: wmctrl -lx" >&2
  exit 1
fi

WIN_HEX="$(printf '0x%08x' "${WIN_DEC}")"
ACTIVE_DEC="$(xdotool getactivewindow 2>/dev/null || echo 0)"

# If Antigravity is currently focused -> hide it back to GeForce Now
if [[ "${ACTIVE_DEC}" == "${WIN_DEC}" ]]; then
  xdotool windowminimize "${WIN_DEC}" || true
  exit 0
fi

# Otherwise -> pop Antigravity onto the right side of the screen as a sleek popup HUD
read -r SCR_W SCR_H < <(xdotool getdisplaygeometry 2>/dev/null || echo "1920 1080")
W="${POPUP_WIDTH}"
if (( W > SCR_W - 60 )); then
  W=$(( SCR_W - 60 ))
fi
H=$(( SCR_H * 86 / 100 ))
X=$(( SCR_W - W - 20 ))
Y=$(( (SCR_H - H) / 2 ))

# Unmaximize so it can resize cleanly into popup geometry
wmctrl -i -r "${WIN_HEX}" -b remove,maximized_vert,maximized_horz 2>/dev/null || true
wmctrl -i -r "${WIN_HEX}" -b add,above,sticky 2>/dev/null || true

# Apply clean frameless HUD style + subtle X11 translucency if xprop is available
if command -v xprop >/dev/null 2>&1; then
  if [[ "${FRAMELESS}" == "1" ]]; then
    xprop -id "${WIN_HEX}" -f _MOTIF_WM_HINTS 32c -set _MOTIF_WM_HINTS "0x2, 0x0, 0x0, 0x0, 0x0" 2>/dev/null || true
  fi
  OPAC_HEX="$(python3 -c "v=max(0.45,min(1.0,float('${POPUP_OPACITY}'))); print(hex(int(0xffffffff * v)))")"
  xprop -id "${WIN_HEX}" -f _NET_WM_WINDOW_OPACITY 32c -set _NET_WM_WINDOW_OPACITY "${OPAC_HEX}" 2>/dev/null || true
fi

# Position, raise, and focus so you can type immediately
xdotool windowmap "${WIN_DEC}" 2>/dev/null || true
wmctrl -i -r "${WIN_HEX}" -e "0,${X},${Y},${W},${H}" 2>/dev/null || true
xdotool windowactivate --sync "${WIN_DEC}" 2>/dev/null || wmctrl -i -a "${WIN_HEX}" 2>/dev/null || true
