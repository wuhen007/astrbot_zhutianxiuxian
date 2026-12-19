"""Regression coverage for addiction settlement save and notification behavior."""

import asyncio
import copy
from contextlib import asynccontextmanager
import importlib
from pathlib import Path
import random
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_addiction_auto_settlement import _load_plugin_main


class AddictionRegressionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = _load_plugin_main()

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = self.main.DataBase(Path(self.temp.name) / "regressions.sqlite")
        await self.db.connect()
        self.plugin = self.main.ZhutianPlugin.__new__(self.main.ZhutianPlugin)
        self.plugin.db = self.db
        self.plugin.drop_pool = []
        self.plugin.item_index = {}
        self.plugin.content = SimpleNamespace(table=lambda _name: [])
        self.plugin._allowed = lambda _event: True
        self.locks = {}

        @asynccontextmanager
        async def lock(uid):
            async with self.locks.setdefault(str(uid), asyncio.Lock()):
                yield

        self.plugin._pl_lock = lock
        self.plugin._stats = lambda _doc: SimpleNamespace(
            atk=100, defense=50, hp=100, bao=0.0, speed=100,
            crit_damage=None, action_bar=0)
        self.plugin._hp_pair = lambda _doc: (100, 100)
        self.notifications = []
        self.broadcasts = []

        async def notify(rec, text):
            self.notifications.append((dict(rec), text))
            return True

        async def broadcast(*args):
            self.broadcasts.append(args)

        async def require_player(_event):
            return self.main.PlayerDoc(**await self.db.get_player("player-1")), None

        async def dead_planes():
            return {}

        self.plugin._notify_addiction_result = notify
        self.plugin._push_to_group = broadcast
        self.plugin._push_to_subscribers = broadcast
        self.plugin._require_player = require_player
        self.plugin._dead_planes = dead_planes
        self.plugin._plane_data = lambda: {}
        self.plugin._rev_treasure_candidates = lambda _cal: []
        self.plugin._tianjiao_rows = lambda: []
        self.event = SimpleNamespace(
            get_sender_id=lambda: "player-1",
            get_platform_id=lambda: "test-platform",
            get_group_id=lambda: "group-1",
            plain_result=lambda text: text,
        )

    async def asyncTearDown(self):
        await self.db.close()
        self.temp.cleanup()

    async def save(self, **kwargs):
        doc = self.main.PlayerDoc(uid="player-1", name="道友", **kwargs)
        await self.db.save_player(doc.model_dump())
        return doc

    async def claim(self):
        async def consume():
            return [result async for result in self.plugin.handle_addict_claim(self.event)]
        return await asyncio.wait_for(consume(), 3)

    def ordinary_record(self, rounds=3):
        rec = self.main.addict.make("青冥山", 1, now=1000.0)
        rec.update(rounds=rounds, total_count=rounds, interval=60.0,
                   next_settle_time=1060.0, end=1000.0 + rounds * 60,
                   end_time=1000.0 + rounds * 60,
                   platform_id="test-platform", group_id="group-1", user_id="player-1")
        return rec

    @staticmethod
    def simulate(rec, _base, hp, _bao, _pool, _rng, now, **kwargs):
        out = copy.deepcopy(rec)
        done = int(out.get("settled_count", 0)) + 1
        out.update(done=done, settled_count=done, status="died" if done == 2 else "running")
        out["next_settle_time"] = out["start"] + (done + 1) * out["interval"]
        out["stones"] = int(out.get("stones", 0)) + 10
        out["exp"] = int(out.get("exp", 0)) + 20
        out["xiuwei_gained"] = out["exp"]
        out["xueqi_gained"] = int(out.get("xueqi_gained", 0)) + 5
        out["items_gained"] = {"灵草": done}
        out["items"] = {"灵草": done}
        out["log"] = ["战败" if done == 2 else "通过"]
        if done == 2:
            out.update(deaths=1, death_count=1, end=now, end_time=now, settled_at=now)
        return out, max(0, hp - 10), {
            "stones": 10, "exp": 20, "xueqi": 5, "items": {"灵草": 1},
            "fled": done == 2, "log": out["log"][-1],
        }

    async def test_claim_prefers_latest_plane_result_over_stale_ordinary_record(self):
        rec = self.ordinary_record()
        latest = {"receipt": "plane:run-2", "kind": "遮天位面", "place": "荒古禁地",
                  "ended_at": 5000.0, "status": "completed", "text": "荒古禁地沉迷已完成"}
        await self.save(state="沉迷中", state_start=1000.0,
                        ext={"addiction": rec, "last_addiction_settlement": latest})
        self.assertEqual(await self.claim(), [latest["text"]])
        saved = await self.db.get_player("player-1")
        self.assertNotIn("addiction", saved["ext"])
        self.assertEqual(saved["state"], "空闲")
        self.assertEqual(saved["ext"]["addiction_history"][0]["status"], "superseded")
        self.assertEqual(await self.claim(), [latest["text"]])
        self.assertEqual(await self.db.get_inventory("player-1"), {})

    async def test_new_ordinary_run_is_not_deleted_by_older_plane_result(self):
        rec = self.ordinary_record()
        latest = {"ended_at": 500.0, "text": "旧荒古禁地结算"}
        await self.save(state="沉迷中", state_start=1000.0,
                        ext={"addiction": rec, "last_addiction_settlement": latest})
        with patch.object(self.main.time, "time", return_value=1001.0):
            replies = await self.claim()
        self.assertIn("青冥山", replies[0])
        self.assertIn("addiction", (await self.db.get_player("player-1"))["ext"])

    async def test_due_rounds_notify_only_once_after_terminal_loss_and_keep_rewards(self):
        rec = self.ordinary_record()
        await self.save(stones=100, exp=5, state="沉迷中", state_start=1000.0,
                        ext={"hp": 100, "addiction": rec})
        with patch.object(self.main.addict, "simulate_round", side_effect=self.simulate):
            terminal, _ = await asyncio.wait_for(
                self.plugin._settle_ordinary_addiction("player-1", 1061.0), 3)
            self.assertFalse(terminal)
            self.assertEqual(len(self.notifications), 0)
            duplicate, _ = await self.plugin._settle_ordinary_addiction("player-1", 1061.0)
            self.assertFalse(duplicate)
            self.assertEqual(len(self.notifications), 0)
            terminal, text = await asyncio.wait_for(
                self.plugin._settle_ordinary_addiction("player-1", 1121.0), 3)
            self.assertTrue(terminal)
            self.assertIn("战败", text)
            await self.plugin._settle_ordinary_addiction("player-1", 2000.0)
        self.assertEqual(len(self.notifications), 1)
        self.assertTrue(all(origin["user_id"] == "player-1" for origin, _ in self.notifications))
        self.assertIn("+20", self.notifications[0][1])
        self.assertIn("+40", self.notifications[0][1])
        saved = await self.db.get_player("player-1")
        self.assertEqual(saved["stones"], 120)
        self.assertEqual(saved["exp"], 45)
        self.assertNotIn("addiction", saved["ext"])
        self.assertEqual(await self.db.get_inventory("player-1"), {"灵草": 2})

    async def test_notification_failure_is_persisted_then_retried_without_second_reward(self):
        rec = self.ordinary_record()
        await self.save(stones=100, ext={"hp": 100, "addiction": rec})
        attempts = []

        async def fails_then_succeeds(origin, text):
            attempts.append((origin, text))
            return len(attempts) >= 2

        self.plugin._notify_addiction_result = fails_then_succeeds
        with patch.object(self.main.time, "time", return_value=2000.0), \
                patch.object(self.main.addict, "simulate_round", side_effect=self.simulate):
            await self.plugin._settle_ordinary_addiction("player-1", 1061.0)
            saved = await self.db.get_player("player-1")
            self.assertNotIn("addiction_round_notifications_pending", saved["ext"])
            self.assertEqual(attempts, [], "intermediate rounds must not send notices")
            await self.plugin._settle_ordinary_addiction("player-1", 1121.0)
            saved = await self.db.get_player("player-1")
            pending = saved["ext"]["addiction_round_notifications_pending"]
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["attempts"], 1)
            self.assertGreater(pending[0]["next_attempt_at"], 2000.0)
            await self.plugin._deliver_addiction_round_notifications("player-1")
            self.assertEqual(len(attempts), 1)
        with patch.object(self.main.time, "time", return_value=2031.0):
            self.assertTrue(await self.plugin._deliver_addiction_round_notifications("player-1"))
            self.assertTrue(await self.plugin._deliver_addiction_round_notifications("player-1"))
        saved = await self.db.get_player("player-1")
        self.assertEqual(len(attempts), 2)
        self.assertNotIn("addiction_round_notifications_pending", saved["ext"])
        self.assertEqual(saved["stones"], 120)
        self.assertEqual(await self.db.get_inventory("player-1"), {"灵草": 2})

    async def test_save_failure_rolls_back_round_before_any_notification(self):
        rec = self.ordinary_record()
        await self.save(stones=100, exp=5, ext={"hp": 100, "addiction": rec})
        original_save = self.db.save_player

        async def fail_queued_save(data):
            if data["ext"].get("addiction_round_notifications_pending"):
                raise RuntimeError("injected persistence failure")
            return await original_save(data)

        with patch.object(self.main.addict, "simulate_round", side_effect=self.simulate), \
                patch.object(self.db, "save_player", side_effect=fail_queued_save):
            terminal, _ = await self.plugin._settle_ordinary_addiction("player-1", 1061.0)
            self.assertFalse(terminal)
            self.assertEqual((await self.db.get_player("player-1"))["stones"], 110)
            with self.assertRaisesRegex(RuntimeError, "injected persistence"):
                await self.plugin._settle_ordinary_addiction("player-1", 1121.0)
        saved = await self.db.get_player("player-1")
        self.assertEqual(saved["stones"], 110)
        self.assertEqual(saved["ext"]["addiction"]["settled_count"], 1)
        self.assertEqual(await self.db.get_inventory("player-1"), {"灵草": 1})
        self.assertEqual(self.notifications, [])
        with patch.object(self.main.addict, "simulate_round", side_effect=self.simulate):
            terminal, _ = await self.plugin._settle_ordinary_addiction("player-1", 1121.0)
            self.assertTrue(terminal)
        self.assertEqual((await self.db.get_player("player-1"))["stones"], 120)
        self.assertEqual(len(self.notifications), 1)

    async def test_plane_background_then_manual_claim_do_not_repeat_notification_or_rewards(self):
        action = {"kind": "遮天位面", "place": "荒古禁地", "start_at": 1000.0,
                  "rounds_total": 1, "rounds_done": 0, "settlement_seed": "run-1",
                  "platform_id": "test-platform", "group_id": "group-1", "user_id": "player-1"}
        await self.save(exp=5, ext={"plane_addiction": action})

        def settle(doc, now, rng, **kwargs):
            self.assertEqual(doc.ext["plane_addiction"]["place"], "荒古禁地")
            doc.ext.pop("plane_addiction")
            doc.exp += 20
            return True, "荒古禁地通过，本次沉迷完成", {"灵草": 1}

        with patch.object(self.main.dungeon, "settle_plane_addiction", side_effect=settle):
            await asyncio.wait_for(self.plugin._settle_due_dungeon_actions(), 3)
            first_notifications = len(self.notifications) + len(self.broadcasts)
            replies = await self.claim()
            await asyncio.wait_for(self.plugin._settle_due_dungeon_actions(), 3)
        self.assertIn("荒古禁地", replies[0])
        self.assertEqual(first_notifications, 1, "background must send one @ notice, not an extra group copy")
        self.assertEqual(len(self.notifications) + len(self.broadcasts), 1)
        self.assertEqual((await self.db.get_player("player-1"))["exp"], 25)
        self.assertEqual(await self.db.get_inventory("player-1"), {"灵草": 1})

    async def test_manual_plane_claim_then_background_does_not_repeat_settlement(self):
        action = {"kind": "遮天位面", "place": "荒古禁地", "start_at": 1000.0,
                  "rounds_total": 1, "rounds_done": 0, "settlement_seed": "run-manual",
                  "platform_id": "test-platform", "group_id": "group-1", "user_id": "player-1"}
        await self.save(exp=5, ext={"plane_addiction": action})

        def settle(doc, now, rng, **kwargs):
            doc.ext.pop("plane_addiction")
            doc.exp += 20
            return True, "荒古禁地战败中断", {"灵草": 1}

        with patch.object(self.main.dungeon, "settle_plane_addiction", side_effect=settle) as runner:
            replies = await self.claim()
            await asyncio.wait_for(self.plugin._settle_due_dungeon_actions(), 3)
            repeated = await self.claim()
        self.assertEqual(runner.call_count, 1)
        self.assertIn("荒古禁地", replies[0])
        self.assertIn("战败", repeated[0])
        self.assertEqual(len(self.notifications) + len(self.broadcasts), 1)
        self.assertEqual((await self.db.get_player("player-1"))["exp"], 25)
        self.assertEqual(await self.db.get_inventory("player-1"), {"灵草": 1})

    async def test_claim_does_not_resurrect_a_previously_delivered_pending_notice(self):
        doc = await self.save(ext={"forbidden_trip": {
            "kind": "forbidden", "name": "禁地甲", "addict": True, "start_at": 1000.0,
            "rounds_total": 1, "rounds_done": 0, "end_at": 1000.0,
            "platform_id": "test-platform", "group_id": "group-1", "user_id": "player-1"}})
        self.plugin._queue_addiction_round_notification(
            doc, {"platform_id": "test-platform", "group_id": "group-1", "user_id": "player-1"},
            "prior-round", "上一轮通知")
        await self.db.save_player(doc.model_dump())
        fl_mod = importlib.import_module(self.main.__package__ + ".core.forbidden_land")

        def settle(actor, now, rng):
            actor.ext.pop("forbidden_trip")
            return True, "禁地甲已通过", {"灵草": 1}

        with patch.object(fl_mod, "settle", side_effect=settle):
            replies = await self.claim()
        self.assertIn("禁地甲", replies[0])
        notices = [text for _, text in self.notifications]
        self.assertEqual(notices.count("上一轮通知"), 1,
                         "claim must not save its stale snapshot and resurrect an acknowledged notice")
        self.assertEqual(len(notices), 2)
        self.assertNotIn("addiction_round_notifications_pending",
                         (await self.db.get_player("player-1"))["ext"])

    def test_true_body_addiction_slots_are_mutually_exclusive(self):
        for ext, current, expected in (
                ({"addiction": {"place": "青冥山"}}, "plane", "普通沉迷"),
                ({"plane_addiction": {"place": "荒古禁地"}}, "ordinary", "位面"),
                ({"forbidden_trip": {"addict": True}}, "plane", "禁地"),
                ({"shengxu": {"action": {"addict": True}}}, "plane", "圣墟"),
                ({"shangcang": {"action": {"addict": True}}}, "plane", "上苍")):
            with self.subTest(current=current, ext=ext):
                doc = self.main.PlayerDoc(uid="player-1", ext=ext)
                self.assertIn(expected, self.plugin._active_addiction_conflict(doc, current))


if __name__ == "__main__":
    unittest.main()
