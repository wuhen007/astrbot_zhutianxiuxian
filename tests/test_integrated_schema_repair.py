import asyncio
import tempfile
import unittest
from pathlib import Path

from infra.db import DataBase


class IntegratedSchemaRepairTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "integrated.sqlite"
        self.db = DataBase(self.path)
        await self.db.connect()

    async def asyncTearDown(self):
        await self.db.close()
        self.temp_dir.cleanup()

    async def _table_names(self):
        async with self.db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ) as cursor:
            return {row[0] for row in await cursor.fetchall()}

    async def _create_core_schema(self):
        await self.db.conn.execute(
            "CREATE TABLE IF NOT EXISTS daily_action_claims ("
            "uid TEXT NOT NULL, action TEXT NOT NULL, day TEXT NOT NULL, expires_at REAL NOT NULL,"
            "PRIMARY KEY(uid, action, day))"
        )
        await self.db.conn.commit()

    async def test_schema_repair_runs_even_when_database_version_is_current(self):
        await self._create_core_schema()
        await self.db.conn.execute("DROP TABLE daily_action_claims")
        await self.db.conn.execute("DROP TABLE dark_revolt_schedule")
        await self.db.conn.execute("DROP TABLE other_shore_threat_claims")
        await self.db.conn.commit()

        await self.db._migrate()
        await self.db._ensure_integrated_schema()

        tables = await self._table_names()
        self.assertTrue({
            "daily_action_claims", "dark_revolt_state", "dark_revolt_settlements",
            "dark_revolt_schedule", "trial_players", "action_reservations",
            "other_shore_threat_claims",
        } <= tables)

    async def test_newer_version_is_not_downgraded_but_missing_schema_is_repaired(self):
        await self._create_core_schema()
        await self.db.conn.execute("DROP TABLE daily_action_claims")
        await self.db.conn.execute("UPDATE db_info SET version=999")
        await self.db.conn.commit()

        await self.db._migrate()
        await self.db._ensure_integrated_schema()

        async with self.db.conn.execute("SELECT version FROM db_info") as cursor:
            self.assertEqual((await cursor.fetchone())[0], 999)
        self.assertIn("daily_action_claims", await self._table_names())

    async def test_nested_transaction_uses_savepoint_and_outer_can_continue(self):
        # This fails against the baseline adapter until its nested transaction contract is integrated.
        await self.db.save_player({"uid": "nested", "name": "before", "ext": {}})

        async with self.db.transaction(immediate=True):
            await self.db.save_player({"uid": "nested", "name": "outer", "ext": {}})
            with self.assertRaisesRegex(RuntimeError, "inner"):
                async with self.db.transaction():
                    await self.db.save_player({"uid": "nested", "name": "inner", "ext": {}})
                    raise RuntimeError("inner")
            self.assertEqual((await self.db.get_player("nested"))["name"], "outer")
            await self.db.add_items("nested", {"灵石": 5})

        self.assertEqual((await self.db.get_player("nested"))["name"], "outer")
        self.assertEqual(await self.db.get_inventory("nested"), {"灵石": 5})

    async def test_trial_import_rechecks_main_save_revision_atomically(self):
        await self.db._ensure_integrated_schema()
        await self.db.save_player({"uid": "trial", "name": "before", "ext": {}})
        snapshot = await self.db.get_player_snapshot("trial")
        self.assertIsNotNone(snapshot)
        doc, revision = snapshot
        await self.db.save_player({**doc, "name": "changed", "ext": {}})

        created = await self.db.create_trial_player(
            "trial", {"revision": 0, "source_name": "before"}, revision,
            expected_main_revision=revision,
        )

        self.assertFalse(created)
        self.assertIsNone(await self.db.get_trial_player("trial"))

    async def test_competing_trial_imports_create_only_one_save(self):
        await self.db._ensure_integrated_schema()
        await self.db.save_player({"uid": "trial", "name": "before", "ext": {}})
        _, revision = await self.db.get_player_snapshot("trial")

        results = await asyncio.gather(*(
            self.db.create_trial_player(
                "trial", {"revision": 0, "owner": str(i)}, revision,
                expected_main_revision=revision,
            )
            for i in range(2)
        ))

        self.assertEqual(sum(results), 1)
        self.assertIsNotNone(await self.db.get_trial_player("trial"))


if __name__ == "__main__":
    unittest.main()
