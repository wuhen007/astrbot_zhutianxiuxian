"""Daily claim, monotonic route ACKs and durable Dark Revolt persistence."""

import asyncio
import copy
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from core import dark_revolt_schedule as schedule
from infra.db import DataBase


class DarkRevoltOutboxDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "outbox.sqlite"
        self.db = DataBase(self.path)
        self.addAsyncCleanup(self.db.close)
        await self.db.connect()
        self.day = "2026-12-03"
        self.record = schedule.outbox_record("原始公告", [("qq", "g1"), ("qq", "g2")], 1, "e1")
        async with self.db.transaction():
            self.assertTrue(await self.db.claim_dark_revolt_schedule(self.day, self.record))

    async def test_duplicate_day_and_skip_cannot_replace_started_event_snapshot(self):
        other = schedule.outbox_record("另一公告", [("qq", "g3")], 2, "e2")
        async with self.db.transaction():
            self.assertFalse(await self.db.claim_dark_revolt_schedule(self.day, other))
        await self.db.update_dark_revolt_schedule(self.day, {"status": "skipped_active", "at": 9})
        await self.db.update_dark_revolt_schedule(self.day, other)
        actual = await self.db.get_dark_revolt_schedule(self.day)
        self.assertEqual(actual["status"], "started")
        self.assertEqual(actual["event_id"], "e1")
        self.assertEqual(actual["message"], "原始公告")
        self.assertEqual(set(actual["delivery"]), {"qq:g1", "qq:g2"})

    async def test_stale_route_snapshots_merge_without_regressing_terminal_ack(self):
        self.assertTrue(await self.db.claim_dark_revolt_notice_route(self.day, "qq:g1"))
        first = await self.db.get_dark_revolt_schedule(self.day)
        self.assertTrue(await self.db.claim_dark_revolt_notice_route(self.day, "qq:g2"))
        second = await self.db.get_dark_revolt_schedule(self.day)
        await asyncio.gather(
            self.db.ack_dark_revolt_notice_route(
                self.day, "qq:g1", "sent", claim_token=first["delivery"]["qq:g1"]["claim_token"]),
            self.db.ack_dark_revolt_notice_route(
                self.day, "qq:g2", "sent", claim_token=second["delivery"]["qq:g2"]["claim_token"]),
        )
        await self.db.update_dark_revolt_schedule(self.day, self.record)
        actual = await self.db.get_dark_revolt_schedule(self.day)
        self.assertEqual([actual["delivery"][key]["status"] for key in ("qq:g1", "qq:g2")], ["sent", "sent"])
        self.assertEqual(actual["notice_status"], "complete")
        self.assertEqual(await self.db.pending_dark_revolt_notices(), [])
        # An outside reader sees committed ACKs immediately, not a lingering implicit transaction.
        observer = sqlite3.connect(self.path)
        try:
            self.assertEqual(observer.execute(
                "SELECT notice_status FROM dark_revolt_schedule WHERE day_key=?", (self.day,)
            ).fetchone()[0], "complete")
        finally:
            observer.close()

    async def test_route_reservation_is_once_and_recovery_marks_expired_claim_uncertain(self):
        results = await asyncio.gather(self.db.claim_dark_revolt_notice_route(self.day, "qq:g1"),
                                       self.db.claim_dark_revolt_notice_route(self.day, "qq:g1"))
        self.assertEqual(sorted(results), [False, True])
        actual = await self.db.get_dark_revolt_schedule(self.day)
        self.assertEqual(actual["delivery"]["qq:g1"]["status"], "sending")
        self.assertEqual(actual["delivery"]["qq:g2"]["status"], "pending")
        claim_token = actual["delivery"]["qq:g1"]["claim_token"]
        # An unrelated stale pending snapshot cannot steal the live sender lease.
        await self.db.update_dark_revolt_schedule(self.day, self.record)
        actual = await self.db.get_dark_revolt_schedule(self.day)
        self.assertEqual(actual["delivery"]["qq:g1"]["status"], "sending")
        self.assertEqual(actual["delivery"]["qq:g1"]["claim_token"], claim_token)
        # A superseded/foreign token still cannot ACK the live lease.
        self.assertFalse(await self.db.ack_dark_revolt_notice_route(
            self.day, "qq:g1", "sent", claim_token="stale-token"),
            "a superseded claim token must not authorize route ACK")
        await self.db.conn.execute(
            "UPDATE dark_revolt_schedule SET doc=? WHERE day_key=?",
            (__import__("json").dumps({**actual, "delivery": {
                **actual["delivery"], "qq:g1": {
                    **actual["delivery"]["qq:g1"], "lease_until": 0}}}), self.day),
        )
        await self.db.conn.commit()
        self.assertTrue(await self.db.recover_dark_revolt_notice_routes(self.day))
        actual = await self.db.get_dark_revolt_schedule(self.day)
        self.assertEqual(actual["delivery"]["qq:g1"]["status"], "uncertain")
        self.assertFalse(await self.db.claim_dark_revolt_notice_route(self.day, "qq:g1"))
        self.assertNotIn("qq:g1", {route[0] for route in schedule.pending_routes(actual)})

    async def test_failed_claim_transaction_rolls_back_daily_marker(self):
        other_day = "2026-12-04"
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            async with self.db.transaction():
                self.assertTrue(await self.db.claim_dark_revolt_schedule(other_day, self.record))
                raise RuntimeError("rollback")
        self.assertIsNone(await self.db.get_dark_revolt_schedule(other_day))

    async def test_scheduled_start_api_owns_transaction_only_when_needed(self):
        state = {"event_id": "e2", "alive": True}
        calamity = {}
        schedule_record = schedule.outbox_record("scheduled", [], 2, "e2")

        # Standalone calls persist their atomic event/day/world snapshot.
        self.assertTrue(await self.db.claim_scheduled_dark_revolt(
            "2026-12-04", schedule_record, state, calamity, expected_event_id=None))
        self.assertEqual((await self.db.get_dark_revolt_schedule("2026-12-04"))["event_id"], "e2")
        self.assertEqual((await self.db.get_dark_revolt())["event_id"], "e2")

        # A caller-owned transaction retains rollback control over all three records.
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            async with self.db.transaction(immediate=True):
                self.assertTrue(await self.db.claim_scheduled_dark_revolt(
                    "2026-12-05", {**schedule_record, "event_id": "e3"},
                    {"event_id": "e3", "alive": True}, {}, expected_event_id="e2"))
                raise RuntimeError("rollback")
        self.assertIsNone(await self.db.get_dark_revolt_schedule("2026-12-05"))
        self.assertEqual((await self.db.get_dark_revolt())["event_id"], "e2")

    async def test_battle_state_reopens_only_after_matching_completed_event(self):
        first = {"event_id": "battle:1", "alive": True, "health": 100}
        second = {"event_id": "battle:2", "alive": True, "health": 200}
        self.assertTrue(await self.db.save_dark_revolt_if_absent(first))
        self.assertFalse(await self.db.save_dark_revolt_if_absent(second))
        self.assertEqual(await self.db.get_dark_revolt(), first)
        await self.db.save_dark_revolt({**first, "alive": False, "health": 0})
        self.assertFalse(await self.db.save_dark_revolt_if_absent(second, "stale-event"))
        self.assertTrue(await self.db.save_dark_revolt_if_absent(second, "battle:1"))
        self.assertEqual(await self.db.get_dark_revolt(), second)

    async def test_state_and_settlement_follow_outer_transaction_rollback(self):
        first = {"event_id": "battle:1", "alive": True}
        await self.db.save_dark_revolt(first)
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            async with self.db.transaction(immediate=True):
                await self.db.save_dark_revolt({**first, "alive": False})
                await self.db.save_dark_revolt_settlement("battle:1", {"winner": "u"})
                raise RuntimeError("rollback")
        self.assertEqual(await self.db.get_dark_revolt(), first)
        self.assertIsNone(await self.db.get_dark_revolt_settlement("battle:1"))
        await self.db.save_dark_revolt_settlement("battle:1", {"winner": "u"})
        self.assertEqual(await self.db.get_dark_revolt_settlement("battle:1"), {"winner": "u"})

    async def test_unresolved_group_routes_resolve_without_erasing_acks(self):
        record = {**self.record, "unresolved_groups": ["g3"]}
        await self.db.update_dark_revolt_schedule(self.day, record)
        await self.db.register_qq_group("qq", "g3")
        await self.db.register_qq_group("onebot", "g3")
        await self.db.register_qq_group("qq", "other")
        routes = await self.db.registered_group_routes(["g3", "g3"])
        self.assertEqual(routes, [("onebot", "g3"), ("qq", "g3")])
        self.assertEqual(await self.db.registered_group_routes([]), [])
        self.assertTrue(await self.db.replace_dark_revolt_unresolved_routes(self.day, "g3", routes))
        self.assertFalse(await self.db.replace_dark_revolt_unresolved_routes(self.day, "g3", routes))
        actual = await self.db.get_dark_revolt_schedule(self.day)
        self.assertEqual(actual["unresolved_groups"], [])
        self.assertEqual(set(actual["delivery"]), {"qq:g1", "qq:g2", "qq:g3", "onebot:g3"})

    async def test_competing_connections_claim_each_day_and_route_once(self):
        second = DataBase(self.path)
        await second.connect()
        self.addAsyncCleanup(second.close)
        results = await asyncio.gather(
            self.db.claim_dark_revolt_schedule("2026-12-04", self.record),
            second.claim_dark_revolt_schedule("2026-12-04", self.record),
        )
        self.assertEqual(sorted(results), [False, True])
        results = await asyncio.gather(
            self.db.claim_dark_revolt_notice_route(self.day, "qq:g1"),
            second.claim_dark_revolt_notice_route(self.day, "qq:g1"),
        )
        self.assertEqual(sorted(results), [False, True])

    async def test_standalone_write_failure_does_not_leave_a_writer_transaction(self):
        for call in (
            lambda: self.db.save_dark_revolt_if_absent({"event_id": "e2"}),
            lambda: self.db.claim_dark_revolt_schedule("2026-12-04", self.record),
            lambda: self.db.update_dark_revolt_schedule(self.day, self.record),
        ):
            with self.subTest(call=call):
                with mock.patch("infra.db.json.dumps", side_effect=ValueError("serialize failure")):
                    with self.assertRaisesRegex(ValueError, "serialize failure"):
                        await call()
                self.assertFalse(self.db.conn.in_transaction)


if __name__ == "__main__":
    unittest.main()
