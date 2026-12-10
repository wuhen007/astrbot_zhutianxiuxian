import random
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import endless, extra_cultivation
from core.player import PlayerDoc


class EndlessSweepRewardTests(unittest.TestCase):
    def test_sweep_command_parser_accepts_aliases_and_bounded_counts(self):
        for message, expected in (
            ("#扫荡无尽劫境", 1),
            ("#扫荡无尽劫境*12", 12),
            ("#使用无尽扫荡券 × 3", 3),
            ("#使用无尽扫荡券1000", 1000),
        ):
            with self.subTest(message=message):
                self.assertEqual(expected, endless.parse_sweep_count(message))
        for message in ("#扫荡无尽劫境*0", "#使用无尽扫荡券*1001", "#扫荡无尽劫境 abc"):
            with self.subTest(message=message):
                self.assertIsNone(endless.parse_sweep_count(message))

    def test_sweep_is_rejected_while_player_has_an_active_action(self):
        busy = PlayerDoc(uid="sweep-busy", state="闭关中", ext={})
        idle = PlayerDoc(uid="sweep-idle", state="空闲", ext={})
        self.assertFalse(endless.can_sweep(busy))
        self.assertTrue(endless.can_sweep(idle))

    def test_old_total_layer_field_migrates_to_tier_progress_and_unlocked_tiers(self):
        doc = PlayerDoc(uid="legacy-layer", ext={"legacy_source": {"无尽劫境最高层": 305}})
        state = endless.state_of(doc)
        self.assertEqual(305, endless.highest_overall_layer(state, doc))
        self.assertEqual(3, endless.unlocked_tier(state))
        self.assertEqual(3, state["unlocked_tier"])
        # 原版 ENDLESS_TIER_MAX_LAYER=150：305 = 前两档满层 + 第三档第 5 层。
        self.assertEqual(5, state["best_layers"]["3"])
        self.assertEqual({1, 2}, set(state["clears"]))
        self.assertEqual(3, endless.state_of(endless.save(doc, state))["unlocked_tier"])

    def test_old_difficulty_progress_migrates_without_losing_a_higher_scalar(self):
        doc = PlayerDoc(uid="legacy-tier", ext={"legacy_source": {
            "无尽劫境最高层": 420,
            "无尽劫境进阶": {"highestLayers": {"1": 150, "2": 37}},
        }})
        state = endless.state_of(doc)
        self.assertEqual(420, endless.highest_overall_layer(state, doc))
        self.assertEqual(120, state["best_layers"]["3"])
        # 总层数跨档时，原版把前序档次归一到最高层。
        self.assertEqual(150, state["best_layers"]["2"])

    def test_legacy_per_tier_progress_derives_total_even_without_scalar_field(self):
        doc = PlayerDoc(uid="legacy-no-total", ext={"legacy_source": {
            "无尽劫境进阶": {
                "unlockedTier": 4, "selectedTier": 3,
                "clearedTiers": [1, 2, 3],
                "highestLayers": {"1": 150, "2": 150, "3": 150},
            },
        }})
        state = endless.state_of(doc)
        self.assertEqual(450, endless.highest_overall_layer(state, doc))
        self.assertEqual(4, state["unlocked_tier"])
        self.assertEqual(3, state["tier"])
        self.assertEqual(4, state["unlocked_tier"])

    def test_original_partial_progress_preserves_selected_and_unlocked_tier(self):
        doc = PlayerDoc(uid="legacy-partial", ext={"legacy_source": {
            "无尽劫境进阶": {"unlockedTier": 3, "selectedTier": 2,
                             "highestLayers": {"1": 150, "2": 31}},
        }})
        state = endless.state_of(doc)
        self.assertEqual((3, 2), (state["unlocked_tier"], state["tier"]))
        self.assertEqual(181, endless.highest_overall_layer(state, doc))

    def test_rank_uses_a_bounded_overall_layer_projection(self):
        doc = PlayerDoc(uid="old", name="旧档", ext={
            "legacy_source": {"无尽劫境最高层": 305},
            "endless": {},
        })
        rows = endless.rank_rows([doc.model_dump()])
        self.assertEqual((3, 5, 305),
                         (rows[0]["tier"], rows[0]["layer"], rows[0]["overall_layer"]))

    def test_status_rank_scalar_is_not_truncated_when_top_total_exceeds_150(self):
        state = endless.migrate_legacy_progress({}, {"无尽劫境最高层": 305})
        self.assertEqual(305, endless.highest_overall_layer(state))
        self.assertEqual((3, 5), (state["best_tier"], state["best_layer"]))
        self.assertEqual(305, state["best_total_layer"])

    def test_original_sweep_reward_uses_legacy_realms_and_exact_layer_reward_fixture(self):
        doc = PlayerDoc(uid="legacy-reward", realm_index=0, physique_index=0, ext={
            "legacy_source": {
                "level_id": 3, "Physique_id": 4,
                "mijinglevel_id": 2, "xiangulevel_id": 5,
                "称号列表": ["无尽劫境天尊"], "当前称号": "无尽劫境天尊",
            }
        })
        reward = endless.sweep_rewards(
            doc, 1, random.Random(1), token_bonus=endless.sweep_title_bonus(doc))
        self.assertEqual(19_229_278, reward["cultivation"])
        self.assertEqual(45_578_939, reward["blood"])
        self.assertEqual(309_000_000, reward["stones"])
        self.assertEqual(640_000, reward["source_stone"])
        self.assertEqual(41, reward["tokens"])
        self.assertEqual(0.25, endless.sweep_title_bonus(doc))

    def test_new_account_reward_uses_source_defaults_for_all_four_fields(self):
        doc = PlayerDoc(uid="new-reward", realm_index=0, physique_index=0, ext={})
        reward = endless.sweep_rewards(doc, 1, random.Random(1))
        fields = extra_cultivation.legacy_fields(doc)
        expected_cultivation = int((2000 + 10000 * 1**2 * fields["mijinglevel_id"]
                                    * max(1, fields["xiangulevel_id"] - 1) * (2 + random.Random(1).random())) * 10)
        expected_blood = int((2000 + 10000 * 1**2 * fields["mijinglevel_id"]
                              * max(1, fields["xiangulevel_id"] - 1) * (2 + 0.8474337369372327)) * 10)
        self.assertEqual(expected_cultivation, reward["cultivation"])
        self.assertEqual(expected_blood, reward["blood"])
        self.assertEqual({"mijinglevel_id": 1, "xiangulevel_id": 2,
                          "huafenlevel_id": 1}, fields)

    def test_title_not_created_from_a_layer_milestone(self):
        state = endless.state_of(PlayerDoc(uid="no-title", ext={}))
        state["best_layer"] = 150
        state["best_layers"] = {str(tier): 150 for tier in range(1, 11)}
        state["clears"] = list(range(1, 11))
        # 原版天尊需「打穿第 30 层且全服榜一」，十档通关不再直接授予，也不伪造 legacy 来源。
        self.assertNotEqual("legacy:taizun", endless.title_of(state).get("id"))
        self.assertNotIn("无尽劫境天尊", {row["name"] for row in endless.owned_titles(state)})

    def test_original_taizun_title_imports_only_from_owned_current_legacy_record(self):
        old_holder = PlayerDoc(uid="legacy-title", ext={"legacy_source": {
            "称号列表": ["无尽劫境天尊"], "当前称号": "无尽劫境天尊",
        }})
        state = endless.state_of(old_holder)
        self.assertEqual("legacy:taizun", endless.title_of(state)["id"])
        self.assertIn("无尽劫境天尊", {row["name"] for row in endless.owned_titles(state)})
        self.assertEqual(0.25, endless.sweep_title_bonus(old_holder, state))

        forged_equipped_only = PlayerDoc(uid="forged-title", ext={"legacy_source": {
            "称号列表": [], "当前称号": "无尽劫境天尊",
        }})
        self.assertNotEqual("legacy:taizun", endless.title_of(endless.state_of(forged_equipped_only)).get("id"))

    def test_other_legacy_title_is_not_lost_when_it_was_granted_in_source_save(self):
        doc = PlayerDoc(uid="legacy-other-title", ext={"legacy_source": {
            "称号列表": ["世外逍遥客"], "当前称号": "世外逍遥客",
        }})
        state = endless.state_of(doc)
        self.assertIn("世外逍遥客", {row["name"] for row in endless.owned_titles(state)})
        self.assertEqual("世外逍遥客", endless.title_of({**state, "title": "世外逍遥客"})["name"])

    def test_native_side_path_reward_uses_independent_mijing_xiangu_fields(self):
        doc = PlayerDoc(uid="native-xiangu-reward", realm_index=0, ext={"extra_track": "xiangu"})
        tracks = extra_cultivation.legacy_fields(doc)
        self.assertEqual({"mijinglevel_id": 1, "xiangulevel_id": 2, "huafenlevel_id": 1}, tracks)
        reward = endless.sweep_rewards(doc, 1, random.Random(1))
        # 原版新号 xiangulevel_id 初始为 1；原生仙古从 2 起算，映射时减一。
        expected_ancient = max(1, tracks["xiangulevel_id"] - 1)
        self.assertEqual(int((2_000 + 10_000 * 1 * tracks["mijinglevel_id"]
                              * expected_ancient
                              * (2 + random.Random(1).random())) * 10),
                         reward["cultivation"])

    def test_old_multiple_top_layers_and_rank_order_use_total_progress(self):
        players = [
            {"uid": "a", "name": "高档", "ext": {"legacy_source": {"无尽劫境最高层": 300}}},
            {"uid": "b", "name": "跨档旧存档", "ext": {"legacy_source": {
                "无尽劫境进阶": {"highestLayers": {"1": 150, "2": 150, "3": 1}}
            }}},
        ]
        rows = endless.rank_rows(players)
        self.assertEqual(["跨档旧存档", "高档"], [row["name"] for row in rows])
        self.assertEqual(301, endless.board_max_layer(players))

    def test_reward_range_is_last_ten_layers_and_currency_total_is_layered(self):
        doc = PlayerDoc(uid="sweep-rewards", realm_index=4, physique_index=2, ext={})
        one = endless.sweep_rewards(doc, 15, random.Random(7))
        self.assertEqual((6, 15, 10), (one["start_layer"], one["end_layer"], one["layers"]))
        self.assertGreater(one["stones"], 0)
        self.assertGreater(one["source_stone"], 0)
        self.assertGreater(one["tokens"], 0)

    def test_batch_rerolls_random_yields_and_multiplies_every_reward(self):
        doc = PlayerDoc(uid="sweep-batch", realm_index=2, physique_index=1, ext={})
        seed = 1234
        expected_rng = random.Random(seed)
        per_run = [endless.sweep_rewards(doc, 4, expected_rng) for _ in range(3)]
        actual = endless.aggregate_sweep_rewards(doc, 4, 3, random.Random(seed))
        for key in ("cultivation", "blood", "stones", "source_stone", "tokens"):
            self.assertEqual(sum(row[key] for row in per_run), actual[key])
        self.assertEqual((1, 4, 4), (actual["start_layer"], actual["end_layer"], actual["layers"]))

    def test_token_bonus_applies_per_run_before_batch_sum(self):
        doc = PlayerDoc(uid="sweep-title", realm_index=2, physique_index=1, ext={})
        no_title = endless.aggregate_sweep_rewards(doc, 10, 2, random.Random(99))
        titled = endless.aggregate_sweep_rewards(doc, 10, 2, random.Random(99), token_bonus=0.25)
        self.assertGreaterEqual(titled["tokens"], int(no_title["tokens"] * 1.25) - 1)


if __name__ == "__main__":
    unittest.main()
