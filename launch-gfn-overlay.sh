#!/usr/bin/env bash
# Launch Exile AI as a fast Chromium/Electron always-on-top HUD for GeForce Now / Borderless Steam
# (Falls back cleanly to GTK3/WebKit2GTK or system Chrome if Electron isn't installed.)
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${EXILE_AI_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"
mkdir -p "${DIR}/data"

# Include nvm Node on PATH when launched from Desktop shortcut / Zorin hotkey
NVM_NODE_BIN="$(ls -d "${HOME}"/.nvm/versions/node/*/bin 2>/dev/null | sort -V | tail -n1 || true)"
if [[ -n "${NVM_NODE_BIN}" ]]; then
  export PATH="${NVM_NODE_BIN}:${PATH}"
fi

# 1. Start local server in background if not already running
if ! curl -fsS "${URL}/api/health" >/dev/null 2>&1; then
  nohup python3 "${DIR}/server.py" --port "${PORT}" >"${DIR}/data/server.log" 2>&1 &
  echo $! > "${DIR}/data/server.pid"
  for _ in $(seq 1 25); do
    if curl -fsS "${URL}/api/health" >/dev/null 2>&1; then
      break
    fi
    sleep 0.2
  done
fi

# 2. If HUD overlay is already running, just bring it visible
if [[ -f "${DIR}/data/overlay.pid" ]]; then
  PID="$(cat "${DIR}/data/overlay.pid" || true)"
  if [[ -n "${PID}" ]] && kill -0 "${PID}" 2>/dev/null; then
    kill -USR2 "${PID}"
    exit 0
  fi
fi

# 3. Prefer fast Chromium/Electron multi-tab HUD (GPU WebGL/WASM + crash auto-recovery)
ELECTRON_BIN="${DIR}/electron-hud/node_modules/electron/dist/electron"
if [[ -x "${ELECTRON_BIN}" && "${EXILE_USE_GTK:-0}" != "1" ]]; then
  EXILE_AI_URL="${URL}" nohup "${ELECTRON_BIN}" "${DIR}/electron-hud" >"${DIR}/data/overlay.log" 2>&1 &
  OV_PID=$!
  sleep 0.8
  if kill -0 "${OV_PID}" 2>/dev/null; then
    echo "Launched Chromium/Electron Exile AI HUD (${URL})."
    exit 0
  else
    echo "Electron HUD exited unexpectedly. Log:"
    cat "${DIR}/data/overlay.log"
    exit 1
  fi
fi

# 4. Fallback: GTK3 + WebKit2GTK HUD
GTK_PY=""
for pybin in python3 /usr/bin/python3; do
  if command -v "${pybin}" >/dev/null 2>&1; then
    if "${pybin}" -c "import gi; gi.require_version('Gdk','3.0'); gi.require_version('Gtk','3.0'); gi.require_version('WebKit2','4.1')" 2>/dev/null || \
       "${pybin}" -c "import gi; gi.require_version('Gdk','3.0'); gi.require_version('Gtk','3.0'); gi.require_version('WebKit2','4.0')" 2>/dev/null; then
      GTK_PY="${pybin}"
      break
    fi
  fi
done

if [[ -n "${GTK_PY}" ]]; then
  nohup "${GTK_PY}" "${DIR}/overlay_window.py" "${URL}" >"${DIR}/data/overlay.log" 2>&1 &
  OV_PID=$!
  sleep 0.5
  if kill -0 "${OV_PID}" 2>/dev/null; then
    echo "Launched GTK Exile AI HUD overlay (${URL})."
    exit 0
  else
    echo "Overlay window exited unexpectedly. Log:"
    cat "${DIR}/data/overlay.log"
    exit 1
  fi
fi

# 5. Fallback: Chromium/Chrome/Brave/Edge compact app window
BROWSER=""
for bin in google-chrome chromium chromium-browser brave-browser microsoft-edge vivaldi; do
  if command -v "${bin}" >/dev/null 2>&1; then
    BROWSER="${bin}"
    break
  fi
done

if [[ -n "${BROWSER}" ]]; then
  echo "Launching compact ${BROWSER} app overlay at ${URL} ..."
  nohup "${BROWSER}" \
    --app="${URL}" \
    --window-size=560,780 \
    --user-data-dir="${DIR}/data/chrome-overlay-profile" \
    >"${DIR}/data/overlay.log" 2>&1 &
  if command -v wmctrl >/dev/null 2>&1; then
    sleep 1.2
    wmctrl -r "Exile AI Overlay" -b add,above,sticky || true
  fi
  exit 0
fi

echo "Server is running at ${URL}. Open it in any browser or Steam Shift+Tab Overlay!"
