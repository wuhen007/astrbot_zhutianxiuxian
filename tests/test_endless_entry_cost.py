import ast
import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import endless
from core import yuanshen as ysh_mod
from core.player import PlayerDoc
from source_analysis import main_ast

NOW = 1_796_000_000.0
MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


def load_start_handler():
    nodes = [copy.deepcopy(node) for node in ast.walk(main_ast())
             if isinstance(node, ast.AsyncFunctionDef)
             and node.name == "handle_endless_start"]
    for node in nodes:
        node.decorator_list = []
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")],
                       level=0),
        *nodes,
    ], type_ignores=[])
    namespace = {
        "endless": endless,
        "ysh_mod": ysh_mod,
        "time": SimpleNamespace(time=lambda: NOW),
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    return namespace["handle_endless_start"]


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _DB:
    def __init__(self, inventory=None):
        self.inventory = dict(inventory or {})
        self.saved = []

    async def get_inventory(self, _uid):
        return dict(self.inventory)

    def transaction(self):
        return _Tx()

    async def remove_item(self, _uid, item, count):
        if int(self.inventory.get(item, 0) or 0) < int(count):
            return False
        self.inventory[item] = int(self.inventory.get(item, 0)) - int(count)
        return True

    async def save_player(self, data):
        self.saved.append(data)


class _Host:
    def __init__(self, inventory=None, weekend=False, suiyun=False):
        self.db = _DB(inventory)
        self._weekend = weekend
        self._suiyun = suiyun

    def _allowed(self, _event):
        return True

    async def _require_player(self, _event):
        return PlayerDoc(uid="endless-entry", name="入门者", realm_index=14,
                         ext={}), None

    def _endless_base(self, _doc):
        return {"hp": 1000, "bao": 0.1}

    def _endless_content(self):
        return {"worlds": [{"id": "perfect", "name": "乱古界海", "rule": ""}],
                "abilities": [], "boons": []}

    async def _smart(self, event, text, _title):
        yield event.plain_result(text)


class EndlessEntryCostTests(unittest.IsolatedAsyncioTestCase):
    def make_event(self):
        return SimpleNamespace(plain_result=lambda text: text)

    async def run_handler(self, host):
        handler = load_start_handler()
        results = []
        patches = [patch.object(endless, "weekend_available",
                                return_value=host._weekend),
                   patch.object(endless, "suiyun_stage",
                                return_value=1 if host._suiyun else 0)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        async for item in handler(host, self.make_event()):
            results.append(item)
        return results

    async def test_entry_requires_the_endless_key_and_reports_the_heart_cost(self):
        host = _Host(inventory={})

        results = await self.run_handler(host)

        self.assertIn("缺少无尽秘钥", results[-1])
        self.assertEqual(host.db.saved, [])

    async def test_entry_consumes_one_key_and_thirty_heart(self):
        host = _Host(inventory={endless.ENTRY_ITEM: 1})

        results = await self.run_handler(host)

        self.assertNotIn("缺少无尽秘钥", results[-1])
        self.assertEqual(host.db.inventory[endless.ENTRY_ITEM], 0)
        self.assertEqual(len(host.db.saved), 1)
        saved = host.db.saved[0]
        self.assertTrue(saved["ext"]["endless"]["active"])
        self.assertEqual(saved["ext"]["yuanshen"]["heart"]["cur"],
                         ysh_mod.HEART_BASE_MAX - endless.SPIRIT_HEART_COST)

    async def test_entry_stops_when_heart_is_insufficient(self):
        host = _Host(inventory={endless.ENTRY_ITEM: 1})

        def low_heart(doc, now):
            return 0, 30

        with patch.object(ysh_mod, "heart_of", low_heart):
            results = await self.run_handler(host)

        self.assertIn("心神不足", results[-1])
        self.assertEqual(host.db.inventory[endless.ENTRY_ITEM], 1)
        self.assertEqual(host.db.saved, [])

    async def test_weekend_and_suiyun_bypass_key_and_heart(self):
        for kwargs, note in (({"weekend": True}, "周末免费额度"),
                             ({"suiyun": True}, "岁云特权")):
            with self.subTest(note=note):
                host = _Host(inventory={}, **kwargs)
                results = await self.run_handler(host)
                self.assertIn(note, results[-1])
                self.assertEqual(host.db.inventory, {})
                self.assertTrue(host.db.saved[0]["ext"]["endless"]["active"])


if __name__ == "__main__":
    unittest.main()
