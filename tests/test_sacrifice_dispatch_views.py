import ast
import copy
import random
import sys
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import authority, calamity, plane, plane_destruction, sacrifice
from core.player import PlayerDoc
from source_analysis import main_ast

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


@asynccontextmanager
async def _tx_ctx(_db):
    yield


def load_dispatch():
    tree = main_ast()
    wanted = {"_ss_dispatch", "_pd_tick"}
    nodes = [copy.deepcopy(node) for node in ast.walk(tree)
             if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted]
    for node in nodes:
        node.decorator_list = []
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")],
                       level=0),
        *nodes,
    ], type_ignores=[])
    namespace = {
        "calamity": calamity,
        "ss_mod": sacrifice,
        "pd_mod": plane_destruction,
        "authority_mod": authority,
        "plane": plane,
        "PlayerDoc": PlayerDoc,
        "time": time,
        "random": random,
        "_db_transaction_if_needed": _tx_ctx,
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    _Host._pd_tick = namespace["_pd_tick"]
    return namespace["_ss_dispatch"]


class _DB:
    def __init__(self, state):
        self.state = state
        self.saved = []

    async def get_calamity(self):
        return self.state

    async def save_calamity(self, state):
        self.saved.append(state)

    async def all_players(self):
        return []


class _Host:
    def __init__(self, state):
        self.db = _DB(state)

    def _allowed(self, _event):
        return True

    async def _require_player(self, _event):
        from core.player import PlayerDoc
        return PlayerDoc(uid="ss-dispatch", name="祭礼观测者", ext={}), None

    async def _era_state(self):
        return {"years_total": 5_000}

    def _stats(self, _doc):
        return SimpleNamespace(atk=10, defense=10, hp=100, bao=0.1)

    async def _dz_finish(self, event, _doc, result, _title):
        yield event.plain_result(result[1])


class SacrificeDispatchViewTests(unittest.IsolatedAsyncioTestCase):
    async def test_status_reads_dark_destruction_and_destroyed_plane_views(self):
        state = calamity.ensure({
            "destroyed_planes": {"下界": {"source": "dark_revolt"}},
            "dark_revolt": {"destruction": {
                "active": True, "next_world_year": 16_000, "rounds": 0,
                "rescue_used": False, "protected_planes": {},
            }},
        })
        host = _Host(state)
        event = SimpleNamespace(plain_result=lambda text: text,
                                is_admin=False,
                                get_group_id=lambda: "")
        handler = load_dispatch()

        def fn(_doc, w, years, _now, _rng, _admin, _stats):
            return (True, sacrifice.status_text(w, years) + "\n"
                    + sacrifice.planes_text(w), {}, [])

        results = [item async for item in handler(host, event, "诡异祭礼状态", fn)]

        text = results[-1]
        self.assertIn("自动位面毁灭：首轮待触发（10 秒）", text)
        self.assertIn("下界　来源：dark_revolt", text)
        self.assertTrue(host.db.saved)
        self.assertNotIn("destruction_view", sacrifice.world_of(host.db.saved[-1]))


if __name__ == "__main__":
    unittest.main()
