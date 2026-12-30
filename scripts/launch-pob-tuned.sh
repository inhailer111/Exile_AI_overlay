#!/usr/bin/env bash
# Hardware-tuned launcher for native Linux Path of Building on Intel i7-5500U + HD 5500
# - Prefers PoB Redux (works natively on Broadwell HD 5500 without Vulkan descriptorIndexing)
# - Uses MESA_SHADER_CACHE_DISABLE=0, vblank_mode=1, and nice +10 so GFN stays silky smooth
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export vblank_mode=1
export MESA_SHADER_CACHE_DISABLE=0

# 1. Prefer PoB Redux (native Rust + PoB calculation engines, full Intel HD 5500 compatibility)
if command -v pob-redux >/dev/null 2>&1; then
  export WEBKIT_DISABLE_DMABUF_RENDERER=1
  exec nice -n 10 pob-redux "$@"
fi

# 2. Fallback: PoB Redux AppImage if stored in data/
APPIMG="$(ls -1 "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/data"/PoB.Redux*.AppImage 2>/dev/null | head -n1 || true)"
if [[ -n "${APPIMG}" && -x "${APPIMG}" ]]; then
  export WEBKIT_DISABLE_DMABUF_RENDERER=1
  exec nice -n 10 "${APPIMG}" "$@"
fi

# 3. Fallback: Rusty Path of Building via Mesa lavapipe (software Vulkan) since HD 5500 lacks TEXTURE_BINDING_ARRAY
GAME="${1:-poe1}"
shift || true
if command -v flatpak >/dev/null 2>&1 && flatpak info community.pathofbuilding.PathOfBuilding >/dev/null 2>&1; then
  echo "Note: Intel HD 5500 lacks Vulkan TEXTURE_BINDING_ARRAY required by Rusty PoB." >&2
  echo "For native GPU speed, run: \"${ROOT_DIR}/scripts/setup-local-pob.sh\" to install PoB Redux." >&2
  if [[ -f /usr/share/vulkan/icd.d/lvp_icd.x86_64.json ]]; then
    exec nice -n 10 flatpak run \
      --env=vblank_mode=1 \
      --env=MESA_SHADER_CACHE_DISABLE=0 \
      --env=VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.x86_64.json \
      community.pathofbuilding.PathOfBuilding "${GAME}" "$@"
  fi
fi

echo "PoB Redux is not installed yet. Run:"
echo "  \"${ROOT_DIR}/scripts/setup-local-pob.sh\""
exit 1
