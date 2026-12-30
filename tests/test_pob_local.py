"""Offline round-trip tests for PoB Redux XML parsing and safe backup-backed edits."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import exile_ai.pob_local as pob_local


SAMPLE_POB_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding>
  <Build level="92" className="Shadow" ascendClassName="Trickster" mainSocketGroup="1" pantheonMajorGod="TheBrineKing" pantheonMinorGod="Garukhan">
    <PlayerStat stat="EnergyShield" value="10685"/>
    <PlayerStat stat="CombinedDPS" value="2403323"/>
    <PlayerStat stat="FireResist" value="75"/>
    <PlayerStat stat="ColdResist" value="75"/>
    <PlayerStat stat="LightningResist" value="76"/>
  </Build>
  <Tree activeSpec="1">
    <Spec title="Default" treeVersion="3_30" nodes="100,200,300">
      <Sockets/>
    </Spec>
  </Tree>
  <Items activeItemSet="1">
    <Item id="1">
Rarity: RARE
Test Helmet
Lich's Circlet
Energy Shield: 430
+70 to maximum Energy Shield
{crafted}+35% to Fire Resistance
    </Item>
    <ItemSet id="1">
      <Slot name="Helmet" itemId="1"/>
    </ItemSet>
  </Items>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill slot="Body Armour" enabled="true">
        <Gem nameSpec="Forbidden Rite of Soul Sacrifice" level="20" quality="20" enabled="true"/>
        <Gem nameSpec="Cast On Critical Strike" level="20" quality="20" enabled="true"/>
      </Skill>
    </SkillSet>
  </Skills>
  <Config activeConfigSet="1">
    <ConfigSet id="1"/>
  </Config>
  <Notes>Initial note.</Notes>
</PathOfBuilding>
"""


class TestPobLocalXml(unittest.TestCase):
    def test_parse_and_apply_edits_round_trip_creates_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            xml_path = tmp_dir / "TestBuild.xml"
            xml_path.write_text(SAMPLE_POB_XML, encoding="utf-8")
            data_dir = tmp_dir / "data"

            with (
                mock.patch.object(pob_local, "DATA_DIR", data_dir),
                mock.patch.object(pob_local, "POB_CHANGELOG_FILE", data_dir / "pob_changelog.json"),
            ):
                summary = pob_local.parse_pob_xml_summary(xml_path.read_text(encoding="utf-8"))
                self.assertEqual(summary["meta"]["level"], "92")
                self.assertEqual(summary["meta"]["ascendancy"], "Trickster")
                self.assertEqual(summary["allocated_nodes"], ["100", "200", "300"])
                self.assertEqual(len(summary["equipped"]), 1)
                self.assertEqual(summary["equipped"][0]["slot"], "Helmet")
                self.assertEqual(len(summary["skill_groups"]), 1)

                res = pob_local.apply_pob_xml_edits(
                    str(xml_path),
                    pantheon_major="SoulOfLunaris",
                    add_nodes=[400, 500],
                    remove_nodes=[200],
                    equip_items={
                        "Weapon 1": "Rarity: RARE\nCrafted Foil\nJewelled Foil\n88% increased Spell Damage\n{crafted}Hits can't be Evaded"
                    },
                    notes_append="Upgraded sword.",
                    summary_label="Unit test edit",
                )

                # Verify timestamped backup exists and still has original content
                backup = Path(res["backup_path"])
                self.assertTrue(backup.is_file())
                self.assertIn("TheBrineKing", backup.read_text(encoding="utf-8"))

                # Verify updated XML parses cleanly with all edits applied
                updated = pob_local.parse_pob_xml_summary(xml_path.read_text(encoding="utf-8"))
                self.assertEqual(updated["allocated_nodes"], ["100", "300", "400", "500"])
                slots = {it["slot"]: it["name"] for it in updated["equipped"]}
                self.assertEqual(slots["Weapon 1"], "Crafted Foil — Jewelled Foil")
                self.assertIn("Upgraded sword.", updated["notes_preview"])
                self.assertGreaterEqual(len(res["changelog_entry"]["changes"]), 4)


if __name__ == "__main__":
    unittest.main()
