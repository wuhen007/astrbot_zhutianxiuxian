"""Source-parity regression draft; not executed during implementation phase."""
import copy
import random
import unittest
from unittest.mock import patch

from core import fashan, memory, secret
from core.player import PlayerDoc


def player(plane="凡间"):
    return PlayerDoc(uid="fashan-draft", name="测试道友", realm_index=60,
                     exp=10**9, stones=10**9, state="闭关中", state_start=70,
                     ext={"hp": 777, "xueqi": 10**9, "shouyuan": 10**9,
                          "linggen": {"name": "逐火行者"},
                          "memory": {"sim": 0, "factors": {}},
                          "fashan": {"owned": True, "plane": plane,
                                      "state": "空闲", "hp": 1000,
                                      "hp_max": 1000, "action": None}})


def row(name="灵墟洞天"):
    return {"name": name, "level": 20, "Price": 10, "experience": 4,
            "shouyuan": 2, "one": [{"name": "普通材料", "class": "材料"}],
            "two": [{"name": "中档材料", "class": "材料"}],
            "three": [{"name": "高档材料", "class": "材料"}]}


def pending(doc, *, automatic=False, rounds=1, interval=10, seed="draft", place=None):
    state = fashan.state_of(doc)
    place = row() if place is None else place
    state["state"] = "行动中"
    state["action"] = {"kind": "原版地点", "category": "秘境",
                       "place": place["name"], "plane": state["plane"],
                       "row": place, "rounds": rounds, "rounds_done": 0,
                       "count": 1, "start": 100, "end": 100 + rounds * interval,
                       "interval": interval, "settlement_id": seed,
                       "automatic": automatic, "battle_required": not automatic,
                       "addiction": rounds > 1}


def no_extra(*_args):
    return {}


def winning(actor, _row, _rng):
    return {"winner": 0, "a_hp": 800, "a_hp_max": 1000}


class FashanNamedPlaceDraftTests(unittest.TestCase):
    def test_law_guarantee_uses_memory_only_multiplier(self):
        # 律法保底由成功钩子（collect_original_dungeon_rewards）发放，件数只吃记忆倍率+平加。
        from core import dungeon
        doc = player()
        place = row("律法秘境")
        doc.ext["memory"] = {"sim": 0, "factors": {"律法": 1}}
        doc.ext["linggen"] = {"name": "逐火行者"}
        with patch("core.memory.effects", return_value={"item_mult": 3, "loot_bonus": 2}), \
                patch("core.memory.memory_factor_tier", return_value=1):
            items, _notes = dungeon.original_memory_law_rewards(
                doc, place, {}, "law-token", source="fashan")

        self.assertEqual(sum(items.values()), 5)

    def test_explicit_fashan_none_tier_revival_fallback_is_not_multiplied(self):
        doc = player()
        pending(doc)
        fallback = {"name": "起死回生丹", "class": "丹药", "quantity": 1,
                    "tier": "none", "t1": 0.5, "t2": 0.5}
        outcome = {"exp": 100, "xueqi": 50, "items": {"起死回生丹": 1}}
        callback = lambda *_args: {"item_multiplier": 4, "jyh_multiplier": 5,
                                   "resource_multiplier": 1}
        with patch.object(secret, "original_drop", return_value=fallback), \
                patch.object(secret, "original_settlement", return_value=outcome), \
                patch("core.suiyun.loot_mult", return_value=3), \
                patch("core.memory.effects", return_value={"item_mult": 2, "loot_bonus": 0}):
            ok, _message, items = fashan.settle_named_place(
                doc, 110, random.Random(5), battle_runner=winning,
                round_callback=callback)

        self.assertTrue(ok)
        self.assertEqual(items, {"起死回生丹": 1})

    def test_explicit_fashan_dedicated_callback_does_not_inherit_generic_clear_multipliers(self):
        doc = player()
        item = {"name": "普通材料", "class": "材料"}
        with patch("core.suiyun.loot_mult", return_value=4), \
                patch("core.memory.effects", return_value={"item_mult": 3, "loot_bonus": 0}):
            self.assertEqual(fashan._item_loot_multiplier(doc, item), 12)
            self.assertEqual(fashan._item_loot_multiplier(
                doc, {"name": "全服唯一物品", "全服唯一": True}), 1)

    def test_fashan_hidden_gift_uses_source_receipt_and_does_not_repeat(self):
        doc = player()
        doc.ext["岁月馈赠次数"] = 1
        lookup = lambda name: {"name": name, "class": "材料"}

        class FirstGiftRng:
            @staticmethod
            def random():
                return 0.0
            @staticmethod
            def choice(values):
                return values[0]

        with patch("core.suiyun.loot_mult", return_value=3), \
                patch("core.memory.effects", return_value={"item_mult": 2, "loot_bonus": 0}):
            reward, _note = fashan._settle_fashan_suiyun_gift(
                doc, "gift-token", True, FirstGiftRng(), lookup, {})
            duplicate, _duplicate_note = fashan._settle_fashan_suiyun_gift(
                doc, "gift-token", True, FirstGiftRng(), lookup, {})

        self.assertEqual(sum(reward.values()), 6)
        self.assertEqual(duplicate, {})
        self.assertEqual(doc.ext["岁月馈赠次数"], 0)
        self.assertEqual([entry["token"] for entry in doc.ext["岁月馈赠记录"]], ["gift-token"])
        self.assertEqual(doc.ext["岁月馈赠记录"][0]["reward"]["amount"], 6)
        self.assertEqual(doc.ext["岁月馈赠记录"][0]["remaining"], 0)

    def test_explicit_fashan_uses_supplied_round_callback_with_tier_flag(self):
        doc = player()
        place = row("往世星海")
        pending(doc, place=place)
        seen = []

        def source_round_callback(actor, action, token, battle_rng, won,
                                  base_items, resources, tier_drop, battle_result):
            seen.append((actor.uid, action["place"], token, won, tier_drop,
                         dict(base_items), dict(resources)))
            return {"items": {"法身剧情物品": 1}, "item_multiplier": 1,
                    "jyh_multiplier": 1, "resource_multiplier": 1}

        with patch("core.suiyun.loot_mult", return_value=3), \
                patch("core.memory.effects", return_value={"item_mult": 2, "loot_bonus": 0}), \
                patch("core.memory.add_sim", return_value=0):
            settled, _text, items = fashan.settle_named_place(
                doc, 110, random.Random(7), battle_runner=winning,
                round_callback=source_round_callback)

        self.assertTrue(settled)
        self.assertEqual(seen[0][:2], (doc.uid, "往世星海"))
        self.assertTrue(seen[0][4])
        # seed 7 下抽中二档「中档材料」，回调收到的 base_items 即该档掉落。
        self.assertEqual(seen[0][5], {"中档材料": 1})
        self.assertEqual(items.get("法身剧情物品"), 1)

    def test_automatic_draw_count_extra_and_callback_are_not_double_scaled(self):
        doc = player()
        place = row()
        place["items"] = [{"name": "普通材料", "class": "材料"}]
        pending(doc, automatic=True, place=place)
        calls = []

        def callback(actor, action, token, rng, won, items, resources, tier_drop,
                     battle_result):
            calls.append((token, won, dict(items), dict(resources)))
            actor.ext["world_hook_seen"] = True
            return {"item_multiplier": 30, "jyh_multiplier": 5,
                    "items": {"剧情信物": 1}}

        with patch("core.suiyun.loot_mult", return_value=5), \
                patch("core.memory.effects", return_value={"item_mult": 2, "loot_bonus": 1}):
            settled, _text, items = fashan.settle_named_place(
                doc, 110, random.Random(1), round_callback=callback)

        self.assertTrue(settled)
        self.assertEqual(items, {"普通材料": 61, "剧情信物": 1})
        self.assertEqual(calls[0][:2], ("draft:0", True))
        self.assertEqual(calls[0][3], {"exp": 0, "xueqi": 0})
        self.assertEqual(doc.ext["memory"]["sim"], 2)
        self.assertTrue(doc.ext["world_hook_seen"])
        self.assertEqual(doc.ext["hp"], 777)
        self.assertIsNone(fashan.state_of(doc)["action"])
        self.assertIn("draft:0", fashan.state_of(doc)["receipts"])

    def test_automatic_protected_items_are_at_most_one_and_not_regranted(self):
        for already_owned, expected in ((0, 1), (1, 0)):
            doc = player()
            place = row()
            place["items"] = [{"name": "唯一至宝", "全服唯一": True}]
            pending(doc, automatic=True, place=place)
            lookup = lambda name: {"name": name, "全服唯一": True}
            ok, _text, items = fashan.settle_named_place(
                doc, 110, random.Random(3), round_callback=no_extra,
                inventory={"唯一至宝": already_owned}, item_lookup=lookup)
            self.assertTrue(ok)
            self.assertEqual(items.get("唯一至宝", 0), expected)

    def test_explicit_single_is_real_battle_with_isolated_health_and_multiplier(self):
        doc = player()
        pending(doc)
        resources = {"exp": 100, "xueqi": 200, "items": {"普通材料": 2}}
        before_exp, before_xq = doc.exp, doc.ext["xueqi"]
        callback = lambda *_: {"item_multiplier": 3, "jyh_multiplier": 5,
                               "resource_multiplier": 7, "items": {"剧情信物": 1}}
        with patch.object(secret, "original_settlement", return_value=resources), \
                patch("core.suiyun.loot_mult", return_value=5), \
                patch("core.memory.effects", return_value={"item_mult": 2}):
            ok, _text, items = fashan.settle_named_place(
                doc, 110, random.Random(3), battle_runner=winning,
                round_callback=callback)
        self.assertTrue(ok)
        # 原版流程：先战斗、后抽档，抽取件数再乘 (红尘×先天×岁云)×记忆 + 记忆平加。
        self.assertEqual(items["普通材料"], 20)
        self.assertEqual(items["剧情信物"], 1)
        # 修为/血气倍率 = 红尘×先天×岁云 = 5（回调自报 7 不叠加）。
        self.assertEqual((doc.exp - before_exp, doc.ext["xueqi"] - before_xq), (500, 1000))
        self.assertEqual((doc.ext["hp"], doc.state, doc.state_start), (777, "闭关中", 70))
        self.assertEqual(fashan.state_of(doc)["hp"], 800)
        self.assertIn("draft:0", fashan.state_of(doc)["receipts"])

    def test_partially_due_rounds_and_repeated_calls_do_not_duplicate_rewards(self):
        doc = player()
        pending(doc, rounds=10)
        ok, _text, _items = fashan.settle_named_place(
            doc, 125, random.Random(2), battle_runner=winning, round_callback=no_extra)
        self.assertTrue(ok)
        self.assertEqual(fashan.state_of(doc)["action"]["rounds_done"], 2)
        after = copy.deepcopy(doc.model_dump())
        ok, _text, items = fashan.settle_named_place(
            doc, 125, random.Random(2), battle_runner=winning, round_callback=no_extra)
        self.assertFalse(ok)
        self.assertEqual(items, {})
        self.assertEqual(doc.model_dump(), after)

    def test_loss_keeps_next_rounds_and_grants_proficiency(self):
        doc = player()
        doc.ext["gongfa"] = ["鲲鹏宝术", "行字秘"]
        pending(doc, rounds=10)
        exp = doc.exp
        lose = lambda *_: {"winner": 1, "a_hp": 0, "a_hp_max": 1000}
        ok, _text, items = fashan.settle_named_place(
            doc, 110, random.Random(1), battle_runner=lose, round_callback=no_extra)
        self.assertTrue(ok)
        self.assertEqual(doc.exp - exp, 800)
        self.assertEqual(items, {})
        self.assertEqual(doc.ext["prof"], {"鲲鹏宝术": 2, "行字秘": 2})
        self.assertEqual(fashan.state_of(doc)["action"]["rounds_done"], 1)
        self.assertEqual(fashan.state_of(doc)["hp"], 0)
        self.assertEqual(doc.ext["hp"], 777)

    def test_loss_reports_prebattle_tier_without_delivering_items(self):
        # 原版：档位在战斗后抽取，败北不给档位奖励；但无档保底「起死回生丹」
        # 在抽档当场发放（SecretPlaceplusTask.js:529-531），与胜负无关。
        for tier, name, expected_flag, expected_items in (
                ("one", "普通材料", True, {}),
                ("none", "起死回生丹", False, {"起死回生丹": 1})):
            doc = player()
            pending(doc)
            before_exp = doc.exp
            seen = []

            def callback(actor, action, token, rng, won, items, resources, tier_drop,
                         battle_result):
                seen.append((won, dict(items), tier_drop))
                return {"resource_multiplier": 3}

            def lose(actor, place, rng):
                return {"winner": 1, "a_hp": 0, "a_hp_max": 1000}

            with patch.object(secret, "original_drop", return_value={
                    "name": name, "tier": tier, "quantity": 1}) as drop:
                ok, _text, items = fashan.settle_named_place(
                    doc, 110, random.Random(1), battle_runner=lose,
                    round_callback=callback)

            self.assertEqual(drop.call_count, 1)
            self.assertTrue(ok)
            self.assertEqual(seen, [(False, {}, expected_flag)])
            self.assertEqual(items, expected_items)
            # 败北固定修为 800，只乘真实状态倍率（此处无红尘/先天/岁云 → ×1）。
            self.assertEqual(doc.exp - before_exp, 800)

    def test_revival_cost_is_not_multiplied_or_cancelled_before_drop_scaling(self):
        doc = player()
        pending(doc)
        fashan.state_of(doc)["hp"] = 100
        result = {"exp": 0, "xueqi": 0, "items": {"起死回生丹": 1}}
        with patch.object(secret, "original_settlement", return_value=result), \
                patch("core.suiyun.loot_mult", return_value=1), \
                patch("core.memory.effects", return_value={"item_mult": 1}):
            ok, _text, items = fashan.settle_named_place(
                doc, 110, random.Random(1), battle_runner=winning,
                round_callback=lambda *_: {"item_multiplier": 5},
                inventory={"起死回生丹": 1})
        self.assertTrue(ok)
        # 起死回生丹消耗固定 1 件、不参与掉落倍率；同轮只回 1 件，净 0。
        self.assertEqual(items["起死回生丹"], 0)

    def test_bad_second_round_discards_private_player_mutations(self):
        doc = player()
        pending(doc, rounds=2)
        before = copy.deepcopy(doc.model_dump())
        battles = iter(({"winner": 0, "a_hp": 800, "a_hp_max": 1000}, {}))
        ok, _text, items = fashan.settle_named_place(
            doc, 120, random.Random(1), battle_runner=lambda *_: next(battles),
            round_callback=no_extra)
        self.assertFalse(ok)
        self.assertEqual(items, {})
        self.assertEqual(doc.model_dump(), before)

    def test_entry_costs_are_zeroed_by_suiyun_free_entry(self):
        doc = player()
        doc.ext["suiyun"] = {"awake": True, "stage": 3}
        before = (doc.stones, doc.exp, doc.ext["xueqi"], doc.ext["shouyuan"])
        ok, _text, tickets = fashan.begin_named_place(
            doc, row(), "秘境", 2, 100, addiction=True, inventory={})
        self.assertTrue(ok)
        self.assertEqual(tickets, {})
        after = (doc.stones, doc.exp, doc.ext["xueqi"], doc.ext["shouyuan"])
        # 原版 getSuiyunDungeonEntryPlace：岁云免费入场把 Price/experience/shouyuan 全清零。
        self.assertEqual(tuple(a - b for a, b in zip(before, after)), (0, 0, 0, 0))

    def test_explicit_base_minutes_are_source_7_or_10_and_ten_rounds(self):
        for category, expected_plane, minutes in (("秘境", "凡间", 7),
                                                 ("遮天位面", "遮天位面", 7),
                                                 ("下界八域", "下界八域", 10),
                                                 ("九天十地", "九天十地", 7)):
            for addiction in (False, True):
                doc = player(expected_plane)
                ok, _text, _tickets = fashan.begin_named_place(
                    doc, row(), category, 1, 100, addiction=addiction,
                    inventory={"秘境之匙": 1})
                self.assertTrue(ok)
                action = fashan.state_of(doc)["action"]
                self.assertEqual(action["rounds"], 10 if addiction else 1)
                self.assertEqual(action["interval"], minutes * 60)
