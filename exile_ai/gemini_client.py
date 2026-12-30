"""Zero-dependency Gemini REST client with PoE Trade tool calling and Vision."""

from __future__ import annotations

import json
import logging
import urllib.parse
from typing import Any, Callable

log = logging.getLogger("exile_ai.gemini")

from .config import load_build_path, load_config, read_notes, save_build_path
from .http_pool import PoolHTTPError, PoolNetworkError, http_request_json, http_stream_sse_json
from .hud_bridge import dispatch_hud_command
from .poe_trade import (
    TradeError,
    build_trade_query,
    find_matching_stats,
    get_leagues,
    search_trade,
)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiError(RuntimeError):
    """Raised on Gemini API errors or missing credentials."""


def _format_pool_http_error(exc: PoolHTTPError) -> GeminiError:
    body = exc.body or ""
    detail = body[:260]
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
            detail = parsed["error"].get("message", detail)
    except json.JSONDecodeError:
        pass
    return GeminiError(f"Gemini API error (HTTP {exc.code}): {detail}")


def _gemini_request(
    path: str,
    api_key: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: int = 45,
) -> dict[str, Any]:
    if not api_key:
        raise GeminiError(
            "No Gemini API key configured. Add one in Settings (Google AI Studio has a free tier)."
        )

    url = f"{GEMINI_API_BASE}/{path.lstrip('/')}"
    headers = {
        "x-goog-api-key": api_key,
        "Accept": "application/json",
    }
    try:
        return http_request_json(
            url,
            method=method,
            headers=headers,
            payload=payload,
            timeout=timeout,
        )
    except PoolHTTPError as exc:
        raise _format_pool_http_error(exc) from exc
    except PoolNetworkError as exc:
        raise GeminiError(f"Network error contacting Gemini API: {exc}") from exc


def _gemini_stream_generate(
    model: str,
    api_key: str,
    payload: dict[str, Any],
    *,
    on_token: Callable[[str], None] | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Stream Gemini SSE chunks over keep-alive HTTPS and assemble a standard response dict."""
    if not api_key:
        raise GeminiError(
            "No Gemini API key configured. Add one in Settings (Google AI Studio has a free tier)."
        )
    enc_model = urllib.parse.quote(model, safe="")
    url = f"{GEMINI_API_BASE}/models/{enc_model}:streamGenerateContent?alt=sse"
    headers = {"x-goog-api-key": api_key}

    merged_parts: list[dict[str, Any]] = []
    block_reason: str | None = None
    try:
        for chunk in http_stream_sse_json(url, method="POST", headers=headers, payload=payload, timeout=timeout):
            pf = chunk.get("promptFeedback") or {}
            if pf.get("blockReason"):
                block_reason = str(pf["blockReason"])
            for cand in chunk.get("candidates") or []:
                parts = (cand.get("content") or {}).get("parts") or []
                for p in parts:
                    if "text" in p and p["text"]:
                        delta = str(p["text"])
                        if on_token:
                            on_token(delta)
                        if merged_parts and "text" in merged_parts[-1] and "functionCall" not in merged_parts[-1]:
                            merged_parts[-1]["text"] += delta
                        else:
                            merged_parts.append({"text": delta})
                    else:
                        merged_parts.append(p)
    except PoolHTTPError as exc:
        raise _format_pool_http_error(exc) from exc
    except PoolNetworkError as exc:
        raise GeminiError(f"Network error streaming Gemini API: {exc}") from exc

    if not merged_parts:
        return {"candidates": [], "promptFeedback": {"blockReason": block_reason or "empty"}}
    return {"candidates": [{"content": {"role": "model", "parts": merged_parts}}]}


def _supports_thinking_budget(model: str) -> bool:
    m = (model or "").lower()
    return "2.5" in m or "thinking" in m


def list_available_models(api_key: str | None = None) -> list[dict[str, str]]:
    """Query Gemini /v1beta/models and return chat-capable Gemini models."""
    key = (api_key or load_config().get("gemini_api_key", "")).strip()
    resp = _gemini_request("models?pageSize=100", key, method="GET", timeout=15)
    models = []
    for item in resp.get("models", []):
        methods = item.get("supportedGenerationMethods", [])
        if "generateContent" not in methods:
            continue
        name = item.get("name", "")
        short_id = name.removeprefix("models/")
        if not short_id.startswith("gemini-"):
            continue
        if any(skip in short_id for skip in ("embedding", "aqa", "imagen", "veo", "tts")):
            continue
        models.append(
            {
                "id": short_id,
                "display_name": item.get("displayName", short_id),
                "description": item.get("description", ""),
            }
        )
    # Sort newer / flash models near the top
    models.sort(key=lambda m: (0 if "flash" in m["id"] else 1, m["id"]), reverse=False)
    return models


TOOL_DECLARATIONS = [
    {
        "functionDeclarations": [
            {
                "name": "lookup_poe_stat_ids",
                "description": (
                    "Search the official Path of Exile 1 or 2 Trade stat database to find exact stat IDs "
                    "(like explicit.stat_3299347043 for maximum life) before calling search_poe_trade. "
                    "Always call this first when the user asks to filter by item mods."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "queries": {
                            "type": "ARRAY",
                            "items": {"type": "STRING"},
                            "description": (
                                "List of mod phrases to look up, e.g. "
                                "['+# to maximum Life', '+#% to Chaos Resistance', '+# to Level of all Lightning Spell Skills']"
                            ),
                        },
                        "game": {
                            "type": "STRING",
                            "enum": ["poe1", "poe2"],
                            "description": "Path of Exile version.",
                        },
                    },
                    "required": ["queries"],
                },
            },
            {
                "name": "search_poe_trade",
                "description": (
                    "Run a live Path of Exile 1 or 2 Trade search on pathofexile.com and return real "
                    "listings, prices, seller names, whisper text, and a direct trade URL. "
                    "Use exact stat IDs returned by lookup_poe_stat_ids."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "game": {"type": "STRING", "enum": ["poe1", "poe2"]},
                        "league": {
                            "type": "STRING",
                            "description": "League name (omit to use the user's currently selected league).",
                        },
                        "name": {
                            "type": "STRING",
                            "description": "Exact unique item name (e.g., 'Headhunter', 'Ingenuity').",
                        },
                        "base_type": {
                            "type": "STRING",
                            "description": "Exact base item type (e.g., 'Utility Belt', 'Heavy Belt', 'Siphoning Wand').",
                        },
                        "term": {
                            "type": "STRING",
                            "description": "General item search term when unsure whether it is a name or base type.",
                        },
                        "rarity": {
                            "type": "STRING",
                            "enum": ["normal", "magic", "rare", "unique", "nonunique"],
                        },
                        "stat_filters": {
                            "type": "ARRAY",
                            "items": {
                                "type": "OBJECT",
                                "properties": {
                                    "id": {"type": "STRING"},
                                    "min": {"type": "NUMBER"},
                                    "max": {"type": "NUMBER"},
                                },
                                "required": ["id"],
                            },
                            "description": "Stat filters using exact IDs from lookup_poe_stat_ids.",
                        },
                        "min_ilvl": {"type": "INTEGER"},
                        "max_price": {"type": "NUMBER"},
                        "price_currency": {
                            "type": "STRING",
                            "description": "e.g., 'divine', 'exalted', 'chaos'",
                        },
                        "online_only": {"type": "BOOLEAN"},
                    },
                },
            },
            {
                "name": "list_poe_leagues",
                "description": "Fetch currently active leagues for PoE 1 or PoE 2.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "game": {"type": "STRING", "enum": ["poe1", "poe2"]},
                    },
                },
            },
            {
                "name": "open_poe_trade_tab",
                "description": (
                    "Open a live pathofexile.com/trade or /trade2 URL directly inside the overlay's "
                    "PoE Trade tab so the user can immediately view listings and click Direct Whisper."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "url": {"type": "STRING", "description": "Trade URL returned by search_poe_trade."},
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "update_build_path",
                "description": (
                    "Update the user's Current Build Path tab (build name, ascendancy, stage, PoB Redux build name, "
                    "or add/mark steps complete)."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "name": {"type": "STRING"},
                        "ascendancy": {"type": "STRING"},
                        "stage": {"type": "STRING"},
                        "pob_build": {"type": "STRING"},
                        "add_step": {
                            "type": "OBJECT",
                            "properties": {
                                "stage": {"type": "STRING"},
                                "title": {"type": "STRING"},
                                "details": {"type": "STRING"},
                                "trade_query": {"type": "STRING"},
                            },
                            "required": ["title"],
                        },
                        "mark_done_title": {
                            "type": "STRING",
                            "description": "Substring of an existing step title to mark as done.",
                        },
                    },
                },
            },
        ]
    }
]


def _build_system_instruction(game: str, league: str) -> str:
    game_label = "Path of Exile 2 (PoE 2)" if game == "poe2" else "Path of Exile 1 (PoE 1)"
    notes = read_notes().strip()
    notes_block = f"\n\nUser's saved build/play notes (notes.md):\n{notes[:1600]}" if notes else ""

    bp = load_build_path()
    next_steps = [
        f"- [{s.get('stage')}] {s.get('title')}" + (f" ({s.get('details')})" if s.get("details") else "")
        for s in bp.get("steps", [])
        if not s.get("done")
    ][:6]
    bp_block = (
        f"\n\nUser's Current Build Path ({bp.get('name')} | {bp.get('ascendancy') or 'Class unset'} | Stage: {bp.get('stage')}):\n"
        + ("\n".join(next_steps) if next_steps else "All milestones completed.")
    )

    return (
        f"You are Exile AI, a fast, concise, expert in-game overlay companion for {game_label} "
        f"(active league: {league}).\n"
        "You are displayed inside a compact game overlay (Steam Overlay or GeForce Now floating HUD), "
        "so keep answers punchy, scannable, and practical (short bullets, bold key numbers, no fluff).\n\n"
        "Guidelines:\n"
        "- Never suggest or generate automation/botting macros that violate GGG's ToS.\n"
        "- When the user asks to find an item to buy, price check an item, or search trade, "
        "USE your tools (`lookup_poe_stat_ids` first for mods, then `search_poe_trade`, and optionally "
        "`open_poe_trade_tab` so it opens live in the HUD's PoE Trade tab).\n"
        "- Use `update_build_path` whenever the user wants to add milestones or update their Current Build Path (linked to local PoB Redux).\n"
        "- If the user pastes an item screenshot (from GeForce Now) or Ctrl+C item text, read the mods "
        "accurately, evaluate whether it's worth keeping/crafting/selling, and offer or run a live price check.\n"
        "- For PoE 2 vs PoE 1 mechanics, respect the active game setting unless the user asks about the other."
        f"{bp_block}{notes_block}"
    )


def _execute_tool(
    name: str,
    args: dict[str, Any],
    default_game: str,
    default_league: str,
    collected_trade_results: list[dict[str, Any]],
) -> dict[str, Any]:
    game = args.get("game") or default_game
    league = args.get("league") or default_league

    try:
        if name == "lookup_poe_stat_ids":
            queries = args.get("queries") or []
            out = {}
            for q in queries[:8]:
                out[q] = find_matching_stats(str(q), game=game, limit=4)
            return {"game": game, "matches": out}

        if name == "list_poe_leagues":
            return {"game": game, "leagues": get_leagues(game)}

        if name == "open_poe_trade_tab":
            return dispatch_hud_command("open_trade_url", {"url": args.get("url", "")})

        if name == "update_build_path":
            bp = load_build_path()
            for k in ("name", "ascendancy", "stage", "pob_build"):
                if args.get(k):
                    bp[k] = str(args[k])
            if isinstance(args.get("add_step"), dict) and args["add_step"].get("title"):
                st = args["add_step"]
                bp.setdefault("steps", []).append(
                    {
                        "id": f"step-{len(bp.get('steps', [])) + 1}",
                        "stage": str(st.get("stage") or "Upgrade"),
                        "title": str(st["title"]),
                        "details": str(st.get("details") or ""),
                        "trade_query": str(st.get("trade_query") or ""),
                        "done": False,
                    }
                )
            if args.get("mark_done_title"):
                needle = str(args["mark_done_title"]).lower()
                for s in bp.get("steps", []):
                    if needle in str(s.get("title", "")).lower():
                        s["done"] = True
            saved = save_build_path(bp)
            return {"ok": True, "build_path": saved}

        if name == "search_poe_trade":
            payload = build_trade_query(
                name=args.get("name"),
                base_type=args.get("base_type"),
                term=args.get("term"),
                rarity=args.get("rarity"),
                stat_filters=args.get("stat_filters"),
                min_ilvl=args.get("min_ilvl"),
                max_price=args.get("max_price"),
                price_currency=args.get("price_currency"),
                online_only=args.get("online_only", True),
                game=game,
            )
            res = search_trade(payload, game=game, league=league, max_results=8)
            collected_trade_results.append(res)
            # Send a compact view back to the LLM to save tokens
            compact_listings = [
                {
                    "name": l["name"],
                    "price": f"{l['price_amount']} {l['price_currency']}" if l["price_amount"] is not None else "unpriced",
                    "ilvl": l["ilvl"],
                    "seller": l["seller_ign"] or l["seller_account"],
                    "status": l["status"],
                    "mods": (l["implicit_mods"] + l["explicit_mods"])[:6],
                }
                for l in res["listings"][:6]
            ]
            return {
                "game": res["game"],
                "league": res["league"],
                "total": res["total"],
                "trade_url": res["trade_url"],
                "summary": res["summary"],
                "top_listings": compact_listings,
            }

        return {"error": f"Unknown tool: {name}"}
    except TradeError as exc:
        return {"error": str(exc)}
    except Exception as exc:
        return {"error": f"Tool execution error: {exc}"}


def chat_with_gemini(
    *,
    history: list[dict[str, Any]],
    user_text: str,
    image_base64: str | None = None,
    image_mime: str = "image/png",
    game: str | None = None,
    league: str | None = None,
    thinking_budget: int | None = 0,
    on_token: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Send a chat turn to Gemini with fast thinkingBudget=0, keep-alive SSE streaming, and tool calling."""
    cfg = load_config()
    api_key = cfg.get("gemini_api_key", "").strip()
    model = cfg.get("model", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    active_game = game or cfg.get("game", "poe2")
    active_league = league or cfg.get("league", "Standard")

    # Trim context on stateless F8 tooltip captures so we don't send 14 stale chat turns
    is_stateless_capture = bool(image_base64) and (
        not user_text.strip() or user_text.strip().upper().startswith("AUTO PRICE CHECK")
    )
    history_window = history[-2:] if is_stateless_capture else history[-14:]

    contents: list[dict[str, Any]] = []
    for msg in history_window:
        role = "user" if msg.get("role") == "user" else "model"
        text = (msg.get("content") or "").strip()
        if text:
            contents.append({"role": role, "parts": [{"text": text}]})

    user_parts: list[dict[str, Any]] = []
    if image_base64:
        clean_b64 = image_base64.split(",", 1)[-1]
        user_parts.append(
            {
                "inlineData": {
                    "mimeType": image_mime or "image/png",
                    "data": clean_b64,
                }
            }
        )
    if user_text.strip():
        user_parts.append({"text": user_text.strip()})
    elif image_base64:
        user_parts.append(
            {
                "text": (
                    "Read this Path of Exile item screenshot carefully. List the item name/base and key mods, "
                    "tell me if it's good or worth crafting/selling, and run a live trade price check if applicable."
                )
            }
        )

    contents.append({"role": "user", "parts": user_parts})

    collected_trade_results: list[dict[str, Any]] = []
    system_instruction = {
        "parts": [{"text": _build_system_instruction(active_game, active_league)}]
    }

    use_thinking_cfg = thinking_budget is not None and _supports_thinking_budget(model)

    # Up to 8 tool-calling hops (e.g. stat lookup -> trade search -> open Trade tab -> update Build Path)
    final_text = ""
    for _ in range(8):
        gen_cfg: dict[str, Any] = {
            "temperature": 0.4,
            "maxOutputTokens": 2048,
        }
        if use_thinking_cfg:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": int(thinking_budget or 0)}

        payload = {
            "systemInstruction": system_instruction,
            "contents": contents,
            "tools": TOOL_DECLARATIONS,
            "generationConfig": gen_cfg,
        }

        try:
            if on_token is not None:
                resp = _gemini_stream_generate(model, api_key, payload, on_token=on_token)
            else:
                resp = _gemini_request(
                    f"models/{urllib.parse.quote(model, safe='')}:generateContent",
                    api_key,
                    method="POST",
                    payload=payload,
                )
        except GeminiError as exc:
            # Graceful fallback if a specific Gemini model rejects thinkingConfig
            if use_thinking_cfg and "thinking" in str(exc).lower():
                use_thinking_cfg = False
                payload["generationConfig"].pop("thinkingConfig", None)
                if on_token is not None:
                    resp = _gemini_stream_generate(model, api_key, payload, on_token=on_token)
                else:
                    resp = _gemini_request(
                        f"models/{urllib.parse.quote(model, safe='')}:generateContent",
                        api_key,
                        method="POST",
                        payload=payload,
                    )
            else:
                raise

        candidates = resp.get("candidates") or []
        if not candidates:
            block_reason = resp.get("promptFeedback", {}).get("blockReason")
            raise GeminiError(f"Gemini returned no response (reason: {block_reason or 'empty'}).")

        model_content = candidates[0].get("content") or {}
        parts = model_content.get("parts") or []
        contents.append({"role": "model", "parts": parts})

        fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
        text_chunks = [p["text"] for p in parts if "text" in p and p["text"]]

        if not fn_calls:
            final_text = "\n".join(text_chunks).strip()
            break

        # Execute each tool call and feed responses back
        fn_response_parts = []
        for call in fn_calls:
            fn_name = call.get("name", "")
            fn_args = call.get("args") or {}
            tool_out = _execute_tool(
                fn_name,
                fn_args,
                default_game=active_game,
                default_league=active_league,
                collected_trade_results=collected_trade_results,
            )
            fn_response_parts.append(
                {
                    "functionResponse": {
                        "name": fn_name,
                        "response": tool_out,
                    }
                }
            )
        contents.append({"role": "user", "parts": fn_response_parts})

    if not final_text:
        final_text = "Completed your trade search — see the live results below."

    return {
        "reply": final_text,
        "model": model,
        "trade_results": collected_trade_results,
    }
