"""Regression-test draft for the isolated Trial Universe state engine."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import trial_universe as trial


class TrialUniverseTests(unittest.TestCase):
    def command(self, state, text, *, now=1_700_000_000, random=lambda: 0.999, request_id=""):
        return trial.run_trial_command(state, text, now=now, random=random, request_id=request_id)

    def test_six_worlds_preserve_source_hazards_and_three_task_stages(self):
        expected = {
            "末日": ("灰烬长夜", 22, 24, 8), "灵异": ("空号病院", 26, 10, 22),
            "科幻": ("寂星协议", 24, 22, 12), "不可名状": ("逆月之海", 32, 8, 30),
            "魔幻": ("食誓王庭", 25, 20, 16), "修仙": ("葬仙药园", 28, 26, 12),
        }
        self.assertEqual({name: (world["name"], world["danger"], world["wounds"], world["horror"])
                          for name, world in trial.TRIAL_WORLDS.items()}, expected)
        self.assertTrue(all(len(world["tasks"]) == 3 for world in trial.TRIAL_WORLDS.values()))

    def test_entry_stays_closed_and_does_not_create_a_trial_record(self):
        result = self.command(None, "入界 确认")

        self.assertFalse(result["changed"])
        self.assertIsNone(result["state"])
        self.assertIn("暂缓接纳新角色", result["message"])

    def test_live_clear_pays_first_clear_reward_and_repairs_independent_body(self):
        state = trial.create_trial_state(1)
        entered = self.command(state, "进入 末日 确认")
        for _ in range(6):
            advanced = self.command(entered["state"], "行动 强攻", random=lambda: 0.999)
            self.assertTrue(advanced["ok"], advanced["message"])
            entered = advanced
        self.assertEqual(entered["state"]["run"]["stage"], 3)

        settled = self.command(entered["state"], "结算")

        self.assertEqual(settled["state"]["credits"], 850)
        self.assertEqual(settled["state"]["seals"], ["末日"])
        self.assertEqual(settled["state"]["clearedTypes"]["末日"], 1)
        self.assertEqual(settled["state"]["place"], "主神空间")
        self.assertEqual(settled["state"]["body"]["hp"], 100)
        self.assertEqual(settled["state"]["body"]["sanity"], 100)
        self.assertEqual(state["revision"], 0)

    def test_death_clears_this_life_and_rebirth_retains_historical_difficulty(self):
        state = trial.create_trial_state(1)
        state["clears"] = 1
        state["clearedTypes"]["灵异"] = 1
        entered = self.command(state, "进入 灵异 确认")["state"]
        entered["body"]["hp"] = 1

        dead = self.command(entered, "行动 强攻", random=lambda: 0)

        self.assertIn("本世死亡", dead["message"])
        self.assertEqual(dead["state"]["status"], "dead")
        self.assertEqual(dead["state"]["credits"], 0)
        self.assertEqual(dead["state"]["body"]["体魄"], 0)
        self.assertEqual(dead["state"]["deaths"], 1)
        self.assertEqual(dead["state"]["clearedTypes"]["灵异"], 1)
        reborn = self.command(dead["state"], "重生 确认")
        self.assertTrue(reborn["ok"])
        self.assertEqual(reborn["state"]["status"], "active")
        self.assertEqual(reborn["state"]["bag"], {"医疗包": 1, "定神剂": 1, "界障护符": 0})
        self.assertEqual(reborn["state"]["clearedTypes"]["灵异"], 1)

    def test_repeated_clear_pays_only_base_reward_and_does_not_repeat_seal(self):
        state = trial.create_trial_state(1)
        state["seals"] = ["末日"]
        state["clears"] = 1
        state["clearedTypes"]["末日"] = 1
        entered = self.command(state, "进入 末日 确认")["state"]
        for _ in range(6):
            entered = self.command(entered, "行动 强攻", random=lambda: 0.999)["state"]

        settled = self.command(entered, "结算")

        self.assertEqual(settled["state"]["credits"], 350)
        self.assertEqual(settled["state"]["seals"], ["末日"])
        self.assertEqual(settled["state"]["clearedTypes"]["末日"], 2)

    def test_shop_and_upgrade_prices_match_source_and_raise_status_caps(self):
        state = trial.create_trial_state(1)
        state["credits"] = 1_000

        bought = self.command(state, "兑换 医疗包")
        upgraded = self.command(bought["state"], "强化 体魄")

        self.assertEqual(upgraded["state"]["credits"], 820)
        self.assertEqual(upgraded["state"]["bag"]["医疗包"], 2)
        self.assertEqual(upgraded["state"]["body"]["体魄"], 1)
        self.assertEqual(upgraded["state"]["body"]["hp"], 108)

    def test_ascension_changes_only_trial_record_and_requires_all_six_seals(self):
        state = trial.create_trial_state(1)
        state["seals"] = list(trial.TRIAL_WORLDS)
        state["clearedTypes"] = {kind: 1 for kind in trial.TRIAL_WORLDS}
        state["clears"] = 6
        state["body"].update({"体魄": 5, "精神": 5, "hp": 140, "sanity": 140})
        state["credits"] = 3_000
        main_profile = {"realm_index": 7, "exp": 123, "stones": 456,
                        "ext": {"power_place": 0.6, "试炼宇宙": state}}
        before = copy.deepcopy(main_profile)
        imported = trial.import_legacy_trial_state(main_profile)

        ascended = self.command(imported, "成神 确认")

        self.assertEqual(ascended["state"]["status"], "ascended")
        self.assertEqual(ascended["state"]["divinity"], "真神")
        self.assertEqual(ascended["state"]["realm"], "无境")
        self.assertEqual(ascended["state"]["credits"], 0)
        self.assertEqual(main_profile, before)

    def test_legacy_import_is_a_detached_snapshot_and_records_its_source_revision(self):
        legacy = trial.create_trial_state(10)
        legacy["place"] = "逆月之海"
        legacy["run"] = {"type": "不可名状", "stage": 1, "progress": 2,
                         "ticks": 4, "intel": 1, "ward": True, "enteredAt": 12}
        main_profile = {"realm_index": 3, "exp": 90, "stones": 500,
                        "ext": {"power_place": 0.6, "legacy_source_revision": 17,
                                "legacy_source": {"试炼宇宙": legacy}}}
        before = copy.deepcopy(main_profile)

        imported = trial.import_legacy_trial_state(main_profile, source_revision=17)

        self.assertEqual(imported["run"]["stage"], 1)
        self.assertEqual(imported["run"]["progress"], 2)
        self.assertEqual(imported["legacyImport"]["sourceRevision"], 17)
        self.assertEqual(imported["legacyImport"]["trialRevision"], 0)
        self.assertEqual(main_profile, before)
        self.assertEqual(trial.import_legacy_trial_state({"ext": {}}), None)

    def test_codec_round_trips_detached_json_and_rejects_corrupt_state(self):
        original = trial.create_trial_state(123)

        encoded = trial.encode_trial_state(original)
        decoded = trial.decode_trial_state(encoded)

        self.assertEqual(decoded, original)
        self.assertIsNot(decoded, original)
        self.assertIsNone(trial.decode_trial_state({"version": 1, "status": "active"}))

    def test_legacy_record_does_not_reactivate_a_modern_mainline_character(self):
        profile = {"realm_index": 14, "ext": {"power_place": 0,
                   "legacy_source": {"power_place": 0.6, "试炼宇宙": trial.create_trial_state(1)}}}

        self.assertIsNone(trial.import_legacy_trial_state(profile))
        self.assertFalse(trial.is_trial_universe_active(profile))

    def test_command_receipt_prevents_duplicate_settlement(self):
        state = trial.create_trial_state(1)
        entered = self.command(state, "进入 末日 确认")["state"]
        for _ in range(6):
            entered = self.command(entered, "行动 强攻", random=lambda: 0.999)["state"]
        first = self.command(entered, "结算", request_id="message-1")

        duplicate = self.command(first["state"], "结算", request_id="message-1")

        self.assertFalse(duplicate["changed"])
        self.assertEqual(duplicate["state"]["credits"], 850)
        self.assertIn("已处理消息", duplicate["message"])

    def test_route_gate_uses_trial_record_without_changing_main_location(self):
        profile = {"realm_index": 7, "ext": {"power_place": 0}}
        state = trial.create_trial_state(1)

        self.assertTrue(trial.is_trial_universe_active(profile, state))
        self.assertEqual(trial.get_trial_command_block(profile, "#试炼宇宙 状态", state), "")
        self.assertIn("普通修仙", trial.get_trial_command_block(profile, "#修仙签到", state))
        self.assertEqual(profile["ext"]["power_place"], 0)

    def test_exact_twelfth_tick_completion_can_settle_but_crossing_deadline_dies(self):
        state = trial.create_trial_state(1)
        state["place"] = "灰烬长夜"
        state["run"] = {"type": "末日", "stage": 2, "progress": 2,
                        "ticks": 11, "intel": 0, "ward": False, "enteredAt": 1}

        exact = self.command(state, "行动 强攻", random=lambda: 0.999)

        self.assertEqual(exact["state"]["status"], "active")
        self.assertEqual(exact["state"]["run"]["ticks"], 12)
        self.assertEqual(exact["state"]["run"]["stage"], 3)
        self.assertEqual(self.command(exact["state"], "结算")["state"]["credits"], 850)
        state["run"]["progress"] = 3

        late = self.command(state, "行动 谨慎", random=lambda: 0.999)

        self.assertEqual(late["state"]["status"], "dead")
        self.assertEqual(late["state"]["credits"], 0)

    def test_ward_halves_only_incident_damage_and_is_used_once(self):
        state = trial.create_trial_state(1)
        state["bag"]["界障护符"] = 1
        entered = self.command(state, "进入 末日 确认")["state"]
        warded = self.command(entered, "使用 界障护符")["state"]

        struck = self.command(warded, "行动 强攻", random=lambda: 0)

        self.assertEqual(struck["state"]["body"]["hp"], 76)
        self.assertEqual(struck["state"]["body"]["sanity"], 92)
        self.assertFalse(struck["state"]["run"]["ward"])
        self.assertEqual(struck["state"]["run"]["ticks"], 2)

    def test_life_first_clear_bonus_returns_after_rebirth_despite_history(self):
        state = trial.create_trial_state(1)
        state["clears"] = 4
        state["clearedTypes"]["末日"] = 4
        entered = self.command(state, "进入 末日 确认")["state"]
        for _ in range(6):
            entered = self.command(entered, "行动 强攻", random=lambda: 0.999)["state"]

        settled = self.command(entered, "结算")

        self.assertEqual(settled["state"]["credits"], 850)
        self.assertEqual(settled["state"]["clearedTypes"]["末日"], 5)

    def test_invalid_random_roll_does_not_consume_action_costs_or_revision(self):
        entered = self.command(trial.create_trial_state(1), "进入 科幻 确认")["state"]
        before = copy.deepcopy(entered)

        result = self.command(entered, "行动 强攻", random=lambda: 1.0)

        self.assertFalse(result["ok"])
        self.assertFalse(result["changed"])
        self.assertEqual(entered, before)
        self.assertEqual(result["state"], before)

    def test_compare_and_swap_gate_rejects_stale_revision(self):
        before = trial.create_trial_state(1)
        after = self.command(before, "进入 修仙 确认")["state"]
        trial.assert_trial_write_current(before, after, expected_revision=0)

        with self.assertRaises(ValueError):
            trial.assert_trial_write_current(before, after, expected_revision=1)

    def test_three_help_themes_keep_same_command_scope_and_closed_entry(self):
        for number, name in ((1, "主神终端"), (2, "禁忌档案"), (3, "诸界星图")):
            reply = self.command(None, f"#试炼宇宙帮助 {number}")
            self.assertTrue(reply["ok"])
            self.assertIn(name, reply["message"])
            self.assertIn("暂缓接纳新角色", reply["message"])
            self.assertIn("#试炼宇宙 成神 确认", reply["message"])

    def test_investigation_generates_intel_and_attack_consumes_it_for_extra_progress(self):
        entered = self.command(trial.create_trial_state(1), "进入 科幻 确认")["state"]

        investigated = self.command(entered, "行动 调查")["state"]
        attack_result = self.command(investigated, "行动 强攻")
        attacked = attack_result["state"]

        self.assertEqual(investigated["run"]["intel"], 1)
        self.assertEqual(investigated["run"]["progress"], 1)
        self.assertEqual(investigated["body"]["hp"], 97)
        self.assertEqual(investigated["body"]["sanity"], 90)
        self.assertEqual(attacked["run"]["intel"], 0)
        # 调查(+1) 后强攻基础+2、耗情报+1 = 推进3点，进度4触发升阶并清零。
        self.assertEqual(attacked["run"]["stage"], 1)
        self.assertEqual(attacked["run"]["progress"], 0)
        self.assertEqual(attacked["body"]["hp"], 85)
        self.assertIn("强攻推进3点", attack_result["message"])
        self.assertIn("阶段1完成", attack_result["message"])

    def test_high_historical_difficulty_survives_rebirth_and_adds_capped_damage(self):
        state = trial.create_trial_state(1)
        state["clears"] = 30
        state["clearedTypes"]["末日"] = 30
        state["body"] = {"体魄": 5, "精神": 5, "hp": 140, "sanity": 140}
        entered = self.command(state, "进入 末日 确认")["state"]

        struck = self.command(entered, "行动 强攻", random=lambda: 0.45)

        self.assertIn("遇险概率47%", struck["message"])
        self.assertEqual(struck["state"]["body"]["hp"], 46)
        self.assertEqual(struck["state"]["body"]["sanity"], 70)

    def test_rule_text_documents_clamped_risk_and_world_command_remains_available(self):
        state = trial.create_trial_state(1)
        state["place"] = "灰烬长夜"
        state["run"] = {"type": "末日", "stage": 1, "progress": 0,
                        "ticks": 0, "intel": 0, "ward": False, "enteredAt": 1}
        profile = {"ext": {"power_place": trial.TRIAL_UNIVERSE_LOCATION}}

        self.assertIn("世界基础危险度+阶段×3", trial.TRIAL_RULES)
        self.assertIn("限制在10%~70%", trial.TRIAL_RULES)
        self.assertEqual(trial.get_trial_command_block(profile, "#世界", state), "")
        self.assertIn("普通修仙", trial.get_trial_command_block(profile, "#修仙签到", state))

    def test_trial_help_allowlist_requires_a_complete_help_command(self):
        state = trial.create_trial_state(1)
        profile = {"ext": {"power_place": trial.TRIAL_UNIVERSE_LOCATION}}

        self.assertEqual(trial.get_trial_command_block(profile, "#试炼宇宙帮助", state), "")
        self.assertEqual(trial.get_trial_command_block(profile, "#试炼宇宙 帮助 1", state), "")
        self.assertIn("普通修仙", trial.get_trial_command_block(
            profile, "#试炼宇宙帮助注入", state))

    def test_mutation_gate_requires_numeric_exact_source_location(self):
        self.assertTrue(trial.is_trial_universe_location({"ext": {"power_place": 0.6}}))
        self.assertTrue(trial.is_trial_universe_location({"power_place": 0.6}))
        self.assertTrue(trial.is_trial_universe_location({"ext": {"power_place": "0.6"}}))
        self.assertTrue(trial.is_trial_universe_location({"ext": {"legacy_source": {"power_place": 0.6}}}))
        for marker in (0.6000000001, float("nan"), True, 0):
            self.assertFalse(trial.is_trial_universe_location({"ext": {"power_place": marker}}))

    def test_new_character_reads_remain_closed_without_creating_trial_state(self):
        result = self.command(None, "状态")

        self.assertTrue(result["ok"])
        self.assertFalse(result["changed"])
        self.assertIsNone(result["state"])
        self.assertIn("无现存试炼档案", result["message"])

    def test_all_six_task_worlds_keep_three_ordered_stages(self):
        worlds = trial.get_trial_help_data()["worlds"]

        self.assertEqual([world["type"] for world in worlds], list(trial.TRIAL_WORLDS))
        self.assertTrue(all(len(trial.TRIAL_WORLDS[world["type"]]["tasks"]) == 3
                            for world in worlds))

    def test_read_only_route_classification_includes_descriptions_but_not_mutations(self):
        for command in ("#试炼宇宙", "#试炼宇宙帮助 2", "#试炼宇宙 规则",
                        "#试炼宇宙 世界", "#试炼宇宙 兑换", "#试炼宇宙 强化"):
            self.assertTrue(trial.is_trial_read_only_command(command), command)
        for command in ("#试炼宇宙 兑换 医疗包", "#试炼宇宙 强化 体魄",
                        "#试炼宇宙 行动 谨慎", "#试炼宇宙 重生 确认"):
            self.assertFalse(trial.is_trial_read_only_command(command), command)

    def test_trial_entry_filter_boundary_rejects_help_prefix_impostors(self):
        self.assertTrue(trial.is_trial_universe_command("#试炼宇宙"))
        self.assertTrue(trial.is_trial_universe_command("#试炼宇宙帮助 2"))
        self.assertFalse(trial.is_trial_universe_command("#试炼宇宙帮助注入"))
        self.assertFalse(trial.is_trial_universe_command("#试炼宇宙外部命令"))


if __name__ == "__main__":
    unittest.main()
