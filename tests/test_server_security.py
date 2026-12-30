"""Security regression tests for server static-file containment."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server


class _DummyHandler(server.ExileHandler):
    """Minimal harness to invoke _serve_static without binding a socket."""

    def __init__(self) -> None:
        self.sent_status: int | None = None
        self.sent_payload: dict | None = None
        self.sent_body: bytes | None = None

    def _send_json(self, status, payload):  # type: ignore[override]
        self.sent_status = int(status)
        self.sent_payload = payload

    def send_response(self, code, message=None):  # type: ignore[override]
        self.sent_status = int(code)

    def send_header(self, keyword, value):  # type: ignore[override]
        pass

    def end_headers(self):  # type: ignore[override]
        pass

    @property
    def wfile(self):  # type: ignore[override]
        handler = self

        class _Buf:
            def write(self, data: bytes) -> int:
                handler.sent_body = data
                return len(data)

        return _Buf()


class TestStaticContainment(unittest.TestCase):
    def test_blocks_parent_and_sibling_prefix_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            web_dir = root / "web"
            sibling_dir = root / "web_secret"
            web_dir.mkdir()
            sibling_dir.mkdir()
            (web_dir / "index.html").write_text("<h1>ok</h1>", encoding="utf-8")
            (sibling_dir / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")

            with mock.patch.object(server, "WEB_DIR", web_dir):
                # Legitimate file inside web/
                h_ok = _DummyHandler()
                h_ok._serve_static("/index.html")
                self.assertEqual(h_ok.sent_status, 200)
                self.assertEqual(h_ok.sent_body, b"<h1>ok</h1>")

                # Sibling directory sharing the "web" string prefix (would bypass str.startswith!)
                h_sib = _DummyHandler()
                h_sib._serve_static("/../web_secret/secret.txt")
                self.assertEqual(h_sib.sent_status, 404)
                self.assertIsNone(h_sib.sent_body)

                # URL-encoded parent traversal
                h_enc = _DummyHandler()
                h_enc._serve_static("/%2e%2e/web_secret/secret.txt")
                self.assertEqual(h_enc.sent_status, 404)
                self.assertIsNone(h_enc.sent_body)


if __name__ == "__main__":
    unittest.main()
