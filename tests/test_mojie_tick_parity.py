import unittest

from core import abilities, motou
from core.player import PlayerDoc


class TickRng:
    def __init__(self, *, drop=.99, tier=.5, rare=.5, luck=.9):
        self.values = iter((drop, tier, rare, .5, .5, luck))

    def random(self):
        return next(self.values)

    def choice(self, values):
        return values[0]


LOOT_ROWS = [{"one": [{"name": "魔石"}],
              "two": [{"name": "修魔丹"}],
              "three": [{"name": "托天魔功"}]}]


class MojieTickParityTests(unittest.TestCase):
    def make_player(self):
        doc = PlayerDoc(uid="mojie-tick", exp=10_000_000, realm_index=0,
                        physique_index=0,
                        ext={"modao": 100, "xueqi": 0,
                             "linggen": {"type": "魔头"}})
        state = motou.state_of(doc)
        ok, _ = abilities.start_mojie(doc, state, 100.0)
        self.assertTrue(ok)
        return doc, state

    def test_each_minute_tick_is_due_once_and_changes_one_set_of_rewards(self):
        doc, state = self.make_player()
        before_exp = doc.exp
        before_blood = doc.ext.get("xueqi", 0)

        early = abilities.settle_mojie_tick(
            doc, state, 139.0, TickRng(), LOOT_ROWS, {})
        self.assertFalse(early[0])
        self.assertEqual(doc.exp, before_exp)

        settled = abilities.settle_mojie_tick(
            doc, state, 140.0, TickRng(), LOOT_ROWS, {})
        self.assertTrue(settled[0])
        self.assertFalse(settled[4])
        self.assertEqual(doc.exp - before_exp, 2005)
        self.assertGreater(doc.ext.get("xueqi", 0), before_blood)
        self.assertEqual(doc.ext["mojie_action"]["ticks_completed"], 1)

        duplicate = abilities.settle_mojie_tick(
            doc, state, 140.0, TickRng(), LOOT_ROWS, {})
        self.assertFalse(duplicate[0])
        self.assertEqual(doc.ext["mojie_action"]["ticks_completed"], 1)

    def test_magic_pills_apply_and_consume_once_per_tick(self):
        doc, state = self.make_player()
        inventory = {"修魔丹": 2, "血魔丹": 2}
        before_exp = doc.exp

        settled = abilities.settle_mojie_tick(
            doc, state, 140.0, TickRng(), LOOT_ROWS, inventory)

        self.assertTrue(settled[0])
        self.assertEqual(settled[3], {"修魔丹": -1, "血魔丹": -1})
        self.assertEqual(doc.exp - before_exp, 200_500)
        self.assertEqual(doc.ext["xueqi"], 36_450)

    def test_tenth_tick_finishes_action_after_ten_independent_awards(self):
        doc, state = self.make_player()
        for tick in range(1, 11):
            result = abilities.settle_mojie_tick(
                doc, state, 80.0 + tick * 60, TickRng(), LOOT_ROWS, {})
            self.assertTrue(result[0])
            self.assertEqual(result[4], tick == 10)

        self.assertEqual(doc.state, "空闲")
        self.assertNotIn("mojie_action", doc.ext)
        self.assertEqual(doc.ext["evil"]["modao"], 0)

    def test_stale_zero_remaining_action_can_be_replaced_after_tenth_tick(self):
        doc, state = self.make_player()
        doc.ext["mojie_action"]["runs_left"] = 0

        ok, _message = abilities.start_mojie(doc, state, 200.0)

        self.assertTrue(ok)
        self.assertEqual(doc.exp, 2_000_000)
        self.assertEqual(doc.ext["mojie_action"]["runs_left"], 10)

    def test_magic_root_bypasses_low_modao_gate_and_only_pays_actual_balance(self):
        doc = PlayerDoc(uid="mojie-root-gate", exp=10_000_000,
                        ext={"modao": 0, "linggen": {"type": "天魔"}})
        state = motou.state_of(doc)

        ok, _message = abilities.start_mojie(doc, state, 100.0)

        self.assertTrue(ok)
        self.assertEqual(doc.ext["evil"]["modao"], -100)
        self.assertEqual(doc.exp, 6_000_000)

    def test_legacy_active_state_restores_action_without_recharging_entry(self):
        doc = PlayerDoc(uid="mojie-legacy", exp=123,
                        state="魔界中", state_start=100.0,
                        ext={"modao": 7, "linggen": {"type": "普通"}})
        state = motou.state_of(doc)

        ok, message = abilities.start_mojie(doc, state, 500.0)

        self.assertFalse(ok)
        self.assertIn("恢复旧档", message)
        self.assertEqual(doc.exp, 123)
        self.assertEqual(doc.ext["evil"]["modao"], 7)
        self.assertEqual(doc.ext["mojie_action"]["runs_left"], 10)
        self.assertEqual(doc.ext["mojie_action"]["next_tick_at"], 140.0)

    def test_newly_dropped_pill_is_delivered_after_existing_stock_is_consumed(self):
        doc, state = self.make_player()
        before_exp = doc.exp

        result = abilities.settle_mojie_tick(
            doc, state, 140.0, TickRng(drop=.5, tier=.2, rare=.5), LOOT_ROWS, {})

        self.assertEqual(result[2], {"修魔丹": 1})
        self.assertEqual(result[3], {"修魔丹": 1})
        self.assertEqual(doc.exp - before_exp, 2003)

    def test_dropped_pill_offsets_existing_pill_consumption_in_atomic_delta(self):
        doc, state = self.make_player()
        before_exp = doc.exp
        result = abilities.settle_mojie_tick(
            doc, state, 140.0, TickRng(drop=.5, tier=.2, rare=.5), LOOT_ROWS,
            {"修魔丹": 1})

        self.assertEqual(result[2], {"修魔丹": 1})
        self.assertEqual(result[3], {})
        self.assertEqual(doc.exp - before_exp, 200_300)

    def test_luck_increases_items_without_multiplying_exp_or_blood(self):
        doc, state = self.make_player()
        doc.ext["buffs"] = {"lucky": {"times": 1, "bonus": 1}}
        before_exp = doc.exp

        result = abilities.settle_mojie_tick(
            doc, state, 140.0, TickRng(drop=.5, tier=.8, luck=.1), LOOT_ROWS, {})

        self.assertEqual(result[2], {"魔石": 2})
        self.assertEqual(doc.exp - before_exp, 2001)
        self.assertEqual(doc.ext["xueqi"], 2007)
        self.assertEqual(doc.ext["buffs"]["lucky"]["times"], 0)

    def test_suiyun_luck_and_lucky_pet_are_counted_once_each(self):
        doc, state = self.make_player()
        doc.ext["suiyun"] = {"awake": True, "stage": 1}
        doc.ext["pet"] = {"type": "幸运", "加成": 0.2}
        doc.ext["luck"] = 0
        result = abilities.settle_mojie_tick(
            doc, state, 140, TickRng(drop=.5, tier=.8, luck=.5), LOOT_ROWS, {})

        self.assertEqual(result[2], {"魔石": 2})

    def test_non_lucky_pet_and_non_luck_extra_ability_do_not_increase_drop_chance(self):
        doc, state = self.make_player()
        doc.ext["pet"] = {"type": "战斗", "加成": 0.9,
                          "附加能力": [{"type": "幸运", "成长值": 0.9}]}
        doc.ext["luck"] = 0
        result = abilities.settle_mojie_tick(
            doc, state, 140, TickRng(drop=.5, tier=.8, luck=.5), LOOT_ROWS, {})

        self.assertEqual(result[2], {"魔石": 1})

    def test_imported_legacy_luck_aggregate_is_not_added_twice(self):
        doc, state = self.make_player()
        doc.ext["legacy_source"] = {"幸运": 0.2}
        doc.ext["luck"] = 0.2
        result = abilities.settle_mojie_tick(
            doc, state, 140, TickRng(drop=.5, tier=.8, luck=.3), LOOT_ROWS, {})

        self.assertEqual(result[2], {"魔石": 1})

    def test_delayed_scheduler_awards_only_one_tick_and_sets_future_deadline(self):
        doc, state = self.make_player()
        result = abilities.settle_mojie_tick(
            doc, state, 4000, TickRng(), LOOT_ROWS, {})

        self.assertTrue(result[0])
        self.assertFalse(result[4])
        self.assertEqual(doc.ext["mojie_action"]["runs_left"], 9)
        self.assertEqual(doc.ext["mojie_action"]["next_tick_at"], 4040)
        self.assertFalse(abilities.settle_mojie_tick(
            doc, state, 4000, TickRng(), LOOT_ROWS, {})[0])

    def test_manual_raid_cannot_consume_reserved_magic_exploration_attempts(self):
        doc, _state = self.make_player()
        self.assertFalse(abilities.mojie_can_raid(doc, 140)[0])
        self.assertEqual(doc.ext["mojie_action"]["runs_left"], 10)
        self.assertEqual(abilities.record_mojie_raid(doc), 10)
        self.assertEqual(doc.ext["mojie_action"]["claimed"], 0)

    def test_mojie_entry_snapshots_innate_action_duration(self):
        doc = PlayerDoc(uid="mojie-clock", exp=10_000_000,
                        ext={"modao": 100, "xtzb": {"current": "混沌钟",
                                                        "owned": ["混沌钟"]},
                             "linggen": {"type": "魔头"}})
        state = motou.state_of(doc)

        ok, _message = abilities.start_mojie(doc, state, 100.0)

        self.assertTrue(ok)
        self.assertEqual(doc.ext["mojie_action"]["ends_at"], 2_620.0)
        self.assertEqual(doc.ext["mojie_action"]["next_tick_at"], 140.0)

    def test_existing_pill_and_same_tick_pill_drop_offset_without_erasing_other_consumption(self):
        doc, state = self.make_player()
        before_exp = doc.exp
        result = abilities.settle_mojie_tick(
            doc, state, 140, TickRng(drop=.5, tier=.2), LOOT_ROWS,
            {"修魔丹": 1, "血魔丹": 1})

        self.assertEqual(result[2], {"修魔丹": 1})
        self.assertEqual(result[3], {"血魔丹": -1})
        self.assertEqual(doc.exp - before_exp, 200_300)

    def test_divine_wisdom_rare_drop_stacks_one_lucky_item_on_ten_items(self):
        doc, state = self.make_player()
        doc.ext["linggen"] = {"type": "神慧者"}
        doc.ext["luck"] = 1
        result = abilities.settle_mojie_tick(
            doc, state, 140, TickRng(drop=.5, tier=.2, rare=.1), LOOT_ROWS, {})

        self.assertEqual(result[2], {"托天魔功": 11})

    def test_legacy_partial_action_keeps_remaining_count_and_finishes_after_it(self):
        doc, state = self.make_player()
        doc.ext["mojie_action"] = {"started_at": 100, "ends_at": 3700,
                                   "runs_left": 1, "claimed": 9}
        result = abilities.settle_mojie_tick(
            doc, state, 4000, TickRng(), LOOT_ROWS, {})

        self.assertTrue(result[4])
        self.assertIn("第 10 轮", result[1])
        self.assertEqual(doc.state, "空闲")

    def test_missing_drop_pool_defers_tick_without_spending_stock_or_awarding_exp(self):
        doc, state = self.make_player()
        snapshot = doc.model_dump()
        result = abilities.settle_mojie_tick(
            doc, state, 140, TickRng(drop=.5), [], {"修魔丹": 1})

        self.assertFalse(result[0])
        self.assertEqual(doc.model_dump(), snapshot)

    def test_negative_cultivation_fate_reduces_only_experience_gain(self):
        doc, state = self.make_player()
        doc.ext["mingge"] = {"effects": {"修炼加成": -.5}}
        before_exp = doc.exp
        result = abilities.settle_mojie_tick(
            doc, state, 140, TickRng(), LOOT_ROWS, {})

        self.assertTrue(result[0])
        self.assertEqual(doc.exp - before_exp, 1002)
        self.assertEqual(doc.ext["xueqi"], 2025)


if __name__ == "__main__":
    unittest.main()
