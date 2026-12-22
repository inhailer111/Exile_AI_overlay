"""Bidirectional command bridge between server.py / AI tools and the live GTK overlay HUD."""

from __future__ import annotations

import json
import queue
import threading
import uuid
from typing import Any

_LOCK = threading.Lock()
_HUD_SUBSCRIBERS: list[queue.Queue[str]] = []
_PENDING: dict[str, tuple[threading.Event, dict[str, Any]]] = {}


def subscribe_hud() -> queue.Queue[str]:
    q: queue.Queue[str] = queue.Queue(maxsize=64)
    with _LOCK:
        _HUD_SUBSCRIBERS.append(q)
    return q


def unsubscribe_hud(q: queue.Queue[str]) -> None:
    with _LOCK:
        if q in _HUD_SUBSCRIBERS:
            _HUD_SUBSCRIBERS.remove(q)


def has_connected_hud() -> bool:
    with _LOCK:
        return len(_HUD_SUBSCRIBERS) > 0


def complete_hud_command(req_id: str, payload: dict[str, Any]) -> bool:
    with _LOCK:
        entry = _PENDING.get(req_id)
        if not entry:
            return False
        evt, box = entry
        box.update(payload)
        evt.set()
        return True


def dispatch_hud_command(
    action: str,
    params: dict[str, Any] | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Send a command to the running GTK overlay window and wait for its JSON result."""
    req_id = uuid.uuid4().hex
    evt = threading.Event()
    box: dict[str, Any] = {}
    msg = f"event: hud_cmd\ndata: {json.dumps({'req_id': req_id, 'action': action, 'params': params or {}})}\n\n"

    with _LOCK:
        if not _HUD_SUBSCRIBERS:
            return {
                "ok": False,
                "error": (
                    "The floating Exile AI HUD window is not currently open. "
                    "Launch it with ./launch-gfn-overlay.sh so I can control the PoE Trade & Exile AI tabs."
                ),
            }
        _PENDING[req_id] = (evt, box)
        dead = []
        for q in _HUD_SUBSCRIBERS:
            try:
                q.put_nowait(msg)
            except queue.Full:
                dead.append(q)
        for q in dead:
            _HUD_SUBSCRIBERS.remove(q)

    try:
        if not evt.wait(timeout=timeout):
            return {"ok": False, "error": f"HUD command '{action}' timed out after {timeout}s."}
        return box
    finally:
        with _LOCK:
            _PENDING.pop(req_id, None)
