import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path

from infra.db import DataBase, LATEST_DB_VERSION


class DailyActionClaimDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = DataBase(Path(self.temp.name) / "claims.sqlite")
        self.addAsyncCleanup(self.db.close)
        await self.db.connect()

    async def test_claim_is_unique_per_player_action_and_day(self):
        self.assertTrue(await self.db.claim_daily_action("u", "vein", "2026-12-09", 100))
        self.assertFalse(await self.db.claim_daily_action("u", "vein", "2026-12-09", 101))
        self.assertTrue(await self.db.claim_daily_action("u", "beast", "2026-12-09", 102))
        self.assertTrue(await self.db.claim_daily_action("u", "vein", "2026-12-10", 103))

    async def test_competing_connections_can_claim_only_once(self):
        second = DataBase(self.db.db_path)
        await second.connect()
        self.addAsyncCleanup(second.close)

        results = await asyncio.gather(
            self.db.claim_daily_action("u", "vein", "2026-12-09", 100),
            second.claim_daily_action("u", "vein", "2026-12-09", 100),
        )

        self.assertEqual(sorted(results), [False, True])

    async def test_player_bundle_deletion_clears_daily_claims(self):
        await self.db.save_player({"uid": "u", "ext": {}})
        await self.db.claim_daily_action("u", "vein", "2026-12-09", 100)
        await self.db.delete_player_bundle("u")
        self.assertTrue(await self.db.claim_daily_action("u", "vein", "2026-12-09", 101))

    async def test_player_deletion_clears_daily_claims(self):
        await self.db.save_player({"uid": "u", "ext": {}})
        await self.db.claim_daily_action("u", "vein", "2026-12-09", 100)
        self.assertTrue(await self.db.delete_player("u"))
        self.assertTrue(await self.db.claim_daily_action("u", "vein", "2026-12-09", 101))

    async def test_daily_claim_table_is_created_for_legacy_version_29_schema(self):
        async with self.db.conn.execute("UPDATE db_info SET version=29"):
            pass
        await self.db.conn.execute("DROP TABLE daily_action_claims")
        await self.db.conn.commit()
        await self.db._migrate()
        async with self.db.conn.execute("SELECT version FROM db_info") as cursor:
            self.assertEqual((await cursor.fetchone())[0], LATEST_DB_VERSION)
        self.assertTrue(await self.db.claim_daily_action("u", "faction_reward", "2026-12-09", 100))


if __name__ == "__main__":
    unittest.main()
