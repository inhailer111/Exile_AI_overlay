"""Modular WoW-style overlay layout presets & persistence (`data/layouts.json`).

Stores per-widget anchor coordinates, sizes, visibility, opacity, snap settings,
and named presets (`mapping`, `hideout`, `leveling`, `classic`).
Coordinates are edge-anchored (`top-left`, `top-right`, `bottom-left`, `bottom-right`,
`bottom-center`) so saved layouts survive monitor resolution changes cleanly.
"""

from __future__ import annotations

import copy
import json
import logging
from typing import Any

from .config import DATA_DIR, ensure_dirs

log = logging.getLogger("exile_ai.layouts")

LAYOUTS_FILE = DATA_DIR / "layouts.json"

WIDGET_IDS = (
    "build_path",
    "pob_diff",
    "trade_radar",
    "price_check",
    "ai_chat",
    "control_dock",
)

VALID_ANCHORS = (
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
    "bottom-center",
    "center",
)

DEFAULT_PRESETS: dict[str, dict[str, Any]] = {
    "mapping": {
        "label": "Mapping (Minimal)",
        "mode": "modular",
        "widgets": {
            "build_path": {
                "visible": True,
                "anchor": "top-left",
                "x": 24,
                "y": 144,
                "w": 328,
                "h": 136,
                "opacity": 0.92,
                "scale": 1.0,
            },
            "trade_radar": {
                "visible": True,
                "anchor": "top-left",
                "x": 24,
                "y": 296,
                "w": 328,
                "h": 192,
                "opacity": 0.92,
                "scale": 1.0,
            },
            "pob_diff": {
                "visible": False,
                "anchor": "top-left",
                "x": 24,
                "y": 504,
                "w": 328,
                "h": 248,
                "opacity": 0.92,
                "scale": 1.0,
            },
            "price_check": {
                "visible": True,
                "anchor": "top-right",
                "x": 24,
                "y": 32,
                "w": 356,
                "h": 264,
                "opacity": 0.94,
                "scale": 1.0,
            },
            "ai_chat": {
                "visible": False,
                "anchor": "top-right",
                "x": 24,
                "y": 312,
                "w": 356,
                "h": 360,
                "opacity": 0.94,
                "scale": 1.0,
            },
            "control_dock": {
                "visible": True,
                "anchor": "bottom-right",
                "x": 24,
                "y": 24,
                "w": 424,
                "h": 64,
                "opacity": 0.95,
                "scale": 1.0,
            },
        },
    },
    "hideout": {
        "label": "Hideout / Trading",
        "mode": "modular",
        "widgets": {
            "build_path": {
                "visible": True,
                "anchor": "top-left",
                "x": 24,
                "y": 24,
                "w": 344,
                "h": 136,
                "opacity": 0.94,
                "scale": 1.0,
            },
            "pob_diff": {
                "visible": True,
                "anchor": "top-left",
                "x": 24,
                "y": 176,
                "w": 344,
                "h": 264,
                "opacity": 0.94,
                "scale": 1.0,
            },
            "trade_radar": {
                "visible": True,
                "anchor": "bottom-left",
                "x": 24,
                "y": 24,
                "w": 344,
                "h": 248,
                "opacity": 0.94,
                "scale": 1.0,
            },
            "price_check": {
                "visible": True,
                "anchor": "top-right",
                "x": 24,
                "y": 24,
                "w": 376,
                "h": 264,
                "opacity": 0.95,
                "scale": 1.0,
            },
            "ai_chat": {
                "visible": True,
                "anchor": "bottom-right",
                "x": 24,
                "y": 24,
                "w": 376,
                "h": 408,
                "opacity": 0.95,
                "scale": 1.0,
            },
            "control_dock": {
                "visible": True,
                "anchor": "bottom-center",
                "x": 0,
                "y": 24,
                "w": 424,
                "h": 64,
                "opacity": 0.95,
                "scale": 1.0,
            },
        },
    },
    "leveling": {
        "label": "Leveling & Tree Diff",
        "mode": "modular",
        "widgets": {
            "build_path": {
                "visible": True,
                "anchor": "top-left",
                "x": 24,
                "y": 32,
                "w": 352,
                "h": 168,
                "opacity": 0.93,
                "scale": 1.0,
            },
            "pob_diff": {
                "visible": True,
                "anchor": "top-left",
                "x": 24,
                "y": 216,
                "w": 352,
                "h": 288,
                "opacity": 0.93,
                "scale": 1.0,
            },
            "trade_radar": {
                "visible": False,
                "anchor": "bottom-left",
                "x": 24,
                "y": 24,
                "w": 328,
                "h": 200,
                "opacity": 0.92,
                "scale": 1.0,
            },
            "price_check": {
                "visible": False,
                "anchor": "top-right",
                "x": 24,
                "y": 32,
                "w": 352,
                "h": 256,
                "opacity": 0.94,
                "scale": 1.0,
            },
            "ai_chat": {
                "visible": True,
                "anchor": "top-right",
                "x": 24,
                "y": 32,
                "w": 352,
                "h": 352,
                "opacity": 0.93,
                "scale": 1.0,
            },
            "control_dock": {
                "visible": True,
                "anchor": "bottom-right",
                "x": 24,
                "y": 24,
                "w": 424,
                "h": 64,
                "opacity": 0.95,
                "scale": 1.0,
            },
        },
    },
    "classic": {
        "label": "Classic Compact Window",
        "mode": "classic",
        "widgets": {},
    },
}


def default_layouts_state() -> dict[str, Any]:
    presets = copy.deepcopy(DEFAULT_PRESETS)
    for pval in presets.values():
        for wcfg in (pval.get("widgets") or {}).values():
            wcfg.setdefault("minimized", False)
    return {
        "version": 1,
        "active_preset": "mapping",
        "snap_enabled": True,
        "grid_size": 8,
        "presets": presets,
    }


def _sanitize_widget(raw: Any, fallback: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return dict(fallback)
    anchor = str(raw.get("anchor") or fallback.get("anchor", "top-left"))
    if anchor not in VALID_ANCHORS:
        anchor = fallback.get("anchor", "top-left")

    def _num(val: Any, lo: float, hi: float, default: float) -> float:
        try:
            return max(lo, min(hi, float(val)))
        except (TypeError, ValueError):
            return default

    return {
        "visible": bool(raw.get("visible", fallback.get("visible", True))),
        "minimized": bool(raw.get("minimized", fallback.get("minimized", False))),
        "anchor": anchor,
        "x": int(round(_num(raw.get("x", fallback["x"]), -2000, 4000, fallback["x"]))),
        "y": int(round(_num(raw.get("y", fallback["y"]), -2000, 4000, fallback["y"]))),
        "w": int(round(_num(raw.get("w", fallback["w"]), 200, 1400, fallback["w"]))),
        "h": int(round(_num(raw.get("h", fallback["h"]), 52, 1200, fallback["h"]))),
        "opacity": round(_num(raw.get("opacity", fallback.get("opacity", 0.94)), 0.35, 1.0, 0.94), 2),
        "scale": round(_num(raw.get("scale", fallback.get("scale", 1.0)), 0.75, 1.35, 1.0), 2),
    }


def _merge_with_defaults(raw: dict[str, Any]) -> dict[str, Any]:
    state = default_layouts_state()
    if not isinstance(raw, dict):
        return state

    if "snap_enabled" in raw:
        state["snap_enabled"] = bool(raw["snap_enabled"])
    if "grid_size" in raw:
        try:
            state["grid_size"] = max(4, min(32, int(raw["grid_size"])))
        except (TypeError, ValueError):
            pass

    raw_presets = raw.get("presets") if isinstance(raw.get("presets"), dict) else {}
    for pid, pval in raw_presets.items():
        if not isinstance(pid, str) or not isinstance(pval, dict):
            continue
        clean_id = pid.strip()[:32]
        if not clean_id:
            continue
        base = DEFAULT_PRESETS.get(clean_id) or DEFAULT_PRESETS["mapping"]
        mode = "classic" if pval.get("mode") == "classic" else "modular"
        widgets_in = pval.get("widgets") if isinstance(pval.get("widgets"), dict) else {}
        if mode == "classic":
            clean_widgets: dict[str, Any] = {}
        else:
            clean_widgets = {}
            for wid in WIDGET_IDS:
                fb = base["widgets"].get(wid) or DEFAULT_PRESETS["mapping"]["widgets"][wid]
                clean_widgets[wid] = _sanitize_widget(widgets_in.get(wid), fb)
        state["presets"][clean_id] = {
            "label": str(pval.get("label") or base.get("label") or clean_id)[:48],
            "mode": mode,
            "widgets": clean_widgets,
        }

    ap = str(raw.get("active_preset") or "mapping")
    state["active_preset"] = ap if ap in state["presets"] else "mapping"
    return state


def load_layouts() -> dict[str, Any]:
    ensure_dirs()
    if not LAYOUTS_FILE.is_file():
        return default_layouts_state()
    try:
        data = json.loads(LAYOUTS_FILE.read_text(encoding="utf-8"))
        return _merge_with_defaults(data)
    except (OSError, json.JSONDecodeError) as exc:
        log.debug("Could not read layouts.json, falling back to defaults: %s", exc)
        return default_layouts_state()


def save_layouts(payload: dict[str, Any]) -> dict[str, Any]:
    ensure_dirs()
    current = load_layouts()
    merged = copy.deepcopy(current)
    if "active_preset" in payload:
        merged["active_preset"] = payload["active_preset"]
    if "snap_enabled" in payload:
        merged["snap_enabled"] = payload["snap_enabled"]
    if "grid_size" in payload:
        merged["grid_size"] = payload["grid_size"]
    if isinstance(payload.get("presets"), dict):
        for pid, pval in payload["presets"].items():
            merged.setdefault("presets", {})[pid] = pval

    clean = _merge_with_defaults(merged)
    LAYOUTS_FILE.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
    return clean


def reset_preset(preset_id: str | None = None) -> dict[str, Any]:
    """Reset one preset (or all presets if None) back to factory defaults."""
    defaults = default_layouts_state()
    current = load_layouts()
    if preset_id and preset_id in defaults["presets"]:
        current["presets"][preset_id] = copy.deepcopy(defaults["presets"][preset_id])
        current["active_preset"] = preset_id
    else:
        current = defaults
    ensure_dirs()
    LAYOUTS_FILE.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    return current
