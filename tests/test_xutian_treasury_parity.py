import unittest

from core import xtzb, xutian_treasury
from core.player import PlayerDoc


class XutianTreasuryParityTests(unittest.TestCase):
    def test_original_reward_weights_and_inheritance_probability(self):
        self.assertEqual(xutian_treasury.TOTAL_WEIGHT, 10_000)
        self.assertEqual(xutian_treasury.MASTER_INHERITANCE_CHANCE, 0.001)
        self.assertEqual(
            [(row["name"], row["class"], row["amount"], row["weight"])
             for row in xutian_treasury.REWARDS],
            [
                ("定神丹", "丹药", 2, 3490),
                ("太虚养神丹", "丹药", 1, 2500),
                ("七窍养神丹", "丹药", 1, 1000),
                ("太虚拓识丹", "丹药", 1, 500),
                ("虚天悟道丹", "丹药", 1, 1000),
                ("九灭重生经", "功法", 1, 500),
                ("神灵斩劫经", "功法", 1, 500),
                ("元神盾", "功法", 1, 500),
                ("虚天之主传承", "道具", 1, 10),
            ],
        )

    def test_existing_unique_boat_owner_does_not_duplicate_second_inheritor(self):
        owner = PlayerDoc(uid="owner", name="舟主", ext={})
        learner = PlayerDoc(uid="learner", name="传承者", ext={})
        world = {"owners": {"虚天舟": {"uid": "owner", "name": "舟主"}},
                 "equipped": {"虚天舟": {"uid": "owner", "sect": ""}}}

        claimed, message = xtzb.grant_xutian_boat(learner, world, 123.0)

        self.assertFalse(claimed)
        self.assertIn("舟主", message)
        self.assertNotIn("虚天舟", xtzb.state_of(learner)["owned"])
        self.assertNotEqual(learner.ext.get("equipment", {}).get("至宝"), "虚天舟")
        self.assertTrue(xtzb.has_xutian_inheritance(learner))
        self.assertEqual(world["owners"]["虚天舟"]["uid"], "owner")
        self.assertEqual(world["equipped"]["虚天舟"]["uid"], "owner")

    def test_first_inheritor_receives_the_unique_boat_once(self):
        learner = PlayerDoc(uid="learner", name="传承者", ext={})
        world = {"owners": {}, "equipped": {}}

        claimed, _message = xtzb.grant_xutian_boat(learner, world, 123.0)

        self.assertTrue(claimed)
        self.assertEqual(world["owners"]["虚天舟"]["uid"], "learner")
        self.assertNotIn("虚天舟", world["equipped"])
        self.assertNotIn("至宝", learner.ext.get("equipment", {}))
        self.assertEqual(xtzb.current(learner, 123.0), "")
        self.assertTrue(xtzb.has_xutian_inheritance(learner))
        self.assertIn("虚天舟", xtzb.state_of(learner)["owned"])

    def test_original_owner_can_record_boat_ownership_without_forcing_equipment(self):
        learner = PlayerDoc(uid="owner", name="船主", ext={
            "xtzb": {"owned": ["混沌钟"], "current": "混沌钟"},
            "equipment": {"至宝": "混沌钟"},
        })
        world = {"owners": {"虚天舟": {"uid": "owner", "name": "船主"}},
                 "equipped": {"混沌钟": {"uid": "owner", "sect": ""}}}

        claimed, _message = xtzb.grant_xutian_boat(learner, world, 123.0)

        self.assertFalse(claimed)
        self.assertIn("已认你为主", _message)
        self.assertEqual(xtzb.current(learner, 123.0), "混沌钟")
        self.assertEqual(learner.ext["equipment"]["至宝"], "混沌钟")
        self.assertNotIn("虚天舟", xtzb.state_of(learner)["owned"])
        self.assertNotIn("虚天舟", world["equipped"])

    def test_ship_cannot_be_equipped_through_ordinary_treasure_selection_without_inheritance(self):
        player = PlayerDoc(uid="without-inheritance", ext={
            "xtzb": {"owned": ["虚天舟"], "current": ""}})
        ok, message, delta = xtzb.equip(player, "虚天舟", {"owners": {}, "equipped": {}}, 123)
        self.assertFalse(ok)
        self.assertIn("虚天之主传承", message)
        self.assertEqual(delta, {})
        self.assertEqual(xtzb.current(player, 123), "")


if __name__ == "__main__":
    unittest.main()
