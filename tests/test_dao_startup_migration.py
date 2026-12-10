import ast
import asyncio
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from core import daotreasure, gongfa_teaching, legacy_import
from infra.db import DataBase


MAIN = Path(__file__).resolve().parents[1] / "main.py"


def load_migration(data_dir, plugin_dir):
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    method = next(node for node in ast.walk(tree)
                  if isinstance(node, ast.AsyncFunctionDef)
                  and node.name == "_migrate_original_dao_treasure_state")
    namespace = {
        "Path": Path, "hashlib": hashlib, "json": json, "time": time,
        "legacy_mod": legacy_import, "dt_mod": daotreasure,
        "StarTools": SimpleNamespace(get_data_dir=lambda _name: data_dir),
        "PLUGIN_DIR": plugin_dir, "PLUGIN_NAME": "astrbot_zhutianxiuxian",
        "logger": Mock(),
    }
    module = ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[]))
    exec(compile(module, str(MAIN), "exec"), namespace)
    return namespace[method.name]


class DaoStartupMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.data_dir = root / "plugin_data" / "astrbot_zhutianxiuxian"
        self.data_dir.mkdir(parents=True)
        self.source = self.data_dir / "dao_treasure_state.json"
        self.source.write_text(json.dumps({
            "treasure": {"name": "legacy-forge", "ownerId": "legacy-owner"},
        }), encoding="utf-8")
        self.db = DataBase(root / "migration.sqlite")
        await self.db.connect()
        self.host = SimpleNamespace(
            db=self.db, config={}, _xt_world_lock=asyncio.Lock())
        self.migrate = load_migration(self.data_dir, root / "plugin")

    async def asyncTearDown(self):
        await self.db.close()
        self.temp_dir.cleanup()

    async def test_startup_import_is_visible_to_live_gameplay(self):
        await self.migrate(self.host)

        state = await self.db.get_calamity()
        treasure = daotreasure.world_of(state)["treasure"]
        self.assertIsInstance(treasure, dict)
        self.assertEqual(treasure["owner_id"], "legacy-owner")
        self.assertEqual(state["dao_treasure_state"]["treasure"]["name"], "legacy-forge")
        marker = state["legacy_dao_treasure_state_migrations"]["completed"]
        self.assertEqual(marker["source"], str(self.source.resolve()))
        self.assertEqual(marker["sha256"], hashlib.sha256(self.source.read_bytes()).hexdigest())

    async def test_current_owner_and_registry_win_and_second_startup_is_idempotent(self):
        root_row = {"name": "same-book", "class": "\u529f\u6cd5", "bonus": 5}
        await self.db.save_calamity({
            gongfa_teaching.DYNAMIC_GONGFA_KEY: [root_row],
            daotreasure.WORLD_KEY: {
                "treasure": {"name": "current-forge", "owner_id": "current-owner"},
                "project": {"name": "current-project"},
                "gongfa_registry": [
                    {"name": "same-book", "class": "\u529f\u6cd5", "bonus": 20},
                    {"name": "nested-book", "class": "\u529f\u6cd5"},
                ],
            },
            "dao_treasure_state": {
                "gongfa_registry": [{"name": "snapshot-book", "class": "\u529f\u6cd5"}],
                "compatibility_note": "keep-this-snapshot",
            },
        })

        await self.migrate(self.host)

        state = await self.db.get_calamity()
        world = daotreasure.world_of(state)
        self.assertEqual(world["treasure"]["owner_id"], "current-owner")
        self.assertEqual(world["project"]["name"], "current-project")
        registry = gongfa_teaching.dynamic_gongfa_index(world)
        self.assertEqual(registry["same-book"]["bonus"], 5)
        self.assertEqual(set(registry), {"same-book", "nested-book", "snapshot-book"})
        self.assertEqual(state["dao_treasure_state"]["compatibility_note"], "keep-this-snapshot")
        world["treasure"] = {"name": "next-forge", "owner_id": "next-owner"}
        daotreasure.set_world(state, world)
        await self.db.save_calamity(state)

        await self.migrate(self.host)

        self.assertEqual(await self.db.get_calamity(), state)

    async def test_completed_legacy_snapshot_is_upgraded_without_original_file(self):
        completed = {"source": "removed/dao_treasure_state.json", "sha256": "old-digest",
                     "migrated_at": 123.0, "source_type": "startup"}
        snapshot = {
            "treasure": {"name": "migrated-forge", "owner_id": "snapshot-owner"},
            "gongfa_registry": [{"name": "migrated-book", "class": "manual"}],
            "history": [{"action": "keep-history"}],
        }
        await self.db.save_calamity({
            "dao_treasure_state": snapshot,
            "legacy_dao_treasure_state_migrations": {"completed": completed},
        })
        self.source.unlink()

        await self.migrate(self.host)

        state = await self.db.get_calamity()
        treasure = daotreasure.world_of(state)["treasure"]
        self.assertIsInstance(treasure, dict)
        self.assertEqual(treasure["owner_id"], "snapshot-owner")
        self.assertEqual(state["dao_treasure_state"], snapshot)
        self.assertEqual(state["legacy_dao_treasure_state_migrations"]["completed"], completed)
        await self.migrate(self.host)
        self.assertEqual(await self.db.get_calamity(), state)

    async def test_completed_snapshot_upgrade_preserves_new_runtime_state(self):
        completed = {"source": "previous/import", "sha256": "old-digest"}
        await self.db.save_calamity({
            gongfa_teaching.DYNAMIC_GONGFA_KEY: [
                {"name": "same-book", "class": "\u529f\u6cd5", "bonus": 7},
            ],
            daotreasure.WORLD_KEY: {
                "treasure": {"name": "current-forge", "owner_id": "current-owner"},
            },
            "dao_treasure_state": {
                "treasure": {"name": "old-forge", "owner_id": "old-owner"},
                "gongfa_registry": [
                    {"name": "same-book", "class": "\u529f\u6cd5", "bonus": 30},
                    {"name": "snapshot-only-book", "class": "\u529f\u6cd5"},
                ],
            },
            "legacy_dao_treasure_state_migrations": {"completed": completed},
        })

        await self.migrate(self.host)

        state = await self.db.get_calamity()
        world = daotreasure.world_of(state)
        self.assertEqual(world["treasure"]["owner_id"], "current-owner")
        registry = gongfa_teaching.dynamic_gongfa_index(world)
        self.assertEqual(registry["same-book"]["bonus"], 7)
        self.assertIn("snapshot-only-book", registry)
        self.assertEqual(state["legacy_dao_treasure_state_migrations"]["completed"], completed)
        await self.migrate(self.host)
        self.assertEqual(await self.db.get_calamity(), state)


if __name__ == "__main__":
    unittest.main()
