"""Offline tests for Milestone 3: shared PoB XML tools, Suggest->Preview->Apply, multi-provider adapter, and Public/Dev edition gating."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import exile_ai.ai_providers as ai_providers
import exile_ai.config as cfg_mod
import exile_ai.pob_local as pob_local
import exile_ai.tools as tools_mod
from exile_ai.http_pool import close_thread_connections


SAMPLE_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding>
  <Build level="92" className="Shadow" ascendClassName="Trickster" mainSocketGroup="1">
    <PlayerStat stat="EnergyShield" value="10685"/>
    <PlayerStat stat="CombinedDPS" value="2403323"/>
  </Build>
  <Tree activeSpec="1">
    <Spec title="Default" treeVersion="3_30" nodes="100,200,300"><Sockets/></Spec>
  </Tree>
  <Items activeItemSet="1">
    <Item id="1">
Rarity: RARE
Old Sword
Dragonbone Rapier
86% increased Spell Damage
    </Item>
    <ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet>
  </Items>
  <Skills activeSkillSet="1"><SkillSet id="1"/></Skills>
  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>
  <Notes>Initial</Notes>
</PathOfBuilding>
"""


class TestSharedToolsAndProposalFlow(unittest.TestCase):
    def test_schema_translators_expose_all_8_tools(self) -> None:
        names = [t["name"] for t in tools_mod.TOOL_SPECS]
        self.assertEqual(len(names), 8)
        for req in ("read_pob_build", "propose_pob_edits", "apply_pob_edits", "search_poe_trade"):
            self.assertIn(req, names)

        gem = tools_mod.to_gemini_tool_declarations()
        self.assertEqual(len(gem[0]["functionDeclarations"]), 8)
        self.assertEqual(gem[0]["functionDeclarations"][0]["parameters"]["type"], "OBJECT")

        oai = tools_mod.to_openai_tools()
        self.assertEqual(len(oai), 8)
        self.assertEqual(oai[0]["type"], "function")

        mcp = tools_mod.to_mcp_tools()
        self.assertEqual(len(mcp), 8)
        self.assertIn("inputSchema", mcp[0])

    def test_suggest_preview_apply_pob_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            xml_path = tmp_dir / "DemoBuild.xml"
            xml_path.write_text(SAMPLE_XML, encoding="utf-8")
            data_dir = tmp_dir / "data"
            prop_file = data_dir / "pob_pending_proposal.json"

            with (
                mock.patch.object(pob_local, "DATA_DIR", data_dir),
                mock.patch.object(pob_local, "POB_CHANGELOG_FILE", data_dir / "pob_changelog.json"),
                mock.patch.object(tools_mod, "DATA_DIR", data_dir),
                mock.patch.object(tools_mod, "POB_PROPOSAL_FILE", prop_file),
                mock.patch.object(tools_mod, "ensure_dirs", side_effect=lambda: data_dir.mkdir(parents=True, exist_ok=True)),
                mock.patch.object(
                    tools_mod,
                    "list_local_builds",
                    return_value=[{"name": "DemoBuild", "path": str(xml_path), "mtime": 1.0}],
                ),
            ):
                # 1. Read build
                r = tools_mod.execute_tool("read_pob_build", {})
                self.assertTrue(r["ok"])
                self.assertEqual(r["meta"]["level"], "92")

                # 2. Propose edits (stages diff WITHOUT modifying disk!)
                seen_props: list[dict] = []
                p = tools_mod.execute_tool(
                    "propose_pob_edits",
                    {
                        "summary_label": "Add 2 jewel nodes",
                        "add_nodes": [400, 500],
                        "remove_nodes": [200],
                    },
                    on_proposal=seen_props.append,
                )
                self.assertTrue(p["ok"] and p["staged"])
                self.assertEqual(len(seen_props), 1)
                self.assertEqual(seen_props[0]["diff_nodes"], {"added": ["400", "500"], "removed": ["200"]})
                # Disk XML must still be untouched!
                self.assertIn('nodes="100,200,300"', xml_path.read_text(encoding="utf-8"))

                # 3. Refuses apply without confirmed=True
                denied = tools_mod.execute_tool("apply_pob_edits", {"confirmed": False})
                self.assertFalse(denied["ok"])

                # 4. Confirmed apply creates backup & updates XML
                applied = tools_mod.execute_tool("apply_pob_edits", {"confirmed": True, "proposal_id": p["proposal_id"]})
                self.assertTrue(applied["ok"])
                self.assertTrue(Path(applied["backup_path"]).is_file())
                self.assertIn('nodes="100,300,400,500"', xml_path.read_text(encoding="utf-8"))
                self.assertIsNone(tools_mod.load_pending_proposal())


class _FakeOpenAIServer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    turn = 0

    def log_message(self, format, *args):  # noqa: A002
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        _FakeOpenAIServer.turn += 1
        if _FakeOpenAIServer.turn == 1:
            # First hop: call read_pob_build tool
            chunks = [
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"read_pob_build","arguments":"{}"}}]}}]}\n\n',
                "data: [DONE]\n\n",
            ]
        else:
            # Second hop: stream final answer
            chunks = [
                'data: {"choices":[{"delta":{"content":"Your Trickster "}}]}\n\n',
                'data: {"choices":[{"delta":{"content":"has 10,685 ES!"}}]}\n\n',
                "data: [DONE]\n\n",
            ]
        raw = "".join(chunks).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class TestOpenAICompatProviderAndEditions(unittest.TestCase):
    def test_openai_compat_tool_loop_and_streaming(self) -> None:
        _FakeOpenAIServer.turn = 0
        srv = HTTPServer(("127.0.0.1", 0), _FakeOpenAIServer)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        tokens: list[str] = []
        try:
            fake_cfg = {
                "ai_provider": "openai_compat",
                "openai_base_url": f"http://127.0.0.1:{port}/v1",
                "openai_api_key": "",
                "model": "qwen2.5:7b",
                "game": "poe1",
                "league": "Standard",
            }
            with (
                mock.patch.object(ai_providers, "load_config", return_value=fake_cfg),
                mock.patch.object(ai_providers, "build_system_instruction", return_value="sys"),
                mock.patch.object(ai_providers, "execute_tool", return_value={"ok": True, "stats": {"EnergyShield": "10685"}}),
            ):
                out = ai_providers.chat_with_active_provider(
                    history=[],
                    user_text="Check my ES",
                    on_token=tokens.append,
                )
            self.assertEqual(out["reply"], "Your Trickster has 10,685 ES!")
            self.assertEqual("".join(tokens), "Your Trickster has 10,685 ES!")
            self.assertEqual(out["provider"], "openai_compat")
        finally:
            close_thread_connections()
            srv.shutdown()
            srv.server_close()

    def test_edition_gating_respects_config_and_env(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EXILE_AI_EDITION", None)
            self.assertFalse(cfg_mod.is_dev_edition({"edition": "public"}))
            self.assertTrue(cfg_mod.is_dev_edition({"edition": "dev"}))
        with mock.patch.dict(os.environ, {"EXILE_AI_EDITION": "dev"}):
            self.assertTrue(cfg_mod.is_dev_edition({"edition": "public"}))
        with mock.patch.dict(os.environ, {"EXILE_AI_EDITION": "public"}):
            self.assertFalse(cfg_mod.is_dev_edition({"edition": "dev"}))


if __name__ == "__main__":
    unittest.main()
