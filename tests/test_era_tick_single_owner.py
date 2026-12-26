from __future__ import annotations

import asyncio
import copy
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import era as era_mod, era_schedule
from plugin_test_support import load_plugin_entrypoint


class EraTickDatabase:
    def __init__(self, era_state, calamity_state=None):
        self.era_state = copy.deepcopy(era_state)
        self.calamity_state = copy.deepcopy(calamity_state or {})
        self.era_saves = []

    async def get_era(self):
        return copy.deepcopy(self.era_state)

    async def save_era(self, state):
        self.era_state = copy.deepcopy(state)
        self.era_saves.append(copy.deepcopy(state))

    async def get_calamity(self):
        return copy.deepcopy(self.calamity_state)

    async def save_calamity(self, state):
        self.calamity_state = copy.deepcopy(state)


def plugin_module():
    return load_plugin_entrypoint("era_tick_single_owner")[0]


class EraTickSingleOwnerTests(unittest.IsolatedAsyncioTestCase):
    async def _run_loop(self, plugin, iterations=1):
        calls = 0
        loaded_main = plugin._main_module

        async def fake_boundary():
            nonlocal calls
            calls += 1
            if calls > iterations:
                raise asyncio.CancelledError()
            span, _years = plugin._era_tick_args()
            plugin._now = era_schedule.next_wakeup(plugin._now, int(span)) + 30

        plugin._wait_for_era_boundary = fake_boundary
        with \
                patch.object(loaded_main.time, "time", side_effect=lambda: plugin._now):
            await plugin._era_push_loop()

    async def test_era_state_read_does_not_consume_or_persist_tick(self):
        now = time.time()
        state = era_mod.default_state(now)
        state["last_tick_slot"] -= 1
        db = EraTickDatabase(state)
        loaded_main = plugin_module()
        plugin = object.__new__(loaded_main.ZhutianPlugin)
        plugin.db = db
        original_tick = loaded_main.era_mod.tick

        def fail_if_called(*_args, **_kwargs):
            raise AssertionError("read-only era state must not consume a tick")

        loaded_main.era_mod.tick = fail_if_called
        try:
            result = await plugin._era_state()
        finally:
            loaded_main.era_mod.tick = original_tick

        self.assertEqual(result["years_total"], 0)
        self.assertEqual(db.era_state["years_total"], 0)
        self.assertEqual(db.era_saves, [])

    async def test_wall_clock_loop_claims_and_sends_one_notice_for_current_slot(self):
        loaded_main = plugin_module()
        now = time.time()
        state = era_schedule.initialize(era_mod.default_state(now), now, 7200)
        state["push_state"] = {
            "era_key": era_mod.era_key(state), "pushed_years": 0, "pending": []}
        db = EraTickDatabase(state, {"realm_event": {"last_processed_world_year": -1}})
        plugin = object.__new__(loaded_main.ZhutianPlugin)
        plugin._main_module = loaded_main
        plugin._now = now
        plugin.db = db
        plugin._era_tick_lock = asyncio.Lock()
        plugin._night_quiet = lambda _now: False
        plugin._night_quiet_settings = lambda: (False, 0, 8, 8)
        plugin._era_tick_args = lambda: (7200.0, 1000)
        plugin._val = lambda _key, default: default
        effects = []
        attempts = []

        async def realm_effect(year, _now, notify=True):
            effects.append(("realm", year, notify))
            cal = await db.get_calamity()
            cal.setdefault("realm_event", {})["last_processed_world_year"] = year
            await db.save_calamity(cal)
            return ""

        async def xiangu_effect(**kwargs):
            effects.append(("xiangu", kwargs["world_year"], kwargs["scheduled"]))
            return {}, {}, ""

        async def broadcast(text):
            attempts.append(text)
            return True

        async def empty(*_args, **_kwargs):
            return []

        plugin._realm_event_era_tick = realm_effect
        plugin._xg_world = xiangu_effect
        plugin._flush_pending_realm_event_broadcasts = empty
        plugin._bz_tick_and_notify = empty
        plugin._flush_xiangu_lifecycle_notice = empty
        plugin._era_broadcast = broadcast
        plugin._push_to_subscribers = empty
        plugin._dark_world_tick = empty
        plugin._forbidden_event_tick = empty

        await self._run_loop(plugin, iterations=1)

        self.assertEqual(db.era_state["years_total"], 1000)
        self.assertEqual(effects, [("realm", 1000, True), ("xiangu", 1000, True)])
        self.assertEqual(len(attempts), 1)
        self.assertIn("时代自动推进 1000 年", attempts[0])
        self.assertEqual(db.era_state["push_state"]["pending"], [])

    async def test_world_side_effect_failure_does_not_replay_failed_era_notice(self):
        loaded_main = plugin_module()
        now = time.time()
        state = era_schedule.initialize(era_mod.default_state(now), now, 7200)
        state["push_state"] = {
            "era_key": era_mod.era_key(state), "pushed_years": 0, "pending": []}
        db = EraTickDatabase(state)
        plugin = object.__new__(loaded_main.ZhutianPlugin)
        plugin._main_module = loaded_main
        plugin._now = now
        plugin.db = db
        plugin._era_tick_lock = asyncio.Lock()
        plugin._night_quiet = lambda _now: False
        plugin._night_quiet_settings = lambda: (False, 0, 8, 8)
        plugin._era_tick_args = lambda: (7200.0, 1000)
        plugin._val = lambda _key, default: default
        attempts = []

        async def broken_world(**_kwargs):
            raise NameError("simulated Xiangu lifecycle failure")

        async def broadcast(text):
            attempts.append(text)
            return False

        async def empty(*_args, **_kwargs):
            return []

        plugin._realm_event_era_tick = empty
        plugin._xg_world = broken_world
        plugin._flush_pending_realm_event_broadcasts = empty
        plugin._bz_tick_and_notify = empty
        plugin._flush_xiangu_lifecycle_notice = empty
        plugin._era_broadcast = broadcast
        plugin._push_to_subscribers = empty
        plugin._dark_world_tick = empty
        plugin._forbidden_event_tick = empty

        await self._run_loop(plugin, iterations=1)

        self.assertEqual(db.era_state["years_total"], 1000)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(db.era_state["push_state"]["pending"], [])


if __name__ == "__main__":
    unittest.main()
