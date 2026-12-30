"""Configuration and persistent settings for Exile AI Overlay."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CONFIG_PATH = ROOT_DIR / "config.json"
NOTES_PATH = ROOT_DIR / "notes.md"
BUILD_PATH_FILE = ROOT_DIR / "build_path.json"

DEFAULT_BUILD_PATH: dict[str, Any] = {
    "name": "My Current Build",
    "game": "poe1",
    "ascendancy": "",
    "stage": "Campaign / Early Maps",
    "pob_build": "",
    "steps": [
        {
            "id": "step-1",
            "stage": "Core Setup",
            "title": "Link main skill + support gems & cap Elemental Resistances (75%)",
            "details": "Save your build in PoB Redux (Ctrl+S) and ask Exile AI to sync & update your progression path here.",
            "trade_query": "",
            "done": False,
        },
    ],
}

DEFAULT_EDITION = "public"

DEFAULT_CONFIG: dict[str, Any] = {
    "edition": DEFAULT_EDITION,
    "ai_provider": "gemini",
    "gemini_api_key": "",
    "openai_base_url": "",
    "openai_api_key": "",
    "agent_engine": "gemini_rest",
    "model": "gemini-2.5-flash",
    "game": "poe1",
    "league": "Standard",
    "poesessid": "",
    "host": "127.0.0.1",
    "port": 8765,
    "opacity": 0.94,
    "compact_mode": False,
    "hotkey_pricecheck": "F8",
    "hotkey_hud": "F9",
    "hotkey_chat": "F10",
    "poe_account": "",
}


def is_dev_edition(cfg: dict[str, Any] | None = None) -> bool:
    """Return True when Developer Edition features (Antigravity / VS Code harness / MCP) are enabled."""
    env_ed = os.environ.get("EXILE_AI_EDITION", "").strip().lower()
    if env_ed in ("dev", "developer"):
        return True
    if env_ed == "public":
        return False
    active = cfg if cfg is not None else load_config()
    return str(active.get("edition", DEFAULT_EDITION)).strip().lower() in ("dev", "developer")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not NOTES_PATH.exists():
        NOTES_PATH.write_text(
            "# Exile AI Notes\n\n"
            "Add your current build, target upgrades, crafting goals, or Atlas/endgame notes here.\n"
            "Exile AI automatically reads this file for context when answering your questions.\n",
            encoding="utf-8",
        )
    if not BUILD_PATH_FILE.exists():
        BUILD_PATH_FILE.write_text(
            json.dumps(DEFAULT_BUILD_PATH, indent=2) + "\n", encoding="utf-8"
        )


def load_config() -> dict[str, Any]:
    ensure_dirs()
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg.update(saved)
        except (OSError, json.JSONDecodeError):
            pass

    # Environment variable fallback (never overwrites explicit saved key unless empty)
    if not cfg.get("gemini_api_key"):
        cfg["gemini_api_key"] = os.environ.get("GEMINI_API_KEY", "").strip()
    if not cfg.get("openai_api_key"):
        cfg["openai_api_key"] = (
            os.environ.get("OPENAI_API_KEY", "").strip()
            or os.environ.get("OPENROUTER_API_KEY", "").strip()
        )
    if not cfg.get("poesessid"):
        cfg["poesessid"] = os.environ.get("POESESSID", "").strip()
    return cfg


def save_config(updates: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    cfg = load_config()
    allowed_keys = set(DEFAULT_CONFIG.keys())
    for key, value in updates.items():
        if key not in allowed_keys:
            continue
        if key == "port":
            try:
                cfg[key] = max(1024, min(65535, int(value)))
            except (TypeError, ValueError):
                continue
        elif key == "opacity":
            try:
                cfg[key] = max(0.35, min(1.0, float(value)))
            except (TypeError, ValueError):
                continue
        elif key == "compact_mode":
            cfg[key] = bool(value)
        elif key == "game":
            if value in ("poe1", "poe2"):
                cfg[key] = value
        elif key == "edition":
            if value in ("public", "dev"):
                cfg[key] = value
        elif key == "ai_provider":
            if value in ("gemini", "openai_compat"):
                cfg[key] = value
        elif key == "agent_engine":
            if value in ("gemini_rest", "antigravity_sdk"):
                cfg[key] = value
        elif isinstance(value, str):
            cfg[key] = value.strip()

    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass
    return cfg


def get_public_config() -> dict[str, Any]:
    cfg = load_config()
    api_key = cfg.get("gemini_api_key", "")
    openai_key = cfg.get("openai_api_key", "")
    poesessid = cfg.get("poesessid", "")
    provider = cfg.get("ai_provider", DEFAULT_CONFIG["ai_provider"])
    base_url = cfg.get("openai_base_url", "")
    is_local_ai = provider == "openai_compat" and (
        "127.0.0.1" in base_url.lower() or "localhost" in base_url.lower()
    )
    has_active_ai_creds = (
        bool(api_key) if provider == "gemini" else (bool(openai_key) or is_local_ai)
    )
    return {
        "edition": "dev" if is_dev_edition(cfg) else "public",
        "is_dev_edition": is_dev_edition(cfg),
        "ai_provider": provider,
        "openai_base_url": base_url,
        "has_openai_api_key": bool(openai_key),
        "openai_api_key_preview": (
            f"{openai_key[:6]}...{openai_key[-4:]}" if len(openai_key) > 12 else ("set" if openai_key else "")
        ),
        "has_gemini_api_key": bool(api_key),
        "has_ai_ready": has_active_ai_creds,
        "gemini_api_key_preview": (
            f"{api_key[:6]}...{api_key[-4:]}" if len(api_key) > 12 else ("set" if api_key else "")
        ),
        "has_poesessid": bool(poesessid),
        "agent_engine": cfg.get("agent_engine", DEFAULT_CONFIG["agent_engine"]),
        "model": cfg.get("model", DEFAULT_CONFIG["model"]),
        "game": cfg.get("game", DEFAULT_CONFIG["game"]),
        "league": cfg.get("league", DEFAULT_CONFIG["league"]),
        "host": cfg.get("host", DEFAULT_CONFIG["host"]),
        "port": cfg.get("port", DEFAULT_CONFIG["port"]),
        "opacity": cfg.get("opacity", DEFAULT_CONFIG["opacity"]),
        "compact_mode": cfg.get("compact_mode", DEFAULT_CONFIG["compact_mode"]),
        "hotkey_pricecheck": cfg.get("hotkey_pricecheck", DEFAULT_CONFIG["hotkey_pricecheck"]),
        "hotkey_hud": cfg.get("hotkey_hud", DEFAULT_CONFIG["hotkey_hud"]),
        "hotkey_chat": cfg.get("hotkey_chat", DEFAULT_CONFIG["hotkey_chat"]),
        "poe_account": cfg.get("poe_account", DEFAULT_CONFIG["poe_account"]),
    }


def read_notes() -> str:
    ensure_dirs()
    try:
        return NOTES_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""


def write_notes(content: str) -> None:
    ensure_dirs()
    NOTES_PATH.write_text(content, encoding="utf-8")


def load_build_path() -> dict[str, Any]:
    ensure_dirs()
    try:
        data = json.loads(BUILD_PATH_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            merged = dict(DEFAULT_BUILD_PATH)
            merged.update(data)
            if not isinstance(merged.get("steps"), list):
                merged["steps"] = []
            return merged
    except (OSError, json.JSONDecodeError):
        pass
    return dict(DEFAULT_BUILD_PATH)


def save_build_path(data: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    current = load_build_path()
    for key in ("name", "game", "ascendancy", "stage", "pob_build"):
        if key in data and isinstance(data[key], str):
            current[key] = data[key].strip()
    if "steps" in data and isinstance(data["steps"], list):
        clean_steps = []
        for idx, st in enumerate(data["steps"]):
            if not isinstance(st, dict):
                continue
            title = str(st.get("title") or "").strip()
            if not title:
                continue
            clean_steps.append(
                {
                    "id": str(st.get("id") or f"step-{idx + 1}"),
                    "stage": str(st.get("stage") or "Upgrade").strip()[:40],
                    "title": title[:160],
                    "details": str(st.get("details") or "").strip()[:500],
                    "trade_query": str(st.get("trade_query") or "").strip()[:120],
                    "done": bool(st.get("done", False)),
                }
            )
        current["steps"] = clean_steps
    BUILD_PATH_FILE.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    return current
