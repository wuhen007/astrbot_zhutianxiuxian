"""Regression tests for source-ordered timed, addiction and Fashan settlements."""
import random
import unittest
from pathlib import Path
from unittest.mock import patch

from core import dungeon
from core.player import PlayerDoc


class TestOriginalDungeonSettlement(unittest.TestCase):
    def _doc(self, *, addiction=False):
        ext = {"hp": 777, "xueqi": 0,
               "original_expedition": {"kind": "秘境", "place": "大荒峡谷",
                   "ends_at": 1, "settlement_id": "clear-1",
                   "row": {"name": "大荒峡谷", "one": [{"name": "材料", "class": "材料"}],
                           "two": [], "three": []}, "loot": None}}
        if addiction:
            ext.pop("original_expedition")
            ext[dungeon.PLANE_ADDICT_KEY] = {
                "kind": "禁地", "place": "大荒峡谷",
                "row": {"name": "大荒峡谷", "one": [{"name": "材料", "class": "材料"}],
                        "two": [], "three": []},
                "rounds_total": 1, "rounds_done": 0, "interval": 60,
                "start_at": 1, "end_at": 61, "settlement_seed": "addiction-1"}
        return PlayerDoc(uid="source-order", realm_index=5, physique_index=5, ext=ext)

    def _run(self, doc, winner, *, callback=None, defeat=None, post=None):
        calls = []
        loot = {"name": "材料", "class": "材料", "quantity": 1,
                "tier": "one", "t1": 1, "t2": 1}
        def battle(*_args):
            calls.append("battle")
            return {"winner": winner, "hp": 50, "a_hp": 50, "log": []}
        def prepare(*_args, **_kwargs):
            calls.append("multipliers")
            return {"resource_multiplier": 3, "item_multiplier": 15,
                    "source_item_multiplier": 3, "memory_multiplier": 1,
                    "jyh_multiplier": 5, "consume_pangu": False}
        def malignant(*_args, **_kwargs):
            calls.append("malignant")
            return {}, []
        def drop(*_args, **_kwargs):
            calls.append("tier")
            return loot
        with patch("core.dungeon.secret.original_drop", side_effect=drop), \
             patch("core.dungeon.prepare_original_dungeon_rewards", side_effect=prepare), \
             patch("core.dungeon_malignant.apply_dungeon_malignant", side_effect=malignant):
            if dungeon.PLANE_ADDICT_KEY in doc.ext:
                result = dungeon.settle_plane_addiction(
                    doc, 62, random.Random(1), battle_runner=battle,
                    victory_callback=callback, defeat_callback=defeat)
                return result, calls
            result = dungeon.settle_original_expedition(
                doc, 2, random.Random(1), battle_runner=lambda actor, action, rng: battle(actor, action, rng),
                victory_callback=callback, defeat_callback=defeat,
                post_round_callback=post)
            return result, calls

    def test_single_expedition_runs_post_round_hook_even_on_defeat(self):
        doc = self._doc()
        seen = []
        def post(actor, row, round_index, battle, snapshot):
            seen.append((row.get("name"), round_index, snapshot.get("round_index")))
            return {"notes": ["【旧怨偷袭】测试天骄额外削去 10 点气血。"]}
        (settled, text, _items, result), _calls = self._run(doc, 1, post=post)
        self.assertTrue(settled)
        self.assertFalse(result["won"])
        self.assertEqual(seen, [("大荒峡谷", 0, 0)])
        self.assertIn("【旧怨偷袭】测试天骄额外削去 10 点气血。", text)

    def test_timed_source_order_and_success_hook_only_raw_win(self):
        doc = self._doc()
        seen = []
        (settled, _text, items, result), calls = self._run(
            doc, 0, callback=lambda *_args: (seen.append("success") or {"items": {}}))
        self.assertTrue(settled)
        self.assertEqual(calls, ["battle", "tier", "malignant", "multipliers"])
        self.assertEqual(seen, ["success"])
        self.assertTrue(result["won"])
        self.assertEqual(items.get("材料"), 15)

    def test_success_collector_owns_progress_and_victory_receipt(self):
        doc = self._doc()
        real_collect = dungeon.collect_original_dungeon_rewards
        def collector(*args, **kwargs):
            return real_collect(*args, **kwargs)
        with patch("core.dungeon.secret.original_drop", return_value={
                "name": "材料", "class": "材料", "quantity": 1,
                "tier": "one", "t1": 1, "t2": 1}), \
             patch("core.dungeon.prepare_original_dungeon_rewards", return_value={
                 "resource_multiplier": 1, "item_multiplier": 1,
                 "source_item_multiplier": 1, "memory_multiplier": 1,
                 "jyh_multiplier": 1, "consume_pangu": False}), \
             patch("core.dungeon_malignant.apply_dungeon_malignant", return_value=({}, [])), \
             patch("core.dungeon.collect_original_dungeon_rewards", side_effect=collector) as collector_mock:
            dungeon.settle_original_expedition(
                doc, 2, random.Random(4),
                battle_runner=lambda *_args: {"winner": 0, "hp": 50})
        self.assertEqual(doc.ext["original_dungeon_victory_receipts"], ["clear-1"])
        self.assertEqual(doc.ext["副本通关次数"], 1)
        collector_mock.assert_called_once()

    def test_success_collector_does_not_double_add_wenxian_reward_to_player_exp(self):
        doc = self._doc()
        with patch("core.dungeon.secret.original_drop", return_value={
                "name": "材料", "class": "材料", "quantity": 1,
                "tier": "one", "t1": 1, "t2": 1}), \
             patch("core.dungeon.prepare_original_dungeon_rewards", return_value={
                 "resource_multiplier": 1, "item_multiplier": 1,
                 "source_item_multiplier": 1, "memory_multiplier": 1,
                 "jyh_multiplier": 1, "consume_pangu": False}), \
             patch("core.dungeon_malignant.apply_dungeon_malignant", return_value=({}, [])), \
             patch("core.wenxian.apply_dungeon_success", return_value={
                 "daily_completed": True, "daily_progress": 3, "daily_reward_exp": 500,
                 "weekly_progress": 1}):
            dungeon.settle_original_expedition(
                doc, 2, random.Random(7),
                battle_runner=lambda *_args: {"winner": 0, "hp": 50})
        # 问仙令每日经验只记在文鲜任务里，绝不二次加到玩家修为。
        from core.secret import original_win_rewards
        expected = original_win_rewards(6, 6, None, {"t1": 1, "t2": 1})["exp"]
        self.assertEqual(doc.exp, expected)
        self.assertNotEqual(doc.exp, expected + 500)

    def test_success_collector_duplicate_receipt_stops_the_second_award(self):
        doc = self._doc()
        doc.ext["original_dungeon_victory_receipts"] = ["clear-1"]
        seen = []
        settled, _text, items, result = dungeon.settle_original_expedition(
            doc, 2, random.Random(5),
            battle_runner=lambda *_args: {"winner": 0, "hp": 50},
            victory_callback=lambda *_args: (seen.append(True) or {"items": {"材料": 2}}))
        # 已完成但已入账：回调不再发放，陈旧行动被回收，避免调度器反复重结。
        self.assertTrue(settled)
        self.assertTrue(result["duplicate"])
        self.assertEqual(seen, [])
        self.assertEqual(items, {})
        self.assertNotIn("original_expedition", doc.ext)

    def test_named_action_restores_only_its_owned_busy_state(self):
        doc = self._doc()
        doc.state = "闭关中"
        doc.state_start = 12
        doc.ext["original_expedition_state_owner"] = {
            "settlement_id": "clear-1", "state": "闭关中", "state_start": 12}
        settled, _text, _items, _result = dungeon.settle_original_expedition(
            doc, 2, random.Random(9),
            battle_runner=lambda *_args: {"winner": 1, "hp": 50},
            defeat_callback=lambda actor, *_args: {
                "triggered": True, "saved": False, "hp": 25,
                "state_updates": {"other_action": {"active": True}}})
        self.assertTrue(settled)
        self.assertEqual((doc.state, doc.state_start), ("闭关中", 12))
        self.assertEqual(doc.ext["other_action"], {"active": True})
        self.assertNotIn("original_expedition_state_owner", doc.ext)

    def test_named_action_does_not_reset_unowned_busy_state(self):
        doc = self._doc()
        doc.state = "战斗中"
        doc.ext.pop("original_expedition_state_owner", None)
        dungeon.settle_original_expedition(
            doc, 2, random.Random(10),
            battle_runner=lambda *_args: {"winner": 1, "hp": 50})
        self.assertEqual(doc.state, "战斗中")

    def test_duplicate_action_receipt_restores_owned_state_without_battle(self):
        doc = self._doc()
        doc.state = "秘境中"
        doc.state_start = 12
        doc.ext["original_expedition_state_owner"] = {
            "settlement_id": "clear-1", "state": "空闲", "state_start": 0,
            "action_state_start": 12}
        doc.ext["dungeon_action_receipts"] = ["clear-1"]
        settled, _text, _items, _result = dungeon.settle_original_expedition(
            doc, 2, random.Random(12),
            battle_runner=lambda *_args: self.fail("duplicate receipt must skip battle"))
        self.assertTrue(settled)
        self.assertEqual(doc.state, "空闲")
        self.assertNotIn("original_expedition_state_owner", doc.ext)

    def test_post_battle_callback_hp_is_not_overwritten_by_battle_snapshot(self):
        doc = self._doc()
        def post(actor, *_args):
            actor.ext["hp"] = 17
            return {"notes": ["地点反噬"]}
        dungeon.settle_original_expedition(
            doc, 2, random.Random(11),
            battle_runner=lambda *_args: {"winner": 1, "hp": 50},
            defeat_callback=lambda *_args: {"triggered": False},
            post_round_callback=post)
        self.assertEqual(doc.ext["hp"], 17)

    def test_raw_loss_does_not_run_success_hook_but_keeps_shared_resource_multiplier(self):
        doc = self._doc()
        seen = []
        (settled, _text, items, result), calls = self._run(
            doc, 1, callback=lambda *_args: (seen.append("success") or {}),
            defeat=lambda *_args: {"triggered": True, "saved": False,
                                   "resource_base_override": {"exp": 800, "xueqi": 0}})
        self.assertTrue(settled)
        self.assertEqual(calls, ["battle", "tier", "malignant", "multipliers"])
        self.assertEqual(seen, [])
        self.assertFalse(result["won"])
        self.assertEqual(doc.exp, 2400)
        self.assertEqual(items, {})
        self.assertNotIn("original_dungeon_victory_receipts", doc.ext)

    def test_raw_loss_uses_fixed_800_and_keeps_only_the_flat_revival_item(self):
        doc = self._doc()
        with patch("core.dungeon.secret.original_drop", return_value={
                "name": "起死回生丹", "class": "丹药", "quantity": 1,
                "tier": "none", "t1": .5, "t2": .5}), \
             patch("core.dungeon.prepare_original_dungeon_rewards", return_value={
                 "resource_multiplier": 4, "item_multiplier": 1,
                 "source_item_multiplier": 1, "memory_multiplier": 1,
                 "jyh_multiplier": 1, "consume_pangu": False}), \
             patch("core.dungeon_malignant.apply_dungeon_malignant", return_value=({}, [])):
            settled, _text, items, result = dungeon.settle_original_expedition(
                doc, 2, random.Random(6),
                battle_runner=lambda *_args: {"winner": 1, "hp": 0})
        self.assertTrue(settled)
        self.assertFalse(result["won"])
        self.assertEqual(items, {"起死回生丹": 1})
        self.assertEqual(doc.exp, 3200)

    def test_addiction_success_receipt_is_zero_based_and_loss_retains_action(self):
        doc = self._doc(addiction=True)
        seen = []
        settled, _text, _items = dungeon.settle_plane_addiction(
            doc, 62, random.Random(2),
            battle_runner=lambda *_args: {"winner": 0, "hp": 60},
            victory_callback=lambda actor, row, index, battle, snapshot, delta:
                (seen.append((index, snapshot["receipt"])) or {"items": {}}))
        self.assertTrue(settled)
        self.assertEqual(seen, [(0, "round:addiction-1:大荒峡谷:0")])
        self.assertIn("round:addiction-1:大荒峡谷:0",
                      doc.ext["dungeon_action_receipts"])
        self.assertNotIn("original_dungeon_victory_receipts", doc.ext)

    def test_addiction_duplicate_action_receipt_completes_without_rebattle(self):
        doc = self._doc(addiction=True)
        rec = doc.ext[dungeon.PLANE_ADDICT_KEY]
        rec["settlement_seed"] = "addiction-1"
        doc.state, doc.state_start = "历练中", 1
        doc.ext["plane_addiction_state_owner"] = {
            "settlement_seed": "addiction-1", "state": "闭关中",
            "state_start": 12, "action_state_start": 1}
        doc.ext["dungeon_action_receipts"] = [
            "round:addiction-1:大荒峡谷:0"]
        settled, _text, items = dungeon.settle_plane_addiction(
            doc, 62, random.Random(3),
            battle_runner=lambda *_args: self.fail("duplicate receipt must skip battle"))
        self.assertTrue(settled)
        self.assertEqual(items, {})
        self.assertEqual((doc.state, doc.state_start), ("闭关中", 12))
        self.assertNotIn(dungeon.PLANE_ADDICT_KEY, doc.ext)
        self.assertNotIn("plane_addiction_state_owner", doc.ext)

    def test_addiction_completion_preserves_a_later_action_state(self):
        doc = self._doc(addiction=True)
        rec = doc.ext[dungeon.PLANE_ADDICT_KEY]
        rec["settlement_seed"] = "addiction-1"
        doc.state, doc.state_start = "战斗中", 99
        doc.ext["plane_addiction_state_owner"] = {
            "settlement_seed": "addiction-1", "state": "空闲",
            "state_start": 0, "action_state_start": 1}
        settled, _text, _items = dungeon.settle_plane_addiction(
            doc, 62, random.Random(4),
            battle_runner=lambda *_args: {"winner": 1, "hp": 50})
        self.assertTrue(settled)
        self.assertEqual((doc.state, doc.state_start), ("战斗中", 99))

    def test_ordinary_addiction_cleanup_is_receipt_and_start_time_owned(self):
        source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
        method = source[source.index("    async def _settle_ordinary_addiction_locked("):
                        source.index("    def _original_dungeon_battle(")]
        self.assertIn("addict.settlement_id(uid, current_rec) != receipt", method)
        self.assertIn("receipt not in current_receipts", method)
        self.assertIn('staged.state == "沉迷中"', method)
        self.assertIn('current.state == "沉迷中"', method)
        self.assertIn('float(rec.get("start", -1) or 0)', method)
        self.assertIn('float(current_rec.get("start", -1) or 0)', method)

    def test_addiction_collector_success_receipt_is_separate_from_action_receipt(self):
        doc = self._doc(addiction=True)
        success = dungeon.apply_original_dungeon_victory(
            doc, "大荒峡谷", "round:addiction-1:大荒峡谷:0:success", 62,
            location_clear=False)
        self.assertTrue(success["applied"])
        self.assertEqual(doc.ext["original_dungeon_victory_receipts"], [
            "round:addiction-1:大荒峡谷:0"])

    def test_automatic_fashan_keeps_memory_law_guarantee_without_true_body_clear_hooks(self):
        doc = self._doc()
        doc.ext["linggen"] = {"name": "逐火行者", "type": "记忆命途"}
        doc.ext["memory"] = {"factors": {"律法": 1}, "sim": 0}
        row = {"name": "往世星海", "one": [{"name": "律法保底", "class": "材料"}],
               "two": [], "three": []}

        collected = dungeon.collect_original_dungeon_rewards(
            doc, "往世星海", "fashan-auto-1", 100, random.Random(8),
            fas_han_single=True, reward_row=row, base_items={"基础法身宝物": 1})

        # 法身代行的档位物品由 settle 侧负责发放；collect 只补律法保底，避免双发。
        self.assertEqual(collected["items"], {"律法保底": 2})
        self.assertEqual(doc.ext.get("副本通关次数"), None)
        self.assertEqual(doc.ext.get("original_dungeon_victory_receipts"), None)
        self.assertTrue(any("律法因子保底" in note for note in collected["notes"]))



if __name__ == "__main__":
    unittest.main()
