"""SQLite persistence for Exile AI chat sessions and messages."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .config import DATA_DIR, ensure_dirs

DB_PATH = DATA_DIR / "exile_ai.db"
_DB_LOCK = threading.Lock()


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    game TEXT NOT NULL DEFAULT 'poe2',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    meta_json TEXT,
                    created_at REAL NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
                """
            )
            conn.commit()
        finally:
            conn.close()


def ensure_default_session(game: str = "poe2") -> int:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT id FROM sessions ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            if row:
                return int(row["id"])
            now = time.time()
            cur = conn.execute(
                "INSERT INTO sessions (title, game, created_at, updated_at) VALUES (?, ?, ?, ?)",
                ("Exile Session", game, now, now),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()


def list_sessions() -> list[dict[str, Any]]:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT s.id, s.title, s.game, s.created_at, s.updated_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count
                FROM sessions s
                ORDER BY s.updated_at DESC
                LIMIT 30
                """
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def create_session(title: str = "New Chat", game: str = "poe2") -> dict[str, Any]:
    init_db()
    now = time.time()
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "INSERT INTO sessions (title, game, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (title[:80] or "New Chat", game, now, now),
            )
            conn.commit()
            return {
                "id": int(cur.lastrowid),
                "title": title[:80] or "New Chat",
                "game": game,
                "created_at": now,
                "updated_at": now,
                "message_count": 0,
            }
        finally:
            conn.close()


def delete_session(session_id: int) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            conn.commit()
        finally:
            conn.close()


def clear_session_messages(session_id: int) -> None:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (time.time(), session_id),
            )
            conn.commit()
        finally:
            conn.close()


def get_messages(session_id: int, limit: int = 100) -> list[dict[str, Any]]:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                """
                SELECT id, session_id, role, content, meta_json, created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
            results = []
            for r in rows:
                meta = None
                if r["meta_json"]:
                    try:
                        meta = json.loads(r["meta_json"])
                    except json.JSONDecodeError:
                        meta = None
                results.append(
                    {
                        "id": r["id"],
                        "session_id": r["session_id"],
                        "role": r["role"],
                        "content": r["content"],
                        "meta": meta,
                        "created_at": r["created_at"],
                    }
                )
            return results
        finally:
            conn.close()


def add_message(
    session_id: int,
    role: str,
    content: str,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    init_db()
    now = time.time()
    meta_json = json.dumps(meta) if meta else None
    with _DB_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO messages (session_id, role, content, meta_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, role, content, meta_json, now),
            )
            # Auto-title new session from first user message
            if role == "user":
                count_row = conn.execute(
                    "SELECT COUNT(*) AS c FROM messages WHERE session_id = ? AND role = 'user'",
                    (session_id,),
                ).fetchone()
                if count_row and count_row["c"] == 1:
                    first_line = (content.strip().splitlines() or ["New Chat"])[0]
                    title = first_line[:48].strip()
                    if len(first_line) > 48:
                        title += "…"
                    conn.execute(
                        "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                        (title or "New Chat", now, session_id),
                    )
                else:
                    conn.execute(
                        "UPDATE sessions SET updated_at = ? WHERE id = ?",
                        (now, session_id),
                    )
            else:
                conn.execute(
                    "UPDATE sessions SET updated_at = ? WHERE id = ?",
                    (now, session_id),
                )
            conn.commit()
            return {
                "id": int(cur.lastrowid),
                "session_id": session_id,
                "role": role,
                "content": content,
                "meta": meta,
                "created_at": now,
            }
        finally:
            conn.close()
