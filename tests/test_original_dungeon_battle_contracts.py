"""AST wiring contracts for extracted original dungeon battle helpers.

These checks validate source structure and extracted helper behavior; they do
not simulate a complete player command flow.
"""

import ast
import unittest
from pathlib import Path


class OriginalDungeonBattleHelperDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
        cls.tree = ast.parse(source)
        plugin = next(node for node in cls.tree.body
                      if isinstance(node, ast.ClassDef) and node.name == "ZhutianPlugin")
        cls.methods = {node.name: node for node in plugin.body
                       if isinstance(node, ast.FunctionDef)}

    def test_battle_callbacks_preserve_winner_and_return_process_local_enemy(self):
        for name in ("_plane_addiction_battle", "_finish_original_named_battle"):
            method = self.methods[name]
            keys = {node.value for node in ast.walk(method)
                    if isinstance(node, ast.Constant) and isinstance(node.value, str)}
            self.assertIn("_enemy", keys)
            self.assertIn("_battle_result", keys)
            self.assertFalse(any(isinstance(node, ast.Call)
                                 and isinstance(node.func, ast.Attribute)
                                 and node.func.attr == "_resolve_original_npc_protector"
                                 for node in ast.walk(method)))

    def test_protector_result_is_separate_from_original_battle_result(self):
        method = self.methods["_resolve_original_npc_protector"]
        returned_keys = {node.value for node in ast.walk(method)
                         if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertTrue({"triggered", "saved", "resource_base_override", "hp"} <= returned_keys)
        self.assertFalse(any(isinstance(node, ast.Attribute)
                             and node.attr == "winner"
                             and isinstance(node.ctx, ast.Store)
                             for node in ast.walk(method)))

    def test_black_emperor_selection_keeps_current_and_source_arrays(self):
        method = self.methods["_prepare_original_dungeon_battle"]
        keys = {node.value for node in ast.walk(method)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertTrue({"当前PVE阵法", "自刻PVE阵纹", "黑皇PVE阵纹",
                         "组字秘", "山河困龙阵", "无始杀阵"} <= keys)


if __name__ == "__main__":
    unittest.main()
