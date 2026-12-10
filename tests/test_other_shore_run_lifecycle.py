"""Regression drafts for shared Other Shore lifecycle authority and local bags."""

import copy
import unittest

from core import other_shore_expedition as expedition
from core import other_shore_true_world as true_world
from core.player import PlayerDoc


class OtherShoreRunLifecycleTests(unittest.TestCase):
    def make_player(self, uid="run-player", status="active", stage=0):
        return PlayerDoc(uid=uid, name="远征修士", ext={
            "hp": 100_000,
            true_world.EXT_KEY: {"active": False, "q": 1, "r": -1},
            expedition.EXT_KEY: {
                "runs": {"1,-1": {
                    "run_id": f"campaign:{uid}:one", "status": status,
                    "stage_index": stage, "started_at": 100.0,
                    "carried": [{"name": "真界源晶", "mid": "true-world-source-crystal", "qty": 8}],
                    "stored": [], "camp_build": 10,
                }},
                "first_clears": [], "pending_rewards": [],
            },
        })

    def make_world(self):
        return {"stars": [{"id": "1,-1", "q": 1, "r": -1, "anchorRequirement": 0}],
                "states": {"1,-1": {"phase": "anchored"}}, "expedition": {
                    "camps": {"1,-1": {"build": 10, "defense_reserve": 0, "siege_stress": 0}},
                }}

    def enter_other_shore(self, world, doc):
        session_id = f"session:{doc.uid}"
        doc.ext["other_shore_session"] = {
            "active": True, "world_id": "canglan-prime-v1", "session_id": session_id}
        doc.ext["plane"] = {"current": "彼岸世界"}
        world.setdefault("residents", {})[doc.uid] = {"session_id": session_id}

    def test_legacy_import_is_one_way_and_does_not_copy_the_bag(self):
        world, doc = self.make_world(), self.make_player("one")
        bag = copy.deepcopy(doc.ext[expedition.EXT_KEY]["runs"]["1,-1"]["carried"])
        first = expedition.sync_shared_run(world, doc, 200)
        first["stage_index"] = 3
        world["expedition"]["runs"]["one"]["stage_index"] = 3

        stale = PlayerDoc.model_validate(doc.model_dump())
        expedition.sync_shared_run(world, stale, 201)

        self.assertEqual(expedition.shared_run_of(world, "one")["stage_index"], 3)
        self.assertNotIn("carried", expedition.shared_run_of(world, "one"))
        self.assertEqual(doc.ext[expedition.EXT_KEY]["runs"]["1,-1"]["carried"], bag)

    def test_legacy_world_run_migrates_newest_lifecycle_and_defers_private_bag(self):
        old = {"player_id": "legacy", "runId": "old-run", "campaignId": "xuanque-divine-furnace",
               "starId": "1,-1", "status": "waiting_boss", "stageIndex": 4,
               "startedAt": 100, "updated_at": 300,
               "bag": {"carried": [{"name": "石料", "mid": "stone", "qty": 3}], "stored": []}}
        newer = {**old, "runId": "new-run", "stageIndex": 2, "updated_at": 200,
                 "bag": {"carried": [], "stored": []}}
        world = self.make_world() | {"runs": {"legacy": newer}, "expedition": {"runs": {"legacy": old}}}

        shared = expedition.ensure_shared_state(world)["runs"]["legacy"]

        self.assertEqual(shared["run_id"], "old-run")
        self.assertEqual(shared["star_id"], "1,-1")
        self.assertNotIn("bag", shared)
        doc = PlayerDoc(uid="legacy", name="旧档", ext={true_world.EXT_KEY: {"q": 1, "r": -1}})
        expedition.sync_player_shared_run(world, doc, 400)
        self.assertEqual(doc.ext[expedition.EXT_KEY]["runs"]["1,-1"]["carried"][0]["mid"], "stone")

    def test_startup_restores_offline_boss_completion_once(self):
        world = self.make_world()
        waiting = self.make_player("offline", "waiting_boss", 4)
        expedition.sync_shared_run(world, waiting, 200)
        expedition.ensure_shared_state(world)["campaigns"]["1,-1"]["boss"].update(
            {"defeated": True, "hp": 0})

        changed = expedition.sync_run_projection_for_all(world, [waiting.model_dump()], 300)
        saved = PlayerDoc(**changed[0])
        replay = expedition.sync_run_projection_for_all(world, [saved.model_dump()], 301)

        self.assertEqual(len(changed), 1)
        self.assertEqual(len(replay), 0)
        self.assertEqual(expedition.shared_run_of(world, "offline")["status"], "evac_ready")
        self.assertTrue(expedition.shared_run_of(world, "offline")["first_clear_item"])
        restored = PlayerDoc(**changed[0])
        self.assertEqual(len(expedition.state_of(restored)["pending_rewards"]), 0)
        self.assertEqual(restored.ext[expedition.EXT_KEY]["runs"]["1,-1"]["status"], "evac_ready")

    def test_shared_first_clear_item_merges_into_private_bag_once(self):
        world, doc = self.make_world(), self.make_player("first", "waiting_boss", 4)
        expedition.sync_shared_run(world, doc, 200)
        expedition.reserve_battle(world, doc, 300, reservation_token="boss:first")
        expedition.apply_shared_boss_hit(world, doc, 300, 600_000_000_000_000,
                                         True, [doc], operation_id="boss:first",
                                         reservation_token="boss:first")
        before = expedition.state_of(doc)["runs"]["1,-1"]["carried"]

        expedition.sync_player_shared_run(world, doc, 301)

        after = expedition.state_of(doc)["runs"]["1,-1"]["carried"]
        self.assertEqual(after, before)
        self.assertEqual(sum(row["qty"] for row in after if row.get("mid", "").startswith("key:")), 1)

    def test_repeat_campaign_clear_keeps_key_reward_but_not_first_clear_era(self):
        world, doc = self.make_world(), self.make_player("repeat", "waiting_boss", 4)
        expedition.sync_shared_run(world, doc, 200)
        campaign_state = expedition._campaign_state(world, "1,-1")
        campaign_state["participants"][doc.uid]["clears"] = 1
        run = expedition.shared_run_of(world, doc.uid)

        completed = expedition._complete_shared_run(world, doc, "1,-1", run, 300)
        reward = expedition.shared_run_of(world, doc.uid)["pending_reward"]

        self.assertTrue(completed)
        self.assertEqual(reward["first_clear_item"]["name"], "纪元之力")
        self.assertNotIn("era", reward)

    def test_every_completed_run_gets_one_key_but_only_lifetime_first_clear_gets_era(self):
        world, doc = self.make_world(), self.make_player("run-key", "waiting_boss", 4)
        expedition.sync_shared_run(world, doc, 200)
        expedition.reserve_battle(world, doc, 300, reservation_token="boss:run-key")
        expedition.apply_shared_boss_hit(
            world, doc, 300, 600_000_000_000_000, True, [doc], operation_id="boss:run-key",
            reservation_token="boss:run-key")
        completed = expedition.shared_run_of(world, doc.uid)
        self.assertEqual(completed["pending_reward"]["first_clear_item"]["qty"], 1)
        self.assertEqual(completed["pending_reward"].get("era"), 3)
        local = expedition.state_of(doc)["runs"]["1,-1"]["carried"]
        self.assertEqual(sum(row["qty"] for row in local if row.get("mid") == "key:era-power"), 1)

        second, repeat = self.make_world(), self.make_player("repeat-key", "waiting_boss", 4)
        expedition.sync_shared_run(second, repeat, 200)
        expedition._campaign_state(second, "1,-1")["participants"][repeat.uid]["clears"] = 1
        expedition.reserve_battle(second, repeat, 300, reservation_token="boss:repeat-key")
        expedition.apply_shared_boss_hit(
            second, repeat, 300, 600_000_000_000_000, True, [repeat],
            operation_id="boss:repeat-key", reservation_token="boss:repeat-key")
        self.assertEqual(expedition.shared_run_of(second, repeat.uid)["pending_reward"].get("era"), None)
        self.assertEqual(expedition.shared_run_of(second, repeat.uid)["first_clear_item"]["qty"], 1)
        repeat_bag = expedition.state_of(repeat)["runs"]["1,-1"]["carried"]
        self.assertEqual(sum(row["qty"] for row in repeat_bag
                             if row.get("mid") == "key:era-power"), 1)

    def test_completion_claim_does_not_double_first_clear_key_annotation(self):
        world, doc = self.make_world(), self.make_player("key-once", "waiting_boss", 4)
        expedition.sync_shared_run(world, doc, 200)
        expedition.reserve_battle(world, doc, 300, reservation_token="boss:key-once")
        expedition.apply_shared_boss_hit(world, doc, 300, 600_000_000_000_000,
                                         True, [doc], operation_id="boss:key-once",
                                         reservation_token="boss:key-once")
        ok, _ = expedition.evacuate(doc, forced=False, world=world, now=301)
        self.assertTrue(ok)
        result = expedition.allocate_claim_rewards(world, doc, 302, "claim:key-once")
        self.assertEqual(result["inventory"].get("纪元之力"), 1)
        self.assertEqual(result["era"], 3)

    def test_old_flattened_claim_migration_is_stable_and_preserves_all_payouts(self):
        world, doc = self.make_world(), self.make_player("old-claim", "evacuated", 5)
        pending = {"settlement_id": "old-run:evacuation", "run_id": "old-run",
                   "star": "1,-1", "items": [
                       {"name": "别名钥匙", "mid": "key:era-power", "kind": "key", "qty": 1},
                       {"name": "砂砾", "mid": "ore", "kind": "common", "qty": 2}],
                   "keys": ["战役钥匙"], "materials": {"ore": 2}, "era": 3,
                   "first_clear_item": {"name": "战役钥匙", "mid": "key:era-power", "qty": 1},
                   "at": 300}
        doc.ext[expedition.EXT_KEY]["pending_rewards"] = [pending]

        first = expedition.allocate_claim_rewards(world, doc, 400, "old-claim:first")
        stored_settlement = world["expedition"]["settlements"]["old-run:evacuation"]
        replay = expedition.allocate_claim_rewards(world, doc, 401, "old-claim:replay")

        self.assertEqual(first["inventory"]["战役钥匙"], 1)
        self.assertEqual(first["inventory"]["别名钥匙"], 1)
        self.assertEqual(first["items"]["ore"], 2)
        self.assertEqual(first["era"], 3)
        self.assertIsNone(replay)
        self.assertEqual(stored_settlement["keys"].count("战役钥匙"), 1)
        self.assertEqual(stored_settlement["materials"]["ore"], 2)

    def test_legacy_pending_row_merges_existing_legacy_receipt_without_duplicate_payout(self):
        world, doc = self.make_world(), self.make_player("legacy-merge", "evacuated", 5)
        sid = "legacy-run:evacuation"
        doc.ext[expedition.EXT_KEY]["pending_rewards"] = [{
            "settlement_id": sid, "run_id": "legacy-run", "star": "1,-1",
            "items": [{"name": "矿砂", "mid": "ore", "kind": "common", "qty": 2}],
            "materials": {"ore": 2}, "inventory": {"矿砂": 2}, "era": 1, "at": 300,
        }]
        world["expedition"]["settlements"] = {sid: {
            "settlement_id": sid, "run_id": "legacy-run", "player_id": doc.uid,
            "star_id": "1,-1", "state": "pending", "items": [], "inventory": {},
            "materials": {"ore": 2}, "keys": [], "era": 1, "legacy": True,
        }}

        payout = expedition.allocate_claim_rewards(world, doc, 400, "legacy-merge:claim")

        self.assertEqual(payout["items"], {"ore": 2})
        self.assertEqual(payout["inventory"], {"矿砂": 2})
        self.assertEqual(payout["era"], 1)

    def test_claim_replay_does_not_duplicate_inventory_or_materials(self):
        world, doc = self.make_world(), self.make_player("claim", "evacuated", 5)
        doc.ext[expedition.EXT_KEY]["pending_rewards"] = [{
            "settlement_id": "run-1:evacuation", "materials": {"true-world-source-crystal": 9},
            "era": 0, "keys": ["纪元之力"]}]
        world["expedition"] = {"runs": {"claim": {"run_id": "run-1", "star_id": "1,-1",
            "status": "evacuated", "settlement_id": "run-1:evacuation", "pending_settlement": True}},
            "campaigns": {}, "camps": {}}

        first = expedition.claim(doc, world, 400)
        second = expedition.claim(doc, world, 401)

        self.assertTrue(first[0])
        self.assertFalse(second[0])
        self.assertEqual(expedition.shared_run_of(world, "claim"), None)

    def test_world_run_drives_stage_progress_and_replay(self):
        world, doc = self.make_world(), self.make_player()
        expedition.sync_shared_run(world, doc, 200)
        run_id = expedition.shared_run_of(world, doc.uid)["run_id"]

        first = expedition.advance(doc, 300, __import__("random").Random(1), world=world,
                                   operation_id="message:1", expected_stage_index=0)
        replay = expedition.advance(doc, 301, __import__("random").Random(2), world=world,
                                    operation_id="message:1", expected_stage_index=0)

        self.assertEqual(first, replay)
        self.assertEqual(expedition.shared_run_of(world, doc.uid)["stage_index"], 1)
        self.assertEqual(expedition.shared_run_of(world, doc.uid)["run_id"], run_id)
        stage_loot = [dict(item) for item in
                      expedition.CAMPAIGN_BY_STAR["1,-1"]["stages"][0]["loot"]]
        self.assertEqual(doc.ext[expedition.EXT_KEY]["runs"]["1,-1"]["carried"],
                         [{"name": "真界源晶", "mid": "true-world-source-crystal", "qty": 8},
                          *stage_loot])

    def test_failed_battle_requires_same_star_rescue_before_retry(self):
        world = self.make_world()
        doc, rescuer = self.make_player("retry", stage=1), self.make_player("helper", stage=0)
        expedition.sync_shared_run(world, doc, 200)
        expedition.sync_shared_run(world, rescuer, 200)

        def battle(_tier):
            doc.ext["hp"] = 0
            return False, 0

        expedition.reserve_battle(world, doc, 300, reservation_token="battle:failed")
        first = expedition.advance(doc, 300, __import__("random").Random(1), battle,
                                   world=world, operation_id="battle:failed",
                                   reservation_token="battle:failed")
        retry = expedition.advance(doc, 301, __import__("random").Random(1), battle,
                                   world=world, operation_id="battle:retry")
        wrong_star = self.make_player("wrong-star", stage=0)
        wrong_star.ext[true_world.EXT_KEY]["q"] = 2
        expedition.sync_shared_run(world, wrong_star, 200)
        wrong_rescue = expedition.rescue(world, wrong_star, doc, 302, "battle:wrong-star")
        rescued, _ = expedition.rescue(world, rescuer, doc, 303, "battle:failed:rescue")

        self.assertIn("濒危", first[1])
        self.assertFalse(retry[0])
        self.assertFalse(wrong_rescue[0])
        self.assertTrue(rescued)
        self.assertEqual(doc.ext["hp"], 0)
        self.assertEqual(expedition.shared_run_of(world, doc.uid)["status"], "active")

    def test_shared_completion_is_idempotent_and_world_gates_next_campaign(self):
        world = self.make_world()
        first, second = self.make_player("one", "waiting_boss", 4), self.make_player("two", "waiting_boss", 4)
        expedition.sync_shared_run(world, first, 200)
        expedition.sync_shared_run(world, second, 200)
        expedition.reserve_battle(world, first, 300, reservation_token="boss:one")

        result = expedition.apply_shared_boss_hit(
            world, first, 300, 600_000_000_000_000, True, [second],
            operation_id="boss:one", reservation_token="boss:one")
        replay = expedition.apply_shared_boss_hit(
            world, first, 301, 600_000_000_000_000, True, [second],
            operation_id="boss:one", reservation_token="boss:one")

        self.assertEqual(result, replay)
        self.assertEqual(result[-1], ["one", "two"])
        self.assertEqual(expedition.shared_run_of(world, "two")["status"], "evac_ready")
        self.assertEqual(expedition.shared_run_of(world, "two")["pending_reward"]["era"], 3)
        self.assertTrue(expedition.campaign_unlocked({}, expedition.CAMPAIGNS[1], world, "one")[0])
        self.assertEqual(world["states"]["1,-1"]["phase"], "cleared")

    def test_boss_action_reservation_blocks_nonowner_and_allows_its_token(self):
        world = self.make_world()
        first = self.make_player("boss-one", "waiting_boss", 4)
        expedition.sync_shared_run(world, first, 200)
        ok, _ = expedition.reserve_battle(world, first, 300, reservation_token="boss-lease")
        self.assertTrue(ok)

        blocked = expedition.apply_shared_boss_hit(
            world, first, 301, 1, True, [first], operation_id="boss:other")
        self.assertFalse(blocked[0])
        result = expedition.apply_shared_boss_hit(
            world, first, 302, 1, True, [first], operation_id="boss:owner",
            reservation_token="boss-lease")

        self.assertTrue(result[0])

    def test_boss_reservation_expires_without_accepting_late_battle_result(self):
        world, doc = self.make_world(), self.make_player("expired-boss", "waiting_boss", 4)
        expedition.sync_shared_run(world, doc, 200)
        expedition.reserve_battle(world, doc, 300, reservation_token="expired")
        result = expedition.apply_shared_boss_hit(
            world, doc, 300 + expedition.BATTLE_LEASE_SECONDS + 1, 10, True, [doc],
            operation_id="boss:late", reservation_token="expired")

        self.assertFalse(result[0])
        self.assertEqual(expedition._campaign_state(world, "1,-1")["boss"]["hp"],
                         expedition.CAMPAIGN_BY_STAR["1,-1"]["boss"]["hp"])

    def test_boss_completion_waits_for_evacuation_before_reward_claim(self):
        world, doc = self.make_world(), self.make_player("owner", "waiting_boss", 4)
        world["expedition"]["camps"] = {"1,-1": {"build": 10, "defense_reserve": 0,
                                                       "siege_stress": 0}}
        expedition.sync_shared_run(world, doc, 200)

        expedition.reserve_battle(world, doc, 300, reservation_token="boss:clear")
        ok, _message, _damage, _defeated, _uids = expedition.apply_shared_boss_hit(
            world, doc, 300, 600_000_000_000_000, True, [doc], operation_id="boss:clear",
            reservation_token="boss:clear")
        self.assertTrue(ok)
        self.assertFalse(expedition.state_of(doc)["pending_rewards"])
        self.assertTrue(expedition.shared_run_of(world, "owner")["pending_reward"])

        evacuated, _ = expedition.evacuate(doc, False, world, now=400)
        self.assertTrue(evacuated)
        # 首领战果并入撤离结算：一次撤离只生成一份待领取结算。
        self.assertEqual(len(expedition.state_of(doc)["pending_rewards"]), 1)
        self.assertNotIn("pending_reward", expedition.shared_run_of(world, "owner"))

    def test_leave_gates_shared_run_and_pending_personal_rewards(self):
        world, doc = self.make_world(), self.make_player()
        self.enter_other_shore(world, doc)
        expedition.sync_shared_run(world, doc, 200)
        self.assertIn("远征仍在进行", expedition.can_leave_shared_world(world, doc)[1])
        doc.ext[expedition.EXT_KEY]["runs"] = {}
        world["expedition"]["runs"].pop(doc.uid, None)
        doc.ext[expedition.EXT_KEY]["pending_rewards"] = [{"materials": {}}]
        self.assertIn("战果待领取", expedition.can_leave_shared_world(world, doc)[1])

    def test_failed_stage_enters_downed_and_same_star_rescue_restores_without_healing(self):
        world = self.make_world()
        rescuer = self.make_player("rescuer", "active", 0)
        target = self.make_player("target", "active", 1)
        expedition.sync_shared_run(world, rescuer, 200)
        expedition.sync_shared_run(world, target, 200)
        target.ext["hp"] = 0
        expedition.mark_downed(world, target, 250, "failed", "downed:target")
        wrong_star = self.make_player("wrong-star", "active", 0)
        wrong_star.ext[true_world.EXT_KEY]["q"] = 2
        expedition.sync_shared_run(world, wrong_star, 200)

        self.assertFalse(expedition.rescue(
            world, wrong_star, target, 299, "rescue:wrong-star")[0])

        ok, message = expedition.rescue(world, rescuer, target, 300, "rescue:one")

        self.assertTrue(ok)
        self.assertIn("不恢复气血", message)
        self.assertEqual(expedition.shared_run_of(world, "target")["status"], "active")
        self.assertEqual(target.ext["hp"], 0)
        self.assertFalse(world["expedition"]["downed"])

    def test_forced_evacuation_separates_common_loss_and_recoverable_key_items(self):
        world, doc = self.make_world(), self.make_player("forced", "active", 1)
        expedition.sync_shared_run(world, doc, 200)
        shared = expedition.shared_run_of(world, "forced")
        carried = [
            {"name": "普通材料", "mid": "common:ore", "kind": "common", "qty": 10},
            {"name": "关键残页", "mid": "key:page", "kind": "key", "qty": 1},
        ]
        local = expedition.state_of(doc)["runs"]["1,-1"]
        local["carried"] = carried
        expedition.save(doc, expedition.state_of(doc))

        ok, _ = expedition.evacuate(doc, True, world, now=400)

        self.assertTrue(ok)
        settlement = world["expedition"]["settlements"][shared["run_id"] + ":evacuation"]
        self.assertEqual(settlement["lost_common"][0]["qty"], 3)
        self.assertIsNotNone(settlement["lost_cache_id"])
        cache = world["expedition"]["lost_caches"][settlement["lost_cache_id"]]
        self.assertEqual(cache["items"][0]["kind"], "key")
        self.assertEqual(cache["expires_at"] - cache["created_at"], 30 * 60)

    def test_recovery_run_retrieves_only_its_owners_unexpired_same_star_cache(self):
        world, doc = self.make_world(), self.make_player("owner", "active", 1)
        self.enter_other_shore(world, doc)
        expedition.sync_shared_run(world, doc, 200)
        world["expedition"]["lost_caches"] = {"cache:one": {
            "owner_id": "owner", "run_id": "old", "star_id": "1,-1",
            "status": "available", "items": [{"name": "界标", "mid": "key:beacon",
                                                    "kind": "key", "qty": 1}],
            "created_at": 100, "expires_at": 1900}}
        world["expedition"]["campaigns"]["1,-1"]["participants"]["owner"]["clears"] = 1
        state = expedition.ensure_shared_state(world)
        state["campaigns"]["1,-1"]["participants"]["owner"]["clears"] = 1
        world["expedition"]["runs"].pop("owner", None)
        doc.ext[expedition.EXT_KEY]["runs"]["1,-1"]["status"] = "evacuated"
        started, _ = expedition.start_run(doc, "1,-1", world, now=200)
        self.assertTrue(started)
        self.assertEqual(expedition.shared_run_of(world, "owner")["mode"], "recovery")
        ok, _ = expedition.recover_lost_cache(world, doc, 200, "recover:one", "cache:one")
        self.assertTrue(ok)
        self.assertEqual(expedition.state_of(doc)["runs"]["1,-1"]["carried"][0]["mid"], "key:beacon")

    def test_source_stage_defeat_records_downed_state_and_preserves_zero_hp(self):
        world, doc = self.make_world(), self.make_player("downed-stage", stage=1)
        expedition.sync_shared_run(world, doc, 200)

        def lose(_tier):
            doc.ext["hp"] = 0
            return False, 0

        expedition.reserve_battle(world, doc, 300, reservation_token="battle:lost-stage")
        ok, message = expedition.advance(
            doc, 300, __import__("random").Random(1), lose, world=world,
            operation_id="battle:lost-stage", expected_stage_index=1,
            reservation_token="battle:lost-stage")

        self.assertTrue(ok)
        self.assertIn("濒危", message)
        run = expedition.shared_run_of(world, doc.uid)
        self.assertEqual(run["status"], "downed")
        self.assertEqual(run["downed"]["resume_status"], "active")
        self.assertEqual(doc.ext["hp"], 0)

    def test_forced_evacuation_only_loses_unstored_common_and_creates_cache(self):
        world, doc = self.make_world(), self.make_player("forced-source", stage=1)
        expedition.sync_shared_run(world, doc, 200)
        run = expedition.state_of(doc)["runs"]["1,-1"]
        run["carried"] = [
            {"name": "普通材料", "mid": "common:ore", "kind": "common", "qty": 10},
            {"name": "战役钥匙", "mid": "key:beacon", "kind": "key", "qty": 2},
            {"name": "遗珍", "mid": "unique:relic", "kind": "unique", "qty": 1},
        ]
        run["stored"] = [
            {"name": "已封存材料", "mid": "common:stored", "kind": "common", "qty": 4}]
        expedition.save(doc, expedition.state_of(doc))
        world["expedition"]["campaigns"]["1,-1"]["participants"][doc.uid] = {
            "name": doc.name, "starts": 1, "clears": 1, "highest_stage": 5}
        world["expedition"]["camps"] = {"1,-1": {"build": 10, "defense_reserve": 0,
                                                       "siege_stress": 0}}

        ok, _message = expedition.evacuate(doc, forced=True, world=world, now=400,
                                           operation_id="evac:forced-source")

        self.assertTrue(ok)
        settlement = world["expedition"]["settlements"]["campaign:forced-source:one:evacuation"]
        self.assertEqual(settlement["lost_common"], [
            {"name": "普通材料", "mid": "common:ore", "kind": "common", "qty": 3}])
        self.assertCountEqual([item["mid"] for item in settlement["items"]],
                              ["common:ore", "common:stored"])
        self.assertEqual(next(item["qty"] for item in settlement["items"]
                              if item["mid"] == "common:ore"), 7)
        cache = world["expedition"]["lost_caches"][settlement["lost_cache_id"]]
        self.assertEqual({row["kind"] for row in cache["items"]}, {"key", "unique"})
        self.assertEqual(cache["expires_at"] - cache["created_at"], 1800)

    def test_forced_evacuation_does_not_annotate_cached_first_clear_key(self):
        world, doc = self.make_world(), self.make_player("cached-key", "evac_ready", 5)
        expedition.sync_shared_run(world, doc, 200)
        run = expedition.shared_run_view(world, doc)[1]
        run["carried"] = [{"name": "纪元之力", "mid": "key:era-power",
                           "kind": "key", "qty": 1}]
        run["first_clear_item"] = {"name": "纪元之力", "mid": "key:era-power",
                                   "kind": "key", "qty": 1}
        expedition._save_shared_run(world, doc, "1,-1", run, 201)

        self.assertTrue(expedition.evacuate(
            doc, True, world, now=300, operation_id="evac:cached-key")[0])
        settlement = world["expedition"]["settlements"][
            "campaign:cached-key:one:evacuation"]
        claimed = expedition.allocate_claim_rewards(world, doc, 301, "claim:cached-key")

        self.assertEqual(settlement["items"], [])
        self.assertIsNone(settlement["first_clear_item"])
        self.assertEqual(claimed["inventory"].get("纪元之力", 0), 0)
        self.assertEqual(world["expedition"]["lost_caches"][settlement["lost_cache_id"]]
                         ["items"][0]["qty"], 1)

    def test_recovery_run_cannot_advance_and_cache_owner_must_match(self):
        world, doc = self.make_world(), self.make_player("recovery-owner")
        self.enter_other_shore(world, doc)
        expedition.sync_shared_run(world, doc, 200)
        run_id = expedition.shared_run_of(world, doc.uid)["run_id"]
        shared = expedition.ensure_shared_state(world)
        shared["campaigns"]["1,-1"]["participants"][doc.uid] = {
            "name": doc.name, "starts": 1, "clears": 1, "highest_stage": 5}
        shared["lost_caches"]["cache:owned"] = {
            "owner_id": doc.uid, "run_id": run_id, "star_id": "1,-1",
            "status": "available", "items": [
                {"name": "钥匙", "mid": "key:beacon", "kind": "key", "qty": 1}],
            "created_at": 100, "expires_at": 1900}
        shared["lost_caches"]["cache:other"] = {
            "owner_id": "someone-else", "run_id": "old", "star_id": "1,-1",
            "status": "available", "items": [], "created_at": 100, "expires_at": 1900}
        expedition._save_shared_run(world, doc, "1,-1", {
            **expedition.shared_run_of(world, doc.uid), "status": "evacuated",
            "settlement_id": "already-claimed"}, 201)
        shared["settlements"]["already-claimed"] = {
            "settlement_id": "already-claimed", "run_id": run_id,
            "player_id": doc.uid, "star_id": "1,-1", "state": "claimed",
            "items": [], "materials": {}, "keys": [], "era": 0,
            "created_at": 200}
        expedition.state_of(doc)["claimed_settlements"].append("already-claimed")

        started, _ = expedition.start_run(doc, "1,-1", world, now=300)

        self.assertTrue(started)
        recovery = expedition.shared_run_of(world, doc.uid)
        self.assertEqual(recovery["mode"], "recovery")
        self.assertEqual(recovery["stage_index"], len(expedition.CAMPAIGN_BY_STAR["1,-1"]["stages"]))
        ok, message = expedition.advance(doc, 301, __import__("random").Random(1),
                                         world=world, operation_id="recovery:advance")
        self.assertFalse(ok)
        self.assertIn("追回专用", message)
        self.assertFalse(expedition.recover_lost_cache(world, doc, 302, "cache:wrong", "cache:other")[0])
        self.assertTrue(expedition.recover_lost_cache(
            world, doc, 303, "cache:right", "cache:owned")[0])


if __name__ == "__main__":
    unittest.main()
