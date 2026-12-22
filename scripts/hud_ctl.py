#!/usr/bin/env python3
"""CLI helper for Antigravity to inspect and manipulate the live Solved Exile & PoE Trade HUD tabs."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request


BASE = "http://127.0.0.1:8765"


def exec_hud(action: str, params: dict) -> dict:
    req = urllib.request.Request(
        f"{BASE}/api/hud-exec",
        data=json.dumps({"action": action, "params": params}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=16) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Control live Exile AI HUD tabs")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect")
    p_ins.add_argument("--switch", action="store_true")

    p_clk = sub.add_parser("click")
    p_clk.add_argument("text", nargs="?", default="")
    p_clk.add_argument("--selector", default="")
    p_clk.add_argument("--no-switch", action="store_true")

    p_typ = sub.add_parser("type")
    p_typ.add_argument("value")
    p_typ.add_argument("--target", default="")
    p_typ.add_argument("--selector", default="")
    p_typ.add_argument("--enter", action="store_true")
    p_typ.add_argument("--no-switch", action="store_true")

    p_nav = sub.add_parser("nav")
    p_nav.add_argument("url")
    p_nav.add_argument("--no-switch", action="store_true")

    p_tr = sub.add_parser("trade")
    p_tr.add_argument("url")

    p_tab = sub.add_parser("tab")
    p_tab.add_argument("name", choices=["exile", "solved", "trade"])

    args = parser.parse_args()

    if args.cmd == "inspect":
        out = exec_hud("solved_exile_inspect", {"switch_tab": args.switch})
    elif args.cmd == "click":
        out = exec_hud(
            "solved_exile_click",
            {"text": args.text, "selector": args.selector, "switch_tab": not args.no_switch},
        )
    elif args.cmd == "type":
        out = exec_hud(
            "solved_exile_type",
            {
                "value": args.value,
                "target": args.target,
                "selector": args.selector,
                "press_enter": args.enter,
                "switch_tab": not args.no_switch,
            },
        )
    elif args.cmd == "nav":
        out = exec_hud(
            "solved_exile_navigate",
            {"url": args.url, "switch_tab": not args.no_switch},
        )
    elif args.cmd == "trade":
        out = exec_hud("open_trade_url", {"url": args.url})
    elif args.cmd == "tab":
        out = exec_hud("switch_hud_tab", {"tab": args.name})
    else:
        out = {"ok": False, "error": "Unknown command"}

    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
