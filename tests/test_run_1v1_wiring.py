import ast
import copy
import random
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.combat import run_1v1
from core.combat.engine import Fighter
from core.combat.loadout import build_fighter
from core import other_shore_expedition as ex_mod
from core.player import PlayerDoc
from source_analysis import main_ast, main_source


MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


class _DropRelativeImports(ast.NodeTransformer):
    def visit_ImportFrom(self, node):
        return None if node.level else node


def load_fight_helpers():
    tree = main_ast()
    wanted = {"_tw_fight_enemy", "_tw_fight_campaign_boss"}
    nodes = [copy.deepcopy(node) for node in ast.walk(tree)
             if isinstance(node, ast.FunctionDef) and node.name in wanted]
    for node in nodes:
        node.decorator_list = []
        _DropRelativeImports().visit(node)
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")],
                       level=0),
        *nodes,
    ], type_ignores=[])
    namespace = {
        "build_fighter": build_fighter,
        "run_1v1": run_1v1,
        "Fighter": Fighter,
        "ex_mod": ex_mod,
        "PlayerDoc": PlayerDoc,
        "random": random,
        "time": SimpleNamespace(time=lambda: 100.0),
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    return namespace


class _Host:
    item_index = {}

    def _battle_skill_tables(self):
        return {}

    def _stats(self, _doc):
        return SimpleNamespace(atk=100, defense=80, hp=5000, bao=0.2)

    def _hp_pair(self, _doc):
        return 5000, 5000


class Run1v1WiringTests(unittest.TestCase):
    def test_main_never_passes_fighter_sequences_to_run_1v1(self):
        source = main_source()
        self.assertNotIn("run_1v1([", source)

    def test_true_world_fight_helpers_run_a_real_duel(self):
        namespace = load_fight_helpers()
        host = _Host()
        doc = PlayerDoc(uid="wiring", name="试验者", ext={})

        foe = namespace["_tw_fight_enemy"].__get__(host, _Host)(
            doc, {"name": "敌群", "atk": 50, "def": 40, "hp": 800}, 5000)
        self.assertIsInstance(foe[0], bool)
        self.assertEqual(foe[2], 5000)
        self.assertGreaterEqual(foe[1], 0)

        campaign = namespace.get("_tw_fight_campaign_boss")
        if campaign is not None:
            boss = campaign.__get__(host, _Host)(
                doc, {"name": "战役大星", "id": "b1"}, 800)
            self.assertIsInstance(boss[0], bool)
            self.assertGreaterEqual(boss[1], 0)
            self.assertGreaterEqual(boss[2], 0)
            self.assertIsInstance(boss[3], list)


if __name__ == "__main__":
    unittest.main()
