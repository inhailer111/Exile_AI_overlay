#!/usr/bin/env python3
"""Quick PoE 1 & 2 Trade CLI so Antigravity can run live trade searches directly inside chat."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from exile_ai.poe_trade import (
    build_trade_query,
    find_matching_stats,
    get_leagues,
    parse_clipboard_item,
    price_check_parsed_item,
    search_trade,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Exile AI Trade CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_lg = sub.add_parser("leagues")
    p_lg.add_argument("--game", default="poe1", choices=["poe1", "poe2"])

    p_st = sub.add_parser("stat")
    p_st.add_argument("query")
    p_st.add_argument("--game", default="poe1", choices=["poe1", "poe2"])

    p_sr = sub.add_parser("search")
    p_sr.add_argument("--game", default="poe1", choices=["poe1", "poe2"])
    p_sr.add_argument("--league", default=None)
    p_sr.add_argument("--name", default=None)
    p_sr.add_argument("--base", default=None)
    p_sr.add_argument("--term", default=None)
    p_sr.add_argument("--rarity", default=None)
    p_sr.add_argument("--max-price", type=float, default=None)
    p_sr.add_argument("--currency", default=None)
    p_sr.add_argument("--stat", action="append", default=[], help="stat_id or stat_id:min")
    p_sr.add_argument(
        "--status",
        default="securable",
        choices=["securable", "available", "online", "any"],
        help="Listing status (default: securable = Instant Buyout only)",
    )
    p_sr.add_argument("--limit", type=int, default=8)

    p_pc = sub.add_parser("price-check")
    p_pc.add_argument("--game", default="poe1", choices=["poe1", "poe2"])
    p_pc.add_argument("--league", default=None)

    args = parser.parse_args()

    if args.cmd == "leagues":
        print(json.dumps(get_leagues(args.game), indent=2))
        return

    if args.cmd == "stat":
        print(json.dumps(find_matching_stats(args.query, game=args.game, limit=8), indent=2))
        return

    if args.cmd == "search":
        league = args.league or get_leagues(args.game)[0]["id"]
        stat_filters = []
        for s in args.stat:
            if ":" in s:
                sid, min_v = s.split(":", 1)
                stat_filters.append({"id": sid, "min": float(min_v)})
            else:
                stat_filters.append({"id": s})
        q = build_trade_query(
            name=args.name,
            base_type=args.base,
            term=args.term,
            rarity=args.rarity,
            stat_filters=stat_filters or None,
            max_price=args.max_price,
            price_currency=args.currency,
            game=args.game,
        )
        q["query"]["status"]["option"] = args.status
        res = search_trade(q, game=args.game, league=league, max_results=args.limit)
        print(json.dumps(res, indent=2))
        return

    if args.cmd == "price-check":
        raw = sys.stdin.read()
        league = args.league or get_leagues(args.game)[0]["id"]
        parsed = parse_clipboard_item(raw)
        res = price_check_parsed_item(parsed, game=args.game, league=league)
        print(json.dumps({"item": parsed, "trade": res}, indent=2))


if __name__ == "__main__":
    main()
