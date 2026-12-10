import unittest

from core import equipment
from core.player import PlayerDoc

LEVELS = [{"level_id": 0, "基础攻击": 100, "基础防御": 200,
           "基础血量": 300, "基础暴击": 0.10}]


class MinggeCritAggregateTests(unittest.TestCase):
    def test_source_formula_adds_mingge_crit_before_final_stats(self):
        # 原版 xiuxian.js：暴击率 = 练气 + 炼体 + 命格效果.暴击加成
        doc = PlayerDoc(uid="mg-crit", ext={
            "mingge": {"name": "测试命格", "effects": {"暴击加成": 0.05}}})
        stats = equipment.aggregate(doc, LEVELS, lambda _name: None)
        self.assertAlmostEqual(stats.bao, 0.15)
        self.assertAlmostEqual(stats.crit_damage, 1.65)

    def test_without_mingge_only_source_base_crit_remains(self):
        doc = PlayerDoc(uid="no-mg-crit", ext={})
        stats = equipment.aggregate(doc, LEVELS, lambda _name: None)
        self.assertAlmostEqual(stats.bao, 0.10)
        self.assertAlmostEqual(stats.crit_damage, 1.60)


if __name__ == "__main__":
    unittest.main()
