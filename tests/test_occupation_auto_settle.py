"""原版 OccupationTask 到时结算与 Occupation.js 盗猎罚款语义。"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import math
import random
import tempfile
import time
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace

from core import mingge, occupation
from core import timed_action as timed_action_mod
from core.player import PlayerDoc
from infra.db import DataBase


class FakeClock:
    def __init__(self, value: float) -> None:
        self.value = float(value)

    def time(self) -> float:
        return self.value


def load_plugin_methods(clock: FakeClock):
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
    wanted = {
        "_timed_action_start", "_timed_action_end", "_occupation_deadline",
        "_settle_plant_action", "_settle_mine_action", "_settle_source_action",
        "_settle_occupation_action", "_settle_due_occupations", "_source_task_finish",
        "_source_task_start", "_settle_plant_action", "_settle_mine_action",
        "_occupation_task_finish",
    }
    methods = [node for node in ast.walk(tree)
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name in wanted]
    assert {m.name for m in methods} == wanted
    for method in methods:
        method.decorator_list = []

    states = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for stmt in node.body:
                if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                        and getattr(stmt.targets[0], "id", "") == "_OCCUPATION_STATES"):
                    states = ast.literal_eval(stmt.value)
    assert states is not None

    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *methods,
    ], type_ignores=[])
    env = {
        "PlayerDoc": PlayerDoc, "time": clock, "math": math,
        "timed_action_mod": timed_action_mod, "occupation": occupation,
        "mingge": mingge, "random": random, "logger": __import__("logging").getLogger("test"),
        "CMD_HUNT": "#狩猎",
    }
    exec(compile(ast.fix_missing_locations(module), "main.py:occupation", "exec"), env)
    return {name: env[name] for name in wanted}, states


EXP_TABLE = [{"id": i, "experience": 10_000, "rate": 0.1} for i in range(1, 39)]


def hunter(uid: str, name: str, **kwargs) -> PlayerDoc:
    return PlayerDoc(uid=uid, name=name, **kwargs)


class OccupationAutoSettleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clock = FakeClock(1_000_000.0)
        methods, states = load_plugin_methods(self.clock)
        self.db = DataBase(Path(self.temp.name) / "occupation.sqlite")
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)

        self.pushes: list[tuple[str, str]] = []
        self.host = SimpleNamespace(
            db=self.db, occ_exp_table=EXP_TABLE, _OCCUPATION_STATES=states,
        )
        self.host._ensure_occ = lambda doc: (
            int(doc.ext.get("occupation_level", 1) or 1),
            int(doc.ext.get("occupation_exp", 0) or 0),
        )

        @contextlib.asynccontextmanager
        async def pl_lock(uid: str):
            yield

        self.host._pl_lock = pl_lock

        async def push(channel: str, text: str) -> None:
            self.pushes.append((channel, text))

        self.host._push_to_subscribers = push

        async def require_player(event):
            raw = await self.db.get_player(event.uid)
            return (PlayerDoc(**raw), None) if raw else (None, "missing")

        self.host._require_player = require_player
        self.host._msg_of = lambda event: event.message_str
        for name, method in methods.items():
            setattr(self.host, name, MethodType(method, self.host))

    async def save(self, doc: PlayerDoc) -> None:
        await self.db.save_player(doc.model_dump())

    def working(self, uid: str, state: str, minutes: int, *, ends_in: float,
                start_ago: float = 3600.0, job: str = "采药师") -> PlayerDoc:
        start = self.clock.value - start_ago
        return hunter(uid, f"道友{uid}", state=state, state_start=start, ext={
            "occupation": job, "occupation_level": 1, "occupation_exp": 0,
            "action_minutes": minutes, "action_time_multiplier": 1.0,
            "action_ends_at": self.clock.value + ends_in,
        })

    async def inventory(self, uid: str) -> dict[str, int]:
        assert self.db.conn is not None
        async with self.db.conn.execute(
                "SELECT item, qty FROM inventory WHERE uid = ?", (uid,)) as cur:
            return {row[0]: row[1] for row in await cur.fetchall()}

    async def test_start_persists_ends_at_and_end_clears_it(self):
        doc = hunter("a", "甲")
        ok, msg, started = self.host._timed_action_start(doc, "采药中", 10, 15, 48)
        self.assertTrue(ok)
        self.assertEqual(started.ext["action_minutes"], 15)
        mult = started.ext["action_time_multiplier"]
        self.assertEqual(started.ext["action_ends_at"],
                         started.state_start + 15 * mult * 60)
        self.assertIn("15分钟", msg)

        self.clock.value = started.ext["action_ends_at"]
        ok, minutes, done = self.host._timed_action_end(started, "采药中", 15, 48)
        self.assertTrue(ok)
        self.assertEqual(minutes, 15)
        self.assertEqual(done.state, "空闲")
        self.assertNotIn("action_ends_at", done.ext)

    async def test_due_loop_settles_only_finished_production_states(self):
        plant = self.working("p", "采药中", 720, ends_in=-60, start_ago=43_200.0)
        plant.ext["occupation_level"] = 30
        mining = self.working("m", "采矿中", 60, ends_in=+60, job="采矿师")
        hunt = self.working("h", "狩猎中", 30, ends_in=-60, job="猎户")
        idle = hunter("i", "闲人", ext={"action_ends_at": self.clock.value - 60})
        for doc in (plant, mining, hunt, idle):
            await self.save(doc)

        await self.host._settle_due_occupations()

        fresh_plant = PlayerDoc(**(await self.db.get_player("p")))
        self.assertEqual(fresh_plant.state, "空闲")
        self.assertEqual(fresh_plant.ext["occupation_exp"], 720 * 10)
        self.assertNotIn("action_ends_at", fresh_plant.ext)
        self.assertTrue(await self.inventory("p"))

        fresh_mining = PlayerDoc(**(await self.db.get_player("m")))
        self.assertEqual(fresh_mining.state, "采矿中")
        self.assertGreater(fresh_mining.ext["action_ends_at"], self.clock.value)

        fresh_hunt = PlayerDoc(**(await self.db.get_player("h")))
        self.assertEqual(fresh_hunt.state, "空闲")
        self.assertEqual(fresh_hunt.ext["occupation_exp"], 30 * 100)
        self.assertTrue(await self.inventory("h"))

        fresh_idle = PlayerDoc(**(await self.db.get_player("i")))
        self.assertEqual(fresh_idle.state, "空闲")

        self.assertEqual([channel for channel, _ in self.pushes], ["game", "game"])
        texts = [text for _, text in self.pushes]
        self.assertTrue(texts[0].startswith("道友p\n") and "采药归来" in texts[0])
        self.assertTrue(texts[1].startswith("道友h\n") and "【狩猎归来】" in texts[1])

    async def test_legacy_action_recovers_deadline_when_start_and_duration_exist(self):
        legacy = hunter("old", "旧档", realm_index=21, state="采药中", state_start=self.clock.value - 43_200,
                        ext={"occupation": "采药师", "occupation_level": 1,
                             "action_minutes": 720, "action_time_multiplier": 1.0})
        await self.save(legacy)
        await self.host._settle_due_occupations()
        fresh = PlayerDoc(**(await self.db.get_player("old")))
        self.assertEqual(fresh.state, "空闲")
        self.assertEqual(fresh.ext["occupation_exp"], 720 * 10)
        self.assertTrue(await self.inventory("old"))

    async def test_two_connections_settle_one_shared_database_action_once(self):
        """Source contract: BEGIN IMMEDIATE owns reread, settlement, and inventory commit."""
        doc = self.working("shared", "采药中", 720, ends_in=-60, start_ago=43_200.0)
        await self.save(doc)

        second_db = DataBase(self.db.db_path)
        await second_db.connect()
        self.addAsyncCleanup(second_db.close)
        methods, states = load_plugin_methods(self.clock)
        second_pushes: list[tuple[str, str]] = []
        second_host = SimpleNamespace(
            db=second_db, occ_exp_table=EXP_TABLE, _OCCUPATION_STATES=states,
            _ensure_occ=self.host._ensure_occ,
        )

        @contextlib.asynccontextmanager
        async def second_pl_lock(uid: str):
            yield

        async def second_push(channel: str, text: str) -> None:
            second_pushes.append((channel, text))

        second_host._pl_lock = second_pl_lock
        second_host._push_to_subscribers = second_push
        for name, method in methods.items():
            setattr(second_host, name, MethodType(method, second_host))

        await asyncio.gather(
            self.host._settle_due_occupations(),
            second_host._settle_due_occupations(),
        )

        fresh = PlayerDoc(**(await self.db.get_player("shared")))
        self.assertEqual(fresh.state, "空闲")
        self.assertEqual(fresh.ext["occupation_exp"], 720 * 10)
        self.assertTrue(await self.inventory("shared"))
        self.assertEqual(len(self.pushes) + len(second_pushes), 1)

    async def test_two_connections_manually_finish_one_shared_action_once(self):
        """Draft contract: manual action, reward, and inventory commit are serialized together."""
        doc = self.working("manual-shared", "狩猎中", 30, ends_in=+600,
                           start_ago=3600.0, job="猎户")
        await self.save(doc)

        second_db = DataBase(self.db.db_path)
        await second_db.connect()
        self.addAsyncCleanup(second_db.close)
        methods, states = load_plugin_methods(self.clock)
        second_host = SimpleNamespace(
            db=second_db, occ_exp_table=EXP_TABLE, _OCCUPATION_STATES=states,
        )
        second_host._ensure_occ = self.host._ensure_occ

        async def second_require_player(event):
            raw = await second_db.get_player(event.uid)
            return (PlayerDoc(**raw), None) if raw else (None, "missing")

        second_host._require_player = second_require_player
        for name, method in methods.items():
            setattr(second_host, name, MethodType(method, second_host))

        event_a = SimpleNamespace(uid="manual-shared", plain_result=lambda text: text)
        event_b = SimpleNamespace(uid="manual-shared", plain_result=lambda text: text)

        async def collect(host, event):
            return [result async for result in host._source_task_finish(
                event, "狩猎", "猎户", "hunt")]

        first_result, second_result = await asyncio.gather(
            collect(self.host, event_a), collect(second_host, event_b))

        fresh = PlayerDoc(**(await self.db.get_player("manual-shared")))
        self.assertEqual(fresh.state, "空闲")
        self.assertEqual(fresh.ext["occupation_exp"], 30 * 100)
        self.assertNotIn("action_minutes", fresh.ext)
        self.assertNotIn("action_ends_at", fresh.ext)
        self.assertEqual(sum("【狩猎归来】" in result for result in first_result + second_result), 1)
        self.assertTrue(await self.inventory("manual-shared"))

    async def test_two_connections_manually_finish_plant_and_mine_once(self):
        cases = (("manual-plant", "采药中", "采药师", "采药"),
                 ("manual-mine", "采矿中", "采矿师", "采矿"))
        for uid, state, job, action in cases:
            with self.subTest(action=action):
                await self.save(self.working(uid, state, 720, ends_in=-60,
                                             start_ago=43_200.0, job=job))
                second_db = DataBase(self.db.db_path)
                await second_db.connect()
                self.addAsyncCleanup(second_db.close)
                methods, _states = load_plugin_methods(self.clock)
                second_host = SimpleNamespace(db=second_db)

                async def second_require_player(event):
                    raw = await second_db.get_player(event.uid)
                    return (PlayerDoc(**raw), None) if raw else (None, "missing")

                second_host._require_player = second_require_player
                for name, method in methods.items():
                    setattr(second_host, name, MethodType(method, second_host))

                event_a = SimpleNamespace(uid=uid, plain_result=lambda text: text)
                event_b = SimpleNamespace(uid=uid, plain_result=lambda text: text)
                first_result, second_result = await asyncio.gather(
                    self.host._occupation_task_finish(event_a, action),
                    second_host._occupation_task_finish(event_b, action),
                )
                fresh = PlayerDoc(**(await self.db.get_player(uid)))
                self.assertEqual(fresh.state, "空闲")
                self.assertEqual(fresh.ext["occupation_exp"], 720 * 10)
                self.assertEqual(sum("归来" in result for result in
                                     (first_result, second_result)), 1)
                self.assertTrue(await self.inventory(uid))

    async def test_dispatch_settles_every_production_state(self):
        cases = {
            "采药中": "采药师", "采矿中": "采矿师", "狩猎中": "猎户",
            "寻源中": "源师", "地脉引气中": "源地师", "寻脉定源中": "源天师",
        }
        for index, (state, job) in enumerate(cases.items()):
            with self.subTest(state=state):
                doc = self.working(f"u{index}", state, 60, ends_in=-60, job=job)
                settled, items, lines = self.host._settle_occupation_action(doc)
                self.assertIsNotNone(settled)
                self.assertEqual(settled.state, "空闲")
                self.assertTrue(lines)
                self.assertIsInstance(items, dict)

    async def test_non_hunter_hunt_is_fined_like_original(self):
        await self.save(hunter("n", "散修", stones=5000, ext={"occupation": "采药师"}))

        event = SimpleNamespace(uid="n", message_str="#狩猎 60",
                                plain_result=lambda text: text)
        results = [r async for r in self.host._source_task_start(
            event, "#狩猎", "猎户", "60")]

        self.assertEqual(results, ["你的狩猎许可证呢？盗猎是吧？罚款2000灵石。"])
        fresh = PlayerDoc(**(await self.db.get_player("n")))
        self.assertEqual(fresh.stones, 3000)
        self.assertNotIn("action_ends_at", fresh.ext)

    async def test_hunter_can_start_hunt_with_expected_schedule(self):
        await self.save(hunter("j", "猎户甲", ext={"occupation": "猎户"}))

        event = SimpleNamespace(uid="j", message_str="#狩猎 60",
                                plain_result=lambda text: text)
        results = [r async for r in self.host._source_task_start(
            event, "#狩猎", "猎户", "60")]

        self.assertTrue(any("现在开始狩猎中60分钟" in text for text in results))
        fresh = PlayerDoc(**(await self.db.get_player("j")))
        self.assertEqual(fresh.state, "狩猎中")
        self.assertIn("action_ends_at", fresh.ext)
