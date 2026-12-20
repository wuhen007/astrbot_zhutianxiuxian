"""Behavior regressions for Fashan named-place settlement and result ownership."""
import random
import unittest
from unittest.mock import patch

from core import fashan, secret
from core.player import PlayerDoc


def make_doc():
    return PlayerDoc(uid="fashan-source-draft", name="测试道友", realm_index=10,
                     physique_index=10, exp=0, stones=10**8, state="闭关中",
                     state_start=1, ext={"hp": 777, "xueqi": 0,
                         "memory": {"sim": 0, "factors": {}},
                         "fashan": {"owned": True, "plane": "凡间", "state": "行动中",
                                    "hp": 100, "hp_max": 100, "receipts": [],
                                    "action": {"kind": "原版地点", "category": "秘境",
                                        "place": "测试秘境", "plane": "凡间",
                                        "row": {"name": "测试秘境", "level": 10,
                                            "one": [{"name": "一档物品", "class": "材料"}],
                                            "two": [{"name": "二档物品", "class": "材料"}],
                                            "three": [{"name": "三档物品", "class": "材料"}]},
                                        "rounds": 1, "rounds_done": 0, "start": 1,
                                        "end": 2, "interval": 1,
                                        "settlement_id": "fashan-draft", "automatic": False,
                                        "battle_required": True}}})


def empty_callback(*_args):
    return {"items": {}, "source_item_multiplier": 1, "jyh_multiplier": 1,
            "resource_multiplier": 1}


class NamedPlaceEntryDraft(unittest.TestCase):
    def test_fashan_location_entry_uses_body_plane_without_true_body_coordinate_gate(self):
        doc = make_doc()
        fs = doc.ext["fashan"]
        fs.update({"state": "空闲", "action": None, "plane": "仙界",
                   "hp": 100, "hp_max": 100})
        doc.ext["plane"] = {"current": "凡间", "coords": {}, "known": ["凡间"]}
        doc.realm_index = 50
        row = {"name": "普通仙境", "Price": 0, "experience": 0,
               "one": [], "two": [], "three": []}
        ok, _message, _debits = fashan.begin_named_place(
            doc, row, "仙境", 1, 100, inventory={})
        self.assertTrue(ok)

    def test_fashan_category_route_gate_does_not_require_true_body_realm_or_track(self):
        doc = make_doc()
        doc.ext["fashan"].update({"state": "空闲", "action": None,
                                  "plane": "下界八域", "hp": 100, "hp_max": 100})
        doc.realm_index = 0
        doc.ext["plane"] = {"current": "凡间", "coords": {}, "known": ["凡间"]}
        row = {"name": "鲲鹏巢", "Price": 0, "experience": 0,
               "one": [], "two": [], "three": []}
        ok, _message, _debits = fashan.begin_named_place(
            doc, row, "下界八域", 1, 100, inventory={})
        self.assertTrue(ok)

    def test_suiyun_and_memory_apply_original_cost_exemptions_in_source_order(self):
        doc = make_doc()
        doc.ext["fashan"]["state"] = "空闲"
        doc.ext["fashan"]["action"] = None
        doc.exp = 10_000
        doc.stones = 10_000
        doc.ext["xueqi"] = 10_000
        doc.ext["shouyuan"] = 10_000
        doc.ext["fashan"]["plane"] = "仙界"
        doc.realm_index = 45
        doc.ext["plane"] = {"current": "仙界", "coords": {},
                            "known": ["凡间", "仙界"]}
        doc.ext["suiyun"] = {"awake": True, "stage": 3}
        row = {"name": "普通仙境", "Price": 100, "experience": 200, "shouyuan": 50,
               "one": [], "two": [], "three": []}

        ok, _message, debits = fashan.begin_named_place(
            doc, row, "仙境", 1, 100, inventory={})

        self.assertTrue(ok)
        self.assertEqual(debits, {})
        self.assertEqual((doc.stones, doc.exp, doc.ext["xueqi"], doc.ext["shouyuan"]),
                         (10_000, 10_000, 10_000, 10_000))

    def test_memory_gate_reduces_fashan_cost_without_removing_dungeon_rewards(self):
        doc = make_doc()
        doc.ext["fashan"]["state"] = "空闲"
        doc.ext["fashan"]["action"] = None
        doc.exp = 10_000
        doc.stones = 10_000
        doc.ext["xueqi"] = 10_000
        doc.ext["shouyuan"] = 10_000
        doc.ext["suiyun"] = {"awake": True, "stage": 1}
        doc.ext["linggen"] = {"name": "金血之体", "type": "记忆命途"}
        doc.ext["memory"] = {"factors": {"门径": 2}}
        doc.ext["extra_cultivation"] = {
            "version": 2,
            "selected_track": "mijing",
            "levels": {"mijing": 12, "xiangu": 2, "huafen": 1},
            "overrides": {"mijing": True},
            "synced": {},
        }
        row = {"name": "凡间秘境", "Price": 101, "experience": 101, "shouyuan": 101,
               "one": [], "two": [], "three": []}

        ok, _message, _debits = fashan.begin_named_place(
            doc, row, "秘境", 1, 100, inventory={})

        self.assertTrue(ok)
        # Source order: Memory reduces 101 to ceil(70.7)=71; stage 1 does
        # not exempt resources, and one-off exploration does not consume a key.
        self.assertEqual((doc.stones, doc.exp, doc.ext["xueqi"], doc.ext["shouyuan"]),
                         (9_929, 9_929, 9_929, 9_929))


class NamedPlaceSettlementDraft(unittest.TestCase):
    def test_fashan_jiehai_timeout_draw_settles_without_zeroing_hp_or_loot(self):
        doc = make_doc()
        fs = doc.ext["fashan"]
        fs.update({"state": "行动中", "hp": 100, "hp_max": 100,
                   "action": {"kind": "界海", "place": "接引古殿",
                              "place_definition": {"name": "接引古殿"},
                              "actor_snapshot": doc.model_dump(),
                              "start": 1, "end": 2, "settlement_id": "jiehai-timeout"}})

        ok, message, items, _learned = fashan.settle_detailed(
            doc, 3, random.Random(1),
            jiehai_battle_runner=lambda *_args: {
                "winner": None, "timed_out": True, "a_hp": 55,
                "a_hp_max": 100, "log": ["战斗未决"],
            },
        )

        self.assertTrue(ok)
        self.assertIn("未决，保留气血", message)
        self.assertEqual(fashan.state_of(doc)["hp"], 55)
        self.assertEqual(fashan.state_of(doc)["action"], None)
        self.assertEqual(items, {})

    def test_raw_win_rolls_tier_after_battle_and_malignant_before_multiplier(self):
        doc = make_doc()
        calls = []
        tier = {"name": "一档物品", "class": "材料", "quantity": 1,
                "tier": "one", "t1": 1, "t2": 1}

        def battle(_actor, action, _rng):
            calls.append(("battle", None))
            return {"winner": 0, "a_hp": 70, "a_hp_max": 100,
                    "state_updates": {"fashan": {"hp": 70}}}

        def malignant(*_args):
            calls.append(("malignant", None))
            return {}, []

        def callback(_actor, _action, _token, _rng, won, *_rest):
            calls.append(("callback", won))
            return empty_callback()

        def prepare(*_args, **_kwargs):
            calls.append(("prepare", None))
            return {"source_item_multiplier": 1, "memory_multiplier": 1,
                    "jyh_multiplier": 1, "resource_multiplier": 1,
                    "consume_pangu": False}

        with patch.object(secret, "original_drop",
                          side_effect=lambda *_args, **_kwargs: (
                              calls.append(("tier", None)) or tier)), \
                patch("core.dungeon.prepare_original_dungeon_rewards", side_effect=prepare), \
                patch("core.dungeon_malignant.apply_dungeon_malignant", side_effect=malignant):
            ok, _message, items = fashan.settle_named_place(
                doc, 2, random.Random(1), battle_runner=battle,
                round_callback=callback)

        self.assertTrue(ok)
        # 通关计数与文鲜进度由生产侧 victory 回调（collect_original_dungeon_rewards）
        # 拥有，settle 本身只做 战斗→抽档→恶性支线→倍率→回调。
        self.assertEqual(calls, [("battle", None), ("tier", None),
                                 ("malignant", None), ("prepare", None),
                                 ("callback", True)])
        self.assertEqual(items.get("一档物品"), 1)
        self.assertNotIn("副本通关次数", doc.ext)
        self.assertEqual(fashan.state_of(doc)["hp"], 70)
        self.assertEqual(doc.ext["hp"], 777)

    def test_location_modifiers_precede_common_snapshot_and_side_rewards_stay_unscaled(self):
        doc = make_doc()
        doc.ext["linggen"] = {"type": "愿望化身"}
        calls = []
        loot = {"name": "一档物品", "class": "材料", "quantity": 1,
                "tier": "one", "t1": 1, "t2": 1}

        def location(*_args, **kwargs):
            phase = kwargs.get("phase")
            calls.append(("location", phase))
            return {"items": {"地点奖励": 1} if phase == "before_malignant" else {},
                    "notes": []}

        def post_location(_doc, selected, *_args, **_kwargs):
            calls.append(("post_location", None))
            return dict(selected)

        def prepare(*_args, **_kwargs):
            calls.append(("multipliers", None))
            return {"resource_multiplier": 1, "source_item_multiplier": 2,
                    "memory_multiplier": 3, "jyh_multiplier": 5,
                    "consume_pangu": False}

        def malignant(*_args, **_kwargs):
            calls.append(("malignant", None))
            return {"恶性支线": 1}, []

        def round_callback(*_args):
            calls.append(("collector", None))
            return {"items": {"collector支线": 2}}

        with patch.object(secret, "original_drop", return_value=loot), \
                patch.object(secret, "apply_original_dungeon_post_location_modifiers",
                             side_effect=post_location), \
                patch("core.dungeon.prepare_original_dungeon_rewards", side_effect=prepare), \
                patch("core.dungeon_malignant.apply_dungeon_malignant", side_effect=malignant):
            ok, _message, items = fashan.settle_named_place(
                doc, 2, random.Random(3),
                battle_runner=lambda *_args: {"winner": 0, "a_hp": 80, "a_hp_max": 100},
                round_callback=round_callback, location_event_callback=location)

        self.assertTrue(ok)
        self.assertEqual([name for name, _ in calls], [
            "location", "malignant", "location", "post_location", "multipliers", "collector"])
        # The tier receives source × innate × Memory × JYH = 30; the
        # Wish-avatar draw and named-location/collector rewards remain flat.
        self.assertEqual(items["一档物品"], 33)
        self.assertEqual(items["地点奖励"], 1)
        self.assertEqual(items["恶性支线"], 1)
        self.assertEqual(items["collector支线"], 2)

    def test_raw_loss_keeps_named_location_rewards_but_drops_unprotected_tier(self):
        doc = make_doc()
        phases = []

        def location(*_args, **kwargs):
            phase = kwargs.get("phase")
            phases.append(phase)
            return {"items": {"地点战利品": 2} if phase == "before_malignant" else {},
                    "notes": []}

        with patch.object(secret, "original_drop", return_value={
                "name": "一档物品", "class": "材料", "quantity": 1,
                "tier": "one", "t1": 1, "t2": 1}), \
                patch("core.dungeon.prepare_original_dungeon_rewards", return_value={
                    "resource_multiplier": 1, "source_item_multiplier": 1,
                    "memory_multiplier": 1, "jyh_multiplier": 1,
                    "consume_pangu": False}), \
                patch("core.dungeon_malignant.apply_dungeon_malignant", return_value=(
                    {"恶性支线": 1}, [])):
            ok, _message, items = fashan.settle_named_place(
                doc, 2, random.Random(4),
                battle_runner=lambda *_args: {"winner": 1, "a_hp": 0, "a_hp_max": 100},
                round_callback=lambda *_args: {}, location_event_callback=location)

        self.assertTrue(ok)
        self.assertEqual(phases, ["before_malignant", "after_malignant"])
        self.assertNotIn("一档物品", items)
        self.assertEqual(items["地点战利品"], 2)
        self.assertEqual(items["恶性支线"], 1)

    def test_raw_loss_uses_selected_tier_without_calling_win_settlement(self):
        doc = make_doc()
        callback_calls = []
        fail = lambda *_args: {"winner": 1, "a_hp": 0, "a_hp_max": 100}

        def callback(_actor, _action, _token, _rng, won, *_rest):
            callback_calls.append(won)
            return {"protected": True,
                    "resource_base_override": {"exp": 1600, "xueqi": 1200},
                    "resource_multiplier": 6, "items": {}}

        with patch.object(secret, "original_drop", return_value={
                "name": "一档物品", "class": "材料", "quantity": 1,
                "tier": "one", "t1": 1, "t2": 1}) as drop, \
                patch.object(secret, "original_settlement") as win_settlement, \
                patch("core.dungeon.prepare_original_dungeon_rewards", return_value={
                    "resource_multiplier": 3, "source_item_multiplier": 1,
                    "memory_multiplier": 1, "jyh_multiplier": 1,
                    "consume_pangu": False}), \
                patch("core.dungeon_malignant.apply_dungeon_malignant", return_value=({}, [])):
            ok, _message, items = fashan.settle_named_place(
                doc, 2, random.Random(2), battle_runner=fail,
                round_callback=callback)

        self.assertTrue(ok)
        self.assertEqual(callback_calls, [False])
        drop.assert_called_once()
        win_settlement.assert_not_called()
        self.assertEqual((doc.exp, doc.ext["xueqi"]), (4800, 3600))
        self.assertEqual(items, {"一档物品": 1})

    def test_plain_loss_800_uses_common_resource_multiplier_and_returns_none_tier_item(self):
        doc = make_doc()
        doc.ext["剑云海庇护"] = {"副本奖励": 1}
        lose = lambda *_args: {"winner": 1, "a_hp": 0, "a_hp_max": 100}

        with patch.object(secret, "original_drop", return_value={
                "name": "起死回生丹", "class": "丹药", "quantity": 1,
                "tier": "none", "t1": .5, "t2": .5}) as drop, \
                patch.object(secret, "original_settlement") as win_settlement, \
                patch("core.dungeon.prepare_original_dungeon_rewards", return_value={
                    "resource_multiplier": 9, "source_item_multiplier": 1,
                    "memory_multiplier": 1, "jyh_multiplier": 1,
                    "consume_pangu": False}) as multiplier, \
                patch("core.dungeon_malignant.apply_dungeon_malignant", return_value=({}, [])):
            ok, _message, items = fashan.settle_named_place(
                doc, 2, random.Random(5), battle_runner=lose,
                round_callback=lambda *_args: {"resource_multiplier": 9, "items": {}})

        self.assertTrue(ok)
        drop.assert_called_once()
        win_settlement.assert_not_called()
        multiplier.assert_called_once()
        self.assertEqual(doc.exp, 7200)
        self.assertEqual(items, {"起死回生丹": 1})
        self.assertEqual(doc.ext["剑云海庇护"]["副本奖励"], 1)

    def test_none_tier_revival_is_not_scaled_or_jyh_consuming(self):
        doc = make_doc()
        doc.ext["剑云海庇护"] = {"副本奖励": 1}
        win = lambda *_args: {"winner": 0, "a_hp": 80, "a_hp_max": 100}

        with patch.object(secret, "original_drop", return_value={
                "name": "起死回生丹", "class": "丹药", "quantity": 1,
                "tier": "none", "t1": .5, "t2": .5}), \
                patch("core.secret.original_dungeon_loot_multiplier", return_value={
                    "resource_multiplier": 4, "source_item_multiplier": 1,
                    "memory_multiplier": 1, "jyh_multiplier": 1,
                    "consume_pangu": False}), \
                patch("core.dungeon_malignant.apply_dungeon_malignant", return_value=({}, [])):
            ok, _message, items = fashan.settle_named_place(
                doc, 2, random.Random(3), battle_runner=win,
                round_callback=lambda *_args: {"item_multiplier": 20,
                                               "jyh_multiplier": 5,
                                               "resource_multiplier": 1})

        self.assertTrue(ok)
        self.assertEqual(items.get("起死回生丹"), 1)
        self.assertEqual(doc.ext["剑云海庇护"]["副本奖励"], 1)


if __name__ == "__main__":
    unittest.main()
