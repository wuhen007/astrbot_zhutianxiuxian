from __future__ import annotations

import random
import unittest
from unittest.mock import patch

from core import battle, boss
from core.player import PlayerDoc
from core.combat.engine import (
    Fighter, _tick_action_effects, _tick_control_immunity, run_1v1, run_team_battle,
)
from core.combat.loadout import build_fighter
from core.combat import skills
from core.combat.skills import SkillSpec


class SequenceRng:
    """Deterministic stand-in for Math.random()/random.Random.random()."""

    def __init__(self, *values: float):
        self.values = iter(values)
        self.calls = 0

    def random(self) -> float:
        self.calls += 1
        return next(self.values)


class OriginalDamageParityTests(unittest.TestCase):
    # Golden semantics are from model/xiuxian.js at original HEAD
    # 04af6a9a7ec11e700a0aedb85a5981e48826035c (2026-11-22).
    def test_harm_uses_fixed_multiplier_and_one_random_roll(self):
        rng = SequenceRng(0.4)

        damage, crit = battle.harm(100, 100, rng, 1.5)

        self.assertEqual((damage, crit), (14, True))
        self.assertEqual(rng.calls, 1)

    def test_harm_clamps_attack_defense_ratio_boundaries_as_original(self):
        cases = (
            (99, 100, 1.0, 0.0, 9),
            (100, 100, 1.0, 0.0, 9),
            (250, 100, 1.0, 0.0, 237),
            (251, 100, 1.0, 0.0, 238),
        )
        for atk, defense, multiplier, roll, expected in cases:
            with self.subTest(atk=atk, defense=defense):
                damage, _ = battle.harm(atk, defense, SequenceRng(roll), multiplier)
                self.assertEqual(damage, expected)

    def test_crit_chance_and_multiplier_are_separate_like_original(self):
        crit_rng = SequenceRng(0.39)
        plain_rng = SequenceRng(0.40)

        self.assertEqual(battle.baojishanghai(0.4, crit_rng, 2.2), 2.2)
        self.assertEqual(battle.baojishanghai(0.4, plain_rng, 2.2), 1.0)
        self.assertEqual((crit_rng.calls, plain_rng.calls), (1, 1))

    def test_attack_rolls_crit_before_harm_randomness_like_original_call_order(self):
        rng = SequenceRng(0.39, 0.5)

        damage, crit = battle.attack_harm(100, 100, rng, 0.4, 2.2)

        self.assertEqual((damage, crit), (19, True))
        self.assertEqual(rng.calls, 2)

    def test_shenpo_zero_segment_matches_original_zero_health_boss(self):
        self.assertEqual(boss.shenpo_specs(0), (0, 0, 0, 0))

    def test_calculate_harm_uses_original_big_integer_branch(self):
        atk = 9_007_199_254_740_992
        defense = 100

        damage = battle.calculate_harm(atk, defense, SequenceRng(0.99))

        self.assertEqual(damage, atk * 850 // 1000 - defense)


class OriginalActionBarParityTests(unittest.TestCase):
    def test_unblockable_attack_does_not_consume_one_shot_dodge_or_rng(self):
        attacker = Fighter(
            "无视闪避者", 10_000, 1, 100_000, 100_000, speed=5000,
            tags={"atk_skills": [{
                "name": "必中神通", "pr": 1, "cnt": -1, "beilv": 1,
                "不可防御": 1,
            }]},
        )
        defender = Fighter(
            "闪避者", 1, 1_000_000, 100_000, 100_000, speed=1,
            effects={"dodge_chance_once": 0.4},
        )
        rng = SequenceRng(0.99, 0.5, 0.0, 0.1)

        run_1v1(attacker, defender, rng, max_rounds=1)

        self.assertEqual(rng.calls, 3)  # 暴击、伤害、攻击技能；没有闪避判定
        self.assertEqual(defender.eff("dodge_chance_once"), 0.4)

    def test_control_immunity_ticks_once_per_run_1v1_action(self):
        actor = Fighter("免控者", 1, 1_000_000, 100_000, 100_000, speed=5000,
                        effects={"control_immunity_turns": 3})
        opponent = Fighter("对手", 1, 1_000_000, 100_000, 100_000, speed=1)

        run_1v1(actor, opponent, random.Random(12), max_rounds=1)

        self.assertEqual(actor.eff("control_immunity_turns"), 2)

    def test_control_immunity_granted_on_action_keeps_full_duration(self):
        def grant_immunity(actor, _opponent, _ctx):
            actor.effects["control_immunity_turns"] = 3

        actor = Fighter("新获免控者", 1, 1_000_000, 100_000, 100_000, speed=5000,
                        skills=("grant_immunity",))
        opponent = Fighter("对手", 1, 1_000_000, 100_000, 100_000, speed=1)
        spec = SkillSpec("grant_immunity", "获得免控", on_turn=grant_immunity)

        with patch("core.combat.engine.skills.get", return_value=spec):
            run_1v1(actor, opponent, random.Random(13), max_rounds=1)

        self.assertEqual(actor.eff("control_immunity_turns"), 3)

    def test_fresh_control_immunity_keeps_its_duration_and_clears_stun(self):
        unit = Fighter("复生者", 10, 1, 100, 100, effects={
            "control_immunity_turns": 3,
            "control_immunity_fresh": True,
            "stun_turns": 4,
        })

        _tick_control_immunity(unit)

        self.assertEqual(unit.eff("control_immunity_turns"), 3)
        self.assertEqual(unit.eff("stun_turns"), 0)
        self.assertNotIn("control_immunity_fresh", unit.effects)

    def test_dao_domain_duration_ticks_once_per_action(self):
        unit = Fighter("持宝者", 10, 1, 100, 100, effects={
            "dao_treasure_domain_turns": 2,
            "dao_treasure_domain_reduction": 0.3,
        })
        hp = [100]
        log = []

        _tick_action_effects(unit, hp, 0, log)

        self.assertEqual(unit.eff("dao_treasure_domain_turns"), 1)
        self.assertEqual(unit.eff("dao_treasure_domain_reduction"), 0.3)
        self.assertFalse(any("大道界归隐" in line for line in log))

        _tick_action_effects(unit, hp, 0, log)
        self.assertEqual(unit.eff("dao_treasure_domain_turns"), 0)
        self.assertEqual(unit.eff("dao_treasure_domain_reduction"), 0)
        self.assertEqual(sum("大道界归隐" in line for line in log), 1)

    def test_team_battle_applies_original_revive_transition_and_immediate_action(self):
        player = Fighter("挑战者", 10_000, 100, 10_000, 10_000, speed=5_000)
        boss = Fighter(
            "彼岸魔主", 10, 1, 100, 100, speed=1,
            effects={
                "revive": {
                    "name": "逆命劫生经", "ratio": 1.0, "pr": 1.0, "times": 1,
                    "original_transition": True, "attack_bonus": 0.25,
                    "defense_bonus": 0.25, "hp_bonus": 0.25,
                    "clear_control": True, "control_immunity_turns": 3,
                    "immediate_action": True,
                },
                "stun_turns": 4, "speed_down_pct": 0.9,
            },
        )

        result = run_team_battle([player], [boss], random.Random(5))

        self.assertEqual((boss.atk, boss.defense, boss.hp_max), (12, 1, 125))
        self.assertEqual(boss.eff("stun_turns"), 0)
        self.assertEqual(boss.eff("speed_down_pct"), 0)
        self.assertFalse(boss.eff("immediate_action"))
        self.assertEqual(boss.eff("control_immunity_turns"), 2)
        revive_at = next(i for i, line in enumerate(result.log) if "逆命劫生经" in line)
        boss_action_at = next(
            i for i, line in enumerate(result.log)
            if "彼岸魔主抢占先机" in line and i > revive_at
        )
        self.assertEqual(boss_action_at, revive_at + 1)

    def test_faster_side_can_take_repeated_actions_before_slower_side_is_ready(self):
        fast = Fighter("快者", 1000, 1_000_000, 100_000, 100_000, speed=5000)
        slow = Fighter("慢者", 1000, 1_000_000, 100_000, 100_000, speed=100)

        result = run_1v1(fast, slow, random.Random(4), max_rounds=3)

        attackers = [line for line in result.log if "出手" in line]
        self.assertEqual(["快者" in line for line in attackers], [True, True, True])

    def test_equal_ready_speed_tie_uses_original_a_side_priority(self):
        a = Fighter("甲", 1000, 1_000_000, 100_000, 100_000, speed=5000)
        b = Fighter("乙", 1000, 1_000_000, 100_000, 100_000, speed=5000)

        result = run_1v1(a, b, random.Random(5), max_rounds=2)

        attackers = [line for line in result.log if "出手" in line]
        self.assertEqual(["甲" in line for line in attackers], [True, True])

    def test_general_duel_uses_85_percent_attack_before_original_harm(self):
        a = Fighter("甲", 1000, 100, 100_000, 100_000, speed=5000)
        b = Fighter("乙", 1, 10_000, 100_000, 100_000, speed=100)

        result = run_1v1(a, b, SequenceRng(0.99, 0.5), max_rounds=1)

        self.assertEqual(result.b_hp, 99_915)

    def test_speed_includes_legacy_dimensions_evergreen_and_innate_treasure(self):
        doc = PlayerDoc(uid="speed-parity", ext={
            "speed": 200,
            "legacy_source": {
                "mijinglevel_id": 2,
                "xiangulevel_id": 3,
                "huafenlevel_id": 4,
            },
            "suiyun": {"awake": True, "stage": 3},
            "xtzb": {"current": "逐日仙辇"},
        })

        self.assertEqual(battle.speed_of(doc), 880)

    def test_player_loadout_passes_original_speed_into_action_bar_engine(self):
        doc = PlayerDoc(uid="fighter-speed", ext={
            "speed": 200,
            "legacy_source": {
                "mijinglevel_id": 2,
                "xiangulevel_id": 3,
                "huafenlevel_id": 4,
            },
        })

        fighter = build_fighter(doc, "道友", 1000, 500, 10_000, 0.2, lambda _name: None)

        self.assertEqual(fighter.speed, 600)
        self.assertEqual(fighter.crit_damage, 1.7)

    def test_initial_ready_bar_acts_before_normal_speed_accumulation(self):
        a = Fighter("甲", 1000, 10_000, 100_000, 100_000, speed=1, action_bar=5000)
        b = Fighter("乙", 1000, 10_000, 100_000, 100_000, speed=100)

        result = run_1v1(a, b, random.Random(7), max_rounds=1)

        self.assertTrue("甲" in next(line for line in result.log if "出手" in line))

    def test_original_inner_action_bar_advance_guard_stops_very_slow_units(self):
        a = Fighter("甲", 1000, 10_000, 100_000, 100_000, speed=1)
        b = Fighter("乙", 1000, 10_000, 100_000, 100_000, speed=1)

        result = run_1v1(a, b, random.Random(8))

        self.assertEqual((result.winner, result.a_hp, result.b_hp), (None, 100_000, 100_000))
        self.assertTrue(any("强制结束" in line for line in result.log))

    def test_100_action_timeout_adjudicates_by_remaining_health_ratio(self):
        a = Fighter("甲", 100, 1000, 1000, 1000, speed=5000)
        b = Fighter("乙", 100, 1000, 2000, 2000, speed=5000)
        a.effects["damage_reduction"] = 0.75

        result = run_1v1(a, b, random.Random(6), max_rounds=100)

        self.assertEqual(result.winner, 0)
        self.assertGreater(result.a_hp, 0)
        self.assertGreater(result.b_hp, result.a_hp)
        self.assertTrue(result.timed_out)
        self.assertTrue(any("行动迭代上限" in line and "剩余气血比例裁决" in line
                            for line in result.log))

    def test_100_action_timeout_ratio_tie_preserves_both_remaining_health(self):
        a = Fighter("甲", 1, 1_000_000, 100, 100, speed=5000)
        b = Fighter("乙", 1, 1_000_000, 200, 200, speed=5000)

        result = run_1v1(a, b, random.Random(6), max_rounds=100)

        self.assertEqual((result.winner, result.a_hp, result.b_hp), (None, 100, 200))
        self.assertTrue(result.timed_out)
        self.assertTrue(any("平局收场" in line for line in result.log))

    def test_timeout_ratio_uses_hp_at_entry_even_if_a_skill_heals_during_battle(self):
        def heal_once(actor, _foe, context):
            if actor.tags.get("test_healed"):
                return
            actor.tags["test_healed"] = True
            index = context["side"]
            context["hp"][index] = min(actor.hp_max, context["hp"][index] + 100)
            actor.hp = context["hp"][index]

        heal_skill = SkillSpec("test_timeout_heal", "测试疗伤", on_turn=heal_once)
        a = Fighter("甲", 1, 1_000_000, 100, 200, speed=5000,
                    skills=("test_timeout_heal",))
        b = Fighter("乙", 1, 1_000_000, 100, 100, speed=5000)

        with patch.object(skills, "get",
                          side_effect=lambda skill_id: heal_skill
                          if skill_id == "test_timeout_heal" else None):
            result = run_1v1(a, b, random.Random(6), max_rounds=100)

        self.assertEqual(result.winner, 0)
        self.assertEqual((result.a_hp, result.b_hp), (200, 100))

    def test_100_action_timeout_preserve_hp_policy_bypasses_ratio_adjudication(self):
        a = Fighter("甲", 100, 1000, 1000, 1000, speed=5000)
        b = Fighter("乙", 100, 1000, 2000, 2000, speed=5000)
        a.effects["damage_reduction"] = 0.75

        result = run_1v1(
            a, b, random.Random(6), max_rounds=100, preserve_hp_on_timeout=True
        )

        self.assertIsNone(result.winner)
        self.assertGreater(result.a_hp, 0)
        self.assertGreater(result.b_hp, 0)
        self.assertTrue(result.timed_out)
        self.assertTrue(any("双方保留当前气血" in line for line in result.log))


if __name__ == "__main__":
    unittest.main()
