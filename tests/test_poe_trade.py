"""Offline unit tests for PoE 1 & PoE 2 clipboard item parsing."""

from __future__ import annotations

import unittest

from exile_ai.poe_trade import is_poe_item_text, parse_clipboard_item


POE1_RARE_SWORD = """\
Item Class: Thrusting One Hand Swords
Rarity: Rare
Eagle Bite
Dragonbone Rapier
--------
One Handed Sword
Quality: +20% (augmented)
Critical Strike Chance: 8.39% (augmented)
Attacks per Second: 1.80 (augmented)
--------
Requirements:
Level: 58
Dex: 185
--------
Sockets: W-W-W
--------
Item Level: 85
--------
+25% to Global Critical Strike Multiplier (implicit)
--------
Hits can't be Evaded (fractured)
86% increased Spell Damage
16% increased Attack Speed
29% increased Critical Strike Chance
+26 to Strength (crafted)
--------
Fractured Item
"""

POE1_UNIQUE_FLASK = """\
Item Class: Utility Flasks
Rarity: Unique
Oriath's End
Bismuth Flask
--------
Quality: +20% (augmented)
Lasts 8.50 Seconds
--------
Item Level: 85
--------
Used when Charges reach full (enchant)
--------
36% increased Charge Recovery
Enemies you Kill during Effect have a 29% chance to Explode, dealing a tenth of their maximum Life as Damage of a Random Element
--------
"The Oriathan Empire fell in a single night."
"""

POE1_CORRUPTED_GEM = """\
Item Class: Skill Gems
Rarity: Gem
Forbidden Rite of Soul Sacrifice
--------
Chaos, Spell, AoE, Projectile
Level: 21 (Max)
Quality: +20% (augmented)
--------
Item Level: 83
--------
Corrupted
"""

POE2_RARE_WAND = """\
Item Class: Wands
Rarity: Rare
Brimstone Spire
Siphoning Wand
--------
Item Level: 79
--------
+3 to Level of all Chaos Spell Skills
94% increased Spell Damage
24% increased Cast Speed
--------
"""


class TestClipboardParser(unittest.TestCase):
    def test_detects_valid_and_invalid_text(self) -> None:
        self.assertTrue(is_poe_item_text(POE1_RARE_SWORD))
        self.assertTrue(is_poe_item_text(POE2_RARE_WAND))
        self.assertFalse(is_poe_item_text(""))
        self.assertFalse(is_poe_item_text("just a normal chat sentence"))

    def test_parses_poe1_rare_with_fractured_and_crafted_mods(self) -> None:
        item = parse_clipboard_item(POE1_RARE_SWORD)
        self.assertEqual(item["item_class"], "Thrusting One Hand Swords")
        self.assertEqual(item["rarity"], "Rare")
        self.assertEqual(item["name"], "Eagle Bite")
        self.assertEqual(item["base_type"], "Dragonbone Rapier")
        self.assertEqual(item["item_level"], 85)
        self.assertEqual(item["quality"], 20)
        self.assertEqual(item["sockets"], "W-W-W")
        self.assertFalse(item["corrupted"])

        mod_texts = [m["text"] for m in item["mods"]]
        self.assertIn("+25% to Global Critical Strike Multiplier", mod_texts)
        self.assertIn("Hits can't be Evaded", mod_texts)
        self.assertIn("86% increased Spell Damage", mod_texts)
        self.assertIn("+26 to Strength", mod_texts)

        by_text = {m["text"]: m for m in item["mods"]}
        self.assertEqual(by_text["+25% to Global Critical Strike Multiplier"]["type"], "implicit")
        self.assertEqual(by_text["Hits can't be Evaded"]["type"], "fractured")
        self.assertEqual(by_text["+26 to Strength"]["type"], "crafted")

    def test_parses_poe1_unique_flask_and_strips_flavor_text(self) -> None:
        item = parse_clipboard_item(POE1_UNIQUE_FLASK)
        self.assertEqual(item["rarity"], "Unique")
        self.assertEqual(item["name"], "Oriath's End")
        self.assertEqual(item["base_type"], "Bismuth Flask")
        self.assertEqual(item["quality"], 20)
        mod_texts = [m["text"] for m in item["mods"]]
        self.assertTrue(any("chance to Explode" in t for t in mod_texts))
        self.assertFalse(any("Oriathan Empire" in t for t in mod_texts))

    def test_parses_corrupted_gem(self) -> None:
        item = parse_clipboard_item(POE1_CORRUPTED_GEM)
        self.assertEqual(item["rarity"], "Gem")
        self.assertEqual(item["name"], "Forbidden Rite of Soul Sacrifice")
        self.assertTrue(item["corrupted"])

    def test_parses_poe2_rare_wand(self) -> None:
        item = parse_clipboard_item(POE2_RARE_WAND)
        self.assertEqual(item["rarity"], "Rare")
        self.assertEqual(item["name"], "Brimstone Spire")
        self.assertEqual(item["base_type"], "Siphoning Wand")
        self.assertEqual(item["item_level"], 79)
        self.assertGreaterEqual(len(item["mods"]), 3)


if __name__ == "__main__":
    unittest.main()
