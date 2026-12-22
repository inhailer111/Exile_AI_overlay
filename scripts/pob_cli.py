#!/usr/bin/env python3
"""CLI for reading local PoB builds, decoding pobb.in/PoB codes, and running 0%-GPU LuaJIT calcs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from exile_ai.pob_local import (
    decode_pob_code,
    headless_engine_status,
    list_local_builds,
    parse_pob_xml_summary,
    run_headless_calc,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Exile AI Local PoB CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")
    sub.add_parser("list")

    p_sum = sub.add_parser("summary")
    p_sum.add_argument("source", help="Path to .xml file, pobb.in URL, or raw PoB code")

    p_calc = sub.add_parser("calc")
    p_calc.add_argument("source", help="Path to .xml file, pobb.in URL, or raw PoB code")
    p_calc.add_argument("--test-item", default="", help="Optional path to Ctrl+C item text to simulate")

    args = parser.parse_args()

    if args.cmd == "status":
        print(json.dumps({"engine": headless_engine_status(), "builds": list_local_builds()[:10]}, indent=2))
        return

    if args.cmd == "list":
        print(json.dumps(list_local_builds(), indent=2))
        return

    src = Path(args.source)
    xml_text = src.read_text(encoding="utf-8", errors="replace") if src.is_file() else decode_pob_code(args.source)

    if args.cmd == "summary":
        print(json.dumps(parse_pob_xml_summary(xml_text), indent=2))
        return

    if args.cmd == "calc":
        item_txt = None
        if args.test_item:
            ip = Path(args.test_item)
            item_txt = ip.read_text(encoding="utf-8", errors="replace") if ip.is_file() else args.test_item
        print(json.dumps(run_headless_calc(xml_text, test_item_text=item_txt), indent=2))


if __name__ == "__main__":
    main()
