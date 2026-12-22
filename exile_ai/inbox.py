"""File-backed message inbox connecting the floating overlay chat directly to this Antigravity session."""

from __future__ import annotations

import base64
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .config import DATA_DIR, ensure_dirs

INBOX_FILE = DATA_DIR / "inbox.jsonl"
CURSOR_FILE = DATA_DIR / "inbox_cursor.txt"
LISTENER_PID_FILE = DATA_DIR / "listener.pid"
CAPTURES_DIR = DATA_DIR / "captures"

_LOCK = threading.Lock()


def is_listener_active() -> bool:
    if not LISTENER_PID_FILE.is_file():
        return False
    try:
        pid = int(LISTENER_PID_FILE.read_text(encoding="utf-8").strip())
        if pid <= 0:
            return False
        os.kill(pid, 0)
        return True
    except (ValueError, OSError):
        return False


def _read_cursor() -> int:
    if not CURSOR_FILE.is_file():
        return 0
    try:
        return int(CURSOR_FILE.read_text(encoding="utf-8").strip() or "0")
    except (ValueError, OSError):
        return 0


def _write_cursor(val: int) -> None:
    ensure_dirs()
    CURSOR_FILE.write_text(str(val), encoding="utf-8")


def enqueue_overlay_message(
    text: str,
    *,
    image_base64: str | None = None,
    image_mime: str = "image/png",
    game: str = "poe1",
    league: str = "Standard",
) -> dict[str, Any]:
    ensure_dirs()
    image_path = ""
    if image_base64:
        CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
        clean_b64 = image_base64.split(",", 1)[-1]
        ext = "jpg" if "jpeg" in image_mime or "jpg" in image_mime else "png"
        fname = f"overlay_{int(time.time())}_{uuid.uuid4().hex[:6]}.{ext}"
        out_path = CAPTURES_DIR / fname
        out_path.write_bytes(base64.b64decode(clean_b64))
        image_path = str(out_path)

    with _LOCK:
        existing_lines = 0
        if INBOX_FILE.is_file():
            existing_lines = len(INBOX_FILE.read_text(encoding="utf-8", errors="replace").splitlines())
        seq = existing_lines + 1
        entry = {
            "seq": seq,
            "id": uuid.uuid4().hex[:10],
            "text": text.strip(),
            "image_path": image_path,
            "game": game,
            "league": league,
            "timestamp": time.time(),
        }
        with INBOX_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    return entry


def get_unread_messages() -> list[dict[str, Any]]:
    """Return overlay messages sent after the current cursor (without consuming)."""
    if not INBOX_FILE.is_file():
        return []
    cursor = _read_cursor()
    out: list[dict[str, Any]] = []
    try:
        for line in INBOX_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
                if int(obj.get("seq", 0)) > cursor:
                    out.append(obj)
            except (json.JSONDecodeError, ValueError):
                continue
    except OSError:
        pass
    return out


def consume_next_messages() -> list[dict[str, Any]]:
    """Consume and return all unread overlay messages, advancing the cursor."""
    with _LOCK:
        unread = get_unread_messages()
        if unread:
            max_seq = max(int(m.get("seq", 0)) for m in unread)
            _write_cursor(max_seq)
        return unread
