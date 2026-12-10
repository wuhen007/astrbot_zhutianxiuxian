"""Handler-level regression for lucky-pet treasure-hunt rewards."""

from __future__ import annotations

import ast
import contextlib
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace

from core.player import PlayerDoc
from core import treasure_hunt


class _DeterministicRng:
    def __init__(self, _seed):
        pass

    def random(self):
        return 0.0

    def choice(self, values):
        return values[0]


class _MemoryDb:
    def __init__(self):
        self.inventory = {}

    async def get_inventory(self, _uid):
        return {}

    @contextlib.asynccontextmanager
    async def transaction(self):
        yield

    async def save_player(self, _doc):
        pass

    async def remove_item(self, _uid, _item, _amount):
        return True

    async def add_items(self, uid, items):
        bag = self.inventory.setdefault(uid, {})
        for name, amount in items.items():
            bag[name] = bag.get(name, 0) + amount


def _load_handler():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
    method = next(node for node in ast.walk(tree)
                  if isinstance(node, ast.AsyncFunctionDef) and node.name == "handle_hunt_go")
    method.decorator_list = []
    for node in ast.walk(method):
        if isinstance(node, ast.ImportFrom) and node.level:
            node.level = 0
            node.module = "core"
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        method,
    ], type_ignores=[])
    env = {
        "CMD_HUNT_GO": "#前往寻宝",
        "PlayerDoc": PlayerDoc,
        "random": SimpleNamespace(Random=_DeterministicRng),
        "time": SimpleNamespace(time=lambda: 100.0),
    }
    exec(compile(ast.fix_missing_locations(module), "main.py:handle_hunt_go", "exec"), env)
    return env["handle_hunt_go"]


class HuntPetLuckHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_lucky_pet_doubles_reward_written_by_real_handler(self):
        doc = PlayerDoc(uid="lucky-player", name="幸运修士", stones=100,
                        ext={"luck": 1.0})
        data = {
            "treasureMaps": {
                "青石滩": {"rewards": {"base": [{"name": "灵砂", "amount": 3}]}}
            },
            "foodRequirements": {"青石滩": 0},
        }
        db = _MemoryDb()
        host = SimpleNamespace(db=db)
        host._allowed = lambda _event: True
        host._require_player = lambda _event: _player(doc)
        host._hunt_data = lambda: data
        host._smart = MethodType(_smart, host)
        method = _load_handler()
        host.handle_hunt_go = MethodType(method, host)
        event = SimpleNamespace(plain_result=lambda text: text)

        async for _ in host.handle_hunt_go(event, "青石滩"):
            pass

        self.assertEqual(db.inventory[doc.uid].get("灵砂"), 6)


async def _player(doc):
    return doc, None


async def _smart(_self, _event, text, _title):
    yield text
