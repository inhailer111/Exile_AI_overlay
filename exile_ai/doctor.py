"""Single-command environment & dependency health check (`python3 server.py --doctor`)."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from .config import CONFIG_PATH, ROOT_DIR, load_config
from .pob_local import list_local_builds


def _cmd_version(cmd: list[str]) -> str | None:
    try:
        out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, timeout=3, text=True)
        return out.strip().splitlines()[0] if out.strip() else ""
    except (OSError, subprocess.SubprocessError):
        return None


def _parse_major(version_str: str | None) -> int | None:
    if not version_str:
        return None
    for tok in version_str.replace("v", " ").split():
        parts = tok.split(".")
        if parts and parts[0].isdigit():
            return int(parts[0])
    return None


def run_doctor() -> int:
    """Print an actionable setup diagnostic report; returns 0 if core checks pass, 1 otherwise."""
    print("Exile AI Overlay — Environment Doctor")
    print("=" * 46)
    print(f"OS: {platform.system()} {platform.release()} ({platform.machine()})")

    failures = 0
    warnings = 0

    def ok(label: str, detail: str) -> None:
        print(f"  [OK]   {label:<22} {detail}")

    def warn(label: str, detail: str) -> None:
        nonlocal warnings
        warnings += 1
        print(f"  [WARN] {label:<22} {detail}")

    def fail(label: str, detail: str) -> None:
        nonlocal failures
        failures += 1
        print(f"  [FAIL] {label:<22} {detail}")

    # 1. Python 3.10+
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 10):
        ok("Python 3.10+", py_ver)
    else:
        fail("Python 3.10+", f"Found {py_ver}; please upgrade to Python 3.10+")

    # 2. Node.js 20+ (optional for Steam browser mode, required for Electron HUD)
    node_bin = shutil.which("node")
    node_ver = _cmd_version([node_bin, "--version"]) if node_bin else None
    node_major = _parse_major(node_ver)
    if node_major and node_major >= 20:
        ok("Node.js 20+", node_ver or "")
    elif node_ver:
        warn("Node.js 20+", f"Found {node_ver} (Node 20+ recommended for Electron HUD)")
    else:
        warn("Node.js 20+", "Not on PATH (required for electron-hud/; optional for Steam Shift+Tab)")

    # 3. Electron HUD dependencies
    hud_electron = ROOT_DIR / "electron-hud" / "node_modules" / "electron"
    if hud_electron.exists():
        ok("Electron HUD deps", str(hud_electron))
    else:
        warn("Electron HUD deps", "Not installed — run: cd electron-hud && npm install")

    # 4. Linux X11 helpers (maim, xdotool, wmctrl, xclip, curl)
    if platform.system() == "Linux":
        session_type = os.environ.get("XDG_SESSION_TYPE", "unknown")
        if session_type.lower() == "wayland":
            warn("Display Server", "Wayland detected — X11 capture/hotkeys (maim/wmctrl) work best on X11")
        else:
            ok("Display Server", session_type or "x11")

        missing_x11: list[str] = []
        for tool in ("maim", "xdotool", "wmctrl", "xclip", "curl"):
            path = shutil.which(tool)
            if path:
                ok(tool, path)
            else:
                missing_x11.append(tool)
                warn(tool, "Missing")
        if missing_x11:
            print(f"         Install tip: sudo apt install -y {' '.join(missing_x11)}")

    # 5. Optional sub-second local OCR & image compression helpers (for GFN F8 fast-path)
    from .fast_pricecheck import detect_local_ocr_engine

    ocr_engine = detect_local_ocr_engine()
    if ocr_engine:
        ok("Local Fast OCR", f"{ocr_engine} (sub-second F8 price check active)")
    else:
        warn("Local Fast OCR", "Not installed — optional: sudo apt install -y tesseract-ocr (falls back to Vision)")

    if shutil.which("ffmpeg") or shutil.which("convert"):
        ok("Image Crop/JPEG", shutil.which("ffmpeg") or shutil.which("convert") or "")
    else:
        warn("Image Crop/JPEG", "ffmpeg/ImageMagick missing — F8 will upload uncompressed PNG")

    # 6. Local PoB Redux / builds directory
    builds = list_local_builds()
    if builds:
        ok("PoB XML builds", f"{len(builds)} build(s) found (latest: {builds[0]['name']})")
    else:
        warn("PoB XML builds", "No saved .xml builds found in ~/Documents/Path of Building/Builds/")

    # 6. Config & API key status
    cfg = load_config()
    cfg_state = "present" if CONFIG_PATH.is_file() else "using defaults (will create on save)"
    ok("Config", f"{cfg_state} · game={cfg.get('game')} · league={cfg.get('league')}")
    if cfg.get("gemini_api_key"):
        ok("Gemini API key", "Configured (Standalone AI + Vision ready)")
    else:
        warn("Gemini API key", "Not set yet (add free Google AI Studio key in Setup tab for Standalone AI)")

    print("-" * 46)
    if failures:
        print(f"Result: {failures} required check(s) failed, {warnings} warning(s).")
        return 1
    print(f"Result: Core checks passed ({warnings} optional warning(s)).")
    return 0
