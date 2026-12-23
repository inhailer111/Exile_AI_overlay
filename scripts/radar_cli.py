#!/usr/bin/env python3
"""On-demand PoE Trade Radar CLI (fastest sellers, spikes, live flips, turnover probe)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from exile_ai.trade_radar import check_my_listings, probe_live_turnover, scan_market


def main() -> None:
    p = argparse.ArgumentParser(description="Exile AI Dynamic Trade Radar")
    sub = p.add_subparsers(dest="cmd", required=True)

    s_scan = sub.add_parser("scan", help="Scan live Covens market (fastest | spikes | flips)")
    s_scan.add_argument("--mode", default="fastest", choices=["fastest", "spikes", "flips"])
    s_scan.add_argument("--league", default="Covens")
    s_scan.add_argument("--category", default="all")
    s_scan.add_argument("--min", dest="min_c", type=float, default=2.0)
    s_scan.add_argument("--max", dest="max_c", type=float, default=5000.0)
    s_scan.add_argument("--limit", type=int, default=20)
    s_scan.add_argument("--refresh", action="store_true")

    s_turn = sub.add_parser("turnover", help="Probe live Instant Buyout listing-age turnover for an item")
    s_turn.add_argument("term", help="Item name or base type")
    s_turn.add_argument("--league", default="Covens")
    s_turn.add_argument("--game", default="poe1")
    s_turn.add_argument("--status", default="securable")

    s_mine = sub.add_parser("my-listings", help="Check active public listings & detect sales")
    s_mine.add_argument("account", help="PoE account name (e.g. Boxicorn#5753)")
    s_mine.add_argument("--league", default="Covens")

    args = p.parse_args()
    if args.cmd == "scan":
        out = scan_market(
            league=args.league,
            mode=args.mode,
            category=args.category,
            min_chaos=args.min_c,
            max_chaos=args.max_c,
            limit=args.limit,
            force_refresh=args.refresh,
        )
    elif args.cmd == "turnover":
        out = probe_live_turnover(
            term=args.term, game=args.game, league=args.league, status=args.status
        )
    else:
        out = check_my_listings(account=args.account, league=args.league)

    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
