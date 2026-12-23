from __future__ import annotations

import unittest

from core import extra_cultivation, furnace, physique, worldline, xiangu_early_route
from core.player import PlayerDoc
from core.xiangu_tribulation import apply_lei_chi_liquid
from core.life_source import current as current_life_source


class _FixedRandom:
    def __init__(self, *values: float):
        self._values = iter(values)

    def random(self) -> float:
        return next(self._values)

    def choice(self, values):
        return values[0]


def _xiangu_player(level: int, *, exp: int, xueqi: int,
                   learned: tuple[str, ...] = (), ext: dict | None = None) -> PlayerDoc:
    player_ext = {
        "xueqi": xueqi,
        "potential": 100,
        "gongfa": list(learned),
    }
    if ext:
        player_ext.update(ext)
    doc = PlayerDoc(uid=f"xiangu-{level}", exp=exp, ext=player_ext)
    extra_cultivation.select_track(doc, "xiangu")
    extra_cultivation.set_level(doc, "xiangu", level)
    return doc


class RemainingDropConsumerTests(unittest.TestCase):
    def test_furnace_fuel_and_recipe_commit_deltas_separately_from_forging(self):
        ext = {}
        ok, _message, delta, patch = furnace.place_furnace(ext, {"熔炉": 1})
        self.assertTrue(ok)
        self.assertEqual(delta, {"熔炉": -1})
        ext.update(patch)

        ok, _message, delta, patch = furnace.add_fuel(ext, {"木板": 2}, "原木", 2)
        self.assertTrue(ok)
        self.assertEqual(delta, {"木板": -2})
        ext.update(patch)

        recipe = {
            "name": "烤土豆", "热量": 1,
            "inputs": [{"name": "土豆", "amount": 1, "const_amount": 0}],
            "outputs": [{"name": "烤土豆", "amount": 1, "const_amount": 0}],
        }
        ok, _message, delta, patch = furnace.process_recipe(
            ext, {"土豆": 2}, recipe, 2)
        self.assertTrue(ok)
        self.assertEqual(delta, {"土豆": -2, "烤土豆": 2})
        self.assertEqual(patch["life_furnace"]["heat"], 2)

    def test_furnace_rejects_missing_heat_without_mutating_state(self):
        ext = {"life_furnace": {"installed": True, "heat": 0}}
        recipe = {
            "name": "烤土豆", "热量": 1,
            "inputs": [{"name": "土豆", "amount": 1, "const_amount": 0}],
            "outputs": [{"name": "烤土豆", "amount": 1, "const_amount": 0}],
        }
        ok, message, delta, patch = furnace.process_recipe(ext, {"土豆": 1}, recipe)
        self.assertFalse(ok)
        self.assertIn("热量不足", message)
        self.assertEqual(delta, {})
        self.assertEqual(patch, {})
        self.assertEqual(ext["life_furnace"]["heat"], 0)

    def test_wuzu_seek_and_authority_use_follow_original_material_and_life_source(self):
        doc = PlayerDoc(uid="wuzu", ext={
            "immortal_world_coordinate_obtained": True,
            "linggen": {"name": "凡体", "eff": 1, "origin": 0},
        })
        ok, _message, delta = physique.seek_wuzu(
            doc, {"彼岸轮回果": 10, "纪元之力": 10})
        self.assertTrue(ok)
        self.assertEqual(delta, {"彼岸轮回果": -10, "纪元之力": -10, "武祖权柄": 1})

        ok, _message, delta = physique.consume_wuzu_authority(
            doc, {"武祖权柄": 1})
        self.assertTrue(ok)
        self.assertEqual(delta, {"武祖权柄": -1})
        self.assertEqual(doc.ext["linggen"]["origin"], 100)
        self.assertEqual(current_life_source(doc), 200)

    def test_past_body_talisman_consumes_only_after_original_trigger(self):
        triggered, protected, delta = worldline.try_past_body_talisman(
            {"诸世无痕符": 1}, _FixedRandom(0.29))
        self.assertTrue(triggered)
        self.assertTrue(protected)
        self.assertEqual(delta, {"诸世无痕符": -1})

        triggered, protected, delta = worldline.try_past_body_talisman(
            {"诸世无痕符": 1}, _FixedRandom(0.30))
        self.assertFalse(triggered)
        self.assertFalse(protected)
        self.assertEqual(delta, {})

    def test_lei_chi_liquid_caps_at_five_drops(self):
        result = apply_lei_chi_liquid(1000, 99)
        self.assertEqual(result["used"], 5)
        self.assertEqual(result["damage"], 500)
        self.assertEqual(result["reduction"], 0.5)

    def test_xiangu_dongtian_consumes_original_material_set(self):
        doc = _xiangu_player(2, exp=2_000_000, xueqi=2_000_000,
                             learned=("原始真解神引篇",))
        inventory = {
            "猴儿酒": 10, "不老泉": 1, "太一真水": 1,
            "金翅大鹏鸟血肉": 1,
        }
        ok, _message, delta, updated = xiangu_early_route.breakthrough(
            doc, inventory, now=1, rng=_FixedRandom(0.0))
        self.assertTrue(ok)
        self.assertEqual(delta, {
            "猴儿酒": -10, "不老泉": -1, "太一真水": -1,
            "金翅大鹏鸟血肉": -1,
        })
        self.assertEqual(extra_cultivation.level_of(updated, "xiangu"), 3)
        self.assertEqual(extra_cultivation.level_of(doc, "xiangu"), 2)

    def test_failed_xiangu_fire_attempt_still_returns_paid_player_snapshot(self):
        doc = _xiangu_player(7, exp=900_000_000, xueqi=900_000_000)
        ok, message, delta, updated = xiangu_early_route.breakthrough(
            doc, {}, now=1, rng=_FixedRandom(0.99))
        self.assertFalse(ok)
        self.assertIn("已消耗", message)
        self.assertEqual(delta, {})
        self.assertEqual(updated.exp, 100_000_000)
        self.assertEqual(updated.ext["xueqi"], 100_000_000)
        self.assertEqual(doc.exp, 900_000_000)

    def test_failed_zunzhe_alchemy_consumes_materials_and_resources(self):
        names = {
            "白玉骨鼎": 1, "地脉灵焰": 1, "黄泉竹": 1, "龟叶兰": 1,
            "血凰藤": 1, "黄金草": 1, "紫星兰": 1,
        }
        doc = _xiangu_player(6, exp=300_000_000, xueqi=300_000_000,
                             learned=("药神秘典",))
        ok, message, delta, updated = xiangu_early_route.breakthrough(
            doc, names, now=1, rng=_FixedRandom(0.5))
        self.assertFalse(ok)
        self.assertIn("炼丹失败", message)
        self.assertEqual(delta, {name: -amount for name, amount in names.items()})
        self.assertLess(updated.exp, doc.exp)
        self.assertEqual(extra_cultivation.level_of(updated, "xiangu"), 6)

    def test_zunzhe_extreme_runs_four_waves_and_consumes_its_own_resource_pack(self):
        resources = {"雷池真液": 3, "血魂草": 1, "五行本源": 5}
        doc = _xiangu_player(
            7, exp=2_000_000_000, xueqi=2_000_000_000,
            learned=("五行涅槃法",),
            ext={"plane": {"current": "九天十地"}, "hp": 10_000_000,
                 "hp_max": 100_000_000},
        )
        ok, message, delta, updated = xiangu_early_route.breakthrough(
            doc, resources, extreme=True, now=1,
            rng=_FixedRandom(0.0), defense=0, max_hp=100_000_000)
        self.assertTrue(ok)
        self.assertEqual(delta, {name: -amount for name, amount in resources.items()})
        self.assertIn("五行雷罚", message)
        self.assertIn("终极雷海", message)
        self.assertEqual(updated.ext["hp_max"], 100_000_000)
        self.assertEqual(updated.ext["zunzhe_extreme_trial"]["status"], "passed")
        self.assertIn(6, updated.ext["extra_cultivation"]["xiangu_extreme_ids"])


if __name__ == "__main__":
    unittest.main()
