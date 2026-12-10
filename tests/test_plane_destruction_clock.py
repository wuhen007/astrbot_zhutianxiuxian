import ast
import random
import sys
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import authority, calamity, plane, plane_destruction, sacrifice
from core.player import PlayerDoc

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


def load_handlers():
    tree = ast.parse(MAIN_PATH.read_text(encoding="utf-8"))
    wanted = {"_ss_dispatch", "_pd_tick"}
    nodes = [node for node in ast.walk(tree)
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
    return namespace


@asynccontextmanager
async def _tx_ctx(_db):
    yield


class _DB:
    def __init__(self, state, players):
        self.state = state
        self.players = players
        self.saved = []
        self.saved_players = []

    async def get_calamity(self):
        return self.state

    async def save_calamity(self, state):
        self.saved.append(state)

    async def all_players(self):
        return [p.model_dump() for p in self.players]

    async def save_player(self, raw):
        self.saved_players.append(raw)


class _Host:
    _pd_tick = None

    def __init__(self, state, players=()):
        self.db = _DB(state, list(players))

    def _allowed(self, _event):
        return True

    async def _require_player(self, _event):
        return PlayerDoc(uid="ss-observer", name="观测者", ext={}), None

    async def _era_state(self):
        return {"years_total": 1_500}

    def _stats(self, _doc):
        return SimpleNamespace(atk=10, defense=10, hp=100, bao=0.1)

    async def _dz_finish(self, event, _doc, result, _title):
        yield event.plain_result(result[1])


class PlaneDestructionClockTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        ns = load_handlers()
        _Host._pd_tick = ns["_pd_tick"]
        self.dispatch = ns["_ss_dispatch"]

    def event(self):
        return SimpleNamespace(plain_result=lambda text: text, is_admin=False,
                                get_group_id=lambda: "")

    def active_big_state(self):
        state = calamity.ensure({})
        w = sacrifice.world_of(state)
        w["active"] = {"type": "big", "id": "big-1-1000", "first": False,
                       "start": 1_000, "end": 3_000}
        w["last_activity"] = time.time()
        sacrifice.set_world(state, w)
        return state

    async def test_opening_a_big_sacrifice_starts_the_clock_and_closing_stops_it(self):
        state = self.active_big_state()
        host = _Host(state)

        def fn(_doc, _w, _years, _now, _rng, _admin, _stats):
            return True, "观测", {}, []

        async def run(host_):
            async for _item in self.dispatch(host_, self.event(), "测试", fn):
                pass
        await run(host)
        clock = state["plane_destruction"]
        self.assertTrue(clock["active"])
        self.assertEqual("ss:big-1-1000", clock["activity_id"])
        self.assertTrue(clock["first_round_pending"])

        state2 = calamity.ensure({"plane_destruction": dict(clock)})
        state2.pop("sacrifice", None)
        host2 = _Host(state2)
        await run(host2)
        self.assertFalse(state2["plane_destruction"]["active"])
        self.assertTrue(state2["plane_destruction"]["stopped"])

    async def test_due_clock_marks_plane_evacuates_high_tier_and_records_yongji(self):
        state = calamity.ensure({})
        clock = plane_destruction.state_of(state)
        clock.update({"active": True, "activity_id": "ss:big-1-1000",
                      "first_round_pending": True, "next_check_at": 0,
                      "next_world_year": 0, "rounds": 0})
        w = sacrifice.world_of(state)
        low = PlayerDoc(uid="low", name="低境", realm_index=0, physique_index=0,
                        ext={"plane": {"current": "下界八域", "known": ["下界八域"]}})
        high = PlayerDoc(uid="high", name="准仙帝", realm_index=63, physique_index=63,
                         ext={"plane": {"current": "下界八域", "known": ["下界八域"]}})
        host = _Host(state, [low, high])
        with patch.object(plane_destruction, "tick", return_value=["下界八域"]):
            notes = await host._pd_tick(state, w, 3_000, 1_000.0)
        self.assertEqual("诡异大祭·毁灭时钟", state["destroyed_planes"]["下界八域"]["source"])
        self.assertIn("low", w["yongji"])
        self.assertNotIn("high", w["yongji"])
        saved = {row["uid"]: row for row in host.db.saved_players}
        self.assertEqual("凡间", saved["high"]["ext"]["plane"]["current"])
        self.assertIn("下界八域", w["plane_log"])
        text = "\n".join(notes)
        self.assertIn("位面崩灭", text)
        self.assertIn("准仙帝及以上 1 人", text)
        self.assertIn("坠入永寂 1 人", text)
