"""原版 endlessTreasure.js 规则：随机/秘藏获取、升级与觉醒战斗被动。"""

from __future__ import annotations

import ast
import copy
import random
import unittest
from pathlib import Path

from core import endless
from core.player import PlayerDoc


class FakeRng:
    def __init__(self, values=(), choice_index: int = 0) -> None:
        self.values = list(values)
        self.choice_index = choice_index
        self.calls = 0

    def random(self) -> float:
        self.calls += 1
        return self.values.pop(0) if self.values else 0.0

    def choice(self, seq):
        return seq[self.choice_index % len(seq)]


def blank_treasury() -> dict:
    return {"owned": {}, "equipped": [], "slots": 1}


class EndlessTreasureRulesTests(unittest.TestCase):
    def test_random_grant_prefers_unowned_then_upgrades(self):
        tres, gain = endless.grant_random_treasure(blank_treasury(), FakeRng(choice_index=2))
        self.assertFalse(gain["upgraded"])
        self.assertEqual(gain["name"], endless.TREASURES[2]["name"])
        self.assertEqual(tres["owned"], {endless.TREASURES[2]["id"]: 1})

        for data in endless.TREASURES:
            tres["owned"].setdefault(data["id"], 1)
        tres, gain = endless.grant_random_treasure(tres, FakeRng(choice_index=0))
        self.assertTrue(gain["upgraded"])
        self.assertEqual(gain["level"], 2)

    def test_random_grant_stops_at_level_cap(self):
        tres = blank_treasury()
        for data in endless.TREASURES:
            tres["owned"][data["id"]] = endless.TREASURE_LEVEL_CAP

        upgraded, gain = endless.grant_random_treasure(tres, FakeRng())

        self.assertIsNone(gain)
        self.assertEqual(upgraded["owned"], tres["owned"])

    def test_tier_treasure_uses_original_chances(self):
        self.assertEqual(endless.TREASURE_TIER_CHANCE[3], 0.25)
        self.assertEqual(endless.TREASURE_TIER_CHANCE[10], 0.6)

        same, gain = endless.grant_tier_treasure(blank_treasury(), 2, FakeRng([0.0]))
        self.assertIsNone(gain)
        self.assertEqual(same["owned"], {})

        hit, gain = endless.grant_tier_treasure(blank_treasury(), 3, FakeRng([0.24]))
        self.assertTrue(gain["special"])
        self.assertEqual(gain["chance"], 0.25)
        self.assertIn(gain["id"], hit["owned"])

        missed, gain = endless.grant_tier_treasure(blank_treasury(), 3, FakeRng([0.25]))
        self.assertIsNone(gain)
        self.assertEqual(missed["owned"], {})

    def test_awaken_unlocks_combat_passives(self):
        st = {"treasures": [{"id": "yoriichi", "lv": 1}], "abilities": {}}
        locked = endless.treasure_effects(st)
        self.assertEqual(locked["comboAttackPct"], 0.0)
        self.assertEqual(locked["executePct"], 0.0)

        st["abilities"] = {"anime_sun_breath": 1, "anime_transparent_world": 1}
        awake = endless.treasure_effects(st)
        self.assertEqual(awake["comboAttackPct"], 0.12)
        self.assertEqual(awake["executePct"], 0.05)
        self.assertGreater(awake["atk"], locked["atk"])

    def test_treasure_passives_enter_run_stats(self):
        content = {"abilities": [], "boons": []}
        base = {"atk": 100, "def": 50, "hp": 1000, "bao": 0.0}
        st = {"treasures": [{"id": "domain", "lv": 1}],
              "abilities": {"a": 1, "b": 1, "c": 1}}

        stats = endless.run_stats(st, base, content)

        self.assertEqual(stats["damageReduction"], 0.08)
        self.assertEqual(stats["dodgeChance"], 0.05)

    def test_meta_gate_and_nodes_match_original(self):
        names = [node["name"] for node in endless.META_NODES]
        for expected in ("一念双悟", "鬼域复苏", "鬼影", "鬼手", "鬼柴刀",
                         "许愿鬼", "八音盒", "棺材钉"):
            self.assertIn(expected, names)
        choice = endless.META_MAP["choice"]
        double = endless.META_MAP["double"]
        self.assertEqual(choice["gates"], [20])
        self.assertEqual(double["gates"], [40])
        self.assertEqual(endless.META_MAP["three_pointed_blade"]["gates"], [450])

    def test_meta_gate_uses_highest_cleared_layer(self):
        meta = {"nodes": {}, "branch": "", "spent": 0,
                "puzzleSlots": 1, "equippedPuzzles": []}
        st = {"marks_total": 5000, "best_total_layer": 19}
        ok, msg, _, _ = endless.upgrade_meta(meta, st, "衍算天机")
        self.assertFalse(ok)
        self.assertIn("20", msg)

        st["best_total_layer"] = 20
        ok, msg, meta2, st2 = endless.upgrade_meta(dict(meta, nodes={}), st, "衍算天机")
        self.assertTrue(ok, msg)
        self.assertEqual(meta2["nodes"]["choice"], 1)
        self.assertEqual(st2["marks_total"], 4200)

    def test_puzzle_slots_toggle_replace_and_expand(self):
        meta = {"nodes": {"ghost_shadow": 1, "ghost_hand": 1, "ghost_cleaver": 1},
                "branch": "", "spent": 1900, "puzzleSlots": 1,
                "equippedPuzzles": []}
        ok, _, meta = endless.toggle_puzzle(meta, "鬼影")
        self.assertTrue(ok)
        self.assertEqual(meta["equippedPuzzles"], ["ghost_shadow"])
        ok, msg, meta = endless.toggle_puzzle(meta, "鬼手")
        self.assertFalse(ok)
        self.assertIn("槽已满", msg)

        st = {"marks_total": 2500}
        ok, msg, meta, st = endless.expand_puzzle_slots(meta, st)
        self.assertTrue(ok, msg)
        self.assertEqual(meta["puzzleSlots"], 2)
        self.assertEqual(meta["spent"], 4400)
        self.assertEqual(st["marks_total"], 0)

        ok, _, meta = endless.toggle_puzzle(meta, "鬼手")
        self.assertTrue(ok)
        ok, msg, meta = endless.replace_puzzle(meta, "鬼影", "鬼柴刀")
        self.assertTrue(ok, msg)
        self.assertEqual(meta["equippedPuzzles"], ["ghost_cleaver", "ghost_hand"])
        ok, _, meta = endless.unequip_puzzle(meta, "鬼手")
        self.assertTrue(ok)
        self.assertEqual(meta["equippedPuzzles"], ["ghost_cleaver"])

    def test_reset_refunds_ninety_percent(self):
        meta = {"nodes": {"attack": 1}, "branch": "", "spent": 1000,
                "puzzleSlots": 2, "equippedPuzzles": ["ghost_shadow"]}
        ok, msg, meta2, st2 = endless.reset_meta(meta, {"marks_total": 0})
        self.assertTrue(ok)
        self.assertEqual(st2["marks_total"], 900)
        self.assertEqual(meta2["spent"], 0)
        self.assertEqual(meta2["puzzleSlots"], 1)
        self.assertEqual(meta2["equippedPuzzles"], [])
        self.assertIn("90%", msg)

    def test_double_choice_grants_one_extra_pick_per_cycle(self):
        content = {"abilities": [
            {"id": "a", "name": "甲", "maxLevel": 3, "description": ""},
            {"id": "b", "name": "乙", "maxLevel": 3, "description": ""},
            {"id": "c", "name": "丙", "maxLevel": 3, "description": ""},
        ]}
        st = {"phase": "choice", "choices": ["a", "b", "c"], "abilities": {},
              "layer": 5, "meta": {"double": True}, "rerolls": 1}
        ok, msg, st2 = endless.pick_ability(st, 1, content)
        self.assertTrue(ok, msg)
        self.assertEqual(st2["phase"], "choice")
        self.assertTrue(st2["double_choice_pending"])
        self.assertEqual(st2["choices"], ["b", "c"])
        self.assertIn("一念双悟", msg)

        ok, msg, _ = endless.reroll_choices(st2, content, FakeRng())
        self.assertFalse(ok)

        ok, msg, st3 = endless.pick_ability(st2, 1, content)
        self.assertTrue(ok, msg)
        self.assertEqual(st3["phase"], "ready")
        self.assertNotIn("double_choice_pending", st3)
        self.assertEqual(st3["abilities"], {"a": 1, "b": 1})

        st3.update({"phase": "choice", "choices": ["a", "b", "c"],
                    "abilities": {"a": 1, "b": 1}, "layer": 15})
        ok, msg, st4 = endless.pick_ability(st3, 1, content)
        self.assertTrue(ok, msg)
        self.assertEqual(st4["phase"], "choice", "下一轮十层循环应可再次双选")


class EndlessTreasureWiringTests(unittest.TestCase):
    def test_next_handler_grants_at_layer_25_and_tier_chance(self):
        root = Path(__file__).resolve().parents[1]
        tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
        handler = next(node for node in ast.walk(tree)
                       if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and node.name == "handle_endless_next")
        called = {node.attr for node in ast.walk(handler)
                  if isinstance(node, ast.Attribute)}
        self.assertIn("grant_random_treasure", called)
        self.assertIn("grant_tier_treasure", called)
        self.assertIn("TREASURE_UNLOCK_LAYER", called)


if __name__ == "__main__":
    unittest.main()
