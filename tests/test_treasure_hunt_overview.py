"""原版 #寻宝「全部寻宝地点」总览的文本等价实现。"""
import ast
import unittest
from pathlib import Path

from core import treasure_hunt as th
from source_analysis import main_ast, main_source

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"
DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "item" / "寻宝列表.json"


def load_data():
    import json
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


MAIN_SOURCE = main_source()


class TreasureHuntOverviewTests(unittest.TestCase):
    def test_all_places_cover_every_category_and_dedupe(self):
        data = load_data()
        names = th.all_places(data)
        expected = {name for category in th.CATEGORY_ORDER
                    for name in th.places(data, category)}
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), expected)

    def test_all_places_sorted_by_category_order_then_price(self):
        data = load_data()
        names = th.all_places(data)
        keys = []
        for name in names:
            category = next(c for c in th.CATEGORY_ORDER
                            if name in th.places(data, c))
            keys.append((th.CATEGORY_ORDER.index(category),
                         th.price_of(data, name)[0]))
        self.assertEqual(keys, sorted(keys))
        # 首个必为钓鱼类（sort=1）中口粮最低者
        self.assertIn(names[0], th.places(data, "fishing"))

    def test_overview_lists_every_place_with_category_hints(self):
        data = load_data()
        text = th.overview(data)
        self.assertIn(f"共 {len(th.all_places(data))} 处", text)
        for name in th.all_places(data):
            self.assertIn(name, text)
        for category in th.CATEGORY_ORDER:
            self.assertIn(f"#{th.label_of(category)}", text)
        self.assertIn("#前往寻宝", text)

    def test_overview_reports_realm_tag_and_stars(self):
        data = load_data()
        text = th.overview(data)
        gated = next(name for name in th.all_places(data) if th.realm_need(data, name))
        self.assertIn(f"{gated}（", text)
        self.assertIn("境界 41+", text)
        self.assertIn("★", text)

    def test_empty_data_reports_missing_places(self):
        self.assertEqual(th.overview({}), "未找到全部寻宝地点的寻宝地点信息。")

    def test_difficulty_star_boundaries(self):
        self.assertEqual(th.difficulty_stars(0), 1)
        self.assertEqual(th.difficulty_stars(500), 1)
        self.assertEqual(th.difficulty_stars(501), 2)
        self.assertEqual(th.difficulty_stars(2000), 2)
        self.assertEqual(th.difficulty_stars(2001), 3)
        self.assertEqual(th.difficulty_stars(5000), 3)
        self.assertEqual(th.difficulty_stars(5001), 4)
        self.assertEqual(th.difficulty_stars(10000), 4)
        self.assertEqual(th.difficulty_stars(10001), 5)


class TreasureHuntOverviewWiringTests(unittest.TestCase):
    def test_bare_xunbao_is_registered_and_uses_overview(self):
        source = MAIN_SOURCE
        tree = main_ast()
        handler = next((node for node in ast.walk(tree)
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == "handle_hunt_overview"), None)
        self.assertIsNotNone(handler)
        patterns = [decorator.args[0].value for decorator in handler.decorator_list
                    if isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr == "regex"
                    and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)]
        self.assertIn(r"^#寻宝$", patterns)
        body = ast.get_source_segment(source, handler)
        self.assertIn("th_mod.overview", body)
        self.assertIn('CMD_HUNT_ALL = "#寻宝"', source)


if __name__ == "__main__":
    unittest.main()
