"""Optional embedded Antigravity Python SDK (`google-antigravity`) agent engine for the overlay.

Install inside a venv with system site packages if you want the overlay to run its own
dedicated local Antigravity Agent instance:
  pip install google-antigravity
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from .config import load_build_path, load_config, save_build_path
from .gemini_client import GeminiError, _build_system_instruction
from .hud_bridge import dispatch_hud_command
from .poe_trade import build_trade_query, find_matching_stats, get_leagues, search_trade


def sdk_is_installed() -> bool:
    try:
        import google.antigravity  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


def chat_with_antigravity_sdk(
    *,
    history: list[dict[str, Any]],
    user_text: str,
    game: str | None = None,
    league: str | None = None,
) -> dict[str, Any]:
    """Run a turn using a real embedded `google-antigravity` SDK Agent with PoB Redux & Trade tools."""
    try:
        from google.antigravity import Agent, CapabilitiesConfig, LocalAgentConfig, tool  # type: ignore
    except ImportError as exc:
        raise GeminiError(
            "Antigravity Python SDK is not installed. Run `pip install google-antigravity` "
            "(or switch AI Engine to 'Built-in Gemini Agent' in Setup, which has the same PoB Redux & Trade tools)."
        ) from exc

    cfg = load_config()
    api_key = cfg.get("gemini_api_key", "").strip()
    if not api_key:
        raise GeminiError(
            "No Gemini API key configured. Add one in Setup (Google AI Studio has a free tier)."
        )

    active_game = game or cfg.get("game", "poe1")
    active_league = league or cfg.get("league", "Standard")
    collected_trade_results: list[dict[str, Any]] = []

    @tool
    def lookup_poe_stat_ids(query: str, target_game: str = "") -> str:
        """Look up official Path of Exile 1 or 2 trade stat filter IDs for a mod phrase."""
        g = target_game or active_game
        return json.dumps(find_matching_stats(query, game=g, limit=5))

    @tool
    def search_poe_trade(
        term: str = "",
        name: str = "",
        base_type: str = "",
        rarity: str = "",
        max_price: float = 0.0,
        price_currency: str = "",
        stat_filters_json: str = "[]",
        open_in_hud: bool = True,
    ) -> str:
        """Run a live Path of Exile trade search and optionally open the search in the HUD's PoE Trade tab."""
        try:
            sfs = json.loads(stat_filters_json) if stat_filters_json else []
        except json.JSONDecodeError:
            sfs = []
        payload = build_trade_query(
            name=name or None,
            base_type=base_type or None,
            term=term or None,
            rarity=rarity or None,
            stat_filters=sfs or None,
            max_price=max_price if max_price > 0 else None,
            price_currency=price_currency or None,
            game=active_game,
        )
        res = search_trade(payload, game=active_game, league=active_league, max_results=8)
        collected_trade_results.append(res)
        if open_in_hud and res.get("trade_url"):
            dispatch_hud_command("open_trade_url", {"url": res["trade_url"]})
        return json.dumps(
            {
                "total": res["total"],
                "trade_url": res["trade_url"],
                "summary": res["summary"],
                "top_listings": [
                    {
                        "name": l["name"],
                        "price": f"{l['price_amount']} {l['price_currency']}",
                        "seller": l["seller_ign"] or l["seller_account"],
                    }
                    for l in res["listings"][:5]
                ],
            }
        )

    @tool
    def update_build_path(
        title: str = "",
        stage: str = "Upgrade",
        details: str = "",
        trade_query: str = "",
        build_name: str = "",
        pob_build: str = "",
    ) -> str:
        """Update the Current Build Path tab (add a milestone or update build metadata)."""
        bp = load_build_path()
        if build_name:
            bp["name"] = build_name
        if pob_build:
            bp["pob_build"] = pob_build
        if title:
            bp.setdefault("steps", []).append(
                {
                    "id": f"step-{len(bp.get('steps', [])) + 1}",
                    "stage": stage,
                    "title": title,
                    "details": details,
                    "trade_query": trade_query,
                    "done": False,
                }
            )
        saved = save_build_path(bp)
        return json.dumps({"ok": True, "steps_count": len(saved.get("steps", []))})

    # Include compact recent conversation context
    context_lines = []
    for m in history[-8:]:
        role = "User" if m.get("role") == "user" else "Assistant"
        context_lines.append(f"{role}: {(m.get('content') or '')[:400]}")
    full_prompt = user_text
    if context_lines:
        full_prompt = "Recent overlay chat context:\n" + "\n".join(context_lines) + f"\n\nNew request:\n{user_text}"

    os.environ["GEMINI_API_KEY"] = api_key

    async def _run() -> str:
        config = LocalAgentConfig(
            api_key=api_key,
            system_instructions=_build_system_instruction(active_game, active_league),
            capabilities=CapabilitiesConfig(),
            enabled_tools=[
                lookup_poe_stat_ids,
                search_poe_trade,
                update_build_path,
            ],
        )
        async with Agent(config) as agent:
            resp = await agent.chat(full_prompt)
            return (await resp.text()).strip()

    reply_text = asyncio.run(_run())
    return {
        "reply": reply_text or "Done — check your PoB / Trade tabs!",
        "model": "Antigravity SDK Agent",
        "trade_results": collected_trade_results,
    }
