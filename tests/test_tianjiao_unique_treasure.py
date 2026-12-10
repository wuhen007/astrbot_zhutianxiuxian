"""Unique Xutian owner regression draft; intentionally unrun in this implementation phase."""

import unittest

from core import tianjiao


class TianjiaoUniqueTreasureTests(unittest.TestCase):
    def test_npc_cannot_overwrite_player_owner(self):
        world = {"owners": {"混沌钟": {"uid": "player-1", "name": "道友"}}}

        assigned = tianjiao.assign_tianjiao_treasure(world, "天骄甲", "混沌钟", 100.0)

        self.assertFalse(assigned)
        self.assertEqual(world["owners"]["混沌钟"]["uid"], "player-1")

    def test_npc_can_keep_its_own_unique_treasure(self):
        world = {"owners": {"混沌钟": {
            "uid": "tianjiao:天骄甲", "name": "天骄甲", "at": 50.0}}}

        assigned = tianjiao.assign_tianjiao_treasure(world, "天骄甲", "混沌钟", 100.0)

        self.assertTrue(assigned)
        self.assertEqual(world["owners"]["混沌钟"]["uid"], "tianjiao:天骄甲")

    def test_recovery_and_release_only_change_the_current_npc_owner(self):
        world = {"owners": {"混沌钟": {"uid": "player-2", "name": "新主人"}}}

        self.assertFalse(tianjiao.recover_tianjiao_treasure(
            world, "天骄甲", "混沌钟", "player-3", "另一人", 100.0))
        self.assertFalse(tianjiao.release_tianjiao_treasure(world, "天骄甲", "混沌钟"))
        self.assertEqual(world["owners"]["混沌钟"]["uid"], "player-2")


if __name__ == "__main__":
    unittest.main()
