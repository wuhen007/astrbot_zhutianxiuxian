"""Tianjiao dungeon hostility parity cases; intentionally unrun draft."""

import unittest

from core import tianjiao
from core.player import PlayerDoc


class SequenceRng:
    def __init__(self, *values):
        self.values = list(values)
        self.calls = 0

    def random(self):
        self.calls += 1
        return self.values.pop(0) if self.values else 0.0


def player(**ext):
    return PlayerDoc(uid="dungeon-hostility", name="历练者", ext=ext)


class TianjiaoDungeonAmbushDraftTests(unittest.TestCase):
    def test_only_hostile_available_living_tianjiao_are_candidates(self):
        now = 10_000.0
        world_year = 100.0
        names = ["低仇", "轮回", "救走", "死者", "期限", "养伤", "可用"]
        # The player's combat cooldown is unrelated to this original dungeon event.
        doc = player(tianjiao_cd=now, tianjiao_hatred={name: 201 for name in names})
        world = {"bosses": {
            "低仇": {"hp_pct": 1.0},
            "轮回": {"hp_pct": 1.0, "alive_until": now + 1},
            "救走": {"hp_pct": 1.0, "escaped_until": now + 1},
            "死者": {"hp_pct": 0.0},
            "期限": {"hp_pct": 1.0, "unavailableUntil": now + 1},
            "养伤": {"hp_pct": 1.0, "isHealing": True,
                     "养伤": {"untilWorldYear": world_year + 1}},
            "可用": {"hp_pct": 1.0, "isHealing": True,
                     "养伤": {"untilWorldYear": world_year}},
        }}
        doc.ext["tianjiao_hatred"]["低仇"] = 60

        rng = SequenceRng(0.0, 0.0)
        selected = tianjiao.select_dungeon_ambush(
            doc, [{"name": name} for name in names], world, now, world_year, rng)

        self.assertEqual(selected["name"], "可用")
        self.assertEqual(rng.calls, 2)

    def test_hatred_weight_selects_before_selected_level_probability(self):
        doc = player(tianjiao_hatred={"仇恨者": 61, "不死不休者": 201})
        world = {"bosses": {"仇恨者": {"hp_pct": 1}, "不死不休者": {"hp_pct": 1}}}

        # 0.2 * (61 + 201) lands on 仇恨者; its 18% roll fails at the exact boundary.
        rng = SequenceRng(0.2, 0.18)
        self.assertIsNone(tianjiao.select_dungeon_ambush(
            doc, [{"name": "仇恨者"}, {"name": "不死不休者"}],
            world, 1_000.0, 0.0, rng))
        self.assertEqual(rng.calls, 2)

        # The first draw chooses 不死不休者; only that candidate's 40% event chance applies.
        rng = SequenceRng(0.5, 0.399999)
        selected = tianjiao.select_dungeon_ambush(
            doc, [{"name": "仇恨者"}, {"name": "不死不休者"}],
            world, 1_000.0, 0.0, rng)
        self.assertEqual(selected["name"], "不死不休者")
        self.assertEqual(selected["chance"], 0.40)
        self.assertNotIn("plunder_basis_points", selected)
        self.assertEqual(rng.calls, 2)

    def test_sneak_attack_uses_25_to_55_percent_of_max_hp_and_leaves_one_hp(self):
        low = player(hp=100)
        result = tianjiao.apply_dungeon_sneak_attack(low, 100, SequenceRng(0.0))
        self.assertEqual((result["damage"], result["remaining_hp"], low.ext["hp"]),
                         (25, 75, 75))

        high = player(hp=100)
        result = tianjiao.apply_dungeon_sneak_attack(high, 100, SequenceRng(1.0))
        self.assertEqual((result["damage"], result["remaining_hp"], high.ext["hp"]),
                         (55, 45, 45))

        wounded = player(hp=1)
        result = tianjiao.apply_dungeon_sneak_attack(wounded, 100, SequenceRng(1.0))
        self.assertEqual(result["remaining_hp"], 1)
        self.assertEqual(wounded.ext["hp"], 1)


if __name__ == "__main__":
    unittest.main()
