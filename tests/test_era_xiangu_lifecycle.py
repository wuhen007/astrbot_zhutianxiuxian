"""Exercise scheduled Xiangu transitions through the actual plugin entrypoint."""

from __future__ import annotations

import asyncio
import copy
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from plugin_test_support import load_plugin_entrypoint


class LifecycleDatabase:
    def __init__(self, lifecycle):
        self.calamity_lock = asyncio.Lock()
        self.calamity_state = {"xiangu": {"lifecycle": copy.deepcopy(lifecycle)}}
        self.era_state = {"years_total": 0}
        self.saved = []

    @asynccontextmanager
    async def transaction(self, *, immediate=False):
        before = copy.deepcopy(self.calamity_state)
        try:
            yield
        except BaseException:
            self.calamity_state = before
            raise

    async def get_calamity(self):
        return copy.deepcopy(self.calamity_state)

    async def save_calamity(self, state):
        self.calamity_state = copy.deepcopy(state)
        self.saved.append(copy.deepcopy(state))

    async def get_era(self):
        return copy.deepcopy(self.era_state)

    async def save_era(self, state):
        self.era_state = copy.deepcopy(state)


class EraXianguLifecycleTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = load_plugin_entrypoint("era_real_xiangu_lifecycle")[0]

    def make_plugin(self, lifecycle):
        plugin = object.__new__(self.main.ZhutianPlugin)
        plugin.db = LifecycleDatabase(lifecycle)
        plugin._night_quiet = lambda _now: False

        async def unexpected_flush():
            raise AssertionError("scheduled lifecycle must not flush a stored notice")

        plugin._flush_xiangu_lifecycle_notice = unexpected_flush
        return plugin

    async def advance(self, plugin, year):
        cal, world, note = await plugin._xg_world(
            world_year=year, notify=False, scheduled=True,
        )
        self.assertTrue(note)
        self.assertEqual(cal["xiangu"], world)
        self.assertEqual(plugin.db.calamity_state["xiangu"], world)
        self.assertNotIn("lifecycle_notice", world)
        self.assertTrue(plugin.db.saved)
        return world, note

    async def test_closed_world_prepares_without_evaluating_closed_notice_error(self):
        plugin = self.make_plugin({
            "stage": "closed", "next_check_year": 2_000,
            "last_tick_year": 1_000, "prob": 1.0,
        })

        world, note = await self.advance(plugin, 2_000)

        self.assertEqual(world["lifecycle"]["stage"], "preparing")
        self.assertEqual(world["lifecycle"]["prep_end_year"], 3_000)
        self.assertEqual(world["lifecycle"]["last_transition"], "preparing")
        self.assertIn("花蕾现世", note)

    async def test_preparing_world_opens_with_entry_command(self):
        plugin = self.make_plugin({
            "stage": "preparing", "prep_end_year": 3_000,
            "last_tick_year": 2_000,
        })

        world, note = await self.advance(plugin, 3_000)

        self.assertEqual(world["lifecycle"]["stage"], "open")
        self.assertEqual(world["lifecycle"]["open_year"], 3_000)
        self.assertEqual(world["lifecycle"]["close_year"], 13_000)
        self.assertEqual(world["lifecycle"]["last_transition"], "opened")
        self.assertIn("门户开启", note)
        self.assertIn(self.main.CMD_XGM_ENTER, note)

    async def test_open_world_closes_with_real_emergency_command(self):
        plugin = self.make_plugin({
            "stage": "open", "open_year": 3_000, "close_year": 13_000,
            "last_tick_year": 12_000, "session": "xiangu-3000",
        })

        world, note = await self.advance(plugin, 13_000)

        self.assertEqual(world["lifecycle"]["stage"], "closed")
        self.assertEqual(world["lifecycle"]["session"], "")
        self.assertEqual(world["lifecycle"]["last_transition"], "closed")
        self.assertIn("门户关闭", note)
        self.assertIn("#紧急撤离", note)
        self.assertIn(self.main.CMD_XGM_STATUS, note)

    async def test_same_world_year_cannot_replay_transition(self):
        plugin = self.make_plugin({
            "stage": "preparing", "prep_end_year": 3_000,
            "last_tick_year": 2_000,
        })
        await self.advance(plugin, 3_000)
        saves_before = len(plugin.db.saved)

        _, world, note = await plugin._xg_world(
            world_year=3_000, notify=False, scheduled=True,
        )

        self.assertEqual(note, "")
        self.assertEqual(world["lifecycle"]["stage"], "open")
        self.assertEqual(len(plugin.db.saved), saves_before)
        self.assertNotIn("lifecycle_notice", world)


if __name__ == "__main__":
    unittest.main()
