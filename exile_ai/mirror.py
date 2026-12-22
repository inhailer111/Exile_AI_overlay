"""Fast incremental read-only live mirror of the active local Antigravity transcript."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"
DEFAULT_CONVERSATION_ID = "82d7b54b-c9b6-4633-8ac4-a00cb8348d44"

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_LOCK = threading.Lock()
_CACHE: dict[str, dict[str, Any]] = {}


def _find_transcript_file(conversation_id: str | None = None) -> tuple[str, Path | None]:
    if conversation_id:
        p = BRAIN_DIR / conversation_id / ".system_generated" / "logs" / "transcript.jsonl"
        if p.is_file():
            return conversation_id, p

    default_p = BRAIN_DIR / DEFAULT_CONVERSATION_ID / ".system_generated" / "logs" / "transcript.jsonl"
    if default_p.is_file():
        return DEFAULT_CONVERSATION_ID, default_p

    if BRAIN_DIR.is_dir():
        candidates = list(BRAIN_DIR.glob("*/.system_generated/logs/transcript.jsonl"))
        if candidates:
            newest = max(candidates, key=lambda path: path.stat().st_mtime)
            cid = newest.parent.parent.parent.name
            return cid, newest

    return "", None


def _clean_user_content(raw: str) -> str:
    m = _USER_REQ_RE.search(raw or "")
    if m:
        text = m.group(1).strip()
        return text or "[Image / attachment sent]"
    return (raw or "").strip()


def _load_full_lines_map(full_path: Path, needed_indices: set[int]) -> dict[int, dict[str, Any]]:
    """Single-pass read of transcript_full.jsonl ONLY for newly appended truncated indices."""
    out: dict[int, dict[str, Any]] = {}
    if not needed_indices or not full_path.is_file():
        return out
    max_idx = max(needed_indices)
    try:
        with full_path.open("r", encoding="utf-8", errors="replace") as f:
            for i, raw in enumerate(f):
                if i in needed_indices:
                    try:
                        out[i] = json.loads(raw)
                    except json.JSONDecodeError:
                        pass
                if i >= max_idx:
                    break
    except OSError:
        pass
    return out


def get_antigravity_mirror(
    conversation_id: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    cid, transcript_path = _find_transcript_file(conversation_id)
    if not transcript_path:
        return {"conversation_id": cid, "available": False, "messages": []}

    try:
        st = transcript_path.stat()
    except OSError:
        return {"conversation_id": cid, "available": False, "messages": []}

    key = str(transcript_path)
    with _LOCK:
        entry = _CACHE.get(key)
        # Fast path: file unchanged -> 0 disk reads, <0.05ms!
        if entry and entry["mtime_ns"] == st.st_mtime_ns and entry["size"] == st.st_size:
            return {
                "conversation_id": cid,
                "available": True,
                "messages": entry["messages"][-limit:],
            }

        # Reset cache if file was truncated/replaced
        if not entry or st.st_size < entry["offset"]:
            entry = {
                "mtime_ns": 0,
                "size": 0,
                "offset": 0,
                "line_idx": 0,
                "messages": [],
            }

        # Incremental read: only parse newly appended bytes!
        try:
            with transcript_path.open("rb") as f:
                f.seek(entry["offset"])
                chunk = f.read()
                new_offset = f.tell()
        except OSError:
            return {"conversation_id": cid, "available": False, "messages": []}

        # Keep incomplete trailing line (if writer is mid-line) for next call
        last_nl = chunk.rfind(b"\n")
        if last_nl == -1:
            return {
                "conversation_id": cid,
                "available": True,
                "messages": entry["messages"][-limit:],
            }
        complete_bytes = chunk[: last_nl + 1]
        entry["offset"] = entry["offset"] + len(complete_bytes)

        raw_lines = complete_bytes.decode("utf-8", errors="replace").splitlines()
        start_idx = entry["line_idx"]
        parsed_new: list[tuple[int, dict[str, Any]]] = []
        truncated_needed: set[int] = set()

        for rel_i, line in enumerate(raw_lines):
            abs_idx = start_idx + rel_i
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = obj.get("type")
            if t in ("USER_INPUT", "PLANNER_RESPONSE"):
                parsed_new.append((abs_idx, obj))
                if "content" in (obj.get("truncated_fields") or []):
                    truncated_needed.add(abs_idx)

        full_map = _load_full_lines_map(
            transcript_path.with_name("transcript_full.jsonl"), truncated_needed
        )

        messages = entry["messages"]
        for abs_idx, obj in parsed_new:
            t = obj.get("type")
            content = obj.get("content") or ""
            if abs_idx in full_map:
                content = full_map[abs_idx].get("content") or content
            if t == "USER_INPUT":
                cleaned = _clean_user_content(content)
                if cleaned:
                    messages.append(
                        {
                            "id": f"ag-u-{abs_idx}",
                            "role": "user",
                            "content": cleaned,
                            "created_at": obj.get("created_at", ""),
                        }
                    )
            elif t == "PLANNER_RESPONSE":
                cleaned = content.strip()
                if cleaned:
                    messages.append(
                        {
                            "id": f"ag-a-{abs_idx}",
                            "role": "assistant",
                            "content": cleaned,
                            "created_at": obj.get("created_at", ""),
                            "meta": {"model": "Antigravity (This Chat)"},
                        }
                    )

        entry["line_idx"] = start_idx + len(raw_lines)
        entry["mtime_ns"] = st.st_mtime_ns
        entry["size"] = st.st_size
        # Cap in-memory history reasonably
        if len(messages) > 250:
            entry["messages"] = messages[-200:]
        _CACHE[key] = entry

        return {
            "conversation_id": cid,
            "available": True,
            "messages": entry["messages"][-limit:],
        }
