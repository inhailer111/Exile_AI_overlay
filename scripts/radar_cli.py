#!/usr/bin/env python3
"""On-demand PoE Profit & ROI Trade Radar CLI (playbook, turnover probe, my listings)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from exile_ai.config import load_config
from exile_ai.trade_radar import check_my_listings, probe_live_turnover, scan_profit_playbook


def main() -> None:
    default_league = load_config().get("league", "Standard")
    p = argparse.ArgumentParser(description="Exile AI Dynamic Profit & ROI Trade Radar")
    sub = p.add_subparsers(dest="cmd", required=True)

    s_scan = sub.add_parser("scan", help="Scan live league ROI & fast-seller playbook")
    s_scan.add_argument("--method", default="all", choices=["all", "arbitrage", "craft", "gems", "farm"])
    s_scan.add_argument("--effort", default="all", choices=["all", "low", "medium", "high"])
    s_scan.add_argument("--sort", dest="sort_by", default="score", choices=["score", "profit", "roi", "speed"])
    s_scan.add_argument("--league", default=default_league)
    s_scan.add_argument("--min", dest="min_c", type=float, default=2.0)
    s_scan.add_argument("--max", dest="max_c", type=float, default=5000.0)
    s_scan.add_argument("--limit", type=int, default=25)
    s_scan.add_argument("--refresh", action="store_true")

    s_turn = sub.add_parser("turnover", help="Probe live Instant Buyout listing-age turnover for an item")
    s_turn.add_argument("term", help="Item name or base type")
    s_turn.add_argument("--league", default=default_league)
    s_turn.add_argument("--game", default="poe1")
    s_turn.add_argument("--status", default="securable")
    s_turn.add_argument("--gem-level", type=int, default=None)
    s_turn.add_argument("--gem-quality", type=int, default=None)

    s_mine = sub.add_parser("my-listings", help="Check active public listings & detect sales")
    s_mine.add_argument("account", help="PoE account name (e.g. AccountName#1234)")
    s_mine.add_argument("--league", default=default_league)

    args = p.parse_args()
    if args.cmd == "scan":
        out = scan_profit_playbook(
            league=args.league,
            method=args.method,
            effort=args.effort,
            min_budget=args.min_c,
            max_budget=args.max_c,
            sort_by=args.sort_by,
            limit=args.limit,
            force_refresh=args.refresh,
        )
    elif args.cmd == "turnover":
        out = probe_live_turnover(
            term=args.term,
            game=args.game,
            league=args.league,
            status=args.status,
            gem_level=args.gem_level,
            gem_quality=args.gem_quality,
        )
    else:
        out = check_my_listings(account=args.account, league=args.league)

    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
