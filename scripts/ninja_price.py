#!/usr/bin/env python3
"""Quick CLI for instant poe.ninja price checks (Currency, Uniques, Gems, Scarabs, Clusters)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from exile_ai.config import load_config
from exile_ai.poe_ninja import lookup_ninja_price


def main() -> None:
    default_league = load_config().get("league", "Standard")
    parser = argparse.ArgumentParser(description="Instant poe.ninja pricer")
    parser.add_argument("query", help="Item, gem, scarab, or currency name")
    parser.add_argument("--league", default=default_league)
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()
    print(json.dumps(lookup_ninja_price(args.query, league=args.league, limit=args.limit), indent=2))


if __name__ == "__main__":
    main()
