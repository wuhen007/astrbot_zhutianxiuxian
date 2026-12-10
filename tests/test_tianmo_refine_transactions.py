"""Unrun regression drafts for cross-process player refinement leases."""

import asyncio
import unittest
from pathlib import Path
import tempfile

from infra.db import DataBase


def player(uid, name, exp=0):
    return {"uid": uid, "name": name, "realm_table": "练气境界", "realm_index": 0,
            "exp": exp, "stones": 0, "created_at": 0.0, "ext": {}}


class TianmoRefineTransactionDrafts(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = DataBase(Path(self.temp_dir.name) / "refine.sqlite")
        await self.db.connect()
        await self.db.save_player(player("caster", "施术者", 10))
        await self.db.save_player(player("target", "目标", 20))

    async def asyncTearDown(self):
        await self.db.close()
        self.temp_dir.cleanup()

    async def test_both_player_leases_release_by_exact_owner_token(self):
        owner = "operation-1"
        self.assertTrue(await self.db.reserve_action_reservation("player:caster", owner, 100, 60))
        self.assertTrue(await self.db.reserve_action_reservation("player:target", owner, 100, 60))
        self.assertFalse(await self.db.release_action_reservation("player:target", "operation-2"))
        self.assertTrue(await self.db.release_action_reservation("player:caster", owner))
        self.assertTrue(await self.db.release_action_reservation("player:target", owner))

    async def test_player_transfer_and_cooldown_finalize_commit_together(self):
        self.assertTrue(await self.db.reserve_action_reservation("player:caster", "owner", 100, 60))
        self.assertTrue(await self.db.reserve_action_reservation("player:target", "owner", 100, 60))
        self.assertTrue(await self.db.reserve_action_reservation("cooldown", "owner", 100, 86400))
        caster = await self.db.get_player("caster")
        target = await self.db.get_player("target")
        caster["exp"] = 30
        target["exp"] = 0

        committed = await self.db.finalize_action_reservation_with_players(
            "cooldown", "owner", 86500, [caster, target],
            reservations=[("player:caster", "owner"), ("player:target", "owner")],
            valid_at=101)

        self.assertTrue(committed)
        self.assertEqual((await self.db.get_player("caster"))["exp"], 30)
        self.assertEqual((await self.db.get_player("target"))["exp"], 0)


if __name__ == "__main__":
    unittest.main()
