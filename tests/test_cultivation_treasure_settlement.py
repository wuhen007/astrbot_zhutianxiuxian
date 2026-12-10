"""Draft rules from maintained PlayerControl.js and InnateTreasureAuthorities.js; not run yet."""

import copy
import unittest

from core import cultivate, xtzb
from core.player import PlayerDoc


class CultivationTreasureSettlementTests(unittest.TestCase):
    def player(self, **ext):
        return PlayerDoc(uid="cultivate", realm_index=41, state="闭关中", state_start=100,
                         exp=1000, stones=99, ext=ext)

    def settle(self, doc, **kwargs):
        return cultivate.end_cultivate_with_treasures(doc, 100 + 60 * 60, 20, 7200,
                                                     kwargs.pop("inv", {}), **kwargs)

    def test_sect_kongtong_and_decree_multiply_before_single_blood_award(self):
        doc = self.player()
        ok, _, result, delta = self.settle(
            doc, extra_cultivation_multiplier=2, decree_active=True)
        self.assertTrue(ok)
        self.assertEqual(result.exp - doc.exp, 3600)
        self.assertEqual(result.ext["xueqi"], 1260)
        self.assertEqual(result.stones, doc.stones)
        self.assertEqual(delta, {})
        self.assertEqual(doc.ext, {})

    def test_equipped_kongtong_yield_is_not_reapplied_by_sect_extra(self):
        doc = self.player(xtzb={"owned": ["崆峒印"], "current": "崆峒印"})
        ok, _, result, _ = self.settle(doc, decree_active=True)
        self.assertTrue(ok)
        self.assertEqual(result.exp - doc.exp, 3600)
        self.assertEqual(result.ext["xueqi"], 1260)

    def test_lian_shen_consumes_ratio_and_adds_decree_blood_once(self):
        doc = self.player(buffs={"lianti": {"times": 1, "ratio": 0.3}})
        ok, message, result, _ = self.settle(
            doc, extra_cultivation_multiplier=2, decree_active=True)
        self.assertTrue(ok)
        self.assertEqual(result.exp, doc.exp)
        self.assertEqual(result.ext["xueqi"], 1080 + 1260)
        self.assertNotIn("buffs", result.ext)
        self.assertIn("血气增进 1080", message)
        self.assertEqual(doc.ext["buffs"]["lianti"]["times"], 1)

    def test_magic_secret_treasure_uses_unmultiplied_base_and_only_one_item(self):
        doc = self.player(modao=1000)
        ok, _, result, delta = self.settle(
            doc, inv={"魔界秘宝": 9}, extra_cultivation_multiplier=2, decree_active=True)
        self.assertTrue(ok)
        self.assertEqual(result.exp - doc.exp, 3600 + 180)
        self.assertEqual(result.ext["xueqi"], 1260)
        self.assertEqual(delta, {"魔界秘宝": -1})

    def test_divine_treasure_gate_and_bonus_are_independent_from_decree(self):
        doc = self.player(modao=0)
        ok, _, result, delta = self.settle(
            doc, inv={"神界秘宝": 3}, extra_cultivation_multiplier=2, decree_active=True)
        self.assertTrue(ok)
        self.assertEqual(result.ext["xueqi"], 1260 + 120)
        self.assertEqual(delta, {"神界秘宝": -1})
        doc.realm_index = 40
        ok, _, _, delta = self.settle(doc, inv={"神界秘宝": 3})
        self.assertTrue(ok)
        self.assertEqual(delta, {})

    def test_less_than_one_period_does_not_consume_treasure_or_pill(self):
        doc = self.player(modao=1000, buffs={"lianti": {"times": 2, "ratio": 0.3}})
        ok, _, result, delta = cultivate.end_cultivate_with_treasures(
            doc, 100 + 29 * 60, 20, 7200, {"魔界秘宝": 1}, decree_active=True)
        self.assertTrue(ok)
        self.assertEqual(result.exp, doc.exp)
        self.assertEqual(result.ext["buffs"]["lianti"]["times"], 2)
        self.assertEqual(delta, {})


class BorrowImperialQiTests(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.doc = PlayerDoc(uid="borrower", exp=11, stones=22, ext={
            "plane": {"current": "仙界"}, "xueqi": 33})
        self.world = {"decree": {"type": "修炼", "plane": "仙界",
                                   "expires": self.now + 100, "borrowed": []}}

    def test_same_plane_gets_cultivation_and_blood_without_ownership(self):
        ok, message, delta = xtzb.borrow_decree(
            self.doc, self.world, self.now, exp_per_minute=25)
        self.assertTrue(ok)
        self.assertEqual(self.doc.exp, 11 + 45000)
        self.assertEqual(self.doc.ext["xueqi"], 33 + 15749)  # 45000*0.35 浮点截断，与原版 Math.floor 一致
        self.assertEqual(self.doc.stones, 22)
        self.assertIn("血气", message)
        self.assertEqual(delta, {})
        self.assertEqual(self.world["decree"]["borrowed"], ["borrower"])

    def test_wrong_plane_does_not_mark_claim_or_grant_rewards(self):
        self.doc.ext["plane"]["current"] = "凡间"
        before = copy.deepcopy(self.doc.model_dump())
        ok, message, _ = xtzb.borrow_decree(self.doc, self.world, self.now, exp_per_minute=25)
        self.assertFalse(ok)
        self.assertIn("需身处【仙界】", message)
        self.assertEqual(self.doc.exp, before["exp"])
        self.assertEqual(self.doc.ext["xueqi"], 33)
        self.assertEqual(self.world["decree"]["borrowed"], [])

    def test_own_seal_is_multiplied_once_and_claim_is_once_per_decree(self):
        self.doc.ext["xtzb"] = {"owned": ["崆峒印"], "current": "崆峒印"}
        ok, _, _ = xtzb.borrow_decree(self.doc, self.world, self.now, exp_per_minute=25)
        self.assertTrue(ok)
        self.assertEqual(self.doc.exp, 11 + 90000)
        self.assertEqual(self.doc.ext["xueqi"], 33 + 31499)  # 90000*0.35 浮点截断，与原版 Math.floor 一致
        ok, message, _ = xtzb.borrow_decree(self.doc, self.world, self.now, exp_per_minute=25)
        self.assertFalse(ok)
        self.assertIn("1 次", message)

    def test_expired_or_adventure_decree_is_not_claimable(self):
        for field, value in (("expires", self.now), ("type", "历练")):
            with self.subTest(field=field):
                world = copy.deepcopy(self.world)
                world["decree"][field] = value
                ok, _, _ = xtzb.borrow_decree(self.doc, world, self.now, exp_per_minute=25)
                self.assertFalse(ok)
                self.assertEqual(world["decree"]["borrowed"], [])

    def test_default_plane_resolution_matches_player_plane_state(self):
        self.assertTrue(xtzb.borrow_decree(
            self.doc, self.world, self.now, exp_per_minute=25)[0])

    def test_malformed_claim_list_is_not_trusted_and_is_normalized_on_success(self):
        self.world["decree"]["borrowed"] = "other-player"
        ok, _, _ = xtzb.borrow_decree(self.doc, self.world, self.now, exp_per_minute=25)
        self.assertTrue(ok)
        self.assertEqual(self.world["decree"]["borrowed"], ["borrower"])


if __name__ == "__main__":
    unittest.main()
