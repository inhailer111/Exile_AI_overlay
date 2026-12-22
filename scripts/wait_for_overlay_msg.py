#!/usr/bin/env python3
"""Wait silently for the next message sent from the Exile AI floating overlay, then print and exit.

Auto-stops cleanly (so it NEVER runs 24/7!) when:
  1. The Exile AI HUD window closes (`hud_connected` is false for ~15s), OR
  2. No overlay message arrives for `--idle-minutes` (default 45 minutes).
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from exile_ai.config import ensure_dirs, load_config
from exile_ai.inbox import LISTENER_PID_FILE, consume_next_messages


def _is_hud_connected(base_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/api/health", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return bool(data.get("hud_connected"))
    except Exception:
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-stopping Exile AI overlay inbox listener")
    parser.add_argument(
        "--idle-minutes",
        type=float,
        default=45.0,
        help="Auto-stop after this many idle minutes with no overlay message (default: 45)",
    )
    parser.add_argument(
        "--hud-grace-checks",
        type=int,
        default=3,
        help="Consecutive disconnected HUD checks (~5s each) before auto-stopping (default: 3)",
    )
    args = parser.parse_args()

    ensure_dirs()
    cfg = load_config()
    base_url = f"http://{cfg.get('host', '127.0.0.1')}:{int(cfg.get('port', 8765))}"
    LISTENER_PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    def _cleanup(*_):
        LISTENER_PID_FILE.unlink(missing_ok=True)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _cleanup)
    signal.signal(signal.SIGINT, _cleanup)

    start_ts = time.monotonic()
    idle_limit_sec = max(60.0, args.idle_minutes * 60.0)
    last_hud_check = 0.0
    disconnected_streak = 0

    try:
        while True:
            msgs = consume_next_messages()
            if msgs:
                print("=== NEW MESSAGE FROM EXILE AI OVERLAY ===")
                for m in msgs:
                    print(f"[Game: {m.get('game', 'poe1')} | League: {m.get('league', 'Standard')}]")
                    if m.get("text"):
                        print(m["text"])
                    if m.get("image_path"):
                        print(f"[Attached screenshot saved at: {m['image_path']}]")
                print("=== END OVERLAY MESSAGE ===", flush=True)
                return

            now = time.monotonic()

            # Auto-stop on idle timeout
            if (now - start_ts) >= idle_limit_sec:
                print(
                    f"[EXILE_AI_LISTENER_STOPPED] Idle for {int(args.idle_minutes)}m — paused until next PoE session.",
                    flush=True,
                )
                return

            # Every 5s, check if the Exile AI HUD is still connected
            if (now - last_hud_check) >= 5.0:
                last_hud_check = now
                if _is_hud_connected(base_url):
                    disconnected_streak = 0
                else:
                    disconnected_streak += 1
                    if disconnected_streak >= max(1, args.hud_grace_checks):
                        print(
                            "[EXILE_AI_LISTENER_STOPPED] Exile AI HUD closed — paused until next PoE session.",
                            flush=True,
                        )
                        return

            time.sleep(0.4)
    finally:
        LISTENER_PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
