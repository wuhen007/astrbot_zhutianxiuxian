import random
import unittest

from core.battle import Unit
from core.combat import Fighter, run_1v1
from core.endless import (_fold_effect, ability_choices, endless_procs,
                          meta_effects, meta_puzzle_effects, run_stats)


class EndlessCombatEffectTests(unittest.TestCase):
    def test_proc_effects_remain_independent_from_static_stats(self):
        effect = _fold_effect({
            "dodgeChance": 0.2,
            "damageReduction": 0.3,
            "reflectChance": 0.4,
            "reflectPct": 0.5,
            "extraActionChance": 0.25,
            "executePct": 0.6,
            "summonPct": 0.7,
        })
        self.assertEqual(0, effect["def"])
        self.assertEqual(0, effect["atk"])
        self.assertEqual(0.2, effect["dodgeChance"])
        self.assertEqual(0.3, effect["damageReduction"])
        self.assertEqual(0.4, effect["reflectChance"])
        self.assertEqual(0.5, effect["reflectPct"])
        self.assertEqual(0.25, effect["extraActionChance"])
        self.assertEqual(0.6, effect["executePct"])
        self.assertEqual(0.7, effect["summonPct"])

    def test_run_stats_exposes_all_dynamic_proc_fields_and_tag_bonuses(self):
        content = {
            "abilities": [{
                "id": "fire",
                "tags": ["火焰"],
                "effect": {
                    "comboAttackPct": 0.1,
                    "takeDamageAttackPct": 0.05,
                    "onWinAttackPct": 0.02,
                    "victoryHealPct": 0.03,
                    "fireScalingPct": 0.01,
                    "teamShieldPct": 0.04,
                },
            }],
            "checkpointBoons": [],
            "worlds": [],
        }
        stats = run_stats({"abilities": {"fire": 3}, "boons": []},
                          {"atk": 100, "def": 10, "hp": 100, "bao": 0.05}, content)
        self.assertAlmostEqual(0.3, stats["comboAttackPct"])
        self.assertAlmostEqual(0.15, stats["takeDamageAttackPct"])
        self.assertAlmostEqual(0.06, stats["onWinAttackPct"])
        self.assertAlmostEqual(0.09, stats["victoryHealPct"])
        self.assertAlmostEqual(0.03, stats["fireScalingPct"])
        self.assertAlmostEqual(0.12, stats["teamShieldPct"])
        self.assertEqual(1.17, stats["atk_mult"])

    def test_guaranteed_dodge_prevents_damage(self):
        a = Fighter("attacker", 100, 0, 100, 100)
        b = Fighter("dodger", 1, 0, 100, 100, effects={"dodge_chance": 1.0})
        result = run_1v1(a, b, random.Random(1), max_rounds=1)
        self.assertEqual(100, result.b_hp)
        self.assertEqual(100, result.a_hp)
        self.assertIn("避开", "".join(result.log))

    def test_celestial_multiplier_only_applies_to_matching_tag(self):
        content = {
            "abilities": [
                {"id": "fire", "tags": ["火焰"], "effect": {"attackPct": 0.1}},
                {"id": "ice", "tags": ["寒冰"], "effect": {"attackPct": 0.1}},
            ],
            "checkpointBoons": [],
        }
        stats = run_stats({"abilities": {"fire": 1, "ice": 1}, "boons": []},
                          {"atk": 100, "def": 10, "hp": 100, "bao": 0},
                          content, {"ability": 1.5, "abilityTag": "火焰"})
        self.assertAlmostEqual(1.25, stats["atk_mult"])

    def test_puzzle_effects_and_resonance_require_ghost_eye(self):
        content = {"abilities": [{"id": "neutral_ghost_eye", "tags": ["瞳术"],
                                  "effect": {}}], "checkpointBoons": []}
        no_eye = run_stats({"abilities": {}, "boons": [],
                            "puzzle_effects": {"atk": 0.08}},
                           {"atk": 100, "def": 10, "hp": 100, "bao": 0}, content)
        self.assertEqual(1.0, no_eye["atk_mult"])
        with_eye = run_stats({"abilities": {"neutral_ghost_eye": 1}, "boons": [],
                              "puzzle_effects": {"atk": 0.08},
                              "meta": {"equippedPuzzles": ["ghost_shadow"]}},
                             {"atk": 100, "def": 10, "hp": 100, "bao": 0}, content)
        self.assertAlmostEqual(1.23, with_eye["atk_mult"])

    def test_meta_effects_can_exclude_puzzles(self):
        meta = {"nodes": {}, "equippedPuzzles": ["ghost_cleaver"]}
        self.assertEqual(1.0, meta_effects(meta, include_puzzles=False)["atk"])
        self.assertAlmostEqual(1.08, meta_effects(meta)["atk"])
        self.assertAlmostEqual(0.08, meta_puzzle_effects(meta)["atk"])

    def test_endless_procs_include_boons_celestial_resonance_and_cleaver(self):
        content = {
            "abilities": [
                {"id": "fire", "name": "火", "tags": ["火焰"],
                 "proc": {"everyRounds": 4, "damagePct": 0.5, "label": "火"}},
                {"id": "neutral_ghost_eye", "name": "鬼眼", "tags": ["瞳术"],
                 "proc": {"everyRounds": 3, "damagePct": 0.5, "label": "鬼眼"}},
            ],
            "checkpointBoons": [
                {"id": "boon", "name": "遗珍",
                 "proc": {"everyRounds": 5, "damagePct": 0.6, "label": "遗珍"}},
            ],
        }
        st = {"abilities": {"fire": 2, "neutral_ghost_eye": 1}, "boons": ["boon"],
              "meta": {"ghostDomainLevel": 5, "equippedPuzzles": ["ghost_shadow", "ghost_cleaver"]}}
        procs = endless_procs(st, content, {"ability": 1.4, "abilityTag": "火焰"})
        by_id = {p["abilityId"]: p for p in procs}
        self.assertAlmostEqual(0.7, by_id["fire"]["damagePct"])
        self.assertEqual(2, by_id["fire"]["level"])
        self.assertAlmostEqual(0.6, by_id["boon"]["damagePct"])
        self.assertAlmostEqual(0.675, by_id["neutral_ghost_eye"]["damagePct"])
        self.assertIn("meta_ghost_cleaver", by_id)
        self.assertEqual(4, by_id["meta_ghost_cleaver"]["everyRounds"])

    def test_ability_choices_respect_requires(self):
        content = {
            "abilities": [
                {"id": "shura", "world": "neutral", "rarity": "普通", "maxLevel": 3,
                 "effect": {}},
                {"id": "rakshasa", "world": "neutral", "rarity": "普通", "maxLevel": 3,
                 "requires": {"shura": 2}, "effect": {}},
            ],
            "checkpointBoons": [],
        }
        locked = {"world": "", "tier": 1, "meta": {}, "abilities": {}}
        for seed in range(50):
            self.assertNotIn("rakshasa",
                             ability_choices(locked, content, random.Random(seed)))
        unlocked = {"world": "", "tier": 1, "meta": {}, "abilities": {"shura": 2}}
        self.assertIn("rakshasa", ability_choices(unlocked, content, random.Random(0)))

    def test_ability_choices_honour_choice_weight(self):
        abilities = [{"id": "low", "world": "neutral", "rarity": "普通",
                      "maxLevel": 3, "choiceWeight": 0.001, "effect": {}}]
        abilities += [{"id": f"common{i}", "world": "neutral", "rarity": "普通",
                       "maxLevel": 3, "effect": {}} for i in range(7)]
        content = {"abilities": abilities, "checkpointBoons": []}
        st = {"world": "", "tier": 1, "meta": {}, "abilities": {}}
        hits = sum("low" in ability_choices(st, content, random.Random(seed))
                   for seed in range(100))
        self.assertLess(hits, 5)

    def test_ability_proc_deals_periodic_damage(self):
        a = Fighter("劫影", 100, 0, 10000, 10000,
                    effects={"endless_procs": [{"everyRounds": 2, "damagePct": 0.5,
                                                "level": 1, "label": "雷罚"}]})
        b = Fighter("巨兽", 1, 1, 100000, 100000)
        result = run_1v1(a, b, random.Random(7), max_rounds=8)
        text = "\n".join(result.log)
        self.assertEqual(2, text.count("雷罚追加 50 点伤害"))

    def test_ability_proc_is_absorbed_by_shield(self):
        a = Fighter("劫影", 100, 0, 10000, 10000,
                    effects={"endless_procs": [{"everyRounds": 2, "damagePct": 0.5,
                                                "level": 1, "label": "雷罚"}]})
        b = Fighter("巨兽", 1, 999, 100000, 100000, effects={"shield": 300})
        result = run_1v1(a, b, random.Random(7), max_rounds=4)
        self.assertIn("雷罚追加 50 点伤害（护盾吸收 50）", "\n".join(result.log))

    def test_ability_proc_self_damage_uses_level_reduction_and_recoil(self):
        a = Fighter("劫影", 100, 999, 1000, 1000,
                    effects={"endless_procs": [{
                        "everyRounds": 1, "damagePct": 0.05, "level": 2,
                        "selfDamagePct": 0.05, "minSelfDamagePct": 0.05,
                        "selfDamageReductionPerLevel": 0.0, "label": "血祭"}],
                        "recoil_reduction": 0.2})
        b = Fighter("巨兽", 1, 999, 100000, 100000)
        result = run_1v1(a, b, random.Random(3), max_rounds=4)
        self.assertIn("反噬 40 点生命（当前反噬率 4.0%）", "\n".join(result.log))
        self.assertLessEqual(result.a_hp, 1000 - 80)

    def test_time_rewind_prevents_death_once(self):
        a = Fighter("劫影", 1, 999, 10, 1000,
                    effects={"time_rewind_chance": 1.0, "time_rewind_heal_pct": 0.5})
        b = Fighter("巨兽", 100000, 0, 100000, 100000)
        result = run_1v1(a, b, random.Random(0), max_rounds=2)
        self.assertEqual(500, result.a_hp)
        self.assertIn("春秋蝉", "\n".join(result.log))

    def test_rider_kick_executes_low_hp_enemy(self):
        a = Fighter("劫影", 10, 999, 10000, 10000,
                    effects={"rider_kick_chance": 1.0})
        b = Fighter("巨兽", 1, 999, 200, 1000)
        result = run_1v1(a, b, random.Random(0), max_rounds=1)
        self.assertEqual(0, result.winner)
        self.assertEqual(0, result.b_hp)
        self.assertIn("Decade骑士踢", "\n".join(result.log))

    def test_proc_replay_uses_skill_replay_chance(self):
        a = Fighter("劫影", 100, 0, 10000, 10000,
                    effects={"endless_procs": [{"everyRounds": 1, "damagePct": 0.2,
                                                "level": 1, "label": "雷罚"}],
                             "skill_replay_chance": 1.0})
        b = Fighter("巨兽", 1, 1, 100000, 100000)
        result = run_1v1(a, b, random.Random(0), max_rounds=1)
        self.assertIn("回响沙漏", "\n".join(result.log))


if __name__ == "__main__":
    unittest.main()
