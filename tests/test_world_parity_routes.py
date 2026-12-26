import random
import unittest
from pathlib import Path
from unittest.mock import patch

from core import dungeon, fashan, plane, river_team
from core import secret
from core.player import PlayerDoc


class WorldParityRouteTests(unittest.TestCase):
    def test_source_dungeon_bonus_splits_resource_and_item_multipliers(self):
        doc = PlayerDoc(uid="loot-split", ext={
            "red_dust_fortune": {"type": "adventure", "expiresAt": 200},
            "xtzb": {"flags": {"盘古开天待用": 300}},
        })
        with patch("core.suiyun.loot_mult", return_value=2), \
                patch("core.memory.effects", return_value={"item_mult": 3}), \
                patch("core.faction.consume_jyh_dungeon_reward", return_value=(5, 4)):
            result = secret.original_dungeon_loot_multiplier(doc, 100)

        self.assertEqual(result["resource_multiplier"], 2 * 2 * 2)
        # 原版：n × 剑云海×5 × 红尘×2 × 先天×2 × 岁云×2 × 记忆×3 = n×120。
        self.assertEqual(result["item_multiplier"], 2 * 2 * 2 * 3 * 5)

    def test_innate_dungeon_decree_applies_only_in_its_live_plane(self):
        doc = PlayerDoc(uid="decree-dungeon", ext={
            "plane": {"current": "凡间"},
        })
        local = secret.original_dungeon_bonus_state(
            doc, 100, {"decree": {"type": "历练", "plane": "凡间", "expiresAt": 200}})
        elsewhere = secret.original_dungeon_bonus_state(
            doc, 100, {"decree": {"type": "历练", "plane": "仙界", "expiresAt": 200}})
        expired = secret.original_dungeon_bonus_state(
            doc, 100, {"decree": {"type": "历练", "plane": "凡间", "expiresAt": 90}})

        self.assertEqual(local["resource_multiplier"], 2)
        self.assertEqual(local["loot_multiplier"], 2)
        self.assertEqual(elsewhere["resource_multiplier"], 1)
        self.assertEqual(expired["resource_multiplier"], 1)

    def test_pending_pangu_dungeon_multiplier_survives_treasure_switch(self):
        doc = PlayerDoc(uid="pangu-pending", ext={
            "xtzb": {"current": "另一件至宝",
                     "flags": {"盘古开天待用": 200}},
        })

        bonus = secret.original_dungeon_bonus_state(doc, 100)

        self.assertEqual(bonus["resource_multiplier"], 2)
        self.assertEqual(bonus["loot_multiplier"], 2)

    def test_no_tier_fallback_does_not_spend_jyh_or_receive_item_multiplier(self):
        doc = PlayerDoc(uid="fallback-tier", ext={
            "red_dust_fortune": {"type": "adventure", "expiresAt": 200},
            "剑云海庇护": {"副本奖励": 5},
        })
        with patch("core.suiyun.loot_mult", return_value=2), \
                patch("core.memory.effects", return_value={"item_mult": 3}), \
                patch("core.faction.consume_jyh_dungeon_reward") as consume:
            result = secret.original_dungeon_loot_multiplier(
                doc, 100, has_item_drop=False)

        consume.assert_not_called()
        self.assertEqual(result["resource_multiplier"], 2 * 2)
        self.assertEqual(result["item_multiplier"], 1)
        self.assertEqual(doc.ext["剑云海庇护"]["副本奖励"], 5)

    def test_named_dungeon_memory_law_uses_memory_only_multiplier(self):
        from core.memory import root_of

        doc = PlayerDoc(uid="law-dungeon", ext={
            "linggen": root_of(2),
            "memory": {"factors": {"律法": 1}},
        })
        items, notes = dungeon.original_memory_law_rewards(
            doc,
            {"name": "测试地点", "one": [{"name": "普通丹", "class": "丹药"}]},
            {}, "law-receipt",
            item_lookup=lambda _name: {"name": "普通丹", "class": "丹药"},
        )

        self.assertEqual(items, {"普通丹": 2})
        self.assertEqual(len(notes), 1)

    def test_original_loss_multiplier_consumes_pending_pangu_and_keeps_source_resource_rates(self):
        doc = PlayerDoc(uid="loss-multiplier", ext={
            "red_dust_fortune": {"type": "adventure", "expiresAt": 200},
            "xtzb": {"flags": {"盘古开天待用": 300}},
        })
        with patch("core.suiyun.loot_mult", return_value=2):
            multiplier = dungeon.original_dungeon_loss_multiplier(doc, 100)

        self.assertEqual(multiplier, 2 * 2 * 2)
        self.assertNotIn("盘古开天待用", doc.ext["xtzb"]["flags"])

    def test_original_pet_food_drop_uses_source_threshold_and_consumes_final_pill(self):
        doc = PlayerDoc(uid="pet-food", ext={"buffs": {"ped": {"times": 1, "bonus": 0.01}}})
        rows = [{"name": "五果", "class": "仙宠口粮"},
                {"name": "六斋", "class": "仙宠口粮"}]
        class FixedRandom:
            def __init__(self, roll):
                self.roll = roll
            def random(self):
                return self.roll
            def choice(self, values):
                return values[0]

        # Source reads its boosted threshold before decrementing the use count,
        # so the final pill still drops on this roll, then clears on the next one.
        first, _ = dungeon.roll_original_dungeon_pet_food(doc, rows, FixedRandom(0.99))
        self.assertEqual(first, {"五果": 1})
        self.assertEqual(doc.ext["buffs"]["ped"], {"times": 0, "bonus": 0.01})
        # ped already 0: threshold still computed with the old bonus (0.985) and
        # only afterwards is the bonus cleared, so 0.995 still drops.
        second, _ = dungeon.roll_original_dungeon_pet_food(doc, rows, FixedRandom(0.995))
        self.assertEqual(second, {"五果": 1})
        self.assertEqual(doc.ext["buffs"]["ped"], {"times": 0, "bonus": 0.0})
        # With the bonus cleared the threshold returns to 0.995 and no longer triggers.
        third, _ = dungeon.roll_original_dungeon_pet_food(doc, rows, FixedRandom(0.995))
        self.assertEqual(third, {})

    def test_plane_addiction_due_round_advances_one_at_a_time_and_loss_keeps_queue(self):
        doc = PlayerDoc(uid="addiction-loss", realm_index=20, state="历练中",
                        state_start=100,
                        ext={"xueqi": 0, "hp": 100,
                             dungeon.PLANE_ADDICT_KEY: {
                                 "kind": "禁地", "place": "荒古禁地",
                                 "row": {"name": "荒古禁地", "Price": 100_000,
                                         "one": [{"name": "普通材料", "class": "材料"}]},
                                 "rounds_total": 10, "rounds_done": 0,
                                 "interval": 600, "start_at": 100,
                                 "end_at": 6100, "settlement_seed": "source-addict",
                             }})

        settled, _message, _items = dungeon.settle_plane_addiction(
            doc, 100 + 600 + 59, random.Random(2),
            battle_runner=lambda *_args: {"winner": 1, "hp": 0},
        )

        self.assertTrue(settled)
        action = doc.ext[dungeon.PLANE_ADDICT_KEY]
        self.assertEqual(action["rounds_done"], 1)
        self.assertEqual(action["rounds_total"], 10)
        self.assertEqual(doc.state, "历练中")
        self.assertEqual(doc.exp, 800)

    def test_plane_addiction_failure_uses_source_loss_multiplier_and_consumes_pangu(self):
        doc = PlayerDoc(uid="addiction-loss-boost", realm_index=20,
                        ext={"xueqi": 0, "hp": 100,
                             "xtzb": {"flags": {"盘古开天待用": 2000}},
                             "red_dust_fortune": {"type": "adventure", "expiresAt": 2000},
                             dungeon.PLANE_ADDICT_KEY: {
                                 "kind": "禁地", "place": "荒古禁地",
                                 "row": {"name": "荒古禁地", "Price": 100_000,
                                         "one": [{"name": "普通材料", "class": "材料"}]},
                                 "rounds_total": 10, "rounds_done": 0,
                                 "interval": 600, "start_at": 100,
                                 "end_at": 6100, "settlement_seed": "source-addict-boost",
                             }})

        with patch("core.suiyun.loot_mult", return_value=2):
            settled, _message, _items = dungeon.settle_plane_addiction(
                doc, 100 + 600 + 59, random.Random(2),
                battle_runner=lambda *_args: {"winner": 1, "hp": 0},
            )

        self.assertTrue(settled)
        self.assertEqual(doc.exp, 800 * 2 * 2 * 2)
        self.assertNotIn("盘古开天待用", doc.ext["xtzb"]["flags"])

    def test_sect_addiction_entry_returns_source_fund_delta_and_pool_tier(self):
        doc = PlayerDoc(uid="sect-addict", realm_index=20, stones=10_000_000,
                        ext={"xueqi": 0})
        rows = [{"name": "中级", "Price": 210_000, "level": 20,
                 "one": [{"name": "低品丹", "class": "丹药"}],
                 "two": [{"name": "中品丹", "class": "丹药"}],
                 "three": [{"name": "高品丹", "class": "丹药"}]}]

        ok, _message, fund_delta = dungeon.begin_sect_addiction(
            doc, "中级", 2, 100, lambda path: rows if path == "item/副本/宗门秘境" else [],
            keys=2, sect_name="测试宗门", sect_power=1, residence="昆仑山",
        )

        self.assertTrue(ok)
        self.assertEqual(fund_delta, int(210_000 * 10 * 2 * 0.05))
        self.assertEqual(doc.ext[dungeon.PLANE_ADDICT_KEY]["rounds_total"], 20)
        self.assertEqual(doc.ext[dungeon.PLANE_ADDICT_KEY]["row"]["_sect_xianfu_tier"], 1)

    def test_sect_addiction_rejects_missing_residence_without_charging(self):
        doc = PlayerDoc(uid="sect-no-home", realm_index=20, stones=10_000_000,
                        ext={"xueqi": 0})
        before = doc.model_dump()
        rows = [{"name": "中级", "Price": 210_000}]

        ok, message, fund_delta = dungeon.begin_sect_addiction(
            doc, "中级", 1, 100, lambda _path: rows, keys=1,
            sect_name="测试宗门", sect_power=0, residence="",
        )

        self.assertFalse(ok)
        self.assertIn("驻地", message)
        self.assertEqual(fund_delta, 0)
        self.assertEqual(doc.model_dump(), before)

    def test_solo_time_river_uses_the_same_delayed_stage_lifecycle(self):
        doc = PlayerDoc(uid="solo", realm_index=20, exp=1_000)
        state = {"time_river": {"teams": {}, "player_team": {}}}

        team, _message = river_team.start_solo(
            state, doc.uid, doc, now=100, is_busy=lambda _uid, _doc: False,
        )

        self.assertIsNotNone(team)
        self.assertEqual(team["status"], "exploring")
        self.assertEqual(team["phase_end"], 100 + river_team.PHASE_SECONDS)
        self.assertTrue(team["solo"])
        self.assertIn(team["id"], state["time_river"]["teams"])

    def test_time_river_team_start_keeps_scheduler_root_shape(self):
        leader = PlayerDoc(uid="leader", name="队长", realm_index=20)
        member = PlayerDoc(uid="member", name="队员", realm_index=20)
        state = {"time_river": {
            "teams": {"123456": {
                "id": "123456", "leader": leader.uid,
                "members": [leader.uid, member.uid], "status": "recruiting",
            }},
            "player_team": {leader.uid: "123456", member.uid: "123456"},
        }}

        team, _message = river_team.start_team(
            state, leader.uid, {leader.uid: leader, member.uid: member}, now=100,
            is_busy=lambda _uid, _doc: False,
        )

        self.assertIsNotNone(team)
        self.assertIn(team["id"], state["time_river"]["teams"])
        self.assertNotIn("time_river", state["time_river"])

    def test_original_entry_quote_rejects_wrong_or_destroyed_plane(self):
        doc = PlayerDoc(uid="wanderer", realm_index=50, stones=10**12,
                        exp=10**12, ext={"xueqi": 10**12, "shouyuan": 10**12})
        row = {"name": "灭仙洞", "Grade": "禁地", "Price": 100_000,
               "experience": 0, "shouyuan": 0}
        content = lambda path: [row] if path == dungeon.ORIGINAL_TABLES["禁地"] else []

        original_doc = doc.model_copy(deep=True)
        wrong_plane = dungeon.original_entry_quote(doc, row, "秘境", "仙界")
        destroyed = dungeon.original_entry_quote(
            doc, row, "禁地", "仙界",
            destroyed_planes={"仙界": {"source": "fixture"}},
        )
        destroyed_expedition = dungeon.begin_original_expedition(
            doc, "灭仙洞", "禁地", content, random.Random(1), 100,
            plane="仙界", destroyed_planes={"仙界": {"source": "fixture"}},
        )

        self.assertEqual(doc.model_dump(), original_doc.model_dump())
        self.assertFalse(wrong_plane["ok"])
        self.assertFalse(destroyed["ok"])
        self.assertFalse(destroyed_expedition[0])

    def test_plane_addiction_entry_rejects_destroyed_current_plane(self):
        doc = PlayerDoc(uid="addict", realm_index=50, stones=10**12,
                        exp=10**12, ext={"xueqi": 10**12, "shouyuan": 10**12,
                                         "plane": {"current": "仙界"}})
        row = {"name": "灭仙洞", "Grade": "禁地", "Price": 100_000,
               "experience": 0, "shouyuan": 0}
        content = lambda path: [row] if path == dungeon.ORIGINAL_TABLES["禁地"] else []

        ok, message = dungeon.begin_plane_addiction(
            doc, "禁地", "灭仙洞", 1, 100, content, random.Random(1),
            keys=1, destroyed_planes={"仙界": {"source": "fixture"}},
        )

        self.assertFalse(ok)
        self.assertIn("毁灭", message)
        self.assertNotIn(dungeon.PLANE_ADDICT_KEY, doc.ext)

    def test_original_expedition_settlement_requires_and_uses_real_battle(self):
        doc = PlayerDoc(
            uid="expedition", realm_index=20, exp=0,
            ext={"original_expedition": {
                "kind": "秘境", "place": "灵墟洞天", "ends_at": 100,
                "settlement_id": "expedition-settlement-1",
                "row": {"name": "灵墟洞天"}, "enemy": {
                    "名号": "守关者", "攻击": 10, "防御": 2,
                    "当前血量": 50, "暴击率": 0.0,
                }, "loot": None,
            }},
        )
        calls = []

        def battle_runner(actor, action, rng):
            calls.append((actor.uid, action["place"], rng.random()))
            return {"winner": 0, "a_hp": 80, "log": ["击败守关者"]}

        settled, message, _items, result = dungeon.settle_original_expedition(
            doc, 101, random.Random(7), battle_runner=battle_runner,
        )

        self.assertTrue(settled)
        self.assertTrue(result["won"])
        self.assertEqual(result["action"]["place"], "灵墟洞天")
        self.assertEqual(calls[0][:2], ("expedition", "灵墟洞天"))
        # 共享随机流：战斗先消耗首个随机数，品质系数在战斗后由同一流抽取。
        self.assertEqual(calls[0][2], random.Random(7).random())
        from core.secret import original_win_rewards
        self.assertEqual(result["resource"],
                         original_win_rewards(21, 1, None, result["loot"]))
        self.assertEqual(doc.exp, result["resource"]["exp"])
        self.assertIn("expedition-settlement-1", doc.ext["dungeon_action_receipts"])
        self.assertIn("历练归来·胜利", message)
        self.assertNotIn("original_expedition", doc.ext)

    def test_original_dungeon_victory_receipt_is_idempotent(self):
        doc = PlayerDoc(uid="winner", realm_index=20, exp=0, ext={})
        first = dungeon.apply_original_dungeon_victory(
            doc, "灵墟洞天", "settlement-1", 100)
        after_first = doc.model_dump()
        second = dungeon.apply_original_dungeon_victory(
            doc, "灵墟洞天", "settlement-1", 100)

        self.assertTrue(first["applied"])
        self.assertEqual(doc.ext["副本通关次数"], 1)
        self.assertFalse(second["applied"])
        self.assertEqual(doc.model_dump(), after_first)

    def test_original_dungeon_bonus_multiplies_base_drop_but_not_special_reward(self):
        gains = dungeon.merge_original_dungeon_gains(
            {"材料甲": 2, "秘境之匙": 1},
            {"故事信物": 1, "七彩火晶": -1}, 3,
        )

        self.assertEqual(gains, {
            "材料甲": 6, "秘境之匙": 3, "故事信物": 1, "七彩火晶": -1,
        })

    def test_realm_event_preferred_type_and_plane_are_independent(self):
        from core import realm_event

        class FirstChoice:
            def random(self):
                return 0.0

            def randrange(self, _limit):
                return 0

        years = 10_000
        state = realm_event.default_state(years)
        plane_data = {
            "凡间": {"locations": [{
                "name": "凡间地点", "type": "site",
                "bounds": {"x1": 0, "y1": 0, "x2": 0, "y2": 0},
            }]},
            "仙界": {"locations": [{
                "name": "仙界地点", "type": "site",
                "bounds": {"x1": 5, "y1": 7, "x2": 5, "y2": 7},
            }]},
        }

        _message, changed = realm_event.maybe_spawn(
            state, years, 0, 100, FirstChoice(), plane_data,
            force=True, preferred="merchantVisit", preferred_plane="仙界",
            merchant_gongfa=[{
                "name": "罕见功法", "class": "功法", "稀有度": 7,
                "出售价": 1000, "修炼加成": 12,
            }],
        )

        self.assertTrue(changed)
        event = state["active"][-1]
        self.assertEqual(event["type"], "merchantVisit")
        self.assertEqual(event["plane"], "仙界")
        self.assertEqual((event["x"], event["y"]), (5, 7))
        self.assertEqual(event["merchant"]["name"], "矮胖道人")
        self.assertEqual(event["stock"][0]["name"], "罕见功法")
        self.assertIn("#前往 5,7", _message)
        self.assertIn("#矮胖道人", _message)
        self.assertEqual(state["pending_broadcasts"], [])

    def test_realm_event_queries_do_not_create_unannounced_events(self):
        source = (Path(__file__).resolve().parents[1] / "main.py").read_text(
            encoding="utf-8")
        start = source.index("    async def _rev_open(")
        end = source.index("    @filter.command(CMD_REV_BOARD", start)
        query_handler = source[start:end]
        self.assertNotIn("rev_mod.maybe_spawn(", query_handler)
        self.assertIn("await self._call_realm_event_era_tick(", source)

    def test_story_rewards_require_met_npc_except_original_open_characters(self):
        from core import npc_story_ext, story_npc

        doc = PlayerDoc(uid="npc-gate")
        self.assertFalse(npc_story_ext.unlocked(doc, npc_story_ext.ZHANG))
        ok, _message, items, _favor, rewards = npc_story_ext.talk(
            doc, npc_story_ext.ZHANG, "请教", "源石辨识", 100)
        self.assertFalse(ok)
        self.assertEqual(items, {})
        self.assertEqual(rewards, {})
        claimed, _message, amount, _resource = npc_story_ext.claim_level_rewards(
            doc, npc_story_ext.ZHANG)
        self.assertFalse(claimed)
        self.assertEqual(amount, 0)
        self.assertTrue(story_npc.is_unlocked(doc, "苏灵"))
        self.assertTrue(story_npc.is_unlocked(doc, "狠人大帝"))

    def test_authority_repair_accounting_has_a_pure_atomic_basis(self):
        cost = plane.world_repair_cost(300_000_000_000, 400_000_000_000)
        world = {"bearing": 9_999_999, "level": 5}

        delta = plane.apply_world_repair(world, 21)

        self.assertEqual(cost, (250_000_000_000, 300_000_000_000))
        self.assertEqual(delta, (210_000, 1))
        self.assertEqual(world, {"bearing": 10_209_999, "level": 6})


if __name__ == "__main__":
    unittest.main()
