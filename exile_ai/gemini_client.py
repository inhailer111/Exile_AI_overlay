"""Zero-dependency Gemini REST client with PoE Trade tool calling and Vision."""

from __future__ import annotations

import json
import logging
import urllib.parse
from typing import Any, Callable

log = logging.getLogger("exile_ai.gemini")

from .config import load_config
from .http_pool import PoolHTTPError, PoolNetworkError, http_request_json, http_stream_sse_json
from .tools import build_system_instruction, execute_tool, to_gemini_tool_declarations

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


TOOL_DECLARATIONS = to_gemini_tool_declarations()


def _build_system_instruction(game: str, league: str) -> str:
    return build_system_instruction(game, league)


def _execute_tool(
    name: str,
    args: dict[str, Any],
    default_game: str,
    default_league: str,
    collected_trade_results: list[dict[str, Any]],
    on_proposal: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    return execute_tool(
        name,
        args,
        default_game=default_game,
        default_league=default_league,
        collected_trade_results=collected_trade_results,
        on_proposal=on_proposal,
    )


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
    on_proposal: Callable[[dict[str, Any]], None] | None = None,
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
                on_proposal=on_proposal,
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
