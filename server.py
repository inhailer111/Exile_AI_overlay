#!/usr/bin/env python3
"""Exile AI Overlay — Local HTTP server (zero external Python dependencies)."""

from __future__ import annotations

import argparse
import json
import mimetypes
import queue
import subprocess
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from exile_ai.ai_providers import (
    PROVIDER_PRESETS,
    chat_with_active_provider,
    list_provider_models,
)
from exile_ai.config import (
    ROOT_DIR,
    get_public_config,
    is_dev_edition,
    load_build_path,
    load_config,
    read_notes,
    save_build_path,
    save_config,
    write_notes,
)
from exile_ai.db import (
    add_message,
    clear_session_messages,
    create_session,
    delete_session,
    ensure_default_session,
    get_messages,
    init_db,
    list_sessions,
)
from exile_ai.fast_pricecheck import fast_price_check_image
from exile_ai.ag_sdk_agent import chat_with_antigravity_sdk, sdk_is_installed
from exile_ai.gemini_client import GeminiError, chat_with_gemini, list_available_models
from exile_ai.hud_bridge import (
    complete_hud_command,
    dispatch_hud_command,
    has_connected_hud,
    subscribe_hud,
    unsubscribe_hud,
)
from exile_ai.inbox import (
    enqueue_overlay_message,
    get_unread_messages,
    is_listener_active,
)
from exile_ai.layouts import load_layouts, reset_preset, save_layouts
from exile_ai.mirror import get_antigravity_mirror
from exile_ai.pob_local import (
    decode_pob_code,
    headless_engine_status,
    list_local_builds,
    load_pob_changelog,
    parse_pob_xml_summary,
    run_headless_calc,
)
from exile_ai.pob_tree import get_tree_geometry
from exile_ai.poe_ninja import lookup_ninja_price
from exile_ai.tools import (
    clear_pending_proposal,
    confirm_and_apply_proposal,
    load_pending_proposal,
)
from exile_ai.trade_radar import (
    build_craft_guide,
    check_my_listings,
    probe_live_turnover,
    scan_market,
    scan_profit_playbook,
)
from exile_ai.poe_trade import (
    TradeError,
    build_trade_query,
    enrich_item_with_stat_ids,
    find_matching_stats,
    get_leagues,
    is_poe_item_text,
    parse_clipboard_item,
    price_check_parsed_item,
    search_trade,
)

WEB_DIR = (ROOT_DIR / "web").resolve()

# Simple pub/sub broker for Server-Sent Events (e.g. GFN hotkey capture -> overlay UI)
_SSE_LOCK = threading.Lock()
_SSE_SUBSCRIBERS: list[queue.Queue[str]] = []


def broadcast_sse(event_name: str, data: dict[str, Any]) -> int:
    payload = f"event: {event_name}\ndata: {json.dumps(data)}\n\n"
    with _SSE_LOCK:
        dead = []
        for q in _SSE_SUBSCRIBERS:
            try:
                q.put_nowait(payload)
            except queue.Full:
                dead.append(q)
        for q in dead:
            _SSE_SUBSCRIBERS.remove(q)
        return len(_SSE_SUBSCRIBERS)


class ExileHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Suppress noisy high-frequency polling logs; log real actions & errors
        if not args or not isinstance(args[0], str):
            return
        req_line = args[0]
        if (
            "/api/antigravity-mirror" in req_line
            or "/api/build-path" in req_line
            or "/api/pob/status" in req_line
            or "/api/health" in req_line
        ):
            return
        if "/api/" in req_line:
            sys.stderr.write(f"[ExileAI] {self.address_string()} - {fmt % args}\n")

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self, max_bytes: int = 12 * 1024 * 1024) -> dict[str, Any]:
        length_hdr = self.headers.get("Content-Length", "0")
        try:
            length = int(length_hdr)
        except ValueError:
            raise ValueError("Invalid Content-Length")
        if length > max_bytes:
            raise ValueError("Request body too large")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("Expected JSON object")
        return parsed

    def _serve_static(self, rel_path: str) -> None:
        if rel_path in ("", "/"):
            rel_path = "/index.html"
        rel_clean = urllib.parse.unquote(rel_path).lstrip("/")
        web_root = WEB_DIR.resolve()
        candidate = (web_root / rel_clean).resolve()
        if not candidate.is_relative_to(web_root) or not candidate.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        ctype, _ = mimetypes.guess_type(str(candidate))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"

        data = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q: queue.Queue[str] = queue.Queue(maxsize=32)
        with _SSE_LOCK:
            _SSE_SUBSCRIBERS.append(q)

        try:
            self.wfile.write(b"event: connected\ndata: {\"ok\": true}\n\n")
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=20)
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with _SSE_LOCK:
                if q in _SSE_SUBSCRIBERS:
                    _SSE_SUBSCRIBERS.remove(q)

    def _handle_hud_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = subscribe_hud()
        try:
            self.wfile.write(b"event: hud_ready\ndata: {\"ok\": true}\n\n")
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=20)
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            unsubscribe_hud(q)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/events":
            self._handle_sse()
            return

        if path == "/api/hud-commands":
            self._handle_hud_sse()
            return

        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "service": "exile-ai-overlay",
                    "hud_connected": has_connected_hud(),
                    "time": time.time(),
                },
            )
            return

        if path == "/api/config":
            pub = get_public_config()
            pub["sdk_installed"] = sdk_is_installed() if pub.get("is_dev_edition") else False
            pub["hud_connected"] = has_connected_hud()
            pub["provider_presets"] = PROVIDER_PRESETS
            self._send_json(HTTPStatus.OK, {"config": pub})
            return

        if path == "/api/notes":
            self._send_json(HTTPStatus.OK, {"notes": read_notes()})
            return

        if path == "/api/build-path":
            self._send_json(HTTPStatus.OK, {"build_path": load_build_path()})
            return

        if path == "/api/layouts":
            self._send_json(HTTPStatus.OK, {"layouts": load_layouts()})
            return

        if path == "/api/pob/status":
            builds = list_local_builds()[:20]
            sel_path = (qs.get("path") or [builds[0]["path"] if builds else ""])[0]
            pending_prop = load_pending_proposal()
            active_summary = None
            if sel_path and Path(sel_path).is_file():
                try:
                    active_summary = parse_pob_xml_summary(
                        Path(sel_path).read_text(encoding="utf-8", errors="replace"),
                        build_path=sel_path,
                    )
                    active_summary["path"] = sel_path
                    active_summary["file_name"] = Path(sel_path).stem
                    # Overlay staged AI proposal diff onto tree & gear badges without touching disk
                    if pending_prop and Path(pending_prop.get("build_path", "")).resolve() == Path(sel_path).resolve():
                        pdiff = pending_prop.get("diff_nodes") or {}
                        active_summary["diff_nodes"] = {
                            "added": list(dict.fromkeys((active_summary.get("diff_nodes", {}).get("added") or []) + (pdiff.get("added") or []))),
                            "removed": list(dict.fromkeys((active_summary.get("diff_nodes", {}).get("removed") or []) + (pdiff.get("removed") or []))),
                        }
                        active_summary["changed_slots"] = list(
                            dict.fromkeys((active_summary.get("changed_slots") or []) + (pending_prop.get("changed_slots") or []))
                        )
                except Exception as exc:
                    active_summary = {"error": str(exc), "path": sel_path}
            self._send_json(
                HTTPStatus.OK,
                {
                    "engine": headless_engine_status(),
                    "builds": builds,
                    "active_build": active_summary,
                    "changelog": load_pob_changelog(limit=20),
                    "pending_proposal": pending_prop,
                },
            )
            return

        if path == "/api/pob/tree":
            ver = (qs.get("version") or [None])[0]
            self._send_json(HTTPStatus.OK, get_tree_geometry(ver))
            return

        if path == "/api/ninja/price":
            q = (qs.get("q") or [""])[0].strip()
            league = (qs.get("league") or [load_config().get("league", "Standard")])[0]
            self._send_json(HTTPStatus.OK, lookup_ninja_price(q, league=league))
            return

        if path == "/api/radar/scan":
            cfg = load_config()
            league = (qs.get("league") or [cfg.get("league", "Standard")])[0]
            method = (qs.get("method") or ["all"])[0]
            effort = (qs.get("effort") or ["all"])[0]
            sort_by = (qs.get("sort") or ["score"])[0]
            try:
                min_c = float((qs.get("min_c") or ["2"])[0])
            except ValueError:
                min_c = 2.0
            try:
                max_c = float((qs.get("max_c") or ["5000"])[0])
            except ValueError:
                max_c = 5000.0
            try:
                limit = max(5, min(60, int((qs.get("limit") or ["40"])[0])))
            except ValueError:
                limit = 40
            refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
            try:
                res = scan_profit_playbook(
                    league=league,
                    method=method,
                    effort=effort,
                    min_budget=min_c,
                    max_budget=max_c,
                    sort_by=sort_by,
                    limit=limit,
                    force_refresh=refresh,
                )
                self._send_json(HTTPStatus.OK, res)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            return

        if path == "/api/antigravity-mirror":
            if not is_dev_edition():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Developer Edition feature disabled in Public mode"})
                return
            cid = (qs.get("conversation_id") or [None])[0]
            data = get_antigravity_mirror(conversation_id=cid, limit=60)
            data["listener_active"] = is_listener_active()
            data["pending_messages"] = get_unread_messages()
            self._send_json(HTTPStatus.OK, data)
            return

        if path == "/api/models":
            provider = (qs.get("provider") or [None])[0]
            base_url = (qs.get("base_url") or [None])[0]
            try:
                models = list_provider_models(provider=provider, base_url=base_url)
                self._send_json(HTTPStatus.OK, {"models": models})
            except GeminiError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "models": []})
            return

        if path == "/api/leagues":
            game = (qs.get("game") or [load_config().get("game", "poe2")])[0]
            refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
            leagues = get_leagues(game=game, force_refresh=refresh)
            self._send_json(HTTPStatus.OK, {"game": game, "leagues": leagues})
            return

        if path == "/api/stats/search":
            q = (qs.get("q") or [""])[0].strip()
            game = (qs.get("game") or [load_config().get("game", "poe2")])[0]
            if not q:
                self._send_json(HTTPStatus.OK, {"matches": []})
                return
            try:
                matches = find_matching_stats(q, game=game, limit=12)
                self._send_json(HTTPStatus.OK, {"game": game, "matches": matches})
            except TradeError as exc:
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc), "matches": []})
            return

        if path == "/api/sessions":
            cfg = load_config()
            default_id = ensure_default_session(cfg.get("game", "poe2"))
            self._send_json(
                HTTPStatus.OK,
                {"sessions": list_sessions(), "default_session_id": default_id},
            )
            return

        if path.startswith("/api/sessions/") and path.endswith("/messages"):
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[2].isdigit():
                sid = int(parts[2])
                self._send_json(HTTPStatus.OK, {"messages": get_messages(sid)})
                return

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
            return

        if path == "/api/config":
            saved_cfg = save_config(body)
            resp: dict[str, Any] = {"config": get_public_config()}
            if any(k in body for k in ("hotkey_pricecheck", "hotkey_hud", "hotkey_chat")):
                if has_connected_hud():
                    resp["hotkeys_status"] = dispatch_hud_command(
                        "update_hotkeys",
                        {
                            "hotkey_pricecheck": saved_cfg.get("hotkey_pricecheck", "F8"),
                            "hotkey_hud": saved_cfg.get("hotkey_hud", "F9"),
                            "hotkey_chat": saved_cfg.get("hotkey_chat", "F10"),
                        },
                        timeout=4.0,
                    )
                else:
                    resp["hotkeys_status"] = {"ok": True, "deferred": True}
            self._send_json(HTTPStatus.OK, resp)
            return

        if path == "/api/notes":
            write_notes(str(body.get("notes", "")))
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/build-path":
            updated = save_build_path(body)
            self._send_json(HTTPStatus.OK, {"build_path": updated})
            return

        if path == "/api/layouts":
            updated = save_layouts(body)
            broadcast_sse("layouts_updated", {"active_preset": updated.get("active_preset")})
            self._send_json(HTTPStatus.OK, {"layouts": updated})
            return

        if path == "/api/layouts/reset":
            preset_id = body.get("preset_id") or None
            updated = reset_preset(str(preset_id) if preset_id else None)
            broadcast_sse("layouts_updated", {"active_preset": updated.get("active_preset")})
            self._send_json(HTTPStatus.OK, {"layouts": updated})
            return

        if path == "/api/pob/open":
            script = ROOT_DIR / "scripts" / "toggle-pob-redux.sh"
            if script.is_file():
                subprocess.Popen(
                    [str(script)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._send_json(HTTPStatus.OK, {"ok": True})
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "PoB toggle script not found"})
            return

        if path == "/api/pob/calc":
            source = str(body.get("source") or "").strip()
            test_item = str(body.get("test_item") or "").strip() or None
            if not source:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Provide PoB file path, pobb.in URL, or PoB code"})
                return
            try:
                p = Path(source)
                xml_text = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else decode_pob_code(source)
                res = run_headless_calc(xml_text, test_item_text=test_item)
                self._send_json(HTTPStatus.OK, res)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/pob/proposal/apply":
            try:
                res = confirm_and_apply_proposal(body.get("proposal_id"))
                broadcast_sse("pob_proposal", {"cleared": True, "applied": True})
                self._send_json(HTTPStatus.OK, res)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/pob/proposal/discard":
            clear_pending_proposal()
            broadcast_sse("pob_proposal", {"cleared": True, "applied": False})
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/pop-antigravity":
            if not is_dev_edition():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Developer Edition feature disabled in Public mode"})
                return
            script = ROOT_DIR / "scripts" / "toggle-antigravity-popup.sh"
            if script.is_file():
                subprocess.Popen(
                    [str(script)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._send_json(HTTPStatus.OK, {"ok": True})
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Popup script not found"})
            return

        if path == "/api/antigravity-send":
            if not is_dev_edition():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Developer Edition feature disabled in Public mode"})
                return
            cfg = load_config()
            text = str(body.get("message") or "").strip()
            image_b64 = body.get("image_base64")
            image_mime = str(body.get("image_mime") or "image/png")
            game = str(body.get("game") or cfg.get("game", "poe1"))
            league = str(body.get("league") or cfg.get("league", "Standard"))
            if not text and not image_b64:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty message"})
                return
            entry = enqueue_overlay_message(
                text or "[Screenshot attached from overlay]",
                image_base64=image_b64,
                image_mime=image_mime,
                game=game,
                league=league,
            )
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "entry": entry,
                    "listener_active": is_listener_active(),
                },
            )
            return

        if path == "/api/hud-result":
            req_id = str(body.get("req_id") or "")
            ok = complete_hud_command(req_id, body)
            self._send_json(HTTPStatus.OK, {"ok": ok})
            return

        if path == "/api/hud-exec":
            action = str(body.get("action") or "").strip()
            params = body.get("params") if isinstance(body.get("params"), dict) else {}
            if not action:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "action is required"})
                return
            res = dispatch_hud_command(action, params, timeout=14.0)
            self._send_json(HTTPStatus.OK, res)
            return

        if path == "/api/sessions":
            cfg = load_config()
            title = str(body.get("title") or "New Chat")
            game = str(body.get("game") or cfg.get("game", "poe2"))
            session = create_session(title=title, game=game)
            self._send_json(HTTPStatus.CREATED, {"session": session})
            return

        if path.startswith("/api/sessions/") and path.endswith("/clear"):
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[2].isdigit():
                clear_session_messages(int(parts[2]))
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

        if path == "/api/item/parse":
            raw_text = str(body.get("raw_text") or "").strip()
            game = str(body.get("game") or load_config().get("game", "poe2"))
            match_stats = body.get("match_stats", True)
            if not raw_text:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "raw_text is required"})
                return
            item = parse_clipboard_item(raw_text)
            if match_stats:
                item = enrich_item_with_stat_ids(item, game=game)
            self._send_json(
                HTTPStatus.OK,
                {"is_poe_item": is_poe_item_text(raw_text), "item": item},
            )
            return

        if path == "/api/trade/price-check":
            cfg = load_config()
            game = str(body.get("game") or cfg.get("game", "poe2"))
            league = str(body.get("league") or cfg.get("league", "Standard"))
            item = body.get("item")
            raw_text = body.get("raw_text")
            if not item and raw_text:
                item = parse_clipboard_item(str(raw_text))
            if not isinstance(item, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Provide item or raw_text"})
                return
            try:
                result = price_check_parsed_item(
                    item,
                    game=game,
                    league=league,
                    selected_stats=body.get("selected_stats"),
                    use_base_type=bool(body.get("use_base_type", True)),
                    online_only=bool(body.get("online_only", True)),
                )
                self._send_json(HTTPStatus.OK, {"result": result})
            except TradeError as exc:
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            return

        if path == "/api/trade/search":
            cfg = load_config()
            game = str(body.get("game") or cfg.get("game", "poe2"))
            league = str(body.get("league") or cfg.get("league", "Standard"))
            try:
                payload = build_trade_query(
                    name=body.get("name") or None,
                    base_type=body.get("base_type") or None,
                    term=body.get("term") or None,
                    rarity=body.get("rarity") or None,
                    stat_filters=body.get("stat_filters") or None,
                    min_ilvl=body.get("min_ilvl"),
                    corrupted=body.get("corrupted"),
                    max_price=body.get("max_price"),
                    price_currency=body.get("price_currency") or None,
                    online_only=bool(body.get("online_only", True)),
                    game=game,
                )
                result = search_trade(payload, game=game, league=league, max_results=10)
                self._send_json(HTTPStatus.OK, {"result": result})
            except TradeError as exc:
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            return

        if path == "/api/chat":
            cfg = load_config()
            game = str(body.get("game") or cfg.get("game", "poe2"))
            league = str(body.get("league") or cfg.get("league", "Standard"))
            session_id = body.get("session_id")
            if not session_id:
                session_id = ensure_default_session(game)
            else:
                session_id = int(session_id)

            user_text = str(body.get("message") or "").strip()
            image_b64 = body.get("image_base64")
            image_mime = str(body.get("image_mime") or "image/png")
            stream_id = str(body.get("stream_id") or "").strip()

            if not user_text and not image_b64:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty message"})
                return

            history = get_messages(session_id, limit=30)
            user_meta: dict[str, Any] = {}
            if image_b64:
                user_meta["has_image"] = True
            if is_poe_item_text(user_text):
                user_meta["parsed_item"] = parse_clipboard_item(user_text)

            user_msg = add_message(
                session_id,
                "user",
                user_text or "[Item screenshot attached]",
                meta=user_meta or None,
            )

            on_tok = None
            if stream_id:
                def _push_delta(delta: str) -> None:
                    broadcast_sse(
                        "chat_stream",
                        {"stream_id": stream_id, "session_id": session_id, "delta": delta},
                    )
                on_tok = _push_delta

            def _push_proposal(prop: dict[str, Any]) -> None:
                broadcast_sse("pob_proposal", prop)

            try:
                if is_dev_edition(cfg) and cfg.get("agent_engine") == "antigravity_sdk" and not image_b64:
                    ai_out = chat_with_antigravity_sdk(
                        history=history,
                        user_text=user_text,
                        game=game,
                        league=league,
                    )
                else:
                    ai_out = chat_with_active_provider(
                        history=history,
                        user_text=user_text,
                        image_base64=image_b64,
                        image_mime=image_mime,
                        game=game,
                        league=league,
                        on_token=on_tok,
                        on_proposal=_push_proposal,
                    )
            except GeminiError as exc:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": str(exc), "user_message": user_msg},
                )
                return

            if stream_id:
                broadcast_sse("chat_stream", {"stream_id": stream_id, "session_id": session_id, "done": True})

            assistant_meta: dict[str, Any] = {"model": ai_out.get("model")}
            if ai_out.get("trade_results"):
                assistant_meta["trade_results"] = ai_out["trade_results"]

            assistant_msg = add_message(
                session_id,
                "assistant",
                ai_out["reply"],
                meta=assistant_meta,
            )
            self._send_json(
                HTTPStatus.OK,
                {
                    "session_id": session_id,
                    "user_message": user_msg,
                    "assistant_message": assistant_msg,
                },
            )
            return

        if path == "/api/radar/turnover":
            cfg = load_config()
            term = str(body.get("term") or "").strip()
            game = str(body.get("game") or cfg.get("game", "poe1"))
            league = str(body.get("league") or cfg.get("league", "Standard"))
            status = str(body.get("status") or "securable")
            gem_level = body.get("gem_level")
            gem_quality = body.get("gem_quality")
            try:
                res = probe_live_turnover(
                    term=term,
                    game=game,
                    league=league,
                    status=status,
                    gem_level=int(gem_level) if gem_level else None,
                    gem_quality=int(gem_quality) if gem_quality else None,
                )
                self._send_json(HTTPStatus.OK, res)
            except TradeError as exc:
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/radar/guide":
            cfg = load_config()
            name = str(body.get("name") or "").strip()
            if not name:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Item name is required"})
                return
            try:
                res = build_craft_guide(
                    name=name,
                    category=str(body.get("category") or ""),
                    base_type=str(body.get("base_type") or ""),
                    variant=str(body.get("variant") or ""),
                    details=str(body.get("details") or ""),
                    chaos=float(body["chaos"]) if body.get("chaos") is not None else None,
                    league=str(body.get("league") or cfg.get("league", "Standard")),
                )
                self._send_json(HTTPStatus.OK, res)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/radar/my-listings":
            cfg = load_config()
            acct = str(body.get("account") or cfg.get("poe_account") or "").strip()
            game = str(body.get("game") or cfg.get("game", "poe1"))
            league = str(body.get("league") or cfg.get("league", "Standard"))
            status = str(body.get("status") or "any")
            if acct and acct != cfg.get("poe_account"):
                save_config({"poe_account": acct})
            try:
                res = check_my_listings(account=acct, game=game, league=league, status=status)
                self._send_json(HTTPStatus.OK, res)
            except TradeError as exc:
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/pricecheck/fast":
            cfg = load_config()
            img_b64 = str(body.get("image_base64") or "")
            img_mime = str(body.get("image_mime") or "image/jpeg")
            game = str(body.get("game") or cfg.get("game", "poe1"))
            league = str(body.get("league") or cfg.get("league", "Standard"))
            if not img_b64:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "image_base64 is required"})
                return
            res = fast_price_check_image(img_b64, image_mime=img_mime, game=game, league=league)
            self._send_json(HTTPStatus.OK, res)
            return

        if path == "/api/capture-ingest":
            # Called by scripts/capture-tooltip.sh (GFN F8 / Ctrl+Alt+D hotkey)
            cfg = load_config()
            kind = str(body.get("kind") or "text")
            auto_pc = bool(body.get("auto_price_check", False))
            event_payload: dict[str, Any] = {
                "kind": kind,
                "timestamp": time.time(),
                "already_queued": False,
            }
            if kind == "item_text":
                raw_text = str(body.get("raw_text") or "")
                event_payload["raw_text"] = raw_text
                event_payload["is_poe_item"] = is_poe_item_text(raw_text)
            elif kind == "image":
                img_b64 = str(body.get("image_base64") or "")
                img_mime = str(body.get("image_mime") or "image/png")
                event_payload["image_base64"] = img_b64
                event_payload["image_mime"] = img_mime
                active_league = cfg.get("league", "Standard")
                active_game = cfg.get("game", "poe1")

                # Tier-2 sub-second local OCR fast-path (when RapidOCR or Tesseract is installed)
                fast_res = None
                if auto_pc and img_b64:
                    fast_res = fast_price_check_image(
                        img_b64,
                        image_mime=img_mime,
                        game=active_game,
                        league=active_league,
                    )
                    if fast_res.get("ok"):
                        event_payload["fast_result"] = fast_res

                # Tier-3 fallback: auto-queue straight to Antigravity when in Dev Edition and listener is active
                if auto_pc and img_b64 and is_dev_edition(cfg) and is_listener_active() and not (fast_res and fast_res.get("ok")):
                    bp_name = (load_build_path().get("pob_build") or "").strip()
                    char_clause = f" for {bp_name}" if bp_name else " for my active build"
                    entry = enqueue_overlay_message(
                        f"AUTO PRICE CHECK (GFN Tooltip Capture): Read this item tooltip screenshot, "
                        f"give me its live {active_league} price (poe.ninja / Instant Buyout), say whether to "
                        f"keep, sell, craft, or vendor it, and note if it's an upgrade{char_clause}.",
                        image_base64=img_b64,
                        image_mime=img_mime,
                        game=active_game,
                        league=active_league,
                    )
                    event_payload["already_queued"] = True
                    event_payload["queued_entry"] = entry
            else:
                event_payload["text"] = str(body.get("text") or "")

            listeners = broadcast_sse("capture", event_payload)
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "listeners": listeners,
                    "queued_to_antigravity": event_payload["already_queued"],
                },
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/sessions/"):
            parts = path.strip("/").split("/")
            if len(parts) == 3 and parts[2].isdigit():
                delete_session(int(parts[2]))
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {path}"})


def main() -> None:
    parser = argparse.ArgumentParser(description="Exile AI Overlay Server")
    parser.add_argument("--host", default=None, help="Bind host (default from config: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default from config: 8765)")
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Run environment & dependency health check and exit",
    )
    args = parser.parse_args()

    if args.doctor:
        from exile_ai.doctor import run_doctor

        raise SystemExit(run_doctor())

    init_db()
    cfg = load_config()
    host = args.host or cfg.get("host", "127.0.0.1")
    port = args.port or int(cfg.get("port", 8765))

    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((host, port), ExileHandler)
    print(f"Exile AI Overlay listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Exile AI Overlay...", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
