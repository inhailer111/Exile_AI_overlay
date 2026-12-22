#!/usr/bin/env bash
# Instant GeForce Now Tooltip Capture & Automated Price Check!
# Triggered by your customizable hotkey in Setup (default F8) or Ctrl+Alt+D.
# Captures the full screen IMMEDIATELY on line 1 (zero delay, never clips tooltips
# in top-left stash or top-right inventory!), then auto-queues a live Price Check.
set -euo pipefail

export DISPLAY="${DISPLAY:-:0}"
export PATH="/usr/local/bin:/usr/bin:/bin:${PATH}"

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${EXILE_AI_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"
mkdir -p "${DIR}/data"
exec 2>>"${DIR}/data/toggle.log"

TMP_IMG="$(mktemp --suffix=.png)"
trap 'rm -f "${TMP_IMG}"' EXIT

# 1. SNAP FULL SCREEN IMMEDIATELY FIRST (zero delay, never clips any tooltip!)
CAPTURED=0
if command -v maim >/dev/null 2>&1; then
  maim -u "${TMP_IMG}" && CAPTURED=1
elif command -v import >/dev/null 2>&1; then
  import -window root "${TMP_IMG}" && CAPTURED=1
elif command -v scrot >/dev/null 2>&1; then
  scrot "${TMP_IMG}" && CAPTURED=1
elif command -v gnome-screenshot >/dev/null 2>&1; then
  gnome-screenshot -f "${TMP_IMG}" && CAPTURED=1
fi

# 2. Ensure local server is running (only after screenshot is safely captured!)
if ! curl -fsS "${URL}/api/health" >/dev/null 2>&1; then
  "${DIR}/launch-gfn-overlay.sh" >/dev/null 2>&1 || true
  sleep 0.8
fi

# 3. Upload straight to /api/capture-ingest (auto-queues to Antigravity + broadcasts to HUD)
if [[ "${CAPTURED}" -eq 1 && -s "${TMP_IMG}" ]]; then
  python3 - "${URL}" "${TMP_IMG}" <<'PY'
import base64, json, sys, urllib.request
url, img_path = sys.argv[1], sys.argv[2]
with open(img_path, "rb") as f:
    b64 = base64.b64encode(f.read()).decode("ascii")
req = urllib.request.Request(
    f"{url}/api/capture-ingest",
    data=json.dumps({
        "kind": "image",
        "image_base64": b64,
        "image_mime": "image/png",
        "auto_price_check": True,
    }).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
urllib.request.urlopen(req, timeout=10).read()
PY
fi

# 4. Pop floating overlay visible AFTER capture so you immediately see the Price Check result
if [[ -f "${DIR}/data/overlay.pid" ]]; then
  PID="$(cat "${DIR}/data/overlay.pid" || true)"
  if [[ -n "${PID}" ]] && kill -0 "${PID}" 2>/dev/null; then
    kill -USR2 "${PID}" || true
  fi
fi
