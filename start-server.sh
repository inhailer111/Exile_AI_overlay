#!/usr/bin/env bash
# Start the Exile AI local web server (for Steam Shift+Tab Overlay & GeForce Now)
set -euo pipefail

  DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${EXILE_AI_PORT:-8765}"
URL="http://127.0.0.1:${PORT}"

if curl -fsS "${URL}/api/health" >/dev/null 2>&1; then
  echo "Exile AI server is already running at ${URL}"
  echo "  -> Steam Overlay: Shift+Tab -> Web Browser -> open ${URL} -> click Pin"
  exit 0
fi

echo "Starting Exile AI Overlay server at ${URL} ..."
echo "  -> Steam Overlay: Shift+Tab -> Web Browser -> open ${URL} -> click Pin"
echo "  -> GeForce Now:   run ./launch-gfn-overlay.sh in another terminal"
exec python3 "${DIR}/server.py" --port "${PORT}"
