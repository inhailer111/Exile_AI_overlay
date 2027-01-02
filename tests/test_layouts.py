"""Offline unit tests for Milestone 4: Modular WoW-style overlay layout presets & persistence."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import exile_ai.layouts as layouts_mod
import server


class TestOverlayLayouts(unittest.TestCase):
    def test_defaults_save_clamp_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            lfile = data_dir / "layouts.json"
            with (
                mock.patch.object(layouts_mod, "DATA_DIR", data_dir),
                mock.patch.object(layouts_mod, "LAYOUTS_FILE", lfile),
                mock.patch.object(layouts_mod, "ensure_dirs", side_effect=lambda: data_dir.mkdir(parents=True, exist_ok=True)),
            ):
                initial = layouts_mod.load_layouts()
                self.assertEqual(initial["active_preset"], "mapping")
                self.assertTrue(initial["snap_enabled"])
                self.assertEqual(initial["grid_size"], 8)
                for pid in ("mapping", "hideout", "leveling", "classic"):
                    self.assertIn(pid, initial["presets"])
                for wid in layouts_mod.WIDGET_IDS:
                    self.assertIn(wid, initial["presets"]["mapping"]["widgets"])

                # Save custom widget placement + invalid anchor/bounds -> sanitized cleanly
                updated = layouts_mod.save_layouts(
                    {
                        "active_preset": "hideout",
                        "snap_enabled": False,
                        "grid_size": 16,
                        "presets": {
                            "hideout": {
                                "label": "Hideout Custom",
                                "mode": "modular",
                                "widgets": {
                                    "price_check": {
                                        "visible": True,
                                        "minimized": True,
                                        "anchor": "invalid-anchor",
                                        "x": 40,
                                        "y": 48,
                                        "w": 99999,
                                        "h": 10,
                                        "opacity": 0.1,
                                        "scale": 5.0,
                                    }
                                },
                            }
                        },
                    }
                )
                self.assertEqual(updated["active_preset"], "hideout")
                self.assertFalse(updated["snap_enabled"])
                self.assertEqual(updated["grid_size"], 16)
                pc = updated["presets"]["hideout"]["widgets"]["price_check"]
                self.assertTrue(pc["minimized"])
                self.assertEqual(pc["anchor"], "top-right")  # restored valid fallback anchor
                self.assertEqual(pc["w"], 1400)  # clamped max width
                self.assertEqual(pc["h"], 52)  # clamped min height
                self.assertEqual(pc["opacity"], 0.35)
                self.assertEqual(pc["scale"], 1.35)
                self.assertTrue(lfile.is_file())

                # Reset hideout preset restores defaults (including minimized=False)
                reset_state = layouts_mod.reset_preset("hideout")
                self.assertEqual(reset_state["presets"]["hideout"]["widgets"]["price_check"]["w"], 376)
                self.assertFalse(reset_state["presets"]["hideout"]["widgets"]["price_check"]["minimized"])

    def test_http_serves_overlay_page_and_layouts_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            lfile = data_dir / "layouts.json"
            with (
                mock.patch.object(layouts_mod, "DATA_DIR", data_dir),
                mock.patch.object(layouts_mod, "LAYOUTS_FILE", lfile),
                mock.patch.object(layouts_mod, "ensure_dirs", side_effect=lambda: data_dir.mkdir(parents=True, exist_ok=True)),
            ):
                srv = ThreadingHTTPServer(("127.0.0.1", 0), server.ExileHandler)
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/overlay.html", timeout=5) as r:
                        html = r.read().decode("utf-8")
                    self.assertIn("EDIT MODE", html)
                    self.assertIn("/widgets.js", html)
                    for wid in layouts_mod.WIDGET_IDS:
                        self.assertIn(f'data-min-widget="{wid}"', html)

                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/layouts", timeout=5) as r:
                        data = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(data["layouts"]["active_preset"], "mapping")
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
