"""Independent Trial Universe persistence and migration drafts; not executed in this batch."""

from pathlib import Path
import json
import sqlite3
import tempfile
import unittest

from infra.db import DataBase, LATEST_DB_VERSION


class TrialPlayerDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "trial.sqlite"
        self.db = DataBase(self.path)
        self.addAsyncCleanup(self.db.close)
        await self.db.connect()
        self.main = {"uid": "u", "name": "真身", "stones": 10, "exp": 20,
                     "ext": {"plane": {"current": "凡间"}}}
        await self.db.save_player(self.main)

    async def test_create_once_preserves_initial_source_revision(self):
        source_revision = await self.db.get_player_revision("u")
        self.assertIsInstance(source_revision, float)
        self.assertTrue(await self.db.create_trial_player("u", {"revision": 0, "stones": 50}, source_revision))
        self.assertFalse(await self.db.create_trial_player("u", {"revision": 0, "stones": 999}, 999))
        stored = await self.db.get_trial_player("u")
        self.assertEqual(stored["state"]["stones"], 50)
        self.assertEqual(stored["revision"], 0)
        self.assertEqual(stored["source_revision"], source_revision)
        self.assertEqual(await self.db.get_player("u"), self.main)
        self.assertIsNone(await self.db.get_player_revision("missing"))

    async def test_racing_legacy_import_keeps_the_first_independent_snapshot(self):
        import asyncio

        revision = await self.db.get_player_revision("u")
        results = await asyncio.gather(
            self.db.create_trial_player("u", {"revision": 0, "points": 10}, revision),
            self.db.create_trial_player("u", {"revision": 0, "points": 999}, revision),
        )
        self.assertEqual(sorted(results), [False, True])
        stored = await self.db.get_trial_player("u")
        self.assertIn(stored["state"]["points"], (10, 999))
        self.assertEqual(stored["source_revision"], revision)
        self.assertEqual(await self.db.get_player("u"), self.main)

    async def test_stale_cas_fails_without_overwriting_trial_or_main_save(self):
        source_revision = await self.db.get_player_revision("u")
        await self.db.create_trial_player("u", {"revision": 0, "stones": 50}, source_revision)
        self.assertTrue(await self.db.save_trial_player("u", {"revision": 1, "stones": 40}, 0))
        self.assertFalse(await self.db.save_trial_player("u", {"revision": 1, "stones": 100}, 0))
        stored = await self.db.get_trial_player("u")
        self.assertEqual(stored["state"], {"revision": 1, "stones": 40})
        self.assertEqual(stored["revision"], 1)
        self.assertEqual(await self.db.get_player_revision("u"), source_revision)
        self.assertEqual(await self.db.get_player("u"), self.main)

    async def test_cas_revision_must_advance_one_and_obeys_outer_rollback(self):
        await self.db.create_trial_player("u", {"revision": 0, "stones": 50}, 1)
        self.assertFalse(await self.db.save_trial_player("u", {"revision": 5}, 0))
        with self.assertRaisesRegex(RuntimeError, "rollback"):
            async with self.db.transaction():
                self.assertTrue(await self.db.save_trial_player("u", {"revision": 1, "stones": 1}, 0))
                raise RuntimeError("rollback")
        self.assertEqual((await self.db.get_trial_player("u"))["state"], {"revision": 0, "stones": 50})

    async def test_delete_player_bundle_clears_trial_save_together(self):
        await self.db.create_trial_player("u", {"revision": 0}, 1)
        await self.db.delete_player_bundle("u")
        self.assertIsNone(await self.db.get_trial_player("u"))
        self.assertIsNone(await self.db.get_player("u"))

    async def test_global_reset_clears_independent_trial_saves(self):
        from core.admin import INIT_TABLES
        await self.db.create_trial_player("u", {"revision": 0}, 1)
        counts = await self.db.wipe_all(INIT_TABLES)
        self.assertEqual(counts["trial_players"], 1)
        self.assertIsNone(await self.db.get_trial_player("u"))
        async with self.db.conn.execute("SELECT version FROM db_info") as cursor:
            self.assertEqual((await cursor.fetchone())[0], LATEST_DB_VERSION)

    async def test_v28_upgrade_keeps_main_and_outbox_then_creates_trial_table(self):
        async with self.db.transaction():
            await self.db.claim_dark_revolt_schedule("2026-12-03", {
                "status": "started", "notice_status": "pending", "event_id": "e1",
                "message": "公告", "delivery": {"qq:g1": {
                    "platform_id": "qq", "group_id": "g1", "status": "pending"}}})
        await self.db.close()
        conn = sqlite3.connect(self.path)
        try:
            conn.execute("DROP TABLE trial_players")
            conn.execute("UPDATE db_info SET version=28")
            conn.commit()
        finally:
            conn.close()
        await self.db.connect()
        self.assertEqual(LATEST_DB_VERSION, 30)
        async with self.db.conn.execute("SELECT version FROM db_info") as cursor:
            self.assertEqual((await cursor.fetchone())[0], 30)
        self.assertEqual(await self.db.get_player("u"), self.main)
        self.assertEqual((await self.db.get_dark_revolt_schedule("2026-12-03"))["event_id"], "e1")
        self.assertTrue(await self.db.create_trial_player("u", {"revision": 0}, 1))

    async def test_v25_upgrade_runs_each_schedule_migration_before_v29(self):
        await self.db.close()
        conn = sqlite3.connect(self.path)
        try:
            conn.execute("DROP TABLE trial_players")
            conn.execute("DROP INDEX idx_dark_revolt_schedule_notice")
            conn.execute("DROP INDEX idx_dark_revolt_schedule_outbox")
            conn.execute("ALTER TABLE dark_revolt_schedule RENAME TO schedule_v28")
            conn.execute("CREATE TABLE dark_revolt_schedule(day_key TEXT PRIMARY KEY, doc TEXT NOT NULL)")
            payload = {"event_id": "legacy:event", "message": "保留公告",
                       "delivery": {"qq:g1": {"platform_id": "qq", "group_id": "g1",
                                                 "status": "pending"}}}
            conn.execute("INSERT INTO dark_revolt_schedule VALUES(?,?)",
                         ("2026-12-02", json.dumps(payload, ensure_ascii=False)))
            conn.execute("DROP TABLE schedule_v28")
            conn.execute("UPDATE db_info SET version=25")
            conn.commit()
        finally:
            conn.close()
        await self.db.connect()
        record = await self.db.get_dark_revolt_schedule("2026-12-02")
        self.assertEqual(record["event_id"], "legacy:event")
        self.assertEqual(record["delivery"]["qq:g1"]["status"], "pending")
        async with self.db.conn.execute("SELECT version FROM db_info") as cursor:
            self.assertEqual((await cursor.fetchone())[0], 30)

    async def test_legacy_v25_outbox_survives_sequential_upgrade(self):
        await self.db.close()
        conn = sqlite3.connect(self.path)
        try:
            conn.execute("DROP TABLE trial_players")
            conn.execute("DROP INDEX idx_dark_revolt_schedule_notice")
            conn.execute("DROP INDEX idx_dark_revolt_schedule_outbox")
            conn.execute("ALTER TABLE dark_revolt_schedule RENAME TO schedule_v28")
            conn.execute("CREATE TABLE dark_revolt_schedule(day_key TEXT PRIMARY KEY, doc TEXT NOT NULL)")
            payload = {"event_id": "legacy:e", "message": "legacy notice",
                       "delivery": {"qq:g1": {"platform_id": "qq", "group_id": "g1", "status": "pending"}}}
            conn.execute("INSERT INTO dark_revolt_schedule VALUES(?,?)",
                         ("2026-12-02", json.dumps(payload)))
            conn.execute("DROP TABLE schedule_v28")
            conn.execute("UPDATE db_info SET version=25")
            conn.commit()
        finally:
            conn.close()
        await self.db.connect()
        record = await self.db.get_dark_revolt_schedule("2026-12-02")
        self.assertEqual(record["event_id"], "legacy:e")
        self.assertEqual(record["delivery"]["qq:g1"]["status"], "pending")
        async with self.db.conn.execute("SELECT version FROM db_info") as cursor:
            self.assertEqual((await cursor.fetchone())[0], LATEST_DB_VERSION)


if __name__ == "__main__":
    unittest.main()
