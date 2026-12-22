#!/usr/bin/env bash
# One-command setup & Intel i7-5500U / HD 5500 tuning for:
#   1. PoB Redux (.deb — native Rust + official PoB 1 & 2 engines, NO Vulkan TEXTURE_BINDING_ARRAY blocker, NO Wine!)
#   2. Zero-GPU Headless LuaJIT PoB Engine (for instant <0.5s DPS & Trade item diffs in Exile AI)
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
POB_ENGINE_DIR="${DIR}/data/pob-engine"

echo "=== 1. Ensuring LuaJIT + git are installed (0%-GPU headless PoB engine) ==="
sudo apt update -qq
sudo apt install -y luajit git curl

echo ""
echo "=== 2. Ensuring official PathOfBuildingCommunity calculation engine is ready ==="
mkdir -p "${DIR}/data" "${DIR}/data/builds"
if [[ ! -d "${POB_ENGINE_DIR}/.git" ]]; then
  git clone --depth 1 https://github.com/PathOfBuildingCommunity/PathOfBuilding.git "${POB_ENGINE_DIR}"
else
  git -C "${POB_ENGINE_DIR}" pull --ff-only || true
fi

echo ""
echo "=== 3. Downloading & installing PoB Redux (amd64 .deb — Intel HD 5500 compatible!) ==="
DEB_URL="$(python3 - <<'PY'
import json, urllib.request
req = urllib.request.Request(
    "https://api.github.com/repos/pobredux/pob-redux/releases/latest",
    headers={"User-Agent": "ExileAI/2.0"},
)
rel = json.loads(urllib.request.urlopen(req, timeout=15).read().decode())
for a in rel.get("assets", []):
    name = a.get("name", "")
    if name.endswith("_amd64.deb"):
        print(a["browser_download_url"])
        break
PY
)"
if [[ -z "${DEB_URL}" ]]; then
  echo "Could not resolve latest PoB Redux amd64.deb URL from GitHub." >&2
  exit 1
fi
TMP_DEB="$(mktemp --suffix=.deb)"
trap 'rm -f "${TMP_DEB}"' EXIT
echo "Downloading ${DEB_URL} ..."
curl -fL --progress-bar "${DEB_URL}" -o "${TMP_DEB}"
sudo apt install -y "${TMP_DEB}"

echo ""
echo "=== 4. Installing tuned launcher ~/.local/bin/exile-pob ==="
mkdir -p "${HOME}/.local/bin"
ln -sf "${DIR}/scripts/launch-pob-tuned.sh" "${HOME}/.local/bin/exile-pob"

echo ""
echo "=== 5. Verifying installations ==="
command -v pob-redux && echo "  [OK] pob-redux installed: $(command -v pob-redux)"
command -v luajit && echo "  [OK] luajit installed: $(command -v luajit)"
test -f "${POB_ENGINE_DIR}/src/HeadlessWrapper.lua" && echo "  [OK] HeadlessWrapper.lua ready"

echo ""
echo "ALL SET! Launch tuned PoB Redux anytime with:"
echo "  exile-pob   (or click '📊 PoB' in your Exile AI HUD)"
