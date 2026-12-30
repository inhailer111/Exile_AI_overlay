"""Offline unit tests for Milestone 2: HTTP keep-alive pool, SSE streaming, fast OCR, and Gemini latency tuning."""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import unittest
from unittest import mock

import exile_ai.fast_pricecheck as fast_pc
import exile_ai.gemini_client as gemini_client
from exile_ai.http_pool import (
    close_thread_connections,
    http_request_json,
    http_stream_sse_json,
)


class _KeepAliveHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    request_count = 0

    def log_message(self, format, *args):  # noqa: A002
        pass

    def do_GET(self):
        _KeepAliveHandler.request_count += 1
        body = json.dumps({"ok": True, "count": _KeepAliveHandler.request_count}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        chunks = [
            b'data: {"candidates":[{"content":{"parts":[{"text":"Hello "}]}}]}\n\n',
            b'data: {"candidates":[{"content":{"parts":[{"text":"Exile!"}]}}]}\n\n',
            b"data: [DONE]\n\n",
        ]
        raw = b"".join(chunks)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.wfile.write(raw)


class TestHttpPoolAndStreaming(unittest.TestCase):
    def test_keep_alive_json_and_sse_streaming(self) -> None:
        _KeepAliveHandler.request_count = 0
        srv = HTTPServer(("127.0.0.1", 0), _KeepAliveHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            r1 = http_request_json(f"http://127.0.0.1:{port}/ping")
            r2 = http_request_json(f"http://127.0.0.1:{port}/ping")
            self.assertTrue(r1["ok"] and r2["ok"])
            self.assertEqual(r2["count"], 2)

            events = list(http_stream_sse_json(f"http://127.0.0.1:{port}/stream", payload={"q": 1}))
            texts = [e["candidates"][0]["content"]["parts"][0]["text"] for e in events]
            self.assertEqual("".join(texts), "Hello Exile!")
        finally:
            close_thread_connections()
            srv.shutdown()
            srv.server_close()


class TestFastPricecheck(unittest.TestCase):
    def test_extracts_item_from_noisy_ocr_tooltip(self) -> None:
        ocr = """
        Oriath's End
        Bismuth Flask
        Quality: +20%
        Lasts 8.50 Seconds
        Item Level: 85
        36% increased Charge Recovery
        Enemies you Kill during Effect have a 29% chance to Explode
        """
        item = fast_pc.extract_item_from_ocr_text(ocr)
        self.assertEqual(item["name"], "Oriath's End")
        self.assertEqual(item["base_type"], "Bismuth Flask")
        self.assertEqual(item["item_level"], 85)
        self.assertEqual(item["gem_quality"], 20)
        self.assertTrue(any("Explode" in m for m in item["mods"]))

    def test_fast_pricecheck_parallel_lookup_and_fallback(self) -> None:
        fake_img = base64.b64encode(b"fakejpegbytes").decode("ascii")
        # 1) When no OCR engine is available -> graceful fallback_needed
        with mock.patch.object(fast_pc, "detect_local_ocr_engine", return_value=None):
            res_fb = fast_pc.fast_price_check_image(fake_img, game="poe1", league="Standard")
            self.assertFalse(res_fb["ok"])
            self.assertEqual(res_fb["mode"], "fallback_needed")

        # 2) When local OCR succeeds -> runs poe.ninja & Trade in parallel
        with (
            mock.patch.object(fast_pc, "detect_local_ocr_engine", return_value="tesseract"),
            mock.patch.object(
                fast_pc,
                "run_local_ocr",
                return_value=("Oriath's End\nBismuth Flask\nItem Level: 85", 0.91, "tesseract"),
            ),
            mock.patch.object(
                fast_pc,
                "lookup_ninja_price",
                return_value={"league": "Standard", "matches": [{"name": "Oriath's End", "chaos": 290, "divine": 1.45}]},
            ),
            mock.patch.object(
                fast_pc,
                "search_trade",
                return_value={"total": 1200, "summary": {"min": 250, "median": 280, "currency": "chaos"}, "listings": []},
            ),
        ):
            res = fast_pc.fast_price_check_image(fake_img, game="poe1", league="Standard")
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "local_ocr")
            self.assertIn("Oriath's End", res["summary_text"])
            self.assertIn("290c", res["summary_text"])


class TestGeminiLatencyOptimizations(unittest.TestCase):
    def test_thinking_budget_zero_and_stateless_capture_history_trim(self) -> None:
        captured_payloads: list[dict] = []
        streamed_tokens: list[str] = []

        def fake_stream(model, api_key, payload, *, on_token=None, timeout=60):
            captured_payloads.append({
                "generationConfig": dict(payload["generationConfig"]),
                "contents": list(payload["contents"]),
            })
            if on_token:
                on_token("Worth ")
                on_token("~2 div!")
            return {"candidates": [{"content": {"role": "model", "parts": [{"text": "Worth ~2 div!"}]}}]}

        long_history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"msg {i}"} for i in range(16)]

        with (
            mock.patch.object(
                gemini_client,
                "load_config",
                return_value={"gemini_api_key": "test-key", "model": "gemini-2.5-flash", "game": "poe1", "league": "Standard"},
            ),
            mock.patch.object(gemini_client, "_build_system_instruction", return_value="sys"),
            mock.patch.object(gemini_client, "_gemini_stream_generate", side_effect=fake_stream),
        ):
            out = gemini_client.chat_with_gemini(
                history=long_history,
                user_text="AUTO PRICE CHECK (GFN Tooltip Capture): check this item",
                image_base64=base64.b64encode(b"img").decode("ascii"),
                image_mime="image/jpeg",
                on_token=streamed_tokens.append,
            )

        self.assertEqual(out["reply"], "Worth ~2 div!")
        self.assertEqual("".join(streamed_tokens), "Worth ~2 div!")
        self.assertEqual(len(captured_payloads), 1)
        payload = captured_payloads[0]
        # thinkingBudget=0 applied on gemini-2.5-flash
        self.assertEqual(payload["generationConfig"]["thinkingConfig"], {"thinkingBudget": 0})
        # Stateless F8 capture trimmed 16-message history down to 2 prior turns + 1 current turn = 3 contents
        self.assertEqual(len(payload["contents"]), 3)


if __name__ == "__main__":
    unittest.main()
