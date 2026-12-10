"""Original tier and post-location item modifier contracts."""

import unittest

from core import secret
from core.player import PlayerDoc


class SequenceRng:
    def __init__(self, *values):
        self.values = list(values)
        self.calls = 0

    def random(self):
        self.calls += 1
        return self.values.pop(0) if self.values else 0.0

    def choice(self, values):
        return values[0]


def row(name="试炼秘境"):
    return {
        "name": name,
        "one": [{"name": "低档", "class": "材料"}],
        "two": [{"name": "中档", "class": "材料"}],
        "three": [{"name": "高档", "class": "材料"}],
    }


def player(root_type="", **ext):
    root = {"name": root_type, "type": root_type} if root_type else {}
    return PlayerDoc(uid="drop-draft", ext={"linggen": root, **ext})


class OriginalDropModifierDraftTests(unittest.TestCase):
    def test_tier_draw_consumes_jyh_once_and_marks_quantity_multiplier(self):
        doc = player("神慧者", 天地气运=True, 剑云海庇护={"副本奖励": 2})
        loot = secret.original_drop(row(), SequenceRng(.0, .0, .0, .0), doc=doc)
        self.assertEqual(loot["tier"], "three")
        # 剑云海×5、神慧者×10、天地气运×2（原版三者在同一分支内连乘）
        self.assertEqual(loot["quantity"], 100)
        self.assertTrue(loot["tier_jyh_consumed"])
        self.assertEqual(doc.ext["剑云海庇护"]["副本奖励"], 1)

    def test_tier_one_source_overrides_keep_original_order(self):
        doc = player("神慧者", 天地气运=True, 剑云海庇护={"副本奖励": 1})
        loot = secret.original_drop(
            row("太极之阳"), SequenceRng(.0, .9, .0, .0), doc=doc)
        self.assertEqual(loot["tier"], "one")
        self.assertEqual(loot["quantity"], 100)
        self.assertTrue(loot["tier_jyh_consumed"])

    def test_old_god_tier_quantity_skips_generic_luck_and_lucky_buff_decay(self):
        doc = player("普通", luck=.99,
                     buffs={"lucky": {"times": 3, "bonus": .5}})
        loot = secret.original_drop(
            row("诸神黄昏·旧神界"), SequenceRng(.0, .9, .0, .0), doc=doc)
        result = secret.apply_original_dungeon_post_location_modifiers(
            doc, loot, row("诸神黄昏·旧神界"), SequenceRng(0.0))
        self.assertEqual(result["quantity"], 1)
        self.assertEqual(doc.ext["buffs"]["lucky"]["times"], 3)

    def test_generic_luck_and_lucky_buff_each_apply_once_and_consume_one_use(self):
        doc = player("普通", luck=1.0,
                     buffs={"lucky": {"times": 2, "bonus": .5}})
        loot = {"name": "高档", "class": "材料", "tier": "three", "quantity": 1}
        result = secret.apply_original_dungeon_post_location_modifiers(
            doc, loot, row(), SequenceRng(.0))
        self.assertEqual(result["quantity"], 2)
        self.assertEqual(doc.ext["buffs"]["lucky"]["times"], 1)

    def test_magic_card_flat_adds_apply_after_luck_doubling(self):
        # 原版：幸运翻倍对全部灵根生效（仅排除旧神界），魔卡少女系在其后平加。
        for root_type, extra in (("魔卡少女", 1), ("魔卡少女·觉醒", 2), ("魔卡少女·完全", 3)):
            doc = player(root_type, luck=1.0)
            loot = {"name": "高档", "class": "材料", "tier": "three", "quantity": 2}
            result = secret.apply_original_dungeon_post_location_modifiers(
                doc, loot, row(), SequenceRng(.99))
            self.assertEqual(result["quantity"], 2 * 2 + extra)

    def test_adventure_potion_is_consumed_before_tier_draw_except_old_god(self):
        active = player("魔法少女", dungeon_fortune={"remaining": 2, "rate": 10, "last_rate": 20})
        first = secret.original_drop(row(), SequenceRng(.9, .9, .9), doc=active)
        self.assertEqual(active.ext["dungeon_fortune"]["remaining"], 1)
        # z=0.25+0.10+0.50=0.85，roll .9 → 二档
        self.assertEqual(first["tier"], "two")

        old_god = player("普通", dungeon_fortune={"remaining": 2, "rate": 10, "last_rate": 20})
        secret.original_drop(row("诸神黄昏·旧神界"), SequenceRng(.9, .9, .9), doc=old_god)
        self.assertEqual(old_god.ext["dungeon_fortune"]["remaining"], 2)


if __name__ == "__main__":
    unittest.main()
