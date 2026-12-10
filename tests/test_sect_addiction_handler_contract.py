import ast
from pathlib import Path
import unittest


MAIN = Path(__file__).resolve().parents[1] / "main.py"


class SectAddictionHandlerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse(MAIN.read_text(encoding="utf-8"))
        cls.handler = next(
            node for node in ast.walk(cls.tree)
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "handle_sect_addiction"
        )

    def test_uses_current_dungeon_apis_and_sect_context(self):
        calls = [node for node in ast.walk(self.handler) if isinstance(node, ast.Call)]
        settled = next(node for node in ast.walk(self.handler)
                       if isinstance(node, ast.Await)
                       and isinstance(node.value, ast.Call)
                       and isinstance(node.value.func, ast.Attribute)
                       and node.value.func.attr == "_settle_player_dungeon_action")
        settle = settled.value
        begin = next(node for node in calls
                     if isinstance(node.func, ast.Attribute)
                     and node.func.attr == "begin_sect_addiction")

        self.assertEqual([ast.unparse(arg) for arg in settle.args], ["doc", "now", "rng"])
        self.assertEqual({keyword.arg: ast.unparse(keyword.value)
                          for keyword in settle.keywords}, {"event": "event"})
        refreshed = next(node for node in calls
                         if isinstance(node.func, ast.Attribute)
                         and node.func.attr == "get_player")
        self.assertLess(settle.lineno, refreshed.lineno)
        self.assertLess(refreshed.lineno, begin.lineno)
        self.assertEqual([ast.unparse(arg) for arg in begin.args],
                         ["doc", "raw", "count", "now", "self.content.table"])
        self.assertEqual({keyword.arg: ast.unparse(keyword.value)
                          for keyword in begin.keywords}, {
            "keys": "int((inv or {}).get('秘境之匙', 0) or 0)",
            "sect_name": "name",
            "sect_power": "sect_power",
            "residence": "str(sect_state.get('place') or '')",
        })

    def test_departure_resource_writes_share_immediate_transaction(self):
        transactions = [node for node in ast.walk(self.handler)
                        if isinstance(node, ast.AsyncWith)]
        immediate = [node for node in transactions
                     if any(isinstance(item.context_expr, ast.Call)
                            and isinstance(item.context_expr.func, ast.Attribute)
                            and item.context_expr.func.attr == "transaction"
                            and any(keyword.arg == "immediate"
                                    and isinstance(keyword.value, ast.Constant)
                                    and keyword.value.value is True
                                    for keyword in item.context_expr.keywords)
                            for item in node.items)]
        self.assertEqual(len(immediate), 1)
        transaction = immediate[0]
        calls = {node.func.attr: node for node in ast.walk(transaction)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        self.assertTrue({"remove_item", "get_sect", "save_player", "update_sect"} <= calls.keys())
        self.assertEqual([ast.unparse(arg) for arg in calls["remove_item"].args],
                         ["doc.uid", "'秘境之匙'", "count"])
        self.assertEqual([ast.unparse(arg) for arg in calls["get_sect"].args], ["name"])
        self.assertEqual([ast.unparse(arg) for arg in calls["update_sect"].args],
                         ["name", "int(current_sect.get('level', 3) or 3)", "new_fund"])
        self.assertEqual([ast.unparse(arg) for arg in calls["save_player"].args],
                         ["doc.model_dump()"])
        assignments = {target.id: node.value for node in ast.walk(transaction)
                       if isinstance(node, ast.Assign)
                       for target in node.targets if isinstance(target, ast.Name)}
        self.assertEqual(ast.unparse(assignments["count"]), "int(rec.get('count', 1) or 1)")
        self.assertEqual(ast.unparse(assignments["new_fund"]),
                         "max(0, int(current_sect.get('fund', 0) or 0) + int(fund_delta))")
        self.assertLess(calls["remove_item"].lineno, calls["get_sect"].lineno)
        self.assertLess(calls["get_sect"].lineno, calls["update_sect"].lineno)
        self.assertLess(calls["update_sect"].lineno, calls["save_player"].lineno)
        guards = {ast.unparse(node.test): node for node in ast.walk(transaction)
                  if isinstance(node, ast.If)}
        for condition in ("not await self.db.remove_item(doc.uid, '秘境之匙', count)",
                          "not current_sect"):
            self.assertIn(condition, guards)
            self.assertTrue(any(isinstance(node, ast.Raise)
                                and isinstance(node.exc, ast.Call)
                                and isinstance(node.exc.func, ast.Name)
                                and node.exc.func.id == "RuntimeError"
                                for node in guards[condition].body))


if __name__ == "__main__":
    unittest.main()
