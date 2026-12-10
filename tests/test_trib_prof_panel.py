import unittest

from core import trib
from core.player import PlayerDoc


class ProfPanelParityTests(unittest.TestCase):
    def test_panel_reports_move_progress_douzi_mimic_and_vitality_lines(self):
        doc = PlayerDoc(uid="prof-panel", ext={
            "gongfa": ["斗字秘", "者字秘", "不灭经"],
            "prof": {"斗字秘": 100, "者字秘": 1000, "不灭经": 250},
        })
        tables = {"atk": [{
            "name": "斗字秘", "class": "功法", "beilv": 2,
            "招式": [
                {"name": "一式", "最低熟练度": 0, "beilv": 1.2},
                {"name": "二式", "最低熟练度": 100, "beilv": 1.5},
                {"name": "三式", "最低熟练度": 250, "beilv": 2.0},
            ],
        }]}
        text = trib.prof_text(doc, tables)
        self.assertIn("伤害 ×2.00", text)
        self.assertIn("已参悟 2/3 式｜下一式需 250 熟练度", text)
        # 原版 getDouziMimicChance：2% + 8% × 100/1000 = 2.80%
        self.assertIn("天骄演法：2.80%", text)
        self.assertIn("概率恢复 35% 最大生命｜每局可复生 2 次（第二次 55% 生命）", text)
        self.assertIn("行动前：概率恢复 20% 最大生命", text)

    def test_douzi_and_vitality_helpers_follow_source_curves(self):
        self.assertAlmostEqual(trib.douzi_mimic_chance(0), 0.02)
        self.assertAlmostEqual(trib.douzi_mimic_chance(1000), 0.10)
        self.assertAlmostEqual(trib.vitality_recovery_rate("者字秘", 0), 0.10)
        self.assertAlmostEqual(trib.vitality_recovery_rate("者字秘", 1000), 0.35)
        self.assertAlmostEqual(trib.vitality_recovery_rate("不灭经", 750), 0.40)
        self.assertEqual(trib.vitality_recovery_rate("斗字秘", 1000), 0.0)


if __name__ == "__main__":
    unittest.main()
