"""Unrun source-parity draft for original extra-tier and drop-gate rewards."""
import random
import unittest

from core import dungeon, secret
from core.player import PlayerDoc


class DungeonExtraTierRewardsDraft(unittest.TestCase):
    def test_wish_avatar_gets_three_first_tier_items_even_when_base_tier_is_empty(self):
        doc = PlayerDoc(uid="wish-draft", ext={"linggen": {"type": "愿望化身"}})
        items, _notes = dungeon.original_dungeon_wish_items(
            doc, {"one": [{"name": "低档", "class": "材料"}]}, random.Random(1))
        self.assertEqual(items, {"低档": 3})

    def test_hope_avatar_draws_six_from_first_and_second_tiers(self):
        doc = PlayerDoc(uid="hope-draft", ext={"linggen": {"type": "希望化身"}})
        items, _notes = dungeon.original_dungeon_wish_items(doc, {
            "one": [{"name": "低档", "class": "材料"}],
            "two": [{"name": "中档", "class": "材料"}],
        }, random.Random(2))
        self.assertEqual(items, {"低档": 6, "中档": 6})

    def test_circle_law_draws_nine_from_each_tier(self):
        doc = PlayerDoc(uid="circle-draft", ext={"linggen": {"type": "圆环之理"}})
        items, _notes = dungeon.original_dungeon_wish_items(doc, {
            "one": [{"name": "低档", "class": "材料"}],
            "two": [{"name": "中档", "class": "材料"}],
            "three": [{"name": "高档", "class": "材料"}],
        }, random.Random(3))
        self.assertEqual(items, {"低档": 9, "中档": 9, "高档": 9})

    def test_tier_gate_honours_magic_girl_and_suiyun_madoka(self):
        doc = PlayerDoc(uid="gate-draft", ext={
            "linggen": {"type": "魔法少女"},
            "suiyun": {"stage": 5, "awake": True},
        })
        row = {"name": "普通秘境", "one": [{"name": "一档", "class": "材料"}],
               "two": [{"name": "二档", "class": "材料"}],
               "three": [{"name": "三档", "class": "材料"}]}
        # 魔法少女把首档随机数压到 0.1 并加三档 0.5；岁云第五阶段 madoka
        # 再加二档 0.5，于是 0.236/0.1032/0.3961 三掷全部命中三档。
        drop = secret.original_drop(row, random.Random(4), (.1, .1, .1), doc=doc)
        self.assertEqual(drop["tier"], "three")
        self.assertEqual(drop["name"], "三档")
        self.assertEqual(drop["quantity"], 1)

    def test_divine_wisdom_root_tenth_tier_multiplies_quantity(self):
        doc = PlayerDoc(uid="divine-draft", ext={"linggen": {"type": "神慧者"}})
        row = {"name": "普通秘境", "three": [{"name": "三档", "class": "材料"}]}
        drop = secret.original_drop(row, random.Random(4), (1.0, 1.0, 1.0), doc=doc)
        self.assertEqual(drop["tier"], "three")
        self.assertEqual(drop["quantity"], 10)


if __name__ == "__main__":
    unittest.main()
