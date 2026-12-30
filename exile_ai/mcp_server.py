#!/usr/bin/env python3
"""Lightweight stdio MCP (Model Context Protocol) server wrapping `exile_ai/tools.py`.

Zero third-party dependencies (pure Python stdlib JSON-RPC 2.0 over newline-delimited stdio).
Allows external coding agents (VS Code, Antigravity, Cursor, Claude Code) to drive
local PoB Redux builds (read / propose / confirmed apply) and live PoE 1 & 2 Trade headlessly.

Usage in an MCP client config:
  "command": "python3",
  "args": ["-m", "exile_ai.mcp_server"]
"""

from __future__ import annotations

import json
import sys
from typing import Any

from .config import load_config
from .tools import execute_tool, to_mcp_tools

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "exile-ai-overlay", "version": "2.3.0-dev"}


def handle_mcp_request(req: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return the response dict (or None for notifications)."""
    method = str(req.get("method") or "")
    req_id = req.get("id")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

    # Notifications (no id) require no JSON-RPC response
    if req_id is None and method.startswith("notifications/"):
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok(
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }
        )

    if method == "ping":
        return ok({})

    if method == "tools/list":
        return ok({"tools": to_mcp_tools()})

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not tool_name:
            return err(-32602, "Missing tool name")

        cfg = load_config()
        out = execute_tool(
            tool_name,
            arguments,
            default_game=cfg.get("game", "poe1"),
            default_league=cfg.get("league", "Standard"),
        )
        is_error = isinstance(out, dict) and bool(out.get("error"))
        return ok(
            {
                "content": [{"type": "text", "text": json.dumps(out, indent=2)}],
                "isError": is_error,
            }
        )

    return err(-32601, f"Method not found: {method}")


def serve_stdio() -> None:
    """Run newline-delimited JSON-RPC 2.0 MCP loop on stdin/stdout."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
        else:
            if not isinstance(req, dict):
                resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                }
            else:
                resp = handle_mcp_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio()
