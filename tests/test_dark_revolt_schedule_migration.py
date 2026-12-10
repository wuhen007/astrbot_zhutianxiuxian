import json
import unittest

import aiosqlite

from infra.db import (
    _v26_dark_revolt_schedule_outbox,
    _v27_dark_revolt_schedule_atomic_claim,
    _v28_dark_revolt_schedule_claim_fix,
)


class DarkRevoltScheduleMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_v25_rows_survive_outbox_upgrade_and_day_key_stays_unique(self):
        async with aiosqlite.connect(":memory:") as conn:
            await conn.execute(
                "CREATE TABLE dark_revolt_schedule(day_key TEXT PRIMARY KEY, doc TEXT NOT NULL)"
            )
            original = {"event_id": "dark:scheduled:2026-12-03", "message": "公告"}
            await conn.execute("INSERT INTO dark_revolt_schedule VALUES(?, ?)",
                               ("2026-12-03", json.dumps(original, ensure_ascii=False)))
            await _v26_dark_revolt_schedule_outbox(conn)
            await _v27_dark_revolt_schedule_atomic_claim(conn)
            await _v28_dark_revolt_schedule_claim_fix(conn)
            await _v26_dark_revolt_schedule_outbox(conn)
            await _v27_dark_revolt_schedule_atomic_claim(conn)
            await _v28_dark_revolt_schedule_claim_fix(conn)
            async with conn.execute(
                "SELECT status, notice_status, doc FROM dark_revolt_schedule WHERE day_key=?",
                ("2026-12-03",),
            ) as cursor:
                status, notice_status, payload = await cursor.fetchone()
            self.assertEqual(status, "started")
            self.assertEqual(notice_status, "complete")
            self.assertEqual(json.loads(payload)["event_id"], original["event_id"])
            async with conn.execute("PRAGMA index_list(dark_revolt_schedule)") as cursor:
                indexes = {row[1] for row in await cursor.fetchall()}
            self.assertIn("idx_dark_revolt_schedule_notice", indexes)

    async def test_atomic_claim_api_migration_is_idempotent(self):
        async with aiosqlite.connect(":memory:") as conn:
            await conn.execute(
                "CREATE TABLE dark_revolt_schedule(day_key TEXT PRIMARY KEY, doc TEXT NOT NULL)"
            )
            await _v26_dark_revolt_schedule_outbox(conn)
            await _v27_dark_revolt_schedule_atomic_claim(conn)
            await _v28_dark_revolt_schedule_claim_fix(conn)
            await conn.execute(
                "INSERT OR IGNORE INTO dark_revolt_schedule(day_key,status,notice_status,doc) "
                "VALUES(?,?,?,?)", ("2026-12-03", "started", "pending", "{}"),
            )
            await conn.execute(
                "INSERT OR IGNORE INTO dark_revolt_schedule(day_key,status,notice_status,doc) "
                "VALUES(?,?,?,?)", ("2026-12-03", "started", "pending", "{}"),
            )
            async with conn.execute("SELECT COUNT(*) FROM dark_revolt_schedule") as cursor:
                self.assertEqual((await cursor.fetchone())[0], 1)


if __name__ == "__main__":
    unittest.main()
