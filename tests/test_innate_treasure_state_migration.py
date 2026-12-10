"""One-time original global treasure-state migration; intentionally unrun."""

import json
from pathlib import Path
import tempfile
import unittest

from core import legacy_import, xtzb
from infra.db import DataBase


class InnateTreasureMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = DataBase(Path(self.tmp.name) / "zhutian.sqlite")
        self.addAsyncCleanup(self.db.close)
        await self.db.connect()
        self.source = Path(self.tmp.name) / "innate_treasure_state.json"
        self.source.write_text(json.dumps({
            "owners": {
                "混沌珠": {"ownerId": "old", "claimedAt": 1_800_000_000_000},
                "混沌钟": {"ownerId": "legacy", "claimedAt": 1_800_000_000_000},
            },
            "equipped": {
                "混沌珠": {"ownerId": "intruder", "sectName": "他宗"},
                "混沌钟": {"ownerId": "legacy", "sectName": "仙门", "equippedAt": 1_800_000_000_000},
            },
            "decree": {"ownerId": "legacy", "type": "修炼", "startedAt": 1_800_000_000_000,
                       "expiresAt": 1_800_086_400_000, "borrowedQqs": ["legacy"]},
            "landscapeRealms": [{"id": "landscape-1", "ownerId": "legacy",
                                 "createdAt": 1_800_000_000_000, "expiresAt": 1_800_021_600_000,
                                 "lastSettlementAt": 1_800_000_000_000,
                                 "hourlyReward": {"修为": 5, "血气": 6, "灵石": 7}}],
        }), encoding="utf-8")

    async def test_startup_migration_is_idempotent_and_current_owner_wins(self):
        calamity = await self.db.get_calamity()
        local = xtzb.world_of(calamity)
        local["owners"]["混沌珠"] = {"uid": "local", "name": "本地主人", "at": 123}
        xtzb.set_world(calamity, local)
        await self.db.save_calamity(calamity)

        self.assertTrue(await legacy_import.migrate_innate_treasure_state(
            self.db, self.source, now=10.0))
        world = xtzb.world_of(await self.db.get_calamity())
        self.assertEqual(world["owners"]["混沌珠"]["uid"], "local")
        self.assertNotIn("混沌珠", world["equipped"], "stale imported equipment disagrees with current owner")
        self.assertEqual(world["owners"]["混沌钟"]["uid"], "legacy")
        self.assertEqual(world["equipped"]["混沌钟"]["uid"], "legacy")
        self.assertEqual(world["decree"]["expires"], 1_800_086_400.0)
        self.assertEqual(world["landscapes"][0]["expires"], 1_800_021_600.0)
        marker = (await self.db.get_calamity())["legacy_innate_state_migrations"]["completed"]
        self.assertEqual(marker["sha256"], __import__("hashlib").sha256(
            self.source.read_bytes()).hexdigest())

        world["owners"].pop("混沌钟")
        calamity = await self.db.get_calamity()
        xtzb.set_world(calamity, world)
        await self.db.save_calamity(calamity)
        self.assertFalse(await legacy_import.migrate_innate_treasure_state(
            self.db, self.source, now=20.0))
        self.assertNotIn("混沌钟", xtzb.world_of(await self.db.get_calamity())["owners"])

    def test_merge_does_not_replace_existing_unique_owner(self):
        local = {"owners": {"虚天舟": {"uid": "current", "name": "现任"}}, "equipped": {}}
        imported = legacy_import.normalize_innate_treasure_state({
            "owners": {"虚天舟": {"ownerId": "legacy", "ownerName": "旧主"}},
            "equipped": {"虚天舟": {"ownerId": "legacy"}},
        })

        merged = legacy_import.merge_innate_treasure_world(local, imported)

        self.assertEqual(merged["owners"]["虚天舟"]["uid"], "current")
        self.assertNotIn("虚天舟", merged["equipped"])

    async def test_multiple_sources_use_newest_ownership_and_keep_distinct_records(self):
        first = Path(self.tmp.name) / "first.json"
        second = Path(self.tmp.name) / "second.json"
        first.write_text(json.dumps({
            "owners": {"混沌珠": {"ownerId": "old", "claimedAt": 1_800_000_000_000},
                       "混沌钟": {"ownerId": "bell", "claimedAt": 1_800_000_000_000}},
            "equipped": {"混沌珠": {"ownerId": "old"},
                         "混沌钟": {"ownerId": "bell"}},
        }), encoding="utf-8")
        second.write_text(json.dumps({
            "owners": {"混沌珠": {"ownerId": "new", "claimedAt": 1_900_000_000_000}},
            "equipped": {"混沌珠": {"ownerId": "new", "equippedAt": 1_900_000_000_001}},
        }), encoding="utf-8")

        self.assertTrue(await legacy_import.migrate_innate_treasure_states(
            self.db, [first, second], now=2_000_000_000.0))
        world = xtzb.world_of(await self.db.get_calamity())
        self.assertEqual(world["owners"]["混沌珠"]["uid"], "new")
        self.assertEqual(world["equipped"]["混沌珠"]["uid"], "new")
        self.assertEqual(world["owners"]["混沌钟"]["uid"], "bell")
        marker = (await self.db.get_calamity())["legacy_innate_state_migrations"]["completed"]
        self.assertEqual(len(marker["sources"]), 2)

    async def test_added_stale_source_cannot_resurrect_a_released_owner(self):
        original = Path(self.tmp.name) / "original.json"
        later = Path(self.tmp.name) / "later.json"
        original.write_text(json.dumps({
            "owners": {"混沌珠": {"ownerId": "released", "claimedAt": 1_800_000_000_000}}
        }), encoding="utf-8")
        self.assertTrue(await legacy_import.migrate_innate_treasure_state(
            self.db, original, now=2_000_000_000.0))
        calamity = await self.db.get_calamity()
        world = xtzb.world_of(calamity)
        world["owners"].pop("混沌珠")
        xtzb.set_world(calamity, world)
        await self.db.save_calamity(calamity)
        later.write_text(json.dumps({
            "owners": {"混沌珠": {"ownerId": "released", "claimedAt": 1_900_000_000_000}}
        }), encoding="utf-8")

        self.assertTrue(await legacy_import.migrate_innate_treasure_states(
            self.db, [original, later], now=2_000_000_001.0))
        self.assertNotIn("混沌珠", xtzb.world_of(await self.db.get_calamity())["owners"])

    async def test_updated_source_can_advance_ownership_by_original_timestamp(self):
        self.source.write_text(json.dumps({
            "owners": {"混沌珠": {"ownerId": "first", "claimedAt": 1_800_000_000_000}}
        }), encoding="utf-8")
        self.assertTrue(await legacy_import.migrate_innate_treasure_state(
            self.db, self.source, now=2_000_000_000.0))
        self.source.write_text(json.dumps({
            "owners": {"混沌珠": {"ownerId": "transferred", "claimedAt": 2_100_000_000_000}}
        }), encoding="utf-8")

        self.assertTrue(await legacy_import.migrate_innate_treasure_state(
            self.db, self.source, now=2_000_000_001.0))
        self.assertEqual(xtzb.world_of(await self.db.get_calamity())["owners"]["混沌珠"]["uid"],
                         "transferred")


if __name__ == "__main__":
    unittest.main()
