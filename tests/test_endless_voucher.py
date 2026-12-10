import ast
import json
import unittest
from pathlib import Path

from core import endless
from core.player import PlayerDoc

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONTENT = json.loads((ROOT / "data" / "无尽劫境.json").read_text(encoding="utf-8"))
BASE = {"atk": 1000, "def": 800, "hp": 2000, "bao": 0.1}


class EndlessVoucherTests(unittest.TestCase):
    def _run(self, voucher: int):
        doc = PlayerDoc(uid="v1", name="试用者", realm_index=20)
        st = endless.state_of(doc)
        st["voucher"] = voucher
        return endless.start_run(st, doc, BASE, CONTENT, "", 1_800_000_000)

    def test_voucher_seeds_level_one_ability_and_is_consumed(self):
        ok, msg, st = self._run(1)
        self.assertTrue(ok, msg)
        self.assertEqual({"perfect_free_transformation": 1}, st["abilities"])
        self.assertEqual(0, st["voucher"])
        self.assertTrue(st["active"])

    def test_without_voucher_run_starts_without_abilities(self):
        ok, msg, st = self._run(0)
        self.assertTrue(ok, msg)
        self.assertEqual({}, st["abilities"])

    def test_voucher_handler_consumes_card_and_sets_flag(self):
        tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        handlers = {node.name: node for node in ast.walk(tree)
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        src = ast.unparse(handlers["handle_endless_voucher"])
        self.assertIn("CMD_ENDLESS_VOUCHER_ITEM", src)
        self.assertIn("st['voucher'] = 1", src)
        self.assertIn("remove_item", src)
        self.assertIn("transaction", src)
        self.assertIn("他化自在体验卡·激活", src)


if __name__ == "__main__":
    unittest.main()
