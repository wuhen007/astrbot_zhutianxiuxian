import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import dungeon, shangcang, xtzb
from core.player import PlayerDoc


class _FixedRng:
    """全胜、必掉三档的确定性 rng。"""

    def random(self):
        return 0.0

    def choice(self, seq):
        return seq[0]


def _doc(uid="xt-uid", **kw):
    return PlayerDoc(uid=uid, name="至宝客", realm_index=1, **kw)


class DungeonMultiplierTests(unittest.TestCase):
    def test_decree_doubles_dungeon_loot_for_anyone_in_plane(self):
        now = 1_000.0
        doc = _doc(ext={"plane": {"current": "下界八域", "known": ["下界八域"]}})
        world = {"decree": {"type": "历练", "plane": "下界八域", "expires": now + 60}}
        self.assertEqual(2.0, xtzb.consume_dungeon_multiplier(doc, world, now))

    def test_decree_of_other_plane_or_type_does_not_apply(self):
        now = 1_000.0
        doc = _doc(ext={"plane": {"current": "下界八域", "known": ["下界八域"]}})
        self.assertEqual(1.0, xtzb.consume_dungeon_multiplier(
            doc, {"decree": {"type": "修炼", "plane": "下界八域", "expires": now + 60}}, now))
        self.assertEqual(1.0, xtzb.consume_dungeon_multiplier(
            doc, {"decree": {"type": "历练", "plane": "遮天位面", "expires": now + 60}}, now))

    def test_pangu_pending_peek_keeps_flag_and_consume_clears_it(self):
        now = 1_000.0
        doc = _doc()
        st = xtzb.state_of(doc)
        st["current"] = "盘古幡"
        st["flags"]["盘古开天待用"] = now + 3600
        xtzb.save(doc, st)

        self.assertEqual(2.0, xtzb.consume_dungeon_multiplier(doc, {}, now, consume=False))
        self.assertIn("盘古开天待用", xtzb.state_of(doc, now)["flags"])
        self.assertEqual(2.0, xtzb.consume_dungeon_multiplier(doc, {}, now))
        self.assertNotIn("盘古开天待用", xtzb.state_of(doc, now)["flags"])

    def test_expedition_items_scale_with_innate_multiplier(self):
        act = {"ends_at": 100, "kind": "历练", "place": "荒原",
               "settlement_id": "multiplier-test",
               "row": {"name": "荒原", "one": [], "two": [],
                       "three": [{"name": "苍穹石", "class": "道具"}]}}
        world = {"decree": {"type": "历练", "plane": "下界八域", "expires": 2_000}}
        plane = {"current": "下界八域", "known": ["下界八域"]}
        settle = lambda: dungeon.settle_original_expedition(
            _doc(ext={"plane": dict(plane), "original_expedition": dict(act)}),
            1_000, _FixedRng(), battle_runner=lambda *_args: {"winner": 0, "hp": 10},
            innate_state=world)

        ok, msg, gains = dungeon.settle_original_expedition(
            _doc(ext={"plane": dict(plane), "original_expedition": dict(act)}),
            1_000, _FixedRng(),
            battle_runner=lambda *_args: {"winner": 0, "hp": 10})[:3]
        self.assertTrue(ok)
        self.assertEqual({"苍穹石": 1}, gains)
        self.assertIn("苍穹石×1", msg)

        ok, msg, gains, _result = settle()
        self.assertTrue(ok)
        self.assertEqual({"苍穹石": 2}, gains)
        self.assertIn("苍穹石×2", msg)

    def test_plane_addiction_rounds_scale_with_innate_multiplier(self):
        rec = {"rounds_total": 1, "rounds_done": 0, "interval": 600,
               "start_at": 10.0, "kind": "历练", "place": "荒原",
               "row": {"name": "荒原", "three": [{"name": "苍穹石", "class": "道具"}]}}
        doc = _doc(ext={"plane": {"current": "下界八域", "known": ["下界八域"]},
                        dungeon.PLANE_ADDICT_KEY: dict(rec)})
        world = {"decree": {"type": "历练", "plane": "下界八域", "expires": 2_000}}
        ok, _msg, gains = dungeon.settle_plane_addiction(
            doc, 700, _FixedRng(), battle_runner=lambda *_args: {"winner": 0, "hp": 10},
            innate_state=world)
        self.assertTrue(ok)
        self.assertEqual({"苍穹石": 2}, gains)

    def test_shangcang_rewards_scale_with_innate_multiplier(self):
        row = {"name": "上苍", "one": [{"name": "仙金", "guaranteed": True}]}
        doc = _doc()
        st = shangcang.state_of(doc)
        ok, _msg, items = shangcang.settle_now(
            doc, st, "上苍", 1, 1_000, _FixedRng(), row, innate_mult=2)
        self.assertTrue(ok)
        self.assertGreaterEqual(items["仙金"], 2)


class ReincarnationProtectionTests(unittest.TestCase):
    def test_equipped_six_path_treasure_blocks_forced_rebirth(self):
        now = 1_000.0
        doc = _doc()
        st = xtzb.state_of(doc)
        st["current"] = "六道轮回盘"
        xtzb.save(doc, st)
        self.assertTrue(xtzb.reincarnation_protected(doc, doc.uid, now))

    def test_protect_reincarnation_registers_target_in_world(self):
        now = 1_000.0
        caster = _doc(uid="caster")
        st = xtzb.state_of(caster)
        st["current"] = "六道轮回盘"
        xtzb.save(caster, st)
        world = xtzb.world_of({})

        ok, _msg, _delta = xtzb.protect_reincarnation(caster, world, "victim", now)
        self.assertTrue(ok)
        self.assertGreater(world["reincarnation_protect"]["victim"], now)
        victim = _doc(uid="victim")
        self.assertTrue(xtzb.reincarnation_protected(victim, "victim", now, world))
        self.assertFalse(xtzb.reincarnation_protected(victim, "victim", now + 25 * 3600, world))


if __name__ == "__main__":
    unittest.main()
