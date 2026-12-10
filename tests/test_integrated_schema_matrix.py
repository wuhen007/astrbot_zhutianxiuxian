"""Startup schema repair across the database-version source trees being merged."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from infra.db import DataBase, LATEST_DB_VERSION


class IntegratedSchemaMatrixTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "matrix.sqlite"
        self.db = DataBase(self.path)
        self.addAsyncCleanup(self.db.close)
        await self.db.connect()

    async def _restart_as(self, version: int, *, drop=(), sql=()):
        await self.db.close()
        conn = sqlite3.connect(self.path)
        try:
            for table in drop:
                conn.execute(f'DROP TABLE IF EXISTS "{table}"')
            for statement, params in sql:
                conn.execute(statement, params)
            conn.execute("UPDATE db_info SET version=?", (version,))
            conn.commit()
        finally:
            conn.close()
        await self.db.connect()

    async def _tables(self):
        async with self.db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ) as cur:
            return {row[0] for row in await cur.fetchall()}

    async def _version(self):
        async with self.db.conn.execute("SELECT version FROM db_info") as cur:
            return (await cur.fetchone())[0]

    async def test_empty_install_creates_integrated_schema(self):
        tables = await self._tables()
        self.assertEqual(await self._version(), LATEST_DB_VERSION)
        self.assertTrue({
            "grant_state", "dark_revolt_state", "dark_revolt_settlements",
            "dark_revolt_schedule", "trial_players", "daily_action_claims",
            "action_reservations", "other_shore_threat_claims",
        } <= tables)

    async def test_release_v23_upgrades_sequentially_and_preserves_existing_rows(self):
        await self.db.conn.execute("INSERT INTO grant_state(id,doc) VALUES(1,'keep')")
        await self.db.conn.commit()
        await self._restart_as(23, drop=(
            "dark_revolt_state", "dark_revolt_settlements", "dark_revolt_schedule",
            "trial_players", "daily_action_claims", "action_reservations",
            "other_shore_threat_claims",
        ))

        self.assertEqual(await self._version(), LATEST_DB_VERSION)
        self.assertTrue({
            "grant_state", "dark_revolt_state", "dark_revolt_settlements",
            "dark_revolt_schedule", "trial_players", "daily_action_claims",
            "action_reservations", "other_shore_threat_claims",
        } <= await self._tables())
        async with self.db.conn.execute("SELECT doc FROM grant_state WHERE id=1") as cur:
            self.assertEqual((await cur.fetchone())[0], "keep")

    async def test_every_core_v24_through_v29_upgrade_stage_preserves_data(self):
        for version in range(24, 30):
            with self.subTest(version=version):
                await self.db.close()
                conn = sqlite3.connect(self.path)
                try:
                    for table in (
                        "dark_revolt_schedule", "trial_players", "daily_action_claims",
                    ):
                        conn.execute(f'DROP TABLE IF EXISTS "{table}"')
                    for index in (
                        "idx_dark_revolt_schedule_notice", "idx_dark_revolt_schedule_day",
                        "idx_dark_revolt_schedule_outbox",
                    ):
                        conn.execute(f'DROP INDEX IF EXISTS "{index}"')

                    if version >= 25:
                        if version == 25:
                            conn.execute(
                                "CREATE TABLE dark_revolt_schedule(day_key TEXT PRIMARY KEY, doc TEXT NOT NULL)"
                            )
                        else:
                            conn.execute(
                                "CREATE TABLE dark_revolt_schedule(day_key TEXT PRIMARY KEY, "
                                "status TEXT NOT NULL, notice_status TEXT NOT NULL, doc TEXT NOT NULL)"
                            )
                        record = (
                            '{"status":"started","notice_status":"pending",'
                            '"event_id":"preserved","message":"公告",'
                            '"delivery":{"qq:g":{"status":"pending"}}}'
                        )
                        if version == 25:
                            conn.execute(
                                "INSERT INTO dark_revolt_schedule(day_key,doc) VALUES('2026-12-10',?)",
                                (record,),
                            )
                        else:
                            conn.execute(
                                "INSERT INTO dark_revolt_schedule(day_key,status,notice_status,doc) "
                                "VALUES('2026-12-10','started','pending',?)", (record,),
                            )
                        if version >= 27:
                            conn.execute(
                                "CREATE INDEX idx_dark_revolt_schedule_notice "
                                "ON dark_revolt_schedule(status,notice_status,day_key)"
                            )
                        if version >= 28:
                            conn.execute(
                                "CREATE UNIQUE INDEX idx_dark_revolt_schedule_day "
                                "ON dark_revolt_schedule(day_key)"
                            )
                            conn.execute(
                                "CREATE INDEX idx_dark_revolt_schedule_outbox "
                                "ON dark_revolt_schedule(status,notice_status,day_key)"
                            )
                    if version >= 29:
                        conn.execute(
                            "CREATE TABLE trial_players(uid TEXT PRIMARY KEY, revision INTEGER NOT NULL, "
                            "source_revision REAL NOT NULL, doc TEXT NOT NULL)"
                        )
                        conn.execute(
                            "INSERT INTO trial_players VALUES('existing-trial',2,4.5,'{\"state\":\"keep\"}')"
                        )
                    conn.execute("UPDATE db_info SET version=?", (version,))
                    conn.commit()
                finally:
                    conn.close()

                await self.db.connect()
                self.assertEqual(await self._version(), LATEST_DB_VERSION)
                self.assertTrue({
                    "dark_revolt_state", "dark_revolt_settlements", "dark_revolt_schedule",
                    "trial_players", "daily_action_claims", "action_reservations",
                    "other_shore_threat_claims",
                } <= await self._tables())
                if version >= 25:
                    record = await self.db.get_dark_revolt_schedule("2026-12-10")
                    self.assertEqual(record["event_id"], "preserved")
                    self.assertEqual(record["message"], "公告")
                    self.assertEqual(record["delivery"]["qq:g"]["status"], "pending")
                if version >= 29:
                    self.assertEqual(
                        (await self.db.get_trial_player("existing-trial"))["state"],
                        {"state": "keep"},
                    )

    async def test_world_v24_repairs_core_tables_without_replacing_trial_save(self):
        await self.db.create_trial_player("world-user", {"revision": 7}, 12.5)
        await self._restart_as(24, drop=(
            "dark_revolt_state", "dark_revolt_settlements", "dark_revolt_schedule",
            "daily_action_claims", "action_reservations", "other_shore_threat_claims",
        ))

        self.assertEqual(await self._version(), LATEST_DB_VERSION)
        self.assertEqual((await self.db.get_trial_player("world-user"))["state"], {"revision": 7})
        self.assertTrue({
            "dark_revolt_state", "dark_revolt_settlements", "dark_revolt_schedule",
            "daily_action_claims", "action_reservations", "other_shore_threat_claims",
        } <= await self._tables())

    async def test_sect_v24_keeps_existing_daily_claim_and_repairs_core_tables(self):
        await self.db.conn.execute(
            "INSERT INTO daily_action_claims(uid,action,day,expires_at) VALUES('sect-user','job','2026-12-10',9999999999)"
        )
        await self.db.conn.commit()
        await self._restart_as(24, drop=(
            "dark_revolt_state", "dark_revolt_settlements", "dark_revolt_schedule",
            "trial_players", "action_reservations", "other_shore_threat_claims",
        ))

        self.assertEqual(await self._version(), LATEST_DB_VERSION)
        async with self.db.conn.execute(
            "SELECT expires_at FROM daily_action_claims WHERE uid='sect-user' AND action='job'"
        ) as cur:
            self.assertEqual((await cur.fetchone())[0], 9999999999)
        self.assertTrue({
            "dark_revolt_state", "dark_revolt_settlements", "dark_revolt_schedule",
            "trial_players", "action_reservations", "other_shore_threat_claims",
        } <= await self._tables())

    async def test_core_v29_creates_v30_claim_table_and_keeps_trial_save(self):
        await self.db.create_trial_player("core-user", {"revision": 3}, 9.0)
        await self._restart_as(29, drop=("daily_action_claims",))

        self.assertEqual(await self._version(), LATEST_DB_VERSION)
        self.assertEqual((await self.db.get_trial_player("core-user"))["state"], {"revision": 3})
        self.assertIn("daily_action_claims", await self._tables())

    async def test_social_lazy_tables_and_old_claim_shape_are_repaired_at_current_version(self):
        await self.db.close()
        conn = sqlite3.connect(self.path)
        try:
            conn.execute("DROP TABLE action_reservations")
            conn.execute("DROP TABLE other_shore_threat_claims")
            conn.execute(
                "CREATE TABLE other_shore_threat_claims(event_id TEXT NOT NULL, uid TEXT NOT NULL, "
                "claimed_at REAL NOT NULL, PRIMARY KEY(event_id,uid))"
            )
            conn.execute(
                "INSERT INTO other_shore_threat_claims(event_id,uid,claimed_at) VALUES('event','player',1)"
            )
            conn.commit()
        finally:
            conn.close()
        await self.db.connect()

        self.assertEqual(await self._version(), LATEST_DB_VERSION)
        self.assertIn("action_reservations", await self._tables())
        async with self.db.conn.execute(
            "SELECT claimed FROM other_shore_threat_claims WHERE event_id='event' AND uid='player'"
        ) as cur:
            self.assertEqual((await cur.fetchone())[0], 0)


if __name__ == "__main__":
    unittest.main()
