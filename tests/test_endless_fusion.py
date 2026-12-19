import ast
import unittest
from pathlib import Path

from core import endless_shop as shop
from core.equipment import aggregate
from core.player import PlayerDoc
from source_analysis import main_ast

HERE = Path(__file__).resolve().parent
MAIN = HERE.parent / "main.py"


def _fixed(name="灭仙剑", slot="武器"):
    return {"id": 100054 if name == "大罗剑胎" else 1, "name": name,
            "class": "装备", "type": slot,
            "atk": 90000000, "def": 80000000, "HP": 70000000, "bao": 0.1}


def _percent(name="一柄", slot="武器"):
    return {"name": name, "class": "装备", "type": slot,
            "atk": 0.92, "def": 0.21, "HP": 0.45, "bao": 0.05}


def _items(*cards):
    return {card["name"]: card for card in cards}


class EndlessFusionTests(unittest.TestCase):
    def test_plan_merge_records_percentage_and_consumes_item_and_furnace(self):
        doc = PlayerDoc(uid="u1", ext={"equipment": {"武器": "灭仙剑"}})
        items = _items(_fixed(), _percent(),
                       {"name": shop.FUSION_ITEM, "class": "道具"})
        before = dict(doc.ext)
        ok, msg, record, consumed = shop.plan_merge(
            doc, {_percent()["name"]: 2, shop.FUSION_ITEM: 3},
            "武器", _percent()["name"], items.get)
        self.assertTrue(ok, msg)
        self.assertEqual({"atk": 0.92, "def": 0.21, "HP": 0.45}, record["百分比"])
        self.assertEqual("一柄", record["来源"])
        self.assertEqual(0.05, record["暴击"])
        self.assertEqual({"一柄": 1, shop.FUSION_ITEM: 1}, consumed)
        self.assertEqual(before, doc.ext)  # 校验阶段不得落档

    def test_plan_merge_rejects_invalid_targets_sources_and_materials(self):
        target = _fixed()
        pct = _percent()
        inv = {"一柄": 1, shop.FUSION_ITEM: 1}

        def run(doc, inventory=inv, slot="武器", source="一柄", items=None):
            return shop.plan_merge(doc, inventory, slot, source,
                                   (items or _items(target, pct,
                                                    {"name": shop.FUSION_ITEM})).get)

        doc = PlayerDoc(uid="u2", ext={"equipment": {"武器": "凡剑"}})
        ok, msg, _, _ = run(doc, items=_items(_fixed(name="凡剑"), pct,
                                             {"name": shop.FUSION_ITEM}))
        self.assertFalse(ok)
        self.assertIn("不是可熔铸的套装部件", msg)

        doc = PlayerDoc(uid="u3", ext={})
        ok, msg, _, _ = run(doc)
        self.assertFalse(ok)

        doc = PlayerDoc(uid="u4", ext={"equipment": {"武器": "灭仙剑"},
                                       "equipment_fusions": {"灭仙剑": {"百分比": {}}}})
        ok, msg, _, _ = run(doc)
        self.assertFalse(ok)
        self.assertIn("已经完成万象归一", msg)

        weak = {"name": "灭仙剑", "class": "装备", "type": "武器",
                "atk": 0.5, "def": 0.2, "HP": 0.1}
        ok, msg, _, _ = run(PlayerDoc(uid="u5", ext={"equipment": {"武器": "灭仙剑"}}),
                            items=_items(weak, pct, {"name": shop.FUSION_ITEM}))
        self.assertFalse(ok)
        self.assertIn("数值装备", msg)

        fixed_source = _percent("巨剑")
        fixed_source.update({"atk": 900, "def": 0, "HP": 0})
        ok, msg, _, _ = run(PlayerDoc(uid="u6", ext={"equipment": {"武器": "灭仙剑"}}),
                            inventory={"巨剑": 1, shop.FUSION_ITEM: 1}, source="巨剑",
                            items=_items(target, fixed_source, {"name": shop.FUSION_ITEM}))
        self.assertFalse(ok)
        self.assertIn("百分比", msg)

        wrong_slot = _percent("护腕", "护具")
        ok, msg, _, _ = run(PlayerDoc(uid="u7", ext={"equipment": {"武器": "灭仙剑"}}),
                            inventory={"护腕": 1, shop.FUSION_ITEM: 1}, source="护腕",
                            items=_items(target, wrong_slot, {"name": shop.FUSION_ITEM}))
        self.assertFalse(ok)

        ok, msg, _, _ = run(PlayerDoc(uid="u8", ext={"equipment": {"武器": "灭仙剑"}}),
                            inventory={"一柄": 1})
        self.assertFalse(ok)
        self.assertIn("缺少", msg)

    def test_daluo_sword_embryo_requires_canonical_instance(self):
        doc = PlayerDoc(uid="u9", ext={"equipment": {"武器": "大罗剑胎"}})
        fake = _fixed("大罗剑胎")
        fake["id"] = 1
        fake.pop("至尊体全属性倍率", None)
        ok, msg, _, _ = shop.plan_merge(
            doc, {"一柄": 1, shop.FUSION_ITEM: 1}, "武器", "一柄",
            _items(fake, _percent(), {"name": shop.FUSION_ITEM}).get)
        self.assertFalse(ok)
        self.assertIn("大罗剑胎", msg)

        canonical = _fixed("大罗剑胎")
        canonical.pop("至尊体全属性倍率", None)
        ok, msg, record, _ = shop.plan_merge(
            doc, {"一柄": 1, shop.FUSION_ITEM: 1}, "武器", "一柄",
            _items(canonical, _percent(), {"name": shop.FUSION_ITEM}).get)
        self.assertTrue(ok, msg)
        self.assertEqual("大罗剑胎", record["目标"])

    def test_fusion_card_injects_merged_stats_and_critical(self):
        doc = PlayerDoc(uid="u10", ext={})
        base = _fixed()
        self.assertIs(base, shop.fusion_card(doc, "灭仙剑", base))
        shop.commit_record(doc, {"目标": "灭仙剑", "槽位": "武器", "来源": "一柄",
                                 "百分比": {"atk": 0.92, "def": 0.21, "HP": 0.45},
                                 "暴击": 0.05})
        card = shop.fusion_card(doc, "灭仙剑", base)
        self.assertEqual({"百分比": {"atk": 0.92, "def": 0.21, "HP": 0.45}},
                         card["归一属性"])
        self.assertEqual("一柄", card["归一来源"])
        self.assertAlmostEqual(0.15, card["bao"])
        self.assertEqual(base["atk"], card["atk"])

    def test_aggregate_applies_fusion_percentages_on_top_of_fixed_stats(self):
        doc = PlayerDoc(uid="u11", ext={"equipment": {"武器": "灭仙剑"}})
        shop.commit_record(doc, {"目标": "灭仙剑", "槽位": "武器", "来源": "一柄",
                                 "百分比": {"atk": 0.5, "def": 0.2, "HP": 0.1},
                                 "暴击": 0.05})
        items = _items(_fixed(), _percent())
        stats = aggregate(
            doc, [{"基础攻击": 100, "基础防御": 100, "基础血量": 1000,
                   "基础暴击": 0}],
            lambda n: shop.fusion_card(doc, n, items.get(n)))
        # 固定数值走 flat 池，归一百分比乘基础三维：100×1.5+9000 万
        self.assertEqual(90000150, stats.atk)
        self.assertEqual(80000120, stats.defense)
        self.assertEqual(70001100, stats.hp)
        self.assertAlmostEqual(0.15, stats.bao)

    def test_fusion_text_reports_rates_against_original_wording(self):
        text = shop.fusion_text({"目标": "灭仙剑", "来源": "一柄",
                                 "百分比": {"atk": 0.92, "def": 0.21, "HP": 0.45},
                                 "暴击": 0.05})
        self.assertIn("【万象归一·熔铸成功】", text)
        self.assertIn("灭仙剑吞纳了一柄的道则", text)
        self.assertIn("攻击+92.00% / 防御+21.00% / 血量+45.00% / 暴击+5.00%", text)
        self.assertIn("原数值属性与套装效果完整保留", text)

    def test_fusion_handler_is_wired_to_transaction(self):
        tree = main_ast()
        handlers = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                handlers[node.name] = node
        fn = handlers["handle_endless_fusion"]
        src = ast.unparse(fn)
        self.assertIn("plan_merge", src)
        self.assertIn("commit_record", src)
        self.assertIn("remove_item", src)
        self.assertIn("transaction", src)
        self.assertIn("fusion_text", src)


if __name__ == "__main__":
    unittest.main()
