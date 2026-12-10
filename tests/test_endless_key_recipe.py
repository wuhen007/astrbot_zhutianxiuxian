import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAIN_TREE = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
PLUGIN_CLASS = next(
    node for node in MAIN_TREE.body
    if isinstance(node, ast.ClassDef) and node.name == "ZhutianPlugin"
)
HANDLERS = {
    node.name: node for node in PLUGIN_CLASS.body
    if isinstance(node, ast.AsyncFunctionDef)
}


class EndlessKeyRecipeTests(unittest.TestCase):
    def test_recipe_handler_consumes_item_and_records_flag(self):
        source = ast.unparse(HANDLERS["handle_endless_recipe"])
        self.assertIn("doc.ext['endless_key_recipe'] = True", source)
        self.assertIn("remove_item(doc.uid, CMD_ENDLESS_KEY_ITEM, 1)", source)
        self.assertIn("get_inventory", source)
        self.assertIn("世界石×3、天外清风×8、星图×1、符纸×20", source)
        self.assertIn("你已参悟", source)

    def test_rift_exchange_refuses_owned_or_learned_recipe(self):
        source = ast.unparse(HANDLERS["handle_rift_exchange"])
        self.assertIn("raw == CMD_ENDLESS_KEY_ITEM", source)
        self.assertIn("endless_key_recipe", source)
        self.assertIn("无需重复兑换", source)


if __name__ == "__main__":
    unittest.main()
