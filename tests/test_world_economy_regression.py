"""Real harvest and pet settlement regressions; run directly with bundled Python."""
import copy
from pathlib import Path
import random
import sys
import unittest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import suiyun, xiaoshijie as x

NOW = 1800000000


def world(count=1, level=1, debt=0, food=0):
    return dict(name='test', level=1, avatar=True,
                last_harvest=NOW - 24 * 3600 / x.WORLD_LEVELS[1]['ratio'],
                fields=[], env=[], temple={}, workshops={'矿脉': level},
                pets=[dict(name=f'pet{i}', type='战斗', quality='仙胎', traits=[],
                           energy=100, max_energy=100, workshop='矿脉', guard=False, cycle=0)
                      for i in range(count)],
                supplies={'欠餐': debt, '仙宠口粮': food})


class WorldEconomyRegression(unittest.TestCase):
    def test_workshop_text_returns_panel_with_max_level(self):
        text = x.workshop_text({'name': 'test', 'workshops': {'灵田': x.WORKSHOP_MAX}})
        self.assertIsInstance(text, str)
        self.assertIn(f"灵田 {x.WORKSHOP_MAX}/{x.WORKSHOP_MAX}", text)
        self.assertIn('「test·工坊」', text)

    def test_current_harvest_consumed_before_old_inventory(self):
        w = world()
        inv = {'仙馐果': 4}
        original = copy.deepcopy(w)
        ok, _, nw, out, extras = x.harvest_full(w, NOW, inv, random.Random(0))
        self.assertTrue(ok)
        self.assertEqual(nw['supplies']['欠餐'], 0)
        self.assertEqual(out['仙馐果'], 1199)
        self.assertEqual(extras.get('meals_used', {}), {})
        self.assertEqual(inv, {'仙馐果': 4})
        self.assertEqual(w, original)

    def test_old_inventory_elixir_is_returned_as_debit(self):
        w, _, _, used = x.settle_pets(world(), 24, {'混沌元液': 1}, random.Random(0))
        self.assertEqual(w['supplies']['欠餐'], 0)
        self.assertEqual(used, {'混沌元液': 1})

    def test_multiple_pets_consume_only_available_old_food(self):
        w, _, _, used = x.settle_pets(world(count=2), 24, {'混沌元液': 1}, random.Random(0))
        self.assertEqual(used, {'混沌元液': 1})
        self.assertEqual(w['supplies']['欠餐'], 1)

    def test_multiple_pets_current_harvest_is_debited_once_each(self):
        ok, _, nw, out, extras = x.harvest_full(world(count=2), NOW, {}, random.Random(0), moon_palace=True)
        self.assertTrue(ok)
        self.assertEqual(nw['supplies']['欠餐'], 0)
        self.assertEqual(out['仙馐果'], 1198)
        self.assertEqual(extras.get('meals_used', {}), {})

    def test_debt_recovers_from_current_harvest_after_supplies(self):
        ok, _, nw, out, extras = x.harvest_full(world(debt=2, food=1), NOW, {}, random.Random(0))
        self.assertTrue(ok)
        self.assertEqual(nw['supplies']['欠餐'], 0)
        self.assertEqual(nw['supplies']['仙宠口粮'], 0)
        self.assertEqual(out['仙馐果'], 1198)
        self.assertGreater(out['__stones__'], 0)
        self.assertEqual(extras.get('meals_used', {}), {})

    def test_missing_food_and_old_inventory_debit_remain_consistent(self):
        w, extra, _, used = x.settle_pets(world(debt=2, food=1), 24, {'仙馐果': 1}, random.Random(0))
        self.assertEqual(w['supplies']['欠餐'], 1)
        self.assertEqual(used, {'仙馐果': 1})
        recovered, extra, _, used = x.settle_pets(world(debt=2, food=3), 24, {}, random.Random(0))
        self.assertEqual(recovered['supplies']['欠餐'], 0)
        self.assertEqual(extra['__stones__'], 700000)

    def test_shared_current_and_old_food_budget_never_duplicates(self):
        harvested = {'仙馐果': 1, '混沌元液': 1}
        old = {'仙馐果': 1}
        nw, _, logs, used = x.settle_pets(
            world(count=4), 24, old, random.Random(0), harvested=harvested)
        self.assertEqual(harvested, {'仙馐果': 0, '混沌元液': 0})
        self.assertEqual(used, {'仙馐果': 1})
        self.assertEqual(old, {'仙馐果': 1})
        self.assertEqual(nw['supplies']['欠餐'], 1)
        self.assertIn('仙馐果×2', logs[0])
        self.assertIn('混沌元液×1', logs[0])

    def test_original_sixth_workshop_level_multiplier(self):
        yields = []
        for level in (1, 2, 3, 4, 5, 6):
            _, extra, _, _ = x.settle_pets(world(level=level), 1, {}, random.Random(0))
            yields.append(extra['__stones__'])
        self.assertEqual(yields, [50000, 60000, 70000, 85000, 100000, 125000])

    def test_over_capacity_pets_are_preserved_and_not_settled(self):
        w = world(count=2)
        w['pets'][1]['name'] = 'overflow'
        w['pets'][1]['energy'] = 37
        before = copy.deepcopy(w['pets'][1])
        _, extra, _, _ = x.settle_pets(w, 1, {}, random.Random(0), habitat_limit=1)
        self.assertEqual(extra['__stones__'], 50000)
        self.assertEqual(w['pets'][1], before)

    def test_month_palace_capacity_is_at_least_24_without_stacking(self):
        w = {'level': 1}
        self.assertEqual(x.habitat_capacity(w, shanhe_bonus=True, moon_palace=True), 24)
        self.assertEqual(x.habitat_capacity(w, shanhe_bonus=False, moon_palace=True), 24)

    def test_month_palace_requires_equipped_fully_unsealed_suiyun_branch(self):
        doc = SimpleNamespace(ext={
            'equipment': {'至宝': '无上天阙枝'},
            'suiyun': {'awake': True, 'stage': 5,
                       'seals': {name: 1 for name, *_ in suiyun.SEALS}},
        })
        self.assertTrue(suiyun.has_moon_palace_authority(doc))
        doc.ext['equipment']['至宝'] = '其他至宝'
        self.assertFalse(suiyun.has_moon_palace_authority(doc))

    def test_godrealm_uses_explicit_flow_without_level_six_table_access(self):
        w = {'name': '道界', 'level': 6, '大道界': True, 'avatar': True,
             'last_harvest': NOW - 3600,
             'attributes': {'灵气浓度': 100000, '时间流速': '1:12'},
             'fields': [], 'pets': [], 'workshops': {}, 'env': [], 'temple': {}}
        self.assertEqual(x.ratio_of(w), 12)
        ok, _, harvested, out, _ = x.harvest_full(w, NOW, {}, random.Random(0))
        self.assertTrue(ok)
        self.assertEqual(out['__stones__'], 1_200_000)
        self.assertEqual(harvested['attributes']['灵气浓度'], 100000)

    def test_godrealm_does_not_invent_crop_capacity_or_reuse_level_five(self):
        w = {'name': '道界', 'level': 6, '大道界': True,
             'attributes': {'灵气浓度': 100000, '时间流速': '1:12'},
             'fields': [], 'pets': []}
        original = copy.deepcopy(w)
        ok, message, unchanged = x.plant(w, '麒麟神药种子')
        self.assertFalse(ok)
        self.assertEqual(message, '大道界暂不支持新增栽种；已有作物仍可收获。')
        self.assertEqual(unchanged, original)
        panel = x.view(w, 0, now=NOW)
        self.assertIn('药田 0/未定义', panel)
        self.assertNotIn(f"药田 0/{x.WORLD_LEVELS[5]['fields']}", panel)
        self.assertEqual(panel.count('大道界暂不支持新增栽种；已有作物仍可收获。'), 1)
        self.assertEqual(w, original)

    def test_existing_upgrade_design_is_preserved(self):
        w = world()
        w['supplies'].update({'界源矿石': 72, '工坊构件': 72})
        ok, _, nw, cost = x.upgrade_workshop(w, '矿脉', 16000000, 2)
        self.assertTrue(ok)
        self.assertEqual(cost, 16000000)
        self.assertEqual(nw['supplies']['界源矿石'], 72)
        self.assertEqual(nw['supplies']['工坊构件'], 72)
        self.assertFalse(x.upgrade_workshop(world(level=6), '矿脉', 10**12, 100)[0])


if __name__ == '__main__':
    unittest.main(verbosity=2)
