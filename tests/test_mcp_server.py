"""Offline unit tests for the Developer Edition stdio MCP server (`exile_ai/mcp_server.py`)."""

from __future__ import annotations

import json
import unittest
from unittest import mock

import exile_ai.mcp_server as mcp_srv


class TestMcpServer(unittest.TestCase):
    def test_initialize_and_tools_list(self) -> None:
        init_resp = mcp_srv.handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertIsNotNone(init_resp)
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "exile-ai-overlay")

        list_resp = mcp_srv.handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = list_resp["result"]["tools"]
        self.assertEqual(len(tools), 8)
        names = [t["name"] for t in tools]
        self.assertIn("read_pob_build", names)
        self.assertIn("propose_pob_edits", names)
        self.assertIn("apply_pob_edits", names)

    def test_tools_call_dispatches_to_shared_registry(self) -> None:
        with (
            mock.patch.object(mcp_srv, "load_config", return_value={"game": "poe1", "league": "Standard"}),
            mock.patch.object(mcp_srv, "execute_tool", return_value={"ok": True, "build_name": "Demo"}) as m_exec,
        ):
            resp = mcp_srv.handle_mcp_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "read_pob_build", "arguments": {"build_name": "Demo"}},
                }
            )
        m_exec.assert_called_once()
        self.assertFalse(resp["result"]["isError"])
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertEqual(payload["build_name"], "Demo")

    def test_notification_returns_none(self) -> None:
        self.assertIsNone(
            mcp_srv.handle_mcp_request({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )


if __name__ == "__main__":
    unittest.main()
