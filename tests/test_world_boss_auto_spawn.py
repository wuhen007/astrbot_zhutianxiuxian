"""原版 BossTask 定时开妖王 → 轮询兜底（apps/Boss/BOSS.js:46-51,426-478）。"""

import ast
import asyncio
import contextlib
import contextvars
import functools
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import MethodType, SimpleNamespace

from core import boss, calamity
from core.player import PlayerDoc
from infra.number_format import format_large_number as _format_game_number

SPAWN_TEXT = "【全服公告】妖王已经苏醒,击杀者额外获得100w灵石"


class _FakeConn:
    def __init__(self):
        self.executed: list[tuple[str, tuple]] = []

    async def execute(self, sql, params=()):
        self.executed.append((sql, params))


class _FakeDB:
    def __init__(self, boss_row=None, players=(), calamity_state=None):
        self.boss_row = dict(boss_row) if boss_row else None
        self.players = [dict(p) for p in players]
        self.calamity = dict(calamity_state or {})
        self.conn = _FakeConn()
        self.init_calls: list[tuple[int, int, int]] = []

    async def get_calamity(self):
        return dict(self.calamity)

    async def get_boss(self):
        return dict(self.boss_row) if self.boss_row else None

    async def all_players(self):
        return list(self.players)

    async def init_boss(self, round_no, health, reward):
        self.init_calls.append((int(round_no), int(health), int(reward)))
        self.boss_row = {"round": round_no, "health": health, "health_max": health,
                         "reward": reward, "alive": True, "killed_at": -1}

    @asynccontextmanager
    async def transaction(self, immediate=False):
        yield


def _load_spawn():
    plugin_main = Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(plugin_main.read_text(encoding="utf-8"))
    wanted = {"_auto_boss_spawn"}
    methods = [node for node in ast.walk(tree)
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name in wanted]
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *methods,
    ], type_ignores=[])
    env = {"_format_game_number": _format_game_number,
           "PlayerDoc": PlayerDoc, "calamity": calamity, "boss": boss, "time": time,
           "logger": __import__("logging").getLogger("test-boss")}
    exec(compile(ast.fix_missing_locations(module), "main.py:boss-spawn", "exec"), env)
    return env["_auto_boss_spawn"]


def _load_ensure():
    plugin_main = Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(plugin_main.read_text(encoding="utf-8"))
    wanted = {"_ensure_boss"}
    methods = [node for node in ast.walk(tree)
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name in wanted]
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *methods,
    ], type_ignores=[])
    env = {"_format_game_number": _format_game_number, "calamity": calamity, "boss": boss}
    exec(compile(ast.fix_missing_locations(module), "main.py:boss-ensure", "exec"), env)
    return env["_ensure_boss"]


def _load_fight_wrapper():
    plugin_main = Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(plugin_main.read_text(encoding="utf-8"))
    names = {"_serialized_world_boss_command"}
    nodes = [node for node in tree.body
             if ((isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names)
                 or (isinstance(node, ast.ClassDef) and node.name == "_BossLockSetChanged"))]
    module = ast.Module(body=nodes, type_ignores=[])
    env = {"_format_game_number": _format_game_number,
           "functools": functools, "contextvars": contextvars,
           "AsyncExitStack": __import__("contextlib").AsyncExitStack}
    exec(compile(ast.fix_missing_locations(module), "main.py:boss-fight-wrapper", "exec"), env)
    return env["_serialized_world_boss_command"], env


def _host(db: _FakeDB):
    pushed: list[tuple[str, str]] = []

    async def _push(category, text):
        pushed.append((category, text))

    host = SimpleNamespace(
        db=db,
        _world_boss_lock=asyncio.Lock(),
        _boss_spawn_last_try=0.0,
        _push_to_subscribers=_push,
        _stats=lambda player: SimpleNamespace(atk=int(player.ext.get("atk", 0))),
    )
    host._auto_boss_spawn = MethodType(_load_spawn(), host)
    host._ensure_boss = MethodType(_load_ensure(), host)
    return host, pushed


HIGH = {"realm_index": 41, "ext": {"atk": 1000}}
HIGH2 = {"realm_index": 60, "ext": {"atk": 2000}}
LOW = {"realm_index": 10, "ext": {"atk": 5000}}


class BossAutoSpawnTests(unittest.TestCase):
    def test_ensure_does_not_create_base_boss_before_population_spawn(self):
        db = _FakeDB(players=[dict(HIGH, uid="a")])
        host, _pushed = _host(db)

        state = asyncio.run(host._ensure_boss())
        self.assertFalse(state["alive"])
        self.assertFalse(state["disabled"])
        self.assertEqual(state["round"], 0)
        self.assertEqual(db.init_calls, [])

    def test_ensure_keeps_disabled_boss_absent(self):
        db = _FakeDB(calamity_state={"world_boss_disabled": True})
        host, _pushed = _host(db)

        state = asyncio.run(host._ensure_boss())
        self.assertTrue(state["disabled"])
        self.assertFalse(state["alive"])
        self.assertEqual(db.init_calls, [])

    def test_wrapped_fight_reads_after_serialized_player_lock_and_locks_ledger(self):
        wrapper, env = _load_fight_wrapper()
        world_lock = asyncio.Lock()
        player_locks = {uid: asyncio.Lock() for uid in ("attacker", "contributor")}
        reads = []
        active = 0
        peak = 0
        holder_uids = []

        class DB:
            async def get_boss(self):
                return {"round": 2}

            async def boss_ledger(self, round_no):
                self_rounds.append(round_no)
                return {"contributor": ("甲", 123)}

        self_rounds = []

        @contextlib.asynccontextmanager
        async def pl_locks_for(*uids):
            acquired = []
            for uid in sorted(set(uids)):
                await player_locks[uid].acquire()
                acquired.append(uid)
            holder_uids.append(tuple(acquired))
            try:
                yield
            finally:
                for uid in reversed(acquired):
                    player_locks[uid].release()

        async def body(self, event):
            nonlocal active, peak
            reads.append(event.get_sender_id())
            self.locked_uids.append(tuple(env["_BOSS_LOCKED_UIDS"].get()))
            active += 1
            peak = max(peak, active)
            if active > 1:
                raise AssertionError("same-player boss fights were not serialized")
            await asyncio.sleep(0.01)
            active -= 1
            yield "done"

        # Extract the owner context variable from the production wrapper namespace.
        host = SimpleNamespace(
            _auto_boss_spawn=lambda: _noop(), _world_boss_lock=world_lock,
            _pl_locks_for=pl_locks_for, db=DB(), locked_uids=[],
        )
        wrapped = wrapper(body)
        host.command = MethodType(wrapped, host)

        async def run():
            event = SimpleNamespace(get_sender_id=lambda: "attacker")
            return [item async for item in host.command(event)]

        async def check():
            await asyncio.gather(run(), run())

        async def noop():
            return False

        env["_BOSS_LOCKED_UIDS"] = contextvars.ContextVar(
            "test_boss_locked_uids", default=frozenset())
        host._auto_boss_spawn = noop
        host.locked_uids = []
        asyncio.run(check())

        self.assertEqual(peak, 1)
        self.assertEqual(reads, ["attacker", "attacker"])
        self.assertEqual(holder_uids, [("attacker", "contributor")] * 2)
        self.assertEqual(self_rounds, [2, 2])

    def test_dead_boss_reopens_after_24h_and_broadcasts(self):
        now = time.time()
        db = _FakeDB(
            boss_row={"round": 3, "health": 0, "health_max": 10, "reward": 1,
                      "alive": False, "killed_at": now - 86_401},
            players=[dict(HIGH, uid="a"), dict(HIGH2, uid="b"), dict(LOW, uid="c")])
        host, pushed = _host(db)

        self.assertTrue(asyncio.run(host._auto_boss_spawn()))

        health, reward = boss.original_world_specs(1500, 2)
        self.assertEqual(db.init_calls, [(3, health, reward)])
        self.assertEqual(pushed, [("auction", SPAWN_TEXT)])
        self.assertTrue(any("DELETE FROM boss_ledger" in sql for sql, _ in db.conn.executed))

    def test_first_boot_spawns_round_one(self):
        db = _FakeDB(players=[dict(HIGH, uid="a")])
        host, pushed = _host(db)

        self.assertTrue(asyncio.run(host._auto_boss_spawn()))

        health, reward = boss.original_world_specs(1000, 1)
        self.assertEqual(db.init_calls, [(1, health, reward)])
        self.assertEqual(pushed, [("auction", SPAWN_TEXT)])

    def test_alive_or_recently_killed_boss_is_left_alone(self):
        alive = _FakeDB(boss_row={"round": 1, "health": 5, "health_max": 10, "reward": 1,
                                  "alive": True, "killed_at": -1},
                        players=[dict(HIGH, uid="a")])
        host, pushed = _host(alive)
        self.assertFalse(asyncio.run(host._auto_boss_spawn()))
        self.assertEqual(alive.init_calls, [])
        self.assertEqual(pushed, [])

        recent = _FakeDB(boss_row={"round": 1, "health": 0, "health_max": 10, "reward": 1,
                                   "alive": False, "killed_at": time.time() - 3600},
                         players=[dict(HIGH, uid="a")])
        host, pushed = _host(recent)
        self.assertFalse(asyncio.run(host._auto_boss_spawn()))
        self.assertEqual(recent.init_calls, [])
        self.assertEqual(pushed, [])

    def test_disabled_flag_blocks_spawn(self):
        db = _FakeDB(boss_row={"round": 1, "health": 0, "health_max": 10, "reward": 1,
                               "alive": False, "killed_at": time.time() - 90_000},
                     players=[dict(HIGH, uid="a")],
                     calamity_state={"world_boss_disabled": True})
        host, pushed = _host(db)
        self.assertFalse(asyncio.run(host._auto_boss_spawn()))
        self.assertEqual(db.init_calls, [])
        self.assertEqual(pushed, [])

    def test_no_eligible_players_skips_spawn(self):
        db = _FakeDB(boss_row={"round": 1, "health": 0, "health_max": 10, "reward": 1,
                               "alive": False, "killed_at": time.time() - 90_000},
                     players=[dict(LOW, uid="c")])
        host, pushed = _host(db)
        self.assertFalse(asyncio.run(host._auto_boss_spawn()))
        self.assertEqual(db.init_calls, [])
        self.assertEqual(pushed, [])

    def test_attempt_is_throttled_between_polls(self):
        db = _FakeDB(players=[dict(HIGH, uid="a")])
        host, pushed = _host(db)
        host._boss_spawn_last_try = time.time() - 10
        self.assertFalse(asyncio.run(host._auto_boss_spawn()))
        self.assertEqual(db.init_calls, [])
        self.assertEqual(pushed, [])


if __name__ == "__main__":
    unittest.main()
