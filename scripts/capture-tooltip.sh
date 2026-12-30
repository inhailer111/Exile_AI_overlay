#!/usr/bin/env bash
# Instant GeForce Now Tooltip Capture & Automated Price Check!
# Triggered by your customizable hotkey in Setup (default F8) or Ctrl+Alt+D.
# 1) Snaps immediately on line 1 (zero delay so tooltips never vanish),
# 2) Crops around the cursor (~880x980 clamped to screen bounds) & compresses to JPEG (~40-95 KB vs 2-5 MB PNG),
# 3) Sends to /api/capture-ingest (local OCR fast-path -> Gemini Vision fallback).
set -euo pipefail

export DISPLAY="${DISPLAY:-:0}"
export PATH="/usr/local/bin:/usr/bin:/bin:${PATH}"

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${EXILE_AI_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"
mkdir -p "${DIR}/data"
exec 2>>"${DIR}/data/toggle.log"

TMP_RAW="$(mktemp --suffix=.png)"
TMP_OPT="$(mktemp --suffix=.jpg)"
trap 'rm -f "${TMP_RAW}" "${TMP_OPT}"' EXIT

# Capture cursor position (fast, ~2ms) before snapping full screen
CURSOR_X=""
CURSOR_Y=""
if command -v xdotool >/dev/null 2>&1; then
  eval "$(xdotool getmouselocation --shell 2>/dev/null | grep -E '^(X|Y)=' || true)"
  CURSOR_X="${X:-}"
  CURSOR_Y="${Y:-}"
fi

# 1. SNAP FULL SCREEN IMMEDIATELY FIRST (zero delay, never clips tooltips!)
CAPTURED=0
if command -v maim >/dev/null 2>&1; then
  maim -u "${TMP_RAW}" && CAPTURED=1
elif command -v import >/dev/null 2>&1; then
  import -window root "${TMP_RAW}" && CAPTURED=1
elif command -v scrot >/dev/null 2>&1; then
  scrot "${TMP_RAW}" && CAPTURED=1
elif command -v gnome-screenshot >/dev/null 2>&1; then
  gnome-screenshot -f "${TMP_RAW}" && CAPTURED=1
fi

# 2. Crop around cursor (~880x980 clamped safely to screen bounds) & compress to crisp JPEG q=82
UPLOAD_PATH="${TMP_RAW}"
UPLOAD_MIME="image/png"
if [[ "${CAPTURED}" -eq 1 && -s "${TMP_RAW}" ]]; then
  if command -v ffmpeg >/dev/null 2>&1; then
    # Read PNG dimensions quickly with Python stdlib (no ffprobe overhead) and crop via ffmpeg
    CROP_FILTER="$(python3 - "${TMP_RAW}" "${CURSOR_X}" "${CURSOR_Y}" <<'PY'
import struct, sys
path, cx_s, cy_s = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    with open(path, "rb") as f:
        hdr = f.read(24)
    if hdr[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", hdr[16:24])
    else:
        w, h = 0, 0
except Exception:
    w, h = 0, 0

if w > 0 and h > 0 and cx_s.isdigit() and cy_s.isdigit():
    cx, cy = int(cx_s), int(cy_s)
    cw, ch = min(880, w), min(980, h)
    x0 = max(0, min(w - cw, cx - cw // 2))
    y0 = max(0, min(h - ch, cy - ch // 2))
    print(f"crop={cw}:{ch}:{x0}:{y0}")
else:
    print("")
PY
)"
    if [[ -n "${CROP_FILTER}" ]]; then
      if ffmpeg -y -loglevel error -i "${TMP_RAW}" -vf "${CROP_FILTER}" -q:v 4 "${TMP_OPT}" && [[ -s "${TMP_OPT}" ]]; then
        UPLOAD_PATH="${TMP_OPT}"
        UPLOAD_MIME="image/jpeg"
      fi
    else
      if ffmpeg -y -loglevel error -i "${TMP_RAW}" -q:v 4 "${TMP_OPT}" && [[ -s "${TMP_OPT}" ]]; then
        UPLOAD_PATH="${TMP_OPT}"
        UPLOAD_MIME="image/jpeg"
      fi
    fi
  elif command -v convert >/dev/null 2>&1; then
    if convert "${TMP_RAW}" -quality 82 "${TMP_OPT}" && [[ -s "${TMP_OPT}" ]]; then
      UPLOAD_PATH="${TMP_OPT}"
      UPLOAD_MIME="image/jpeg"
    fi
  fi
fi

# 3. Ensure local server is running (only after screenshot is safely captured!)
if ! curl -fsS "${URL}/api/health" >/dev/null 2>&1; then
  "${DIR}/launch-gfn-overlay.sh" >/dev/null 2>&1 || true
  sleep 0.8
fi

# 4. Upload compact image to /api/capture-ingest (local OCR fast-path + Vision fallback)
if [[ "${CAPTURED}" -eq 1 && -s "${UPLOAD_PATH}" ]]; then
  python3 - "${URL}" "${UPLOAD_PATH}" "${UPLOAD_MIME}" <<'PY'
import base64, json, sys, urllib.request
url, img_path, mime = sys.argv[1], sys.argv[2], sys.argv[3]
with open(img_path, "rb") as f:
    b64 = base64.b64encode(f.read()).decode("ascii")
req = urllib.request.Request(
    f"{url}/api/capture-ingest",
    data=json.dumps({
        "kind": "image",
        "image_base64": b64,
        "image_mime": mime,
        "auto_price_check": True,
    }).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
urllib.request.urlopen(req, timeout=12).read()
PY
fi

# 5. Pop floating overlay visible AFTER capture so you immediately see the Price Check result
if [[ -f "${DIR}/data/overlay.pid" ]]; then
  PID="$(cat "${DIR}/data/overlay.pid" || true)"
  if [[ -n "${PID}" ]] && kill -0 "${PID}" 2>/dev/null; then
    kill -USR2 "${PID}" || true
  fi
fi
