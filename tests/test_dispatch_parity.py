import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import dispatch
from core import faction
from core.player import PlayerDoc


class DispatchParityTests(unittest.TestCase):
    def test_original_faction_position_gates_and_worker_names(self):
        doc = PlayerDoc(uid="elder", ext={"势力": "摇光圣地", "势力职位": "长老"})
        self.assertTrue(dispatch.authority(doc)[0])
        doc.ext["势力职位"] = "外门弟子"
        self.assertFalse(dispatch.authority(doc)[0])

    def test_dispatch_requires_current_saved_identity(self):
        doc = PlayerDoc(uid="legacy", ext={
            "legacy_source": {"势力": "瑶池", "势力职位": "圣女"},
        })
        self.assertFalse(dispatch.authority(doc)[0])
        doc.ext.update({"势力": "瑶池圣地", "势力职位": "圣女"})
        self.assertTrue(dispatch.authority(doc)[0])
        self.assertTrue(dispatch.task_blocks_exit(
            {"status": "running", "faction": "瑶池", "position": "圣女"}, 10))
        self.assertEqual(dispatch.task_state({"status": "unknown", "endAt": 0}, 10), "none")

    def test_original_count_duration_cost_and_repeatable_draw_pool(self):
        dungeon = {"id": 5200, "name": "大千世界", "Price": 1000,
                   "one": [{"name": "矿渣", "class": "道具"}],
                   "two": [{"name": "碎矿", "class": "道具"}],
                   "three": [{"name": "金矿", "class": "道具"}]}
        doc = PlayerDoc(uid="elder", ext={"势力": "瑶池", "势力职位": "圣女"})
        ok, message, task = dispatch.create_task(doc, dungeon, 2, 1000,
                                                 __import__("random").Random(2), "task-1")
        self.assertTrue(ok, message)
        self.assertEqual(task["endAt"] - task["startedAt"], 180 * 60 * 1000)
        self.assertEqual(task["costs"], {"灵石": 6000, "打工券": 2, "秘境之匙": 2})
        self.assertEqual(sum(row["count"] for row in task["rewards"]), 6)

    def test_claim_receipt_prevents_duplicate_inventory_grant(self):
        task = {"id": "once", "rewards": [{"name": "矿渣", "count": 3}]}
        already, inventory, receipts = dispatch.apply_rewards_once({}, task)
        self.assertFalse(already)
        self.assertEqual(inventory["矿渣"], 3)
        already, inventory_again, receipts_again = dispatch.apply_rewards_once(
            inventory, task, receipts)
        self.assertTrue(already)
        self.assertEqual(inventory_again["矿渣"], 3)
        self.assertEqual(receipts_again, receipts)

    def test_dispatch_snapshot_requires_current_membership_and_position(self):
        doc = PlayerDoc(uid="elder", ext={"势力": "摇光圣地", "势力职位": "长老"})
        state = faction.ensure({"factions": {"摇光圣地": {
            "members": {"elder": {"position": "长老"}},
        }}})
        task = {"faction": "摇光圣地", "position": "长老"}
        self.assertTrue(faction.dispatch_identity_is_current(state, doc, task))
        state["factions"]["摇光圣地"]["members"].clear()
        self.assertFalse(faction.dispatch_identity_is_current(state, doc, task))
        doc.ext["势力职位"] = "外门弟子"
        self.assertFalse(faction.dispatch_identity_is_current(state, doc, task))

    def test_dispatch_running_and_ready_tasks_block_exit(self):
        self.assertTrue(dispatch.task_blocks_exit({"status": "running", "endAt": 100}, 50))
        self.assertTrue(dispatch.task_blocks_exit({"status": "ready", "endAt": 50}, 50))
        self.assertFalse(dispatch.task_blocks_exit({"status": "claimed", "endAt": 50}, 50))

    def test_claim_identity_api_delegates_to_current_faction_membership(self):
        doc = PlayerDoc(uid="elder", ext={"势力": "瑶池圣地", "势力职位": "圣女"})
        state = faction.ensure({"factions": {"瑶池圣地": {
            "members": {"elder": {"position": "圣女"}},
        }}})
        task = {"faction": "瑶池", "position": "圣女"}

        self.assertTrue(dispatch.dispatch_identity_is_current(state, doc, task))
        self.assertFalse(dispatch.dispatch_identity_is_current(state, doc, {
            **task, "position": "长老",
        }))

if __name__ == "__main__":
    unittest.main()
