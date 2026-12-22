#!/usr/bin/env bash
# Automatically installs clean no-space shortcuts in ~/.local/bin,
# registers Super+X (HUD), Ctrl+Alt+X (Antigravity Chat), and Ctrl+Alt+D (GFN Tooltip Price Check)
# in Zorin OS / GNOME, and restarts the Exile AI server & Chromium HUD!
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HUD_BINDING="${1:-<Super>x}"
CHAT_BINDING="${2:-<Primary><Alt>x}"
CAPTURE_BINDING="${3:-<Primary><Alt>d}"

echo "1. Creating clean no-space launcher links in ~/.local/bin ..."
mkdir -p "${HOME}/.local/bin"
ln -sf "${DIR}/scripts/toggle-overlay.sh" "${HOME}/.local/bin/exile-hud"
ln -sf "${DIR}/scripts/toggle-antigravity-popup.sh" "${HOME}/.local/bin/exile-chat"
ln -sf "${DIR}/scripts/capture-tooltip.sh" "${HOME}/.local/bin/exile-pricecheck"

if command -v gsettings >/dev/null 2>&1; then
  echo "2. Registering GNOME / Zorin OS shortcuts (${HUD_BINDING}, ${CHAT_BINDING}, ${CAPTURE_BINDING}) ..."
  SCHEMA="org.gnome.settings-daemon.plugins.media-keys"
  BASE_PATH="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"
  HUD_PATH="${BASE_PATH}/exile-ai-hud/"
  CHAT_PATH="${BASE_PATH}/exile-ai-chat/"
  CAP_PATH="${BASE_PATH}/exile-ai-pricecheck/"

  python3 - "${SCHEMA}" "${HUD_PATH}" "${CHAT_PATH}" "${CAP_PATH}" <<'PY'
import ast, subprocess, sys
schema, hud_p, chat_p, cap_p = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
raw = subprocess.check_output(["gsettings", "get", schema, "custom-keybindings"], text=True).strip()
if raw.startswith("@as"):
    current = []
else:
    current = list(ast.literal_eval(raw))
for p in (hud_p, chat_p, cap_p):
    if p not in current:
        current.append(p)
subprocess.check_call(["gsettings", "set", schema, "custom-keybindings", str(current)])
PY

  gsettings set "${SCHEMA}.custom-keybinding:${HUD_PATH}" name "Exile AI HUD"
  gsettings set "${SCHEMA}.custom-keybinding:${HUD_PATH}" command "${HOME}/.local/bin/exile-hud"
  gsettings set "${SCHEMA}.custom-keybinding:${HUD_PATH}" binding "${HUD_BINDING}"

  gsettings set "${SCHEMA}.custom-keybinding:${CHAT_PATH}" name "Exile AI Antigravity Chat"
  gsettings set "${SCHEMA}.custom-keybinding:${CHAT_PATH}" command "${HOME}/.local/bin/exile-chat"
  gsettings set "${SCHEMA}.custom-keybinding:${CHAT_PATH}" binding "${CHAT_BINDING}"

  gsettings set "${SCHEMA}.custom-keybinding:${CAP_PATH}" name "Exile AI GFN Price Check"
  gsettings set "${SCHEMA}.custom-keybinding:${CAP_PATH}" command "${HOME}/.local/bin/exile-pricecheck"
  gsettings set "${SCHEMA}.custom-keybinding:${CAP_PATH}" binding "${CAPTURE_BINDING}"

  echo "   Registered:"
  echo "     ${HUD_BINDING}     -> ${HOME}/.local/bin/exile-hud"
  echo "     ${CHAT_BINDING}    -> ${HOME}/.local/bin/exile-chat"
  echo "     ${CAPTURE_BINDING} -> ${HOME}/.local/bin/exile-pricecheck"
fi

echo "3. Restarting Exile AI server & Chromium HUD ..."
kill "$(cat "${DIR}/data/server.pid" 2>/dev/null || true)" 2>/dev/null || true
kill "$(cat "${DIR}/data/overlay.pid" 2>/dev/null || true)" 2>/dev/null || true
sleep 0.4
"${DIR}/launch-gfn-overlay.sh"

echo ""
echo "All set! Hotkeys ready (customizable anytime in Setup -> Global Hotkeys):"
echo "  F8 or Ctrl+Alt+D   -> Automated GFN Tooltip Capture & Live Price Check!"
echo "  Super+X or F9      -> Toggle Exile AI HUD"
echo "  Ctrl+Alt+X or F10  -> Toggle Antigravity Chat Popup"
