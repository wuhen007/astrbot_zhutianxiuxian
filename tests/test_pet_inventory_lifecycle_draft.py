"""Core pet inventory lifecycle regressions; intentionally unrun in this phase."""

import unittest

from core import pet, xiaoshijie


class _Roll:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value


class PetInventoryLifecycleDraft(unittest.TestCase):
    def test_missing_encounter_does_not_consume_talisman(self):
        ok, _, world, consume = xiaoshijie.tame(
            {"name": "测试小世界", "pets": [], "tame": None},
            "极品封灵符", _Roll(0.0), now=100)

        self.assertFalse(ok)
        self.assertFalse(consume)
        self.assertIsNone(world["tame"])

    def test_expired_encounter_clears_without_consuming_talisman(self):
        source = {"name": "测试小世界", "pets": [], "tame": {
            "beast": {"name": "野生灵狐", "type": "战斗", "quality": "仙胎", "traits": []},
            "expires": 100,
        }}

        ok, _, world, consume = xiaoshijie.tame(
            source, "极品封灵符", _Roll(0.0), now=100)

        self.assertFalse(ok)
        self.assertFalse(consume)
        self.assertIsNone(world["tame"])

    def test_attempted_tame_failure_consumes_talisman(self):
        source = {"name": "测试小世界", "pets": [], "tame": {
            "beast": {"name": "野生灵狐", "type": "战斗", "quality": "仙胎", "traits": []},
            "expires": 200,
        }}

        ok, _, world, consume = xiaoshijie.tame(
            source, "普通封灵符", _Roll(0.99), now=100)

        self.assertFalse(ok)
        self.assertTrue(consume)
        self.assertIsNone(world["tame"])

    def test_successful_tame_consumes_talisman(self):
        source = {"name": "测试小世界", "level": 2, "pets": [], "tame": {
            "beast": {"name": "野生灵狐", "type": "战斗", "quality": "仙胎", "traits": []},
            "expires": 200,
        }}

        ok, _, world, consume = xiaoshijie.tame(
            source, "普通封灵符", _Roll(0.0), now=100)

        self.assertTrue(ok)
        self.assertTrue(consume)
        self.assertIsNone(world["tame"])
        self.assertEqual(len(world["pets"]), 1)

    def test_complete_inventory_instance_round_trips_through_habitat(self):
        instance = {
            "id": 2801,
            "name": "冉遗鱼",
            "class": "仙宠",
            "type": "战斗",
            "品级": "仙兽",
            "等级": 17,
            "等级上限": 40,
            "经验": 6,
            "特性": ["勤勉", "护主"],
            "每级增加": 0.002,
            "加成": 0.034,
            "islockd": 1,
            "数量": 1,
            "自定义履历": {"来源": "野外", "标记": ["甲", "乙"]},
            "小世界状态": {
                "精力": 37,
                "最大精力": 100,
                "累倒": True,
                "累倒_counter": 2,
            },
        }

        ok, _, inventory, habitat = pet.transfer_inventory_pet_to_habitat(
            [instance], [], "冉遗鱼", settled_at=123.0, max_slots=1)
        self.assertTrue(ok)
        self.assertEqual(inventory, [])
        self.assertEqual(habitat[0]["纳戒数据"]["自定义履历"], instance["自定义履历"])
        self.assertEqual(habitat[0]["纳戒数据"]["islockd"], 1)
        self.assertEqual(habitat[0]["精力"], 37)
        self.assertTrue(habitat[0]["累倒"])

        habitat[0]["等级"] = 18
        habitat[0]["特性"] = ["勤勉", "护主", "守望"]
        habitat[0]["精力"] = 21
        habitat[0]["累倒_counter"] = 3
        ok, _, inventory, habitat = pet.restore_habitat_pet_to_inventory(
            inventory, habitat, "冉遗鱼")

        self.assertTrue(ok)
        restored = inventory[0]
        self.assertEqual(habitat, [])
        self.assertEqual(restored["id"], instance["id"])
        self.assertEqual(restored["自定义履历"], instance["自定义履历"])
        self.assertEqual(restored["islockd"], 1)
        self.assertEqual(restored["等级"], 18)
        self.assertEqual(restored["经验"], 6)
        self.assertEqual(restored["特性"], ["勤勉", "护主", "守望"])
        self.assertEqual(restored["小世界状态"], {
            "精力": 21, "最大精力": 100, "累倒": True, "累倒_counter": 3,
        })

    def test_same_name_pet_instances_always_remain_separate(self):
        first = {"name": "灵狐", "品级": "仙胎", "等级": 1, "特性": ["勤勉"], "数量": 1}
        second = {"name": "灵狐", "品级": "仙胎", "等级": 1, "特性": ["护主"], "数量": 1}

        inventory, merged = pet.add_inventory_pet_variant([first], second)

        self.assertFalse(merged)
        self.assertEqual(len(inventory), 2)
        self.assertEqual({tuple(item["特性"]) for item in inventory}, {("勤勉",), ("护主",)})

    def test_pet_switch_accepts_name_and_number_for_independent_instances(self):
        first = {"name": "灵狐", "level": 7, "exp": 3,
                 "instance_data": {"class": "仙宠", "品级": "仙仔", "特性": ["勤勉"]}}
        second = {"name": "灵狐", "level": 15, "exp": 2,
                  "instance_data": {"class": "仙宠", "品级": "仙仔", "特性": ["聪慧"]}}
        lookup = lambda _name: {"class": "仙宠", "name": "灵狐", "品级": "仙仔"}

        by_name = pet.switch_active_pet(None, [], {"灵狐": 2}, "灵狐", lookup, [first, second])
        by_number = pet.switch_active_pet(None, [], {"灵狐": 2}, "1002", lookup, [first, second])

        self.assertEqual((by_name[2]["level"], by_name[5][0]["level"]), (7, 15))
        self.assertEqual((by_number[2]["level"], by_number[5][0]["level"]), (15, 7))

    def test_active_pet_snapshot_survives_growth_and_evolution(self):
        base = {"id": 2801, "name": "灵狐", "class": "仙宠", "type": "幸运",
                "品级": "仙仔", "等级上限": 40, "每级增加": 0.02, "特性": ["勤勉"]}
        active = pet.active_instance({**base, "level": 12, "exp": 8})
        grown, levels = pet.gain_exp(active, 3, lambda _name: base)
        self.assertEqual((levels, grown["level"], grown["exp"], grown["加成"]), (1, 13, 2, 0.26))
        next_form = {**base, "id": 2802, "name": "灵狐·进阶", "品级": "仙兽", "等级上限": 60,
                     "每级增加": 0.03}
        evolved = pet.evolve_instance(grown, next_form, "均衡成长")
        self.assertEqual((evolved["level"], evolved["exp"], evolved["加成"]), (13, 2, 0.26))
        self.assertEqual(evolved["instance_data"]["id"], 2802)
        self.assertEqual(evolved["特性"], next_form["特性"])

    def test_wild_capture_success_consumes_encounter_and_returns_inventory_reward(self):
        world = {"name": "测试小世界", "tame": {
            "active": True,
            "beast": {"name": "野生灵狐", "type": "战斗", "quality": "仙仔",
                      "hp": 100, "traits": ["护主"]},
            "expires": 200,
        }}

        updated, result = pet.capture_wild_encounter(
            world, "普通封灵符", _Roll(0.1), now=100, now_ms=1234)

        self.assertTrue(result["attempted"])
        self.assertTrue(result["consumed"])
        self.assertTrue(result["clear_encounter"])
        self.assertTrue(result["success"])
        self.assertIsNone(updated["tame"])
        self.assertEqual(result["reward"]["name"], "野生灵狐")
        self.assertEqual(result["reward"]["品级"], "仙仔")
        self.assertEqual(result["reward"]["特性"], ["护主"])
        self.assertEqual(result["reward"]["初始加成"], 0.005)
        self.assertEqual(result["reward"]["每级增加"], 0.001)
        self.assertEqual(result["reward"]["加成"], 0.001)
        self.assertEqual(result["reward"]["数量"], 1)

    def test_wild_capture_failure_consumes_talisman_and_clears_encounter_without_reward(self):
        world = {"tame": {
            "active": True,
            "beast": {"name": "野生灵狐", "hp": 100},
            "expires": 200,
        }}

        updated, result = pet.capture_wild_encounter(
            world, "普通封灵符", _Roll(0.99), now=100)

        self.assertTrue(result["attempted"])
        self.assertTrue(result["consumed"])
        self.assertTrue(result["clear_encounter"])
        self.assertFalse(result["success"])
        self.assertIsNone(result["reward"])
        self.assertIsNone(updated["tame"])

    def test_expired_wild_encounter_clears_without_consuming_talisman(self):
        world = {"tame": {
            "active": True,
            "beast": {"name": "野生灵狐", "hp": 1},
            "expires": 100,
        }}

        updated, result = pet.capture_wild_encounter(
            world, "极品封灵符", _Roll(0.0), now=100)

        self.assertFalse(result["attempted"])
        self.assertFalse(result["consumed"])
        self.assertTrue(result["clear_encounter"])
        self.assertFalse(result["success"])
        self.assertIsNone(result["reward"])
        self.assertIsNone(updated["tame"])


if __name__ == "__main__":
    unittest.main()
