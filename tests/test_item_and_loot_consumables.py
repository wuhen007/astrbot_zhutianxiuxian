import random
import time
import unittest
from unittest.mock import patch

from core import cultivate, dungeon, era, items, secret, trib, yuanshen
from core.player import PlayerDoc


class FixedRandom(random.Random):
    def random(self):
        return 0.99


class ItemConsumableTests(unittest.TestCase):
    def test_dingling_bead_reveals_once_and_keeps_input_doc_unchanged(self):
        doc = PlayerDoc(uid="dingling", ext={
            "linggen": {"name": "先天道胎"},
            "legacy_source": {"linggenshow": 1},
        })
        item = {"name": "定灵珠", "class": "道具", "type": "探灵"}

        ok, text, updated, consume = items.use_item(doc, item, 1)

        self.assertTrue(ok)
        self.assertTrue(consume)
        self.assertIn("先天道胎", text)
        self.assertEqual(updated.ext["legacy_source"]["linggenshow"], 0)
        self.assertEqual(doc.ext["legacy_source"]["linggenshow"], 1)
        again = items.use_item(updated, item, 1)
        self.assertFalse(again[0])
        self.assertFalse(again[3])

    def test_special_route_items_are_not_consumed_by_generic_use(self):
        doc = PlayerDoc(uid="special-route")
        cases = (
            ({"name": "九转天药", "class": "丹药", "type": "天药", "yuanshen": 100},
             "#服食天药"),
            ({"name": "神火丹", "class": "丹药", "type": "神火"}, "#服用神火丹点燃神火"),
            ({"name": "性转丹", "class": "丹药", "type": "性别"}, "#设置性别"),
            ({"name": "破境丹", "class": "丹药", "type": "突破"}, "#突破"),
            ({"name": "如梦的加持", "class": "丹药", "type": "出金率", "chujin": 50},
             "#秘境寻宝"),
        )
        for item, command in cases:
            with self.subTest(item=item["name"]):
                ok, text, _updated, consume = items.use_item(doc, item, 1)
                self.assertFalse(ok)
                self.assertFalse(consume)
                self.assertIn(command, text)

    def test_heart_recovery_uses_yuanshen_state_and_only_takes_needed_pills(self):
        doc = PlayerDoc(uid="heart-recovery")
        state = yuanshen.ensure(doc)
        cap = yuanshen.heart_max(doc, state)
        now = time.time()
        state["heart"] = {"cur": cap - 10, "max": cap, "last": now}
        yuanshen.save(doc, state)
        item = {"name": "太虚养神丹", "class": "丹药", "type": "心神恢复", "heart": 25}

        qty, note = items.daoxin_qty(doc, item, 3)
        ok, text, updated, consume = items.use_item(doc, item, qty, now=now + 1)

        self.assertEqual(qty, 1)
        self.assertIn("余 2 颗留在纳戒", note)
        self.assertTrue(ok)
        self.assertTrue(consume)
        self.assertIn("心神恢复 10", text)
        self.assertEqual(yuanshen.heart_of(updated, now + 1)[0], cap)
        self.assertEqual(yuanshen.heart_of(doc, now + 1)[0], cap - 10)

    def test_heart_limit_pills_obey_per_item_use_limit_and_insight_is_allocatable(self):
        doc = PlayerDoc(uid="heart-limit", ext={"gongfa": ["混元功"]})
        pill = {"name": "七窍养神丹", "class": "丹药", "type": "心神上限",
                "heartMax": 3, "useLimit": 2}
        first = items.use_item(doc, pill, 1)
        second = items.use_item(first[2], pill, 1)
        blocked = items.use_item(second[2], pill, 1)
        self.assertTrue(first[0] and first[3])
        self.assertTrue(second[0] and second[3])
        self.assertFalse(blocked[0] or blocked[3])
        self.assertEqual(second[2].ext["item_use_counts"]["七窍养神丹"], 2)
        self.assertEqual(yuanshen.heart_max(second[2]), yuanshen.heart_max(doc) + 6)

        insight = {"name": "功法参悟丹", "class": "丹药", "type": "功法感悟", "insight": 50}
        ok, _text, learned, consume = items.use_item(second[2], insight, 1)
        self.assertTrue(ok and consume)
        self.assertEqual(learned.ext["insight"], 50)
        allocated, _message = trib.allocate(learned, "混元功", 30)
        self.assertTrue(allocated)
        self.assertEqual(learned.ext["insight"], 20)


class LootPillTests(unittest.TestCase):
    def test_regular_loot_pill_uses_best_available_high_tier_bonus(self):
        doc = PlayerDoc(uid="loot-rate")
        inventory = {"如梦的加持": 1, "琴笙的加持": 2}
        definitions = {
            "如梦的加持": {"name": "如梦的加持", "type": "出金率", "chujin": 50},
            "琴笙的加持": {"name": "琴笙的加持", "type": "出金率", "chujin": 35},
        }

        rates, debits, hidden, name = era.prepare_exploration_loot(
            doc, inventory, definitions.get, (0.99, 0.5, 0.25))

        self.assertEqual(name, "如梦的加持")
        self.assertEqual(debits, {"如梦的加持": -1})
        self.assertEqual(rates, (0.99, 0.5, 0.75))
        self.assertEqual(hidden, 0)

    def test_year_gift_pays_once_for_ten_explorations_then_expires(self):
        doc = PlayerDoc(uid="year-gift")
        gift = {"name": "岁月的馈赠", "type": "出金率", "chujin": 50, "hiddenChance": 0.5}
        definitions = {"岁月的馈赠": gift}
        inventory = {"岁月的馈赠": 1}
        rng = FixedRandom()

        for index in range(10):
            rates, debits, hidden, name = era.prepare_exploration_loot(
                doc, inventory, definitions.get, (0.99, 0.5, 0.25))
            self.assertEqual(name, "岁月的馈赠")
            self.assertEqual(rates[2], 0.75)
            self.assertEqual(hidden, 0.5)
            if index == 0:
                self.assertEqual(debits, {"岁月的馈赠": -1})
                inventory["岁月的馈赠"] = 0
            else:
                self.assertEqual(debits, {})
            secret.settle_suiyun_gift(doc, f"gift:{index}", False, rng, definitions.get)

        self.assertEqual(doc.ext["岁月馈赠次数"], 0)
        rates, debits, hidden, name = era.prepare_exploration_loot(
            doc, inventory, definitions.get, (0.99, 0.5, 0.25))
        self.assertEqual((rates, debits, hidden, name), ((0.99, 0.5, 0.25), {}, 0.0, ""))

    def test_rejected_timed_dungeon_collector_rolls_back_gift_charges_and_receipt(self):
        doc = PlayerDoc(uid="gift-rollback", ext={"hp": 100, "xueqi": 0})
        gift = {"name": "岁月的馈赠", "type": "出金率", "chujin": 50, "hiddenChance": 0.5}
        definitions = {"岁月的馈赠": gift}
        row = {"name": "测试秘境", "one": [], "two": [], "three": []}
        action = {"kind": "秘境", "place": "测试秘境", "settlement_id": "gift-reject"}
        with patch.object(secret, "original_drop", return_value=None), \
             patch("core.dungeon_malignant.apply_dungeon_malignant", return_value=({}, [])):
            settled, _text, delta, result = dungeon._settle_original_dungeon_round(
                doc, row, action, 10, FixedRandom(),
                battle_runner=lambda *_args: {"winner": 0, "hp": 100},
                victory_callback=lambda *_args: {"applied": False},
                inventory={"岁月的馈赠": 1}, item_lookup=definitions.get)

        self.assertTrue(settled)
        self.assertTrue(result["duplicate"])
        self.assertEqual(delta, {})
        self.assertNotIn("岁月馈赠次数", doc.ext)
        self.assertNotIn("岁月馈赠记录", doc.ext)


class BreakthroughPillTests(unittest.TestCase):
    def test_one_key_break_spends_one_pill_per_attempt_until_pills_run_out(self):
        levels = [
            {"level": "凡人", "exp": 100},
            {"level": "筑基", "exp": 100},
            {"level": "金丹", "exp": 100},
            {"level": "元婴", "exp": 100},
        ]
        doc = PlayerDoc(uid="break-pill", exp=200, ext={"potential": 20})
        pills_used = [0]

        _message, updated, _grass = cultivate.one_key_break(
            doc, levels, 1.0, 0.3, FixedRandom(), breakthrough_pills=2,
            breakthrough_pills_used=pills_used)

        self.assertEqual(pills_used[0], 2)
        self.assertEqual(updated.realm_index, 2)
        self.assertEqual(doc.realm_index, 0)


if __name__ == "__main__":
    unittest.main()
