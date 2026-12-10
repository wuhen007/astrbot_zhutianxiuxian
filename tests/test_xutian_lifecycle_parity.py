"""Xutian lifecycle/original-archive regressions; intentionally unrun in this phase."""

import json
import tempfile
import unittest
from pathlib import Path

from core import legacy_import, tianjiao, xiaoshijie, xtzb, xutian_treasury
from core.player import PlayerDoc


class _Roll:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value


class XutianLifecycleParityTests(unittest.TestCase):
    def test_original_small_world_pill_pool_weights_and_virtual_boat_extension(self):
        self.assertEqual(sum(row["weight"] for row in xutian_treasury.SMALL_WORLD_PILL_POOL), 100)
        self.assertEqual(sum(row["weight"] for row in xutian_treasury.XUTIAN_SMALL_WORLD_PILL_POOL), 100)
        self.assertEqual(xutian_treasury.pick_small_world_pill(_Roll(0.0)), "小界蕴灵丹")
        self.assertEqual(xutian_treasury.pick_small_world_pill(_Roll(0.70)), "洞天造化丹")
        self.assertEqual(xutian_treasury.pick_small_world_pill(
            _Roll(0.88), xutian_alchemy=True), "定神丹")
        self.assertEqual(xutian_treasury.pick_small_world_pill(
            _Roll(0.98), xutian_alchemy=True), "太虚养神丹")

    def test_xutian_boat_inheritance_cleans_stale_local_boat_authority(self):
        player = PlayerDoc(uid="late", ext={
            "xtzb": {"owned": ["虚天舟"], "current": "虚天舟"},
            "equipment": {"至宝": "虚天舟"},
        })
        world = {"owners": {"虚天舟": {"uid": "first", "name": "先行者"}},
                 "equipped": {"虚天舟": {"uid": "late"}}}

        _changed, message = xtzb.grant_xutian_boat(player, world, 100.0)

        self.assertIn("传承与配方仍已生效", message)
        self.assertEqual(xtzb.state_of(player)["current"], "")
        self.assertNotIn("虚天舟", xtzb.state_of(player)["owned"])
        self.assertNotIn("至宝", player.ext["equipment"])
        self.assertNotIn("虚天舟", world["equipped"])

    def test_original_innate_treasure_fixed_stats_keep_the_source_magnitude(self):
        self.assertEqual(xtzb.SCALE, 1.0)
        self.assertEqual(xtzb.FLAT_ALL, 100_000_000)
        self.assertEqual(xtzb.BAO_FLAT, 1.0)
        player = PlayerDoc(uid="source-stat", ext={
            "equipment": {"至宝": "混沌钟"},
            "xtzb": {"owned": ["混沌钟"], "current": "混沌钟"},
        })
        self.assertEqual(xtzb.bonus(player), (100_000_000,) * 3 + (1.0,))

    def test_eternal_synthesis_requires_real_component_ownership_and_full_original_cost(self):
        player = PlayerDoc(uid="owner", name="仙图之主", ext={
            "xtzb": {"owned": list(xtzb.ETERNAL_COMPONENTS), "current": "太初仙刃"}})
        world = {"owners": {name: {"uid": "owner", "name": "仙图之主"}
                             for name in xtzb.ETERNAL_COMPONENTS},
                 "equipped": {"太初仙刃": {"uid": "owner"}}}

        ok, message, _ = xtzb.synthesize_eternal(
            player, {"界核": 9, "宇宙核心": 1, "鸿蒙道火": 89, "灵宝残片": 2},
            world, 10.0, world_year=20_000)

        self.assertFalse(ok)
        self.assertIn("鸿蒙道火×1", message)
        self.assertNotIn("永恒", world)

        ok, _message, debit = xtzb.synthesize_eternal(
            player, {"界核": 9, "宇宙核心": 1, "鸿蒙道火": 90},
            world, 10.0, world_year=20_000)
        self.assertTrue(ok)
        self.assertEqual(debit, {"界核": -9, "宇宙核心": -1, "鸿蒙道火": -90})
        self.assertEqual(world["eternal"]["ready_world_year"], 29_000)
        self.assertTrue(all(world["owners"][name]["gestatingInto"] == "永恒仙图"
                            for name in xtzb.ETERNAL_COMPONENTS))
        self.assertNotIn("太初仙刃", xtzb.state_of(player)["owned"])

    def test_eternal_world_year_completion_preserves_components_and_original_stats(self):
        player = PlayerDoc(uid="owner", name="仙图之主", ext={
            "xtzb": {"owned": list(xtzb.ETERNAL_COMPONENTS), "current": "太初仙刃"}})
        world = {"owners": {name: {"uid": "owner", "name": "仙图之主",
                                  "gestatingInto": "永恒仙图"}
                             for name in xtzb.ETERNAL_COMPONENTS},
                 "eternal": {"owner": "owner", "status": "gestating",
                             "started_world_year": 1_000}}

        ok, pending, _ = xtzb.synthesize_eternal(player, {}, world, 10.0, world_year=9_999)
        self.assertTrue(ok)
        self.assertIn("8,999/9,000", pending)
        self.assertEqual(world["eternal"]["status"], "gestating")

        ok, message, _ = xtzb.synthesize_eternal(player, {}, world, 11.0, world_year=10_000)
        self.assertTrue(ok)
        self.assertIn("+1 万亿", message)
        self.assertEqual(xtzb.current(player), "永恒仙图")
        self.assertEqual(xtzb.bonus(player), (0, 0, 0, 0))
        card = xtzb.eternal_item_card(player, "永恒仙图")
        self.assertEqual(card["固定全属性"], 1_000_000_000_000)
        self.assertEqual(card["全属性倍率加成"], 300)
        self.assertEqual(card["bao"], 0)
        self.assertTrue(all(xtzb.has(player, name, world=world)
                            for name in xtzb.ETERNAL_COMPONENTS))
        self.assertTrue(all(world["owners"][name]["fusedInto"] == "永恒仙图"
                            for name in xtzb.ETERNAL_COMPONENTS))

    def test_small_world_alchemy_carries_fractional_output_across_harvests(self):
        world = {"level": 1, "workshops": {"丹房": 1},
                 "pets": [{"name": "炼丹仙宠", "type": "炼丹", "quality": "仙胎",
                           "traits": [], "energy": 1000, "max_energy": 1000,
                           "workshop": "丹房", "guard": False, "cycle": 0.0}],
                 "supplies": {"欠餐": 0, "仙宠口粮": 100}}
        rng = _Roll(0.2)

        _, first, _, _ = xiaoshijie.settle_pets(world, 10.0, {}, rng)
        remainder = world["pets"][0]["产出余量"]["__small_world_pills__"]
        self.assertGreater(remainder, 0)
        self.assertEqual(sum(first.get(name, 0) for name in
                             ("小界蕴灵丹", "洞天造化丹", "世界本源丹", "鸿蒙道源丹")), 0)

        # 炼丹仙宠按 14 工作 / 7 休息 / 3 玩耍 的照料循环计时，
        # 第二次 10 小时里只有 4 小时在工作，因此要第三次结算才凑满 1 颗。
        _, second, _, _ = xiaoshijie.settle_pets(world, 10.0, {}, rng)
        produced = sum(second.get(name, 0) for name in
                       ("小界蕴灵丹", "洞天造化丹", "世界本源丹", "鸿蒙道源丹"))
        self.assertEqual(produced, 0)
        self.assertGreater(world["pets"][0]["产出余量"]["__small_world_pills__"], remainder)

        _, third, _, _ = xiaoshijie.settle_pets(world, 10.0, {}, rng)
        produced = sum(third.get(name, 0) for name in
                       ("小界蕴灵丹", "洞天造化丹", "世界本源丹", "鸿蒙道源丹"))
        self.assertEqual(produced, 1)

    def test_legacy_player_and_shared_innate_state_keep_original_authority(self):
        player, _warnings = legacy_import.normalize_player({
            "名号": "旧档舟主", "虚天之主传承": True, "当前先天至宝": "虚天舟"}, "old")
        self.assertTrue(player["ext"]["虚天之主传承"])
        self.assertEqual(player["ext"]["xtzb"]["current"], "虚天舟")

        world = legacy_import.normalize_innate_treasure_state({
            "owners": {"虚天舟": {"ownerId": "old", "claimedAt": 10}},
            "equipped": {"虚天舟": {"ownerId": "old", "sectName": "仙门"}},
            "eternalMap": {"ownerId": "map-owner", "status": "gestating",
                           "startedAtWorldYear": 100, "readyAtWorldYear": 9_100},
        })
        self.assertEqual(world["owners"]["虚天舟"]["uid"], "old")
        self.assertEqual(world["equipped"]["虚天舟"]["sect"], "仙门")
        self.assertEqual(world["eternal"]["ready_world_year"], 9_100)


if __name__ == "__main__":
    unittest.main()
