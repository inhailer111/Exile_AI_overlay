"""Shared tool registry (Single Source of Truth) for Gemini, OpenAI-compatible models, and MCP.

Exposes 8 tools across Path of Building Redux XML (Suggest -> Preview -> Apply),
Path of Exile 1 & 2 Trade API, and the Current Build Path tracker.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .config import DATA_DIR, ensure_dirs, load_build_path, read_notes, save_build_path
from .hud_bridge import dispatch_hud_command
from .pob_local import apply_pob_xml_edits, list_local_builds, parse_pob_xml_summary
from .poe_trade import (
    TradeError,
    build_trade_query,
    find_matching_stats,
    get_leagues,
    search_trade,
)

log = logging.getLogger("exile_ai.tools")

POB_PROPOSAL_FILE = DATA_DIR / "pob_pending_proposal.json"


# Standard JSON Schema tool specifications (translated on demand for Gemini, OpenAI, and MCP)
TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "read_pob_build",
        "description": (
            "Read the user's active local Path of Building (PoB Redux) .xml build: level, class/ascendancy, "
            "DPS/ES/EHP/resists/attributes, allocated passive node IDs, equipped gear mods, and linked skill gems. "
            "Always call this before recommending build upgrades or proposing PoB edits."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "build_name": {
                    "type": "string",
                    "description": "Optional partial filename or character name (omit to read the most recently saved build).",
                },
            },
        },
    },
    {
        "name": "propose_pob_edits",
        "description": (
            "Stage a previewable diff of edits to the user's local PoB Redux .xml build WITHOUT writing to disk yet. "
            "Lights up Gold/Green/Red passive nodes and a Confirm/Discard banner inside the overlay HUD so the user "
            "can inspect changes before applying."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "build_name": {
                    "type": "string",
                    "description": "Optional build name (omit for the latest saved .xml build).",
                },
                "summary_label": {
                    "type": "string",
                    "description": "Short human-readable summary of the proposed edit.",
                },
                "add_nodes": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Passive tree node IDs to add (highlighted Green in the HUD).",
                },
                "remove_nodes": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Passive tree node IDs to remove (highlighted Red in the HUD).",
                },
                "equip_items": {
                    "type": "object",
                    "description": "Map of PoB slot name (e.g. 'Weapon 1', 'Helmet', 'Ring 2') to full PoE item text.",
                },
                "pantheon_major": {"type": "string"},
                "pantheon_minor": {"type": "string"},
                "notes_append": {"type": "string"},
            },
            "required": ["summary_label"],
        },
    },
    {
        "name": "apply_pob_edits",
        "description": (
            "Apply a previously staged PoB proposal (creating a timestamped backup in data/pob-backups/ first). "
            "ONLY call with confirmed=true after the user explicitly confirms they want the .xml file updated."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "proposal_id": {
                    "type": "string",
                    "description": "Proposal ID returned by propose_pob_edits (omit to apply the latest staged proposal).",
                },
                "confirmed": {
                    "type": "boolean",
                    "description": "Must be true — never overwrite PoB XML without explicit user confirmation.",
                },
            },
            "required": ["confirmed"],
        },
    },
    {
        "name": "lookup_poe_stat_ids",
        "description": (
            "Search the official Path of Exile 1 or 2 Trade stat database to find exact stat IDs "
            "(like explicit.stat_3299347043 for maximum life) before calling search_poe_trade. "
            "Always call this first when the user asks to filter by item mods."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "List of mod phrases to look up, e.g. "
                        "['+# to maximum Life', '+#% to Chaos Resistance']"
                    ),
                },
                "game": {
                    "type": "string",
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
            "type": "object",
            "properties": {
                "game": {"type": "string", "enum": ["poe1", "poe2"]},
                "league": {
                    "type": "string",
                    "description": "League name (omit to use the user's currently selected league).",
                },
                "name": {"type": "string", "description": "Exact unique item name."},
                "base_type": {"type": "string", "description": "Exact base item type."},
                "term": {"type": "string", "description": "General item search term."},
                "rarity": {
                    "type": "string",
                    "enum": ["normal", "magic", "rare", "unique", "nonunique"],
                },
                "stat_filters": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "min": {"type": "number"},
                            "max": {"type": "number"},
                        },
                        "required": ["id"],
                    },
                    "description": "Stat filters using exact IDs from lookup_poe_stat_ids.",
                },
                "min_ilvl": {"type": "integer"},
                "max_price": {"type": "number"},
                "price_currency": {"type": "string", "description": "e.g., 'divine', 'exalted', 'chaos'"},
                "online_only": {"type": "boolean"},
            },
        },
    },
    {
        "name": "list_poe_leagues",
        "description": "Fetch currently active leagues for PoE 1 or PoE 2.",
        "parameters": {
            "type": "object",
            "properties": {
                "game": {"type": "string", "enum": ["poe1", "poe2"]},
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
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Trade URL returned by search_poe_trade."},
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
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "ascendancy": {"type": "string"},
                "stage": {"type": "string"},
                "pob_build": {"type": "string"},
                "add_step": {
                    "type": "object",
                    "properties": {
                        "stage": {"type": "string"},
                        "title": {"type": "string"},
                        "details": {"type": "string"},
                        "trade_query": {"type": "string"},
                    },
                    "required": ["title"],
                },
                "mark_done_title": {
                    "type": "string",
                    "description": "Substring of an existing step title to mark as done.",
                },
            },
        },
    },
]


def _uppercase_schema_types(schema: Any) -> Any:
    """Recursively convert standard JSON Schema types to Gemini REST uppercase enum names."""
    if isinstance(schema, list):
        return [_uppercase_schema_types(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.upper()
        else:
            out[k] = _uppercase_schema_types(v)
    return out


def to_gemini_tool_declarations() -> list[dict[str, Any]]:
    """Return TOOL_SPECS formatted for Gemini REST `tools` payload."""
    decls = [
        {
            "name": spec["name"],
            "description": spec["description"],
            "parameters": _uppercase_schema_types(spec["parameters"]),
        }
        for spec in TOOL_SPECS
    ]
    return [{"functionDeclarations": decls}]


def to_openai_tools() -> list[dict[str, Any]]:
    """Return TOOL_SPECS formatted for OpenAI-compatible `/chat/completions` `tools` payload."""
    return [
        {
            "type": "function",
            "function": {
                "name": spec["name"],
                "description": spec["description"],
                "parameters": spec["parameters"],
            },
        }
        for spec in TOOL_SPECS
    ]


def to_mcp_tools() -> list[dict[str, Any]]:
    """Return TOOL_SPECS formatted for Model Context Protocol (MCP) `tools/list`."""
    return [
        {
            "name": spec["name"],
            "description": spec["description"],
            "inputSchema": spec["parameters"],
        }
        for spec in TOOL_SPECS
    ]


def build_system_instruction(game: str, league: str) -> str:
    """Build compact overlay system prompt with active Build Path and notes.md context."""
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
        "- Always call `read_pob_build` before recommending build upgrades or proposing PoB edits.\n"
        "- Follow Suggest -> Preview -> Apply for PoB edits: call `propose_pob_edits` first so the user "
        "can preview the Gold/Green/Red tree diff in the HUD, and ONLY call `apply_pob_edits(confirmed=true)` "
        "after explicit user confirmation.\n"
        "- When searching trade, call `lookup_poe_stat_ids` first for mods, then `search_poe_trade`, and "
        "optionally `open_poe_trade_tab` so it opens live in the HUD's PoE Trade tab.\n"
        "- Use `update_build_path` whenever the user wants to track upgrade milestones.\n"
        "- If the user pastes an item screenshot or Ctrl+C item text, read the mods accurately, evaluate "
        "keep/craft/sell value, and run a live price check."
        f"{bp_block}{notes_block}"
    )


def _resolve_build_file(build_name: str | None = None) -> Path | None:
    builds = list_local_builds()
    if not builds:
        return None
    if build_name:
        needle = build_name.strip().lower()
        for b in builds:
            if needle in b["name"].lower() or needle in b["path"].lower():
                return Path(b["path"])
    return Path(builds[0]["path"])


def load_pending_proposal() -> dict[str, Any] | None:
    """Return the currently staged PoB edit proposal (if any)."""
    if not POB_PROPOSAL_FILE.is_file():
        return None
    try:
        data = json.loads(POB_PROPOSAL_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError) as exc:
        log.debug("Failed reading pending PoB proposal: %s", exc)
        return None


def clear_pending_proposal() -> None:
    """Remove any staged PoB edit proposal."""
    try:
        POB_PROPOSAL_FILE.unlink(missing_ok=True)
    except OSError as exc:
        log.debug("Failed clearing pending PoB proposal: %s", exc)


def confirm_and_apply_proposal(proposal_id: str | None = None) -> dict[str, Any]:
    """Apply the staged PoB proposal to disk (creating a timestamped backup first)."""
    prop = load_pending_proposal()
    if not prop:
        raise ValueError("No pending PoB proposal found to apply.")
    if proposal_id and prop.get("id") != proposal_id:
        raise ValueError(f"Proposal ID mismatch (expected {prop.get('id')}, got {proposal_id}).")

    edits = prop.get("edits") or {}
    res = apply_pob_xml_edits(
        prop["build_path"],
        equip_items=edits.get("equip_items") or None,
        pantheon_major=edits.get("pantheon_major"),
        pantheon_minor=edits.get("pantheon_minor"),
        notes_append=edits.get("notes_append"),
        add_nodes=edits.get("add_nodes") or None,
        remove_nodes=edits.get("remove_nodes") or None,
        summary_label=prop.get("summary_label") or "Applied AI PoB edits",
    )
    clear_pending_proposal()
    res["applied_proposal_id"] = prop.get("id")
    return res


def execute_tool(
    name: str,
    args: dict[str, Any],
    *,
    default_game: str = "poe1",
    default_league: str = "Standard",
    collected_trade_results: list[dict[str, Any]] | None = None,
    on_proposal: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Execute any shared Exile AI tool and return a JSON-serializable result dict."""
    args = args or {}
    game = str(args.get("game") or default_game)
    league = str(args.get("league") or default_league)

    try:
        if name == "read_pob_build":
            target = _resolve_build_file(args.get("build_name"))
            if not target or not target.is_file():
                return {"error": "No saved PoB Redux .xml builds found in ~/Documents/Path of Building/Builds/."}
            summary = parse_pob_xml_summary(target.read_text(encoding="utf-8", errors="replace"), build_path=str(target))
            return {
                "ok": True,
                "build_name": target.stem,
                "build_path": str(target),
                "meta": summary.get("meta"),
                "stats": summary.get("stats"),
                "passive_count": summary.get("passive_count"),
                "tree_version": summary.get("tree_version"),
                "equipped": summary.get("equipped"),
                "skill_groups": summary.get("skill_groups"),
                "notes_preview": summary.get("notes_preview"),
            }

        if name == "propose_pob_edits":
            target = _resolve_build_file(args.get("build_name"))
            if not target or not target.is_file():
                return {"error": "No saved PoB Redux .xml builds found to propose edits against."}

            summary = parse_pob_xml_summary(target.read_text(encoding="utf-8", errors="replace"), build_path=str(target))
            current_nodes = set(summary.get("allocated_nodes") or [])

            add_nodes = [int(n) for n in (args.get("add_nodes") or [])]
            remove_nodes = [int(n) for n in (args.get("remove_nodes") or [])]
            effective_add = [str(n) for n in add_nodes if str(n) not in current_nodes]
            effective_rm = [str(n) for n in remove_nodes if str(n) in current_nodes]

            equip_items = args.get("equip_items") if isinstance(args.get("equip_items"), dict) else {}
            changed_slots = list(equip_items.keys())

            diff_preview: list[dict[str, str]] = []
            if effective_add:
                diff_preview.append({"area": "Passive Tree (+)", "detail": f"Add {len(effective_add)} node(s): {', '.join(effective_add[:10])}"})
            if effective_rm:
                diff_preview.append({"area": "Passive Tree (-)", "detail": f"Remove {len(effective_rm)} node(s): {', '.join(effective_rm[:10])}"})
            for slot_nm, raw_it in equip_items.items():
                first = [ln.strip() for ln in str(raw_it).splitlines() if ln.strip() and not ln.startswith("Rarity:")]
                diff_preview.append({"area": f"Gear: {slot_nm}", "detail": " — ".join(first[:2]) or "Updated item"})
            if args.get("pantheon_major"):
                diff_preview.append({"area": "Pantheon (Major)", "detail": str(args["pantheon_major"])})
            if args.get("pantheon_minor"):
                diff_preview.append({"area": "Pantheon (Minor)", "detail": str(args["pantheon_minor"])})
            if args.get("notes_append"):
                diff_preview.append({"area": "Notes", "detail": str(args["notes_append"])[:120]})

            proposal = {
                "id": f"prop-{uuid.uuid4().hex[:8]}",
                "created_at": time.time(),
                "build_name": target.stem,
                "build_path": str(target),
                "summary_label": str(args.get("summary_label") or "Proposed PoB Redux edits").strip(),
                "diff_nodes": {"added": effective_add, "removed": effective_rm},
                "changed_slots": changed_slots,
                "diff_preview": diff_preview,
                "edits": {
                    "add_nodes": add_nodes,
                    "remove_nodes": remove_nodes,
                    "equip_items": equip_items,
                    "pantheon_major": args.get("pantheon_major"),
                    "pantheon_minor": args.get("pantheon_minor"),
                    "notes_append": args.get("notes_append"),
                },
            }
            ensure_dirs()
            POB_PROPOSAL_FILE.write_text(json.dumps(proposal, indent=2) + "\n", encoding="utf-8")
            if on_proposal:
                on_proposal(proposal)
            return {
                "ok": True,
                "staged": True,
                "proposal_id": proposal["id"],
                "build_name": proposal["build_name"],
                "diff_preview": diff_preview,
                "next_step": "Ask the user to inspect the Green/Red diff in the PoB tab and confirm before calling apply_pob_edits(confirmed=true).",
            }

        if name == "apply_pob_edits":
            if not bool(args.get("confirmed", False)):
                return {
                    "ok": False,
                    "error": "Refused to write PoB XML without confirmed=true. Ask the user to confirm first.",
                }
            res = confirm_and_apply_proposal(args.get("proposal_id"))
            return res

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
                        "id": f"step-{int(time.time())}",
                        "stage": str(st.get("stage") or bp.get("stage") or "Upgrade"),
                        "title": str(st["title"]),
                        "details": str(st.get("details") or ""),
                        "trade_query": str(st.get("trade_query") or ""),
                        "done": False,
                    }
                )
            if args.get("mark_done_title"):
                needle = str(args["mark_done_title"]).lower()
                for st in bp.get("steps", []):
                    if needle in str(st.get("title", "")).lower():
                        st["done"] = True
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
                online_only=bool(args.get("online_only", True)),
                game=game,
            )
            res = search_trade(payload, game=game, league=league, max_results=10)
            if collected_trade_results is not None:
                collected_trade_results.append(res)
            compact_listings = [
                {
                    "name": l["name"],
                    "price": f"{l['price_amount']} {l['price_currency']}",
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
