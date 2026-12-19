import ast
import copy
import random
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import other_shore_expedition as ex_mod
from core.combat import run_1v1
from core.combat.engine import Fighter
from core.combat.loadout import build_fighter
from core.player import PlayerDoc
from infra.number_format import format_large_number as _format_game_number
from source_analysis import main_ast

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


class _DropRelativeImports(ast.NodeTransformer):
    def visit_ImportFrom(self, node):
        return None if node.level else node


def _load_boss_helper(capture):
    nodes = [copy.deepcopy(node) for node in ast.walk(main_ast())
             if isinstance(node, ast.FunctionDef)
             and node.name == "_tw_fight_campaign_boss"]
    for node in nodes:
        node.decorator_list = []
        _DropRelativeImports().visit(node)
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *nodes,
    ], type_ignores=[])

    def _capture_fighter(**kwargs):
        capture.append(dict(kwargs))
        return Fighter(**kwargs)

    namespace = {
        "_format_game_number": _format_game_number,
        "build_fighter": build_fighter,
        "run_1v1": run_1v1,
        "Fighter": _capture_fighter,
        "PlayerDoc": PlayerDoc,
        "random": random,
        "time": SimpleNamespace(time=lambda: 100.0),
        "ex_mod": ex_mod,
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    return namespace["_tw_fight_campaign_boss"]


class _Host:
    item_index = {}

    def _stats(self, _doc):
        return SimpleNamespace(atk=100, defense=80, hp=5000, bao=0.2)

    def _hp_pair(self, _doc):
        return 5000, 5000


class CampaignBossProfileTests(unittest.TestCase):
    def test_profiles_match_original_js_values(self):
        expected = {
            "1,-1": (1.35, 1.35, 1.2, ("神炉灾焰", "同源映照", "纪元炉心")),
            "4,-4": (1.55, 1.5, 1.35, ("裂界断航", "灵界反照", "古航吞噬")),
            "0,-4": (1.85, 1.75, 1.55, ("母锚封维", "先秦道痕抹除", "噬界皇域")),
        }
        for star, (atk, defense, speed, abilities) in expected.items():
            profile = ex_mod.boss_profile(star)
            self.assertAlmostEqual(profile["attack"], atk)
            self.assertAlmostEqual(profile["defense"], defense)
            self.assertAlmostEqual(profile["speed"], speed)
            self.assertEqual(tuple(profile["abilities"]), abilities)
        # 未知星回落到第一档
        self.assertIs(ex_mod.boss_profile("9,9"), ex_mod.boss_profile("1,-1"))
        self.assertIs(ex_mod.boss_profile(""), ex_mod.boss_profile("1,-1"))

    def test_boss_enemy_scaled_by_star_profile_and_uses_shared_hp(self):
        capture = []
        fight = _load_boss_helper(capture)
        doc = PlayerDoc(uid="profile", name="试验者", ext={})
        won, damage, hp_after, log = fight.__get__(_Host(), _Host)(
            doc, {"name": "噬界锚皇", "id": "b3"}, 777, "0,-4")
        self.assertIsInstance(won, bool)
        self.assertGreaterEqual(damage, 0)
        self.assertGreaterEqual(hp_after, 0)
        self.assertIsInstance(log, list)
        self.assertEqual(len(capture), 1)
        enemy = capture[0]
        self.assertEqual(enemy["hp"], 777)
        self.assertEqual(enemy["hp_max"], 777)
        self.assertEqual(enemy["atk"], int(100 * 1.85))
        self.assertEqual(enemy["defense"], int(80 * 1.75))
        self.assertEqual(enemy["speed"], int(1150 * 1.55))
        self.assertEqual(enemy["tags"]["能力标记"],
                         ["母锚封维", "先秦道痕抹除", "噬界皇域"])
        self.assertTrue(enemy["tags"]["boss"])
        self.assertTrue(enemy["name"].endswith("·纪元残躯"))

    def test_status_panel_shows_shared_current_hp(self):
        doc = SimpleNamespace(uid="p1", name="观察者", ext={
            ex_mod.EXT_KEY: {"runs": {"1,-1": {"status": "waiting_boss",
                                               "stage_index": 4}}}})
        world = {"expedition": {"campaigns": {"1,-1": {
            "boss": {"hp": 321_000_000_000_000, "hp_max": 600_000_000_000_000,
                     "defeated": False, "contributions": {}}}}}}
        text = ex_mod.panel(doc, world)
        self.assertIn("血量 321兆/600兆", text)
        full = ex_mod.panel(SimpleNamespace(uid="p1", name="观察者", ext={
            ex_mod.EXT_KEY: {"runs": {"1,-1": {"status": "waiting_boss",
                                               "stage_index": 4}}}}), {})
        self.assertIn("血量 600兆/600兆", full)


if __name__ == "__main__":
    unittest.main()
