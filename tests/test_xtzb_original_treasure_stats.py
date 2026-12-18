"""Behavior regressions for innate-treasure combat and attribute projections."""

import unittest
import asyncio
import tempfile
from pathlib import Path
from unittest.mock import patch

from core import equipment, xtzb
from core import plane
from core.player import PlayerDoc
from infra.db import DataBase


LEVELS = [{"level_id": 0, "基础攻击": 100, "基础防御": 200, "基础血量": 300}]


class OriginalTreasureStatsDraft(unittest.TestCase):
    def test_equipped_ordinary_innate_treasure_adds_the_original_one_hundred_million_and_bao(self):
        doc = PlayerDoc(uid="ordinary-treasure", ext={
            "equipment": {"至宝": "混沌钟"},
            "xtzb": {"owned": ["混沌钟"], "current": "混沌钟"},
        })

        stats = equipment.aggregate(doc, LEVELS, lambda _name: None)

        self.assertEqual((stats.atk, stats.defense, stats.hp),
                         (100_000_100, 100_000_200, 100_000_300))
        self.assertEqual(stats.bao, 1.0)

    def test_each_equipped_ordinary_innate_slot_contributes_source_bao(self):
        doc = PlayerDoc(uid="dual-treasure", ext={
            "equipment": {"至宝": "混沌钟", "武器": "星铁剑"},
            "xtzb": {"owned": ["混沌钟"], "current": "混沌钟"},
        })

        stats = equipment.aggregate(doc, LEVELS,
                                    lambda name: {"name": name, "class": "装备",
                                                  "type": "武器", "bao": .25}
                                    if name == "星铁剑" else None)

        # Source aggregation adds the treasure slot and ordinary weapon field once.
        self.assertEqual(stats.bao, 1.25)

    def test_projection_keeps_source_bao_but_has_no_fixed_stat_bonus(self):
        doc = PlayerDoc(uid="projection", ext={
            "equipment": {"至宝": {
                "name": "混沌钟·七日投影", "class": "装备", "type": "至宝",
                "品阶": "先天投影", "先天至宝本体": "混沌钟",
                "先天投影截止": 4_000_000_000.0, "atk": 0, "def": 0, "HP": 0,
                "全属性": 0, "bao": 1,
            }},
            "xtzb": {"owned": ["混沌钟"], "current": "混沌钟",
                     "projection": {"混沌钟": 4_000_000_000.0}},
        })

        stats = equipment.aggregate(doc, LEVELS, lambda _name: None)

        self.assertEqual((stats.atk, stats.defense, stats.hp), (100, 200, 300))
        self.assertEqual(stats.bao, 1.0)

    def test_combat_probability_clamps_the_preserved_source_bao_at_the_roll(self):
        import random
        from core import battle

        self.assertEqual(battle.baojishanghai(2.0, random.Random(1), 2.5), 2.5)

    def test_equipped_eternal_map_keeps_one_trillion_flat_and_three_hundred_set_bonus(self):
        doc = PlayerDoc(uid="eternal-treasure", ext={
            "equipment": {"至宝": "永恒仙图"},
            "xtzb": {"owned": ["永恒仙图"], "current": "永恒仙图"},
        })

        stats = equipment.aggregate(doc, LEVELS, lambda _name: None)

        # 原版把“全属性倍率加成 300”作为 (1+300) 的倍率乘在装备后基础上，
        # 固定全属性 1e12 则在最后一步加算。
        self.assertEqual((stats.atk, stats.defense, stats.hp),
                         (1_000_000_030_100, 1_000_000_060_200,
                          1_000_000_090_300))
        self.assertEqual(stats.final_flat, 1_000_000_000_000)


class OriginalXutianPassengerDraft(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = DataBase(Path(self.tmp.name) / "xutian-ship.sqlite")
        self.addAsyncCleanup(self.db.close)
        await self.db.connect()

    async def test_invite_requires_target_confirm_and_expires_after_sixty_seconds(self):
        owner = PlayerDoc(uid="owner", name="舟主", ext={
            "equipment": {"至宝": "虚天舟"},
            "xtzb": {"owned": ["虚天舟"], "current": "虚天舟"},
            "虚天之主传承": True,
        })
        target = PlayerDoc(uid="target", name="乘客", ext={"plane": {"current": "凡间"}})
        with patch("core.xtzb._gate", return_value=(True, "", xtzb.ensure(owner))):
            ok, _message, _ = xtzb.ship_invite(owner, target, 100.0)
        self.assertTrue(ok)
        self.assertEqual(xtzb.ensure(target)["ship_invitation"]["expires_at"], 160.0)
        self.assertEqual(xtzb.ship_members(owner), [])

        ok, _message, _ = xtzb.ship_accept(target, owner, 160.0)
        self.assertFalse(ok)
        self.assertEqual(xtzb.ship_members(owner), [])

    async def test_accept_and_passenger_leave_update_only_the_two_reciprocal_records(self):
        owner = PlayerDoc(uid="owner", name="舟主", ext={
            "equipment": {"至宝": "虚天舟"},
            "xtzb": {"owned": ["虚天舟"], "current": "虚天舟", "ship": []},
            "虚天之主传承": True,
        })
        target = PlayerDoc(uid="target", name="乘客", ext={
            "plane": {"current": "凡间"},
            "xtzb": {"ship_invitation": {"owner_uid": "owner", "expires_at": 160.0}},
        })
        outsider = PlayerDoc(uid="outsider", ext={"plane": {"current": "凡间"}})

        with patch("core.xtzb._gate", return_value=(True, "", xtzb.ensure(owner))):
            ok, _message, _ = xtzb.ship_accept(target, owner, 120.0)
        self.assertTrue(ok)
        self.assertEqual(xtzb.ship_members(owner), ["target"])
        self.assertEqual(xtzb.ensure(target)["ship_owner"], "owner")

        await self.db.save_player(owner.model_dump())
        await self.db.save_player(target.model_dump())
        await self.db.save_player(outsider.model_dump())
        async with self.db.transaction(immediate=True):
            saved_owner = PlayerDoc(**(await self.db.get_player("owner")))
            saved_target = PlayerDoc(**(await self.db.get_player("target")))
            ok, _message, _ = xtzb.ship_leave(saved_target, saved_owner, 130.0)
            self.assertTrue(ok)
            await self.db.save_player(saved_owner.model_dump())
            await self.db.save_player(saved_target.model_dump())
        self.assertEqual(xtzb.ship_members(PlayerDoc(**(await self.db.get_player("owner")))), [])
        self.assertEqual(xtzb.ensure(PlayerDoc(**(await self.db.get_player("target"))))["ship_owner"], "")
        self.assertEqual((await self.db.get_player("outsider"))["uid"], "outsider")

    async def test_invalid_member_is_removed_when_owner_travels_and_valid_member_follows(self):
        owner = PlayerDoc(uid="owner", state="穿梭中", state_start=100.0, ext={
            "plane": {"current": "凡间", "travel": {"from": "凡间", "to": "仙界",
                                                           "arrive": 700.0, "travel_protected": True}},
            "xtzb": {"owned": ["虚天舟"], "current": "虚天舟", "ship": ["ready", "busy"]},
            "equipment": {"至宝": "虚天舟"}, "虚天之主传承": True,
        })
        ready = PlayerDoc(uid="ready", name="同行", state="空闲", ext={
            "plane": {"current": "凡间", "known": ["凡间", "仙界"]},
            "xtzb": {"ship_owner": "owner"},
            "legacy_source": {"lunhui": 1},
        })
        busy = PlayerDoc(uid="busy", name="忙碌", state="闭关中", state_start=90.0, ext={
            "plane": {"current": "凡间", "known": ["凡间", "仙界"]},
            "xtzb": {"ship_owner": "owner"},
        })

        with patch("core.xtzb._gate", return_value=(True, "", xtzb.ensure(owner))), \
                patch("core.xtzb._ship_travel_allowed", return_value=True):
            boarded, rejected = xtzb.prepare_ship_passengers(
                owner, [ready, busy], "仙界", 700.0, 100.0,
                ship_protected=True, source_plane="凡间",
                destroyed={}, member_uids={"ready", "busy"})

        self.assertEqual([p.uid for p in boarded], ["ready"])
        self.assertEqual(rejected, ["busy"])
        self.assertEqual(plane.current(plane.state_of(ready)), "凡间")
        self.assertEqual(plane.travel_state(plane.state_of(ready), 100.0)["arrive"], 700.0)
        self.assertEqual(xtzb.ship_members(owner), [])
        self.assertEqual(xtzb.ensure(busy)["ship_owner"], "")

    async def test_legacy_ship_member_is_imported_and_relation_migrated_both_directions(self):
        owner = PlayerDoc(uid="legacy-owner", ext={
            "equipment": {"至宝": "虚天舟"},
            "xtzb": {"owned": ["虚天舟"], "current": "虚天舟"},
            "虚天之主传承": True,
            "legacy_source": {"虚天舟乘员": ["legacy-passenger"]},
        })
        passenger = PlayerDoc(uid="legacy-passenger", ext={
            "plane": {"current": "凡间"},
            "legacy_source": {"虚天舟船主": "legacy-owner"},
        })

        self.assertEqual(xtzb.ship_members(owner), ["legacy-passenger"])
        self.assertTrue(xtzb.migrate_ship_relation(owner, passenger))
        self.assertEqual(xtzb.ensure(passenger)["ship_owner"], "legacy-owner")


if __name__ == "__main__":
    unittest.main()
