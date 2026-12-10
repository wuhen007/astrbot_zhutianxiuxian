import ast
import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.player import PlayerDoc

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


class _DropRelativeImports(ast.NodeTransformer):
    def visit_ImportFrom(self, node):
        return None if node.level else node


def load_handlers(threat_mod):
    tree = ast.parse(MAIN_PATH.read_text(encoding="utf-8"))
    wanted = {"handle_other_shore_overlord_kill",
              "handle_other_shore_overlord_refine"}
    nodes = [node for node in ast.walk(tree)
             if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted]
    for node in nodes:
        node.decorator_list = []
        _DropRelativeImports().visit(node)
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")],
                       level=0),
        *nodes,
    ], type_ignores=[])
    namespace = {"threat_mod": threat_mod, "PlayerDoc": PlayerDoc, "time": time}
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    return namespace


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _DB:
    def __init__(self):
        self.saved_worlds = 0
        self.saved_players = 0

    async def get_player(self, _uid):
        return PlayerDoc(uid="winner", name="裁定者", ext={}).model_dump()

    async def get_other_shore(self):
        return {}

    def transaction(self):
        return _Tx()

    async def save_other_shore(self, _world):
        self.saved_worlds += 1

    async def save_player(self, _doc):
        self.saved_players += 1


class _Host:
    def __init__(self):
        self.db = _DB()
        self._other_shore_lock = asyncio.Lock()

    def _allowed(self, _event):
        return True

    async def _require_player(self, _event):
        return PlayerDoc(uid="winner", name="裁定者", ext={}), None

    def _osw_is_resident(self, _doc):
        return True

    def _osw_shared_resident(self, _world, _doc):
        return True

    def _pl_lock(self, _uid):
        return asyncio.Lock()

    async def _osw_ensure(self):
        return {}

    def _osw_player_position(self, _doc, _world):
        return "1,-1"


class OverlordDecisionGuardTests(unittest.IsolatedAsyncioTestCase):
    def event(self):
        return SimpleNamespace(plain_result=lambda text: text)

    async def test_value_error_from_decision_is_returned_instead_of_crashing(self):
        def refuse(*_args, **_kwargs):
            raise ValueError("你尚未击败彼岸魔主")

        threat_mod = SimpleNamespace(
            _event=lambda _world, _now: {"star_id": "1,-1"},
            execute_decision=refuse)
        handlers = load_handlers(threat_mod)
        for name in ("handle_other_shore_overlord_kill",
                     "handle_other_shore_overlord_refine"):
            with self.subTest(handler=name):
                host = _Host()
                results = [item async for item in handlers[name](host, self.event())]
                self.assertEqual(results, ["你尚未击败彼岸魔主"])
                self.assertEqual(host.db.saved_worlds, 0)


if __name__ == "__main__":
    unittest.main()
