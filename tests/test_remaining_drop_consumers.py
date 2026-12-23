from __future__ import annotations

import unittest

from core import extra_cultivation, flower, furnace, physique, worldline, xiangu_early_route
from core import mijing_route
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

    def randrange(self, stop: int) -> int:
        return 0

    def uniform(self, start: float, end: float) -> float:
        return start + (end - start) * self.random()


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


def _mijing_player(level: int, *, exp: int, xueqi: int,
                   learned: tuple[str, ...] = (), yuanshi: int = 0) -> PlayerDoc:
    doc = PlayerDoc(uid=f"mijing-{level}", exp=exp,
                    ext={"xueqi": xueqi, "gongfa": list(learned),
                         "yuanshi": {"amount": yuanshi}})
    extra_cultivation.select_track(doc, "mijing")
    extra_cultivation.set_level(doc, "mijing", level)
    return doc


def _flower_player(level: int, *, ext: dict | None = None,
                   exp: int = 30_000_000_000, xueqi: int = 30_000_000_000) -> PlayerDoc:
    player_ext = {
        "xueqi": xueqi,
        "flower": {"level": level, "plane": "阳间", "dao": {},
                   "completed": [], "extremes": [], "accum": 0, "risk": 0},
    }
    if ext:
        player_ext.update(ext)
    doc = PlayerDoc(uid=f"flower-{level}", realm_index=40, exp=exp, ext=player_ext)
    extra_cultivation.select_track(doc, "huafen")
    extra_cultivation.set_level(doc, "huafen", level)
    return doc


class RemainingDropConsumerTests(unittest.TestCase):
    def test_flower_sense_does_not_bypass_unique_shengxu_seed_or_jar(self):
        doc = PlayerDoc(uid="flower-sense-unique", exp=1_000_000,
                        ext={"flower": {"level": 12, "plane": "阳间"}})
        extra_cultivation.select_track(doc, "huafen")
        extra_cultivation.set_level(doc, "huafen", 12)

        ok, _message, delta = flower.sense(
            doc, {}, now=1_800_000_000, rng=_FixedRandom(0.0, 0.0))

        self.assertTrue(ok)
        self.assertNotIn(flower.SEED, delta)
        self.assertNotIn(flower.JAR, delta)

    def test_flower_evolution_cost_uses_the_current_era_rate(self):
        base = flower.evo_cost(12, 2)
        mythic = flower.evo_cost(12, 0)
        extinct = flower.evo_cost(12, 4)

        self.assertEqual(mythic, int(base * 0.75))
        self.assertEqual(extinct, int(base * 3.0))

    def test_flower_wudao_consumes_route_resources_and_supports_daily_extend(self):
        now = 1_800_000_000
        doc = PlayerDoc(
            uid="flower-wudao-costs", exp=10_000_000,
            ext={"xueqi": 10_000_000, "potential": 1_000, "shouyuan": 2_000_001,
                 "yuanshen": {"cur": 100_000_000, "max": 100_000_000},
                 "flower": {"level": 9, "dao": {}, "dao_date": flower._date_key(now),
                            "dao_count": flower.WUDAO_DAILY_LIMIT, "extremes": []}})
        extra_cultivation.select_track(doc, "huafen")
        extra_cultivation.set_level(doc, "huafen", 9)

        ok, message, delta = flower.wudao(
            doc, {"大衍悟道丹": 1}, now, _FixedRandom(0.5), era_index=2)

        self.assertTrue(ok)
        self.assertEqual(delta, {"大衍悟道丹": -1})
        self.assertIn("使用大衍悟道丹续道", message)
        self.assertEqual(doc.exp, 10_000_000 - 4_096_000)
        self.assertEqual(doc.ext["xueqi"], 10_000_000 - 4_096_000)
        self.assertEqual(doc.ext["potential"], 100)
        self.assertEqual(doc.ext["shouyuan"], 2_000_001 - 1_800_000)
        self.assertEqual(doc.ext["yuanshen"]["cur"], 100_000_000 - 90_000_000)

    def test_flower_wudao_applies_jar_discount_after_base_cost_floor(self):
        self.assertEqual(flower.wudao_cultivation_cost(1, 0, 0.9), 90_000)
        self.assertEqual(flower.wudao_cultivation_cost(9, 0, 0.9), 2_764_800)

    def test_flower_wudao_accepts_canonical_seed_and_jar_owner_flags(self):
        now = 1_800_000_000
        doc = PlayerDoc(
            uid="flower-wudao-owner-flags", exp=10_000_000,
            ext={"xueqi": 10_000_000, "potential": 1_000, "shouyuan": 2_000_001,
                 "yuanshen": {"cur": 100_000_000, "max": 100_000_000},
                 "flower": {"level": 9, "dao": {}, "dao_date": flower._date_key(now),
                            "dao_count": flower.WUDAO_DAILY_LIMIT, "extremes": []}})
        extra_cultivation.select_track(doc, "huafen")
        extra_cultivation.set_level(doc, "huafen", 9)

        ok, message, delta = flower.wudao(
            doc, {}, now, _FixedRandom(0.5), era_index=2,
            ancestor_seed_owned=True, stone_jar_owned=True)

        self.assertTrue(ok)
        self.assertEqual(delta, {})
        self.assertIn("今日 4/4", message)
        self.assertEqual(doc.exp, 10_000_000 - 3_686_400)
        self.assertEqual(doc.ext["xueqi"], 10_000_000 - 3_686_400)
        self.assertEqual(doc.ext["potential"], 190)
        self.assertEqual(doc.ext["shouyuan"], 2_000_001 - 1_620_000)
        self.assertEqual(doc.ext["yuanshen"]["cur"], 100_000_000 - 81_000_000)

    def test_flower_level_17_success_selects_and_synchronizes_ultimate_branch(self):
        doc = _flower_player(16, ext={
            "flower": {"level": 16, "plane": "阳间", "dao": {"16": 4_800},
                       "completed": [16], "trib_fail": {},
                       "extremes": ["究极根基"], "accum": 0, "risk": 0},
        })

        ok, message, delta = flower.evolve(
            doc, {"神性进化花粉": 1}, "", 1_800_000_000, _FixedRandom(0.0))

        self.assertTrue(ok)
        self.assertIn("究极分支", message)
        self.assertEqual(delta, {"神性进化花粉": -1})
        self.assertEqual(flower.branch_state(doc), ("究极", "究极"))
        self.assertEqual(doc.ext["flower"]["branch"], "究极")
        self.assertEqual(doc.ext["flower"]["former_branch"], "究极")
        self.assertEqual(doc.ext["legacy_source"]["花粉路分支"], "究极")
        self.assertEqual(doc.ext["legacy_source"]["花粉路前身分支"], "究极")

    def test_flower_level_18_success_merges_branch_and_keeps_legacy_former_branch(self):
        doc = _flower_player(17, ext={
            "flower": {"level": 17, "plane": "阳间", "branch": "大宇",
                       "former_branch": "大宇", "dao": {}, "completed": [17],
                       "trib_fail": {}, "extremes": [], "accum": 0, "risk": 0},
            "legacy_source": {"花粉路分支": "大宇", "花粉路前身分支": "大宇"},
        })

        ok, message, delta = flower.evolve(
            doc, {"无暇进化花粉": 1}, "", 1_800_000_000, _FixedRandom(0.0))

        self.assertTrue(ok)
        self.assertIn("宇究分支", message)
        self.assertEqual(delta, {"无暇进化花粉": -1})
        self.assertEqual(flower.branch_state(doc), ("宇究", "大宇"))
        self.assertEqual(doc.ext["flower"]["branch"], "宇究")
        self.assertEqual(doc.ext["flower"]["former_branch"], "大宇")
        self.assertEqual(doc.ext["legacy_source"]["花粉路分支"], "宇究")
        self.assertEqual(doc.ext["legacy_source"]["花粉路前身分支"], "大宇")

    def test_flower_evolution_chance_includes_breathing_proficiency_and_branch_shift(self):
        plain = _flower_player(17, ext={
            "flower": {"level": 17, "plane": "阳间", "dao": {}, "completed": [17],
                       "trib_fail": {}, "extremes": [], "accum": 0, "risk": 0},
        })
        enhanced = _flower_player(17, ext={
            "flower": {"level": 17, "plane": "阳间", "dao": {}, "completed": [17],
                       "trib_fail": {}, "extremes": [], "accum": 0, "risk": 0},
            "legacy_source": {"花粉路分支": "究极"},
            "gongfa": ["盗引呼吸法"],
            "prof": {"盗引呼吸法": 1_000},
        })

        _ok, plain_message, _ = flower.evolve(
            plain, {"无暇进化花粉": 1}, "", 1_800_000_000,
            _FixedRandom(0.9, 0.99))
        _ok, enhanced_message, _ = flower.evolve(
            enhanced, {"无暇进化花粉": 1}, "", 1_800_000_000,
            _FixedRandom(0.9))

        self.assertIn("成功率 76%", plain_message)
        self.assertIn("进化受阻", plain_message)
        self.assertIn("成功率 95%", enhanced_message)
        self.assertIn("生命跃迁", enhanced_message)
        self.assertAlmostEqual(flower._best_breathing_bonus(enhanced, flower.state_of(enhanced)), 0.3)

    def test_flower_wudao_reads_current_and_legacy_branch_for_dao_bonus(self):
        now = 1_800_000_000
        current_branch = _flower_player(19, exp=100_000_000_000,
                                        xueqi=100_000_000_000, ext={
            "potential": 10_000, "shouyuan": 100_000_000,
            "yuanshen": {"cur": 1_000_000_000, "max": 1_000_000_000},
            "flower": {"level": 19, "branch": "究极", "former_branch": "究极",
                       "dao": {}, "extremes": [], "accum": 0, "risk": 0},
        })
        legacy_branch = _flower_player(19, exp=100_000_000_000,
                                       xueqi=100_000_000_000, ext={
            "potential": 10_000, "shouyuan": 100_000_000,
            "yuanshen": {"cur": 1_000_000_000, "max": 1_000_000_000},
            "legacy_source": {"花粉路分支": "究极"},
            "flower": {"level": 19, "dao": {}, "extremes": [],
                       "accum": 0, "risk": 0},
        })

        for doc in (current_branch, legacy_branch):
            ok, _message, _delta = flower.wudao(
                doc, {}, now, _FixedRandom(0.5), era_index=2)
            self.assertTrue(ok)

        self.assertEqual(current_branch.ext["flower"]["dao"]["19"], 368)
        self.assertEqual(legacy_branch.ext["flower"]["dao"]["19"], 368)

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

    def test_xiangu_opening_route_starts_at_ordinary_person_then_requires_blood(self):
        doc = _xiangu_player(1, exp=900_000, xueqi=900_000,
                             learned=("青鳞鹰宝术",))
        ok, _message, delta, updated = xiangu_early_route.breakthrough(
            doc, {"朱厌真血": 1}, now=1, rng=_FixedRandom(0.0))
        self.assertTrue(ok)
        self.assertEqual(delta, {"朱厌真血": -1})
        self.assertEqual(extra_cultivation.level_of(updated, "xiangu"), 2)
        self.assertEqual(extra_cultivation.level_of(doc, "xiangu"), 1)

    def test_xiangu_route_entry_ignores_unselected_main_realm_projection(self):
        doc = PlayerDoc(uid="high-main-xiangu-opening", realm_index=50, exp=900_000,
                        ext={"xueqi": 900_000, "potential": 1_000,
                             "gongfa": ["青鳞鹰宝术"]})
        ok, _message, delta, updated = xiangu_early_route.breakthrough(
            doc, {"朱厌真血": 1}, now=1, rng=_FixedRandom(0.0))

        self.assertTrue(ok)
        self.assertEqual(delta, {"朱厌真血": -1})
        self.assertEqual(extra_cultivation.level_of(updated, "xiangu"), 2)
        self.assertIsNone(extra_cultivation.selected_track(doc))
        self.assertEqual(extra_cultivation.level_of(doc, "xiangu"), 11)  # 原档仅有未选路线投影

    def test_xiangu_extreme_command_cannot_open_the_ordinary_blood_route(self):
        doc = _xiangu_player(1, exp=900_000, xueqi=900_000,
                             learned=("青鳞鹰宝术",))

        ok, message, delta, updated = xiangu_early_route.breakthrough(
            doc, {"朱厌真血": 1}, extreme=True, now=1, rng=_FixedRandom(0.0))

        self.assertFalse(ok)
        self.assertIn("先使用「#冲关」", message)
        self.assertEqual(delta, {})
        self.assertEqual(updated.exp, doc.exp)
        self.assertEqual(updated.ext["xueqi"], doc.ext["xueqi"])
        self.assertEqual(extra_cultivation.level_of(doc, "xiangu"), 1)

    def test_mijing_route_uses_generic_cost_for_regular_step_but_no_inferred_potential(self):
        doc = _mijing_player(2, exp=1_500_000, xueqi=1_500_000)
        ok, _message, delta, updated = mijing_route.breakthrough(doc, {}, now=1)
        self.assertTrue(ok)
        self.assertEqual(delta, {})
        self.assertEqual(updated.exp, 500_000)
        self.assertEqual(updated.ext["xueqi"], 500_000)
        self.assertNotIn("potential", updated.ext)
        self.assertEqual(extra_cultivation.level_of(updated, "mijing"), 3)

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

    def test_mijing_k苦海_only_consumes_its_item_without_generic_energy_debit(self):
        doc = _mijing_player(1, exp=900_000, xueqi=900_000,
                             learned=("道经·轮海卷",))
        ok, _message, delta, updated = mijing_route.breakthrough(
            doc, {"百草液": 10}, now=1)
        self.assertTrue(ok)
        self.assertEqual(delta, {"百草液": -10})
        self.assertEqual(updated.exp, doc.exp)
        self.assertEqual(updated.ext["xueqi"], doc.ext["xueqi"])
        self.assertEqual(extra_cultivation.level_of(updated, "mijing"), 2)

        low = _mijing_player(1, exp=499_999, xueqi=900_000,
                             learned=("道经·轮海卷",))
        ok, message, delta, _updated = mijing_route.breakthrough(
            low, {"百草液": 10}, now=1)
        self.assertTrue(ok)
        self.assertIn("苦海初开", message)
        self.assertEqual(delta, {"百草液": -10})

    def test_mijing命泉_uses_source_exponential_cost_without_scripture_gate(self):
        doc = _mijing_player(2, exp=1_500_000, xueqi=1_500_000)
        ok, _message, delta, updated = mijing_route.breakthrough(doc, {}, now=1)
        self.assertTrue(ok)
        self.assertEqual(delta, {})
        self.assertEqual(updated.exp, 500_000)
        self.assertEqual(updated.ext["xueqi"], 500_000)
        self.assertEqual(extra_cultivation.level_of(updated, "mijing"), 3)

    def test_mijing_dao_palace_direct_branch_consumes_source_but_not_generic_energy(self):
        doc = _mijing_player(5, exp=9_000_000, xueqi=9_000_000,
                             learned=("西皇经·道宫卷",), yuanshi=1_500_000)
        ok, _message, delta, updated = mijing_route.breakthrough(doc, {}, now=1)
        self.assertTrue(ok)
        self.assertEqual(delta, {})
        self.assertEqual(updated.exp, doc.exp)
        self.assertEqual(updated.ext["xueqi"], doc.ext["xueqi"])
        self.assertEqual(updated.ext["yuanshi"]["amount"], 500_000)
        self.assertEqual(extra_cultivation.level_of(updated, "mijing"), 6)

    def test_mijing_dao_palace_uses_source_without_generic_exp_or_blood_debit(self):
        doc = _mijing_player(5, exp=7_999_999, xueqi=9_000_000,
                             learned=("西皇经·道宫卷",), yuanshi=1_500_000)
        ok, message, delta, _updated = mijing_route.breakthrough(doc, {}, now=1)
        self.assertTrue(ok)
        self.assertIn("突破成功", message)
        self.assertEqual(delta, {})

        doc = _mijing_player(5, exp=9_000_000, xueqi=9_000_000,
                             learned=("西皇经·道宫卷",), yuanshi=1_500_000)
        ok, _message, _delta, updated = mijing_route.breakthrough(doc, {}, now=1)
        self.assertTrue(ok)
        self.assertEqual(updated.exp, doc.exp)
        self.assertEqual(updated.ext["xueqi"], doc.ext["xueqi"])
        self.assertEqual(updated.ext["yuanshi"]["amount"], 500_000)
        self.assertEqual(extra_cultivation.level_of(updated, "mijing"), 6)

    def test_mijing_dragon_branch_consumes_nine_marrow_and_not_generic_energy(self):
        doc = _mijing_player(7, exp=33_000_000, xueqi=33_000_000,
                             learned=("太皇经·化龙卷",))
        ok, _message, delta, updated = mijing_route.breakthrough(
            doc, {"龙髓": 9}, now=1)
        self.assertTrue(ok)
        self.assertEqual(delta, {"龙髓": -9})
        self.assertEqual(updated.exp, doc.exp)
        self.assertEqual(updated.ext["xueqi"], doc.ext["xueqi"])
        self.assertEqual(extra_cultivation.level_of(updated, "mijing"), 8)


if __name__ == "__main__":
    unittest.main()
