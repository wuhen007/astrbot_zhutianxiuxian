"""Source-owner lock classifications for Xutian shared state; intentionally unrun."""

import unittest

from core import xtzb, xutian_treasury
from core.player import PlayerDoc


class XutianWorldMutationContractTests(unittest.TestCase):
    def test_current_local_owner_wins_conflicting_legacy_migration(self):
        from core import legacy_import

        legacy = legacy_import.normalize_innate_treasure_state({
            "owners": {"混沌珠": {"ownerId": "old", "claimedAt": 1_800_000_000_000}},
        })
        merged = legacy_import.merge_innate_treasure_world(
            {"owners": {"混沌珠": {"uid": "new", "name": "本地主人"}},
             "equipped": {}}, legacy)
        self.assertEqual(merged["owners"]["混沌珠"]["uid"], "new")

    def test_unlisted_world_mutation_lifecycle_is_fenced_by_global_lock(self):
        # `_rev_flush` refreshes the current world under `_xt_world_lock` and
        # `calamity_lock`; `_world_tour_run` now serializes the world/equipped index.
        # The assertion is a source-contract draft for the two direct non-dispatch paths.
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        source = (root / "main.py").read_text(encoding="utf-8")
        flush = source[source.index("async def _rev_flush("):source.index(
            "def _rev_treasure_candidates(")]
        self.assertIn("self._xt_world_lock", flush)
        tour = source[source.index("async def _world_tour_run("):source.index(
            "async def _world_tour_run_locked(")]
        self.assertIn("self._xt_world_lock", tour)
        migration = source[source.index("async def _migrate_original_innate_treasure_state("):source.index(
            "async def _recover_mijing_guardian_attempts(")]
        self.assertIn("legacy_mod.migrate_innate_treasure_state", migration)

    def test_item_treasury_reward_probability_and_world_mutation_are_separate(self):
        self.assertEqual(xutian_treasury.MASTER_INHERITANCE_CHANCE, 0.001)
        player = PlayerDoc(uid="p", ext={})
        world = {"owners": {}, "equipped": {}}
        claimed, _message = xtzb.grant_xutian_boat(player, world, 10.0)
        self.assertTrue(claimed)
        self.assertEqual(world["owners"]["虚天舟"]["uid"], "p")
        self.assertNotIn("虚天舟", world["equipped"])


if __name__ == "__main__":
    unittest.main()
