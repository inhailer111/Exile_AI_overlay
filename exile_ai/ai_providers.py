"""Multi-provider AI adapter (pure Python stdlib + persistent HTTP keep-alive pool).

Supports:
  - Google Gemini REST (`ai_provider = "gemini"`, default, free Google AI Studio key)
  - Any OpenAI-compatible `/chat/completions` endpoint (`ai_provider = "openai_compat"`):
    OpenRouter, OpenAI, Claude/DeepSeek gateways, and local Ollama / LM Studio.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

from .config import load_config
from .gemini_client import GeminiError, chat_with_gemini, list_available_models
from .http_pool import PoolHTTPError, PoolNetworkError, http_request_json, http_stream_sse_json
from .tools import build_system_instruction, execute_tool, to_openai_tools

log = logging.getLogger("exile_ai.ai_providers")

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "gemini": {
        "label": "Google Gemini (Free AI Studio key)",
        "provider": "gemini",
        "base_url": "",
        "default_model": "gemini-2.5-flash",
    },
    "openrouter": {
        "label": "OpenRouter (Gemini / Claude / DeepSeek / GPT)",
        "provider": "openai_compat",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.5-flash",
    },
    "ollama": {
        "label": "Ollama (Local — zero API key)",
        "provider": "openai_compat",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:7b",
    },
    "lmstudio": {
        "label": "LM Studio (Local — zero API key)",
        "provider": "openai_compat",
        "base_url": "http://127.0.0.1:1234/v1",
        "default_model": "local-model",
    },
    "openai": {
        "label": "OpenAI API",
        "provider": "openai_compat",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
    },
}


class ProviderError(GeminiError):
    """Raised when an AI provider call fails (inherits GeminiError for uniform HTTP handling)."""


def _is_local_url(base_url: str) -> bool:
    low = (base_url or "").lower()
    return "127.0.0.1" in low or "localhost" in low or "::1" in low


def _openai_headers(base_url: str, api_key: str) -> dict[str, str]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    elif _is_local_url(base_url):
        headers["Authorization"] = "Bearer local"
    if "openrouter.ai" in (base_url or "").lower():
        headers["HTTP-Referer"] = "https://github.com/inhailer111/Exile_AI_overlay"
        headers["X-Title"] = "Exile AI Overlay"
    return headers


def list_provider_models(
    *,
    provider: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> list[dict[str, str]]:
    """List available chat models for either Gemini or an OpenAI-compatible provider."""
    cfg = load_config()
    active_provider = (provider or cfg.get("ai_provider") or "gemini").strip()
    if active_provider == "gemini":
        return list_available_models(api_key or cfg.get("gemini_api_key", ""))

    url_base = (base_url or cfg.get("openai_base_url") or "https://openrouter.ai/api/v1").rstrip("/")
    key = (api_key or cfg.get("openai_api_key") or "").strip()
    if not key and not _is_local_url(url_base):
        raise ProviderError("Add an API key for this provider in Setup (local Ollama/LM Studio need no key).")

    try:
        resp = http_request_json(
            f"{url_base}/models",
            method="GET",
            headers=_openai_headers(url_base, key),
            timeout=15,
        )
    except PoolHTTPError as exc:
        raise ProviderError(f"Provider /models error (HTTP {exc.code}): {exc.body[:220]}") from exc
    except PoolNetworkError as exc:
        raise ProviderError(f"Could not reach provider at {url_base}: {exc}") from exc

    rows = resp.get("data") if isinstance(resp, dict) else []
    models: list[dict[str, str]] = []
    for item in rows or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        mid = str(item["id"])
        models.append(
            {
                "id": mid,
                "display_name": str(item.get("name") or mid),
                "description": str(item.get("description") or "")[:160],
            }
        )
    models.sort(key=lambda m: m["id"])
    return models[:150]


def _stream_openai_chat(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    on_token: Callable[[str], None] | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Stream an OpenAI-compatible SSE chat completion and reconstruct message + tool_calls."""
    text_parts: list[str] = []
    tool_calls_by_idx: dict[int, dict[str, Any]] = {}

    for chunk in http_stream_sse_json(url, method="POST", headers=headers, payload=payload, timeout=timeout):
        choices = chunk.get("choices") or []
        if not choices:
            continue
        delta = choices[0].get("delta") or {}
        if delta.get("content"):
            tok = str(delta["content"])
            text_parts.append(tok)
            if on_token:
                on_token(tok)
        for tc in delta.get("tool_calls") or []:
            idx = int(tc.get("index", 0))
            slot = tool_calls_by_idx.setdefault(
                idx,
                {"id": tc.get("id") or f"call_{idx}", "type": "function", "function": {"name": "", "arguments": ""}},
            )
            if tc.get("id"):
                slot["id"] = tc["id"]
            fn = tc.get("function") or {}
            if fn.get("name"):
                slot["function"]["name"] += str(fn["name"])
            if fn.get("arguments"):
                slot["function"]["arguments"] += str(fn["arguments"])

    ordered_calls = [tool_calls_by_idx[k] for k in sorted(tool_calls_by_idx)]
    msg: dict[str, Any] = {"role": "assistant", "content": "".join(text_parts)}
    if ordered_calls:
        msg["tool_calls"] = ordered_calls
    return msg


def chat_with_openai_compat(
    *,
    history: list[dict[str, Any]],
    user_text: str,
    image_base64: str | None = None,
    image_mime: str = "image/jpeg",
    game: str | None = None,
    league: str | None = None,
    on_token: Callable[[str], None] | None = None,
    on_proposal: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Chat against any OpenAI-compatible `/chat/completions` provider with tool calling & SSE streaming."""
    cfg = load_config()
    base_url = (cfg.get("openai_base_url") or "https://openrouter.ai/api/v1").rstrip("/")
    api_key = (cfg.get("openai_api_key") or "").strip()
    model = (cfg.get("model") or "google/gemini-2.5-flash").strip()
    active_game = game or cfg.get("game", "poe1")
    active_league = league or cfg.get("league", "Standard")

    if not api_key and not _is_local_url(base_url):
        raise ProviderError(
            "No API key configured for your OpenAI-compatible provider. Add one in Setup (or point Base URL to local Ollama/LM Studio)."
        )

    is_stateless_capture = bool(image_base64) and (
        not user_text.strip() or user_text.strip().upper().startswith("AUTO PRICE CHECK")
    )
    history_window = history[-2:] if is_stateless_capture else history[-14:]

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": build_system_instruction(active_game, active_league)}
    ]
    for msg in history_window:
        role = "user" if msg.get("role") == "user" else "assistant"
        txt = (msg.get("content") or "").strip()
        if txt:
            messages.append({"role": role, "content": txt})

    if image_base64:
        clean_b64 = image_base64.split(",", 1)[-1]
        data_url = f"data:{image_mime or 'image/jpeg'};base64,{clean_b64}"
        prompt_txt = user_text.strip() or (
            "Read this Path of Exile item screenshot, list key mods, and run a live trade price check."
        )
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_txt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        )
    else:
        messages.append({"role": "user", "content": user_text.strip()})

    endpoint = f"{base_url}/chat/completions"
    headers = _openai_headers(base_url, api_key)
    tools = to_openai_tools()
    collected_trade_results: list[dict[str, Any]] = []
    final_text = ""

    for _ in range(8):
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "tools": tools,
            "temperature": 0.4,
            "max_tokens": 2048,
        }
        try:
            if on_token is not None:
                payload["stream"] = True
                assistant_msg = _stream_openai_chat(endpoint, headers, payload, on_token=on_token)
            else:
                resp = http_request_json(endpoint, method="POST", headers=headers, payload=payload, timeout=60)
                choices = resp.get("choices") or []
                if not choices:
                    raise ProviderError("Provider returned no completion choices.")
                assistant_msg = choices[0].get("message") or {}
        except PoolHTTPError as exc:
            raise ProviderError(f"Provider API error (HTTP {exc.code}): {exc.body[:260]}") from exc
        except PoolNetworkError as exc:
            raise ProviderError(f"Network error contacting {base_url}: {exc}") from exc

        tool_calls = assistant_msg.get("tool_calls") or []
        content_text = (assistant_msg.get("content") or "").strip()
        messages.append(assistant_msg)

        if not tool_calls:
            final_text = content_text
            break

        for tc in tool_calls:
            fn = tc.get("function") or {}
            fn_name = str(fn.get("name") or "")
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                parsed_args = {}

            tool_out = execute_tool(
                fn_name,
                parsed_args,
                default_game=active_game,
                default_league=active_league,
                collected_trade_results=collected_trade_results,
                on_proposal=on_proposal,
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id") or fn_name,
                    "content": json.dumps(tool_out),
                }
            )

    if not final_text:
        final_text = "Completed your request — see the tool results below."

    return {
        "reply": final_text,
        "model": model,
        "provider": "openai_compat",
        "trade_results": collected_trade_results,
    }


def chat_with_active_provider(
    *,
    history: list[dict[str, Any]],
    user_text: str,
    image_base64: str | None = None,
    image_mime: str = "image/jpeg",
    game: str | None = None,
    league: str | None = None,
    on_token: Callable[[str], None] | None = None,
    on_proposal: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Dispatch chat to the configured AI provider (`gemini` or `openai_compat`)."""
    cfg = load_config()
    provider = (cfg.get("ai_provider") or "gemini").strip()
    if provider == "openai_compat":
        return chat_with_openai_compat(
            history=history,
            user_text=user_text,
            image_base64=image_base64,
            image_mime=image_mime,
            game=game,
            league=league,
            on_token=on_token,
            on_proposal=on_proposal,
        )
    return chat_with_gemini(
        history=history,
        user_text=user_text,
        image_base64=image_base64,
        image_mime=image_mime,
        game=game,
        league=league,
        on_token=on_token,
        on_proposal=on_proposal,
    )
