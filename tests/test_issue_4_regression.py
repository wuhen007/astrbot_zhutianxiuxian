import ast
import unittest
from pathlib import Path


PLUGIN = Path(__file__).resolve().parents[1]
MAIN_TREE = ast.parse((PLUGIN / "main.py").read_text(encoding="utf-8"))


class Issue4RegressionTests(unittest.TestCase):
    def test_time_river_commands_referenced_by_decorators_are_defined(self):
        expected = {
            "CMD_RIVER_TEAM_CREATE": "#组队时间长河",
            "CMD_RIVER_TEAM_JOIN": "#加入时间长河队伍",
            "CMD_RIVER_TEAM_VIEW": "#查看时间长河队伍",
            "CMD_RIVER_TEAM_LEAVE": "#退出时间长河队伍",
            "CMD_RIVER_TEAM_DISBAND": "#解散时间长河队伍",
            "CMD_RIVER_TEAM_START": "#组队遨游时间长河",
            "CMD_RIVER_SACRIFICE": "#献祭魂与血",
        }
        assignments = {}
        for node in MAIN_TREE.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assignments[target.id] = node.value.value

        self.assertEqual({name: assignments.get(name) for name in expected}, expected)

    def test_true_world_module_is_available_to_other_shore_handlers(self):
        module_bindings = {
            alias.asname or alias.name
            for node in MAIN_TREE.body
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module == "core"
            for alias in node.names
        }

        self.assertIn("other_shore_true_world", module_bindings)


if __name__ == "__main__":
    unittest.main()
