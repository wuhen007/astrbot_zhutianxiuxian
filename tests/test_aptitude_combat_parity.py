from __future__ import annotations

import random
import unittest

from core.combat.engine import Fighter, run_1v1
from core.combat.loadout import build_fighter
from core.player import PlayerDoc


ORIGINAL_APTITUDE_MULT = {
    "无演无尽": 0.30,
    "万古无双": 0.24,
    "绝世天骄": 0.18,
    "旷世奇才": 0.13,
    "天纵之资": 0.09,
    "超凡资质": 0.05,
    "平庸之资": 0.0,
    "先天不足": -0.05,
    "天弃之人": -0.10,
    "生而愚痴": -0.15,
}


def _fighter(aptitude: str, *, owns_treasure: bool = False,
             authority: str = "") -> Fighter:
    ext = {"aptitude": aptitude, "speed": 5_000}
    if owns_treasure:
        ext.update({
            "dt": {"owned": "文明至宝", "owner_id": "player",
                   "authority": authority},
            "equipment": {"至宝": "文明至宝"},
            "dt_authorities": {authority: "完整"} if authority else {},
        })
    doc = PlayerDoc(uid="player", name="道友", ext=ext)
    return build_fighter(doc, "道友", 1_000, 100, 10_000, 0, {})


def _first_hit_damage(attacker: Fighter) -> int:
    defender = Fighter("木桩", 1, 10_000, 100_000, 100_000, speed=1)
    result = run_1v1(attacker, defender, random.Random(42), max_rounds=1)
    line = next(row for row in result.log if "出手" in row)
    return int(line.split("造成 ", 1)[1].split(" 点伤害", 1)[0])


class AptitudeCombatParityTests(unittest.TestCase):
    def test_each_aptitude_applies_its_original_damage_multiplier(self):
        for aptitude, bonus in ORIGINAL_APTITUDE_MULT.items():
            with self.subTest(aptitude=aptitude):
                fighter = _fighter(aptitude)
                self.assertAlmostEqual(
                    fighter.effects.get("dmg_dealt_mult", 1.0), 1.0 + bonus)

    def test_aptitude_bonus_affects_actual_fights_with_or_without_treasure(self):
        ordinary = _fighter("平庸之资")
        ordinary_damage = _first_hit_damage(ordinary)
        top_aptitude_damage = _first_hit_damage(_fighter("无演无尽"))
        lowest_aptitude_damage = _first_hit_damage(_fighter("生而愚痴"))
        treasure_damage = _first_hit_damage(
            _fighter("无演无尽", owns_treasure=True))

        self.assertGreater(top_aptitude_damage, ordinary_damage)
        self.assertLess(lowest_aptitude_damage, ordinary_damage)
        self.assertEqual(treasure_damage, top_aptitude_damage)

    def test_owned_treasure_authority_effects_remain_composed_with_aptitude(self):
        fighter = _fighter("无演无尽", owns_treasure=True, authority="世界")

        self.assertEqual(fighter.tags["dao_treasure_authority"], "世界")
        self.assertEqual(fighter.eff("speed_down_pct"), 0.2)
        self.assertEqual(fighter.speed_boost, 1.3)
        self.assertAlmostEqual(fighter.effects.get("dmg_dealt_mult", 1.0), 1.3)


if __name__ == "__main__":
    unittest.main()
