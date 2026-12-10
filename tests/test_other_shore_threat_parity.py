import unittest

from core.combat.engine import Fighter, roll_attack_skills, run_team_battle
from core import calamity
from core import other_shore_threat as threat
from core import other_shore_world
from core.player import PlayerDoc


class OtherShoreThreatParityTests(unittest.TestCase):
    @staticmethod
    def seed_overlord(event):
        event["overlord"] = {
            "hp": threat.OVERLORD_HP, "hp_max": threat.OVERLORD_HP,
            "attack": threat.OVERLORD_ATTACK, "defense": threat.OVERLORD_DEFENSE,
            "life_source": threat.OVERLORD_HP, "revived": False,
            "defeated": False, "contributions": {},
        }

    def test_second_cycle_requires_a_globally_visited_event_star(self):
        world = other_shore_world.create_other_shore_world("threat-cycle")
        first = threat._event(world, 1_000)
        first["phase"] = "resolved"
        first["resolved_at"] = 2_000
        # Before the original 15-minute cycle delay, keep the resolved event.
        self.assertEqual(threat.maintain(world, 2_000)["sequence"], 1)
        # The original only spawns the next cycle on a globally visited star.
        self.assertEqual(threat.maintain(world, 2_000 + 15 * 60)["sequence"], 1)
        world["states"]["1,-1"]["phase"] = "visited"
        second = threat.maintain(world, 2_000 + 15 * 60 + 1)
        self.assertEqual(second["sequence"], 2)
        self.assertEqual(second["star_id"], "1,-1")
        self.assertEqual(world["states"][second["star_id"]]["phase"], "visited")

    def test_overlord_reward_claim_is_one_shot_across_event_records(self):
        world = other_shore_world.create_other_shore_world("threat-claim")
        event = threat._event(world, 1_000)
        event["phase"] = "resolved"
        event["sequence"] = 1
        world["threat_ledger"] = [{
            "event_id": event["event_id"], "sequence": 1,
            "participants": {"player-1": {"name": "道友", "score": 60, "tier": "major"}},
            "claims": {},
        }]
        won, _text, rewards = threat.claim_reward(world, "player-1")
        self.assertTrue(won)
        self.assertEqual(rewards["prestige"], 25)
        self.assertEqual(rewards["fragments"], 2)
        self.assertFalse(threat.claim_reward(world, "player-1")[0])

    def test_failed_calamity_battle_does_not_advance_shared_kill_quota(self):
        world = other_shore_world.create_other_shore_world("threat-kill")
        event = threat._event(world, 1_000)
        event["star_id"] = "0,0"
        message, count = threat.record_calamity(world, "p1", "一号", "0,0", 2_000, won=False)
        self.assertEqual(count, 0)
        self.assertNotIn("p1", event["killers"])
        self.assertEqual(event["phase"], "calamity")

    def test_failed_battle_does_not_claim_a_calamity_variant(self):
        world = other_shore_world.create_other_shore_world("threat-variant")
        event = threat._event(world, 1_000)
        event["star_id"] = "0,0"
        threat.record_calamity(world, "p1", "一号", "0,0", 2_000,
                               variant_id="variant-1", won=False)
        self.assertNotIn("variant-1", event["defeat_ids"])
        threat.record_calamity(world, "p1", "一号", "0,0", 3_000,
                               variant_id="variant-1", won=True)
        self.assertEqual(event["defeat_ids"]["variant-1"], "p1")

    def test_route_siege_ack_replays_uncommitted_route_until_player_writes_are_done(self):
        world = other_shore_world.create_other_shore_world("threat-route-ack")
        event = threat._event(world, 1_000)
        event["star_id"] = "1,-1"
        event["phase"] = "purge"
        event["purge"] = {
            "route": ["0,0", "1,-1"], "route_index": 1,
            "current_star": "1,-1", "pressure": 2,
            "defense": 1, "defense_required": 6, "occupied": True,
        }

        pending = threat.reconcile_purge_siege(world, 1_100)
        self.assertEqual([star for star, _siege in pending], ["0,0", "1,-1"])
        threat.acknowledge_purge_siege(world, event["event_id"], 1, 1_100)
        self.assertEqual(threat.reconcile_purge_siege(world, 1_101), [])

    def test_boss_revive_rebases_health_and_attack_before_recording_contribution(self):
        world = other_shore_world.create_other_shore_world("threat-overlord-revive")
        event = threat._event(world, 1_000)
        event["phase"] = "overlord"
        event["star_id"] = "0,0"
        event["star_id"] = "0,0"
        event["overlord"] = {
            "hp": 100, "hp_max": 100, "attack": threat.OVERLORD_ATTACK,
            "defense": threat.OVERLORD_DEFENSE, "life_source": 100,
            "revived": False, "defeated": False, "contributions": {},
        }

        post_revive_max = int(threat.OVERLORD_HP * 1.25)
        message, defeated, damage = threat.record_overlord_battle(
            world, "p1", "修士甲", "0,0", 0,
            won=False, now=1_100, revived=True, after_hp=post_revive_max - 50)

        self.assertTrue(event["overlord"]["revived"])
        self.assertEqual(event["overlord"]["hp_max"], post_revive_max)
        self.assertEqual(event["overlord"]["hp"], post_revive_max - 50)
        self.assertEqual(event["overlord"]["attack"], int(threat.OVERLORD_ATTACK * 1.25))
        self.assertEqual(event["overlord"]["contributions"]["p1"]["damage"],
                         100 + 50)
        self.assertTrue(event["escalation"]["hyperdimensional"])
        self.assertFalse(defeated)

        # A later defeat against the already-revived boss is recorded without
        # triggering another growth transition.
        message, defeated, damage = threat.record_overlord_battle(
            world, "p2", "修士乙", "0,0", post_revive_max - 50,
            won=True, now=1_200, after_hp=0)
        self.assertTrue(defeated)
        self.assertEqual(event["overlord"]["hp_max"], post_revive_max)
        self.assertEqual(event["overlord"]["hp"], 0)

    def test_revived_boss_can_be_killed_in_same_battle(self):
        world = other_shore_world.create_other_shore_world("threat-overlord-double-kill")
        event = threat._event(world, 1_000)
        event["phase"] = "overlord"
        event["star_id"] = "0,0"
        event["overlord"] = {
            "hp": 100, "hp_max": 100, "attack": threat.OVERLORD_ATTACK,
            "defense": threat.OVERLORD_DEFENSE, "life_source": 100,
            "revived": False, "defeated": False, "contributions": {},
        }

        post_revive_max = int(threat.OVERLORD_HP * 1.25)
        message, defeated, damage = threat.record_overlord_battle(
            world, "p1", "修士甲", "0,0", 0, won=True, now=1_100,
            revived=True, after_hp=0)

        self.assertTrue(defeated)
        self.assertEqual(damage, 100 + post_revive_max)
        self.assertEqual(event["overlord"]["hp"], 0)
        self.assertEqual(event["phase"], "decision")

    def test_purge_reward_tier_includes_rescuer_damage_and_refinement_score(self):
        world = other_shore_world.create_other_shore_world("threat-score")
        event = threat._event(world, 1_000)
        event["star_id"] = "0,0"
        event["phase"] = "purge"
        event["killers"] = {"p1": {"name": "甲"}}
        event["overlord"] = {"hp_max": threat.OVERLORD_HP, "revived": True,
                             "contributions": {"p1": {"name": "甲", "damage": threat.OVERLORD_HP // 3}}}
        event["decision"] = {"choice": "refine", "authorized_player": "p1"}
        event["purge"] = {"current_star": "0,0", "defense": 0,
                           "defense_required": 2, "defenders": {}}
        threat.record_purge_defense(world, "p2", "乙", "0,0", True, 1_100)
        message, resolved = threat.record_purge_defense(world, "p3", "丙", "0,0", True, 1_101)

        self.assertTrue(resolved)
        participants = world["threat_ledger"][0]["participants"]
        # 20 kill + 33.3% boss damage + 10 refine weight = 63.3 => major.
        self.assertEqual(participants["p1"]["tier"], "major")
        self.assertEqual(participants["p2"]["tier"], "participant")
        self.assertEqual(participants["p3"]["tier"], "participant")
        self.assertEqual(participants["p2"]["purge_defense"], 1)

    def test_replayed_boss_death_cannot_open_second_decision(self):
        world = other_shore_world.create_other_shore_world("threat-overlord-death")
        event = threat._event(world, 1_000)
        event["phase"] = "overlord"
        event["star_id"] = "0,0"
        event["overlord"] = {
            "hp": 10, "hp_max": 10, "life_source": 10, "revived": True,
            "defeated": False, "contributions": {},
        }
        first = threat.record_overlord_battle(
            world, "p1", "修士甲", "0,0", 10, True, 1_100, after_hp=0)
        self.assertTrue(first[1])
        with self.assertRaises(ValueError):
            threat.record_overlord_battle(
                world, "p2", "修士乙", "0,0", 10, True, 1_101, after_hp=0)
        self.assertEqual(event["decision"]["authorized_player"], "p1")

    def test_original_revive_payload_applies_growth_immunity_and_extra_action_once(self):
        world = other_shore_world.create_other_shore_world("threat-revive-payload")
        event = threat._event(world, 1_000)
        event["phase"] = "overlord"
        self.seed_overlord(event)
        source = threat.get_event_boss_combatant(world, 1_000)
        self.assertEqual(len(source["分身"]), 2)
        self.assertEqual(source["分身"][0]["hp_max"],
                         int(source["hp_max"] * threat.OVERLORD_CLONE_MULTIPLIER))
        self.assertEqual(source["减伤比例"], 0.7)
        attack_skill = {"name": "魔神斩天诀", "pr": 1, "cnt": 3,
                        "beilv": 10, "不可防御": 1, "推条": 750}
        source = threat.get_event_boss_combatant(world, 1_000,
                                                 attack_skills=[attack_skill])
        self.assertEqual(source["atk_skills"], [attack_skill])
        self.assertIn("魔神斩天诀", source["学习的功法"])
        boss_attacker = Fighter("彼岸魔主", 100, 10, 1000, 1000,
                                tags={"atk_skills": source["atk_skills"]})
        target = Fighter("对手", 10, 10, 1000, 1000)
        damage, messages = roll_attack_skills(
            boss_attacker, target, 100, __import__("random").Random(1),
            action_index=3)
        self.assertEqual(damage, 1_000)
        self.assertTrue(any("魔神斩天诀" in message for message in messages))
        event["overlord"]["revived"] = True
        revived_source = threat.get_event_boss_combatant(
            world, 1_001, attack_skills=[attack_skill])
        self.assertEqual(revived_source["学习的功法"], [
            "灾厄祭世秘法", "魔主化外身", "魔神斩天诀", "万劫魔躯"])
        self.assertEqual(revived_source["atk_skills"], [attack_skill])
        player = Fighter("攻方", 1_000, 100, 10_000_000, 10_000_000, speed=3_000)
        boss = Fighter(source["name"], 10_000, 1_000, 100, 100,
                       speed=1, effects={"revive": dict(source["revive_payload"]),
                                         "stun_turns": 4,
                                         "speed_down_pct": .9,
                                         "damage_reduction": .7})

        result = run_team_battle([player], [boss], __import__("random").Random(5))

        self.assertTrue(boss.eff("battle_revived"))
        self.assertEqual(boss.atk, 12_500)
        self.assertEqual(boss.defense, 1_250)
        self.assertEqual(boss.hp_max, 125)
        self.assertEqual(boss.hp, result.b_hp)
        self.assertEqual(boss.eff("stun_turns"), 0)
        self.assertEqual(boss.eff("speed_down_pct"), 0)
        self.assertFalse(boss.eff("immediate_action"))
        self.assertTrue(any("逆命劫生经" in line for line in result.log))
        event["star_id"] = "0,0"
        _, defeated, dealt = threat.record_overlord_battle(
            world, "p1", "修士甲", "0,0", 0, result.winner == 0,
            1_100, revived=boss.eff("battle_revived"), after_hp=boss.hp)
        self.assertTrue(event["overlord"]["revived"])
        self.assertEqual(event["overlord"]["contributions"]["p1"]["damage"], dealt)

    def test_foreign_overlord_clones_are_recreated_at_full_hp_for_each_challenge(self):
        world = other_shore_world.create_other_shore_world("threat-clone-lifecycle")
        event = threat._event(world, 1_000)
        event["phase"] = "overlord"
        event["star_id"] = "0,0"
        self.seed_overlord(event)
        source = threat.get_event_boss_combatant(world, 1_000)
        first = [dict(row) for row in source["分身"]]
        first[0]["hp"] = 1

        second = threat.get_event_boss_combatant(world, 1_100)

        # The maintained source creates fresh 0.67× clones from the shared
        # boss entity on every battle; clone damage is intentionally not part
        # of the persisted boss HP/contribution record.
        self.assertEqual(second["分身"][0]["hp"], second["分身"][0]["hp_max"])
        self.assertEqual(second["分身"][0]["hp_max"], first[0]["hp_max"])

    def test_camp_siege_receipt_uses_original_pressure_and_defense_reduction(self):
        from core import other_shore_expedition as expedition
        doc = PlayerDoc(uid="siege-parity", ext={})
        result = expedition.apply_camp_siege(
            doc, "1,-1", {"pressure": 4, "defense": 2, "defenseRequirement": 6,
                          "occupied": False}, "purge:e1:0", 90.0)
        self.assertEqual(result["raw_attack"], 4)
        self.assertEqual(result["attack"], 3)
        self.assertEqual(result["operation_id"], "purge:e1:0")

    def test_purge_event_lease_serializes_shared_defense_receipts(self):
        world = other_shore_world.create_other_shore_world("purge-event-lease")
        event = threat._event(world, 1_000)
        event["phase"] = "purge"
        event["star_id"] = "0,0"
        event["purge"] = {"route": ["0,0"], "route_index": 0,
                           "current_star": "0,0", "next_at": None,
                           "occupied": True, "defense": 0,
                           "defense_required": 2, "defenders": {},
                           "battle_receipts": {}}

        first = threat.record_purge_defense(
            world, "p1", "一号", "0,0", True, 1_100,
            battle_id="event:token-1", include_receipt=True)
        replay = threat.record_purge_defense(
            world, "p1", "一号", "0,0", True, 1_101,
            battle_id="event:token-1", include_receipt=True)

        self.assertTrue(first[2])
        self.assertFalse(replay[2])
        self.assertEqual(event["purge"]["defense"], 1)

    def test_failed_purge_battle_cannot_receive_success_reward_receipt(self):
        world = other_shore_world.create_other_shore_world("threat-purge-failed-receipt")
        event = threat._event(world, 1_000)
        event["phase"] = "purge"
        event["purge"] = {"route": ["0,0"], "route_index": 0,
                           "current_star": "0,0", "pressure": 1,
                           "defense": 0, "defense_required": 1,
                           "occupied": True, "defenders": {}}

        message, resolved, successful_receipt = threat.record_purge_defense(
            world, "p1", "道友", "0,0", False, 1_100,
            battle_id="battle-1", include_receipt=True)

        self.assertFalse(resolved)
        self.assertFalse(successful_receipt)
        self.assertEqual(event["purge"]["defense"], 0)
        self.assertFalse(threat.record_purge_defense(
            world, "p1", "道友", "0,0", False, 1_100,
            battle_id="battle-1", include_receipt=True)[2])

    def test_replayed_successful_purge_receipt_is_reported_once(self):
        world = other_shore_world.create_other_shore_world("threat-purge-success-receipt")
        event = threat._event(world, 1_000)
        event["phase"] = "purge"
        event["purge"] = {"route": ["0,0"], "route_index": 0,
                           "current_star": "0,0", "pressure": 1,
                           "defense": 0, "defense_required": 2,
                           "occupied": True, "defenders": {}}

        first = threat.record_purge_defense(
            world, "p1", "道友", "0,0", True, 1_100,
            battle_id="battle-2", include_receipt=True)
        replay = threat.record_purge_defense(
            world, "p1", "道友", "0,0", True, 1_101,
            battle_id="battle-2", include_receipt=True)

        self.assertTrue(first[2])
        self.assertFalse(replay[2])
        self.assertEqual(event["purge"]["defense"], 1)

    def test_overlord_decision_requires_authorized_player_at_event_star(self):
        world = other_shore_world.create_other_shore_world("threat-fate-position")
        event = threat._event(world, 1_000)
        event.update({"phase": "decision", "star_id": "1,-1",
                      "decision": {"authorized_player": "winner", "choice": None},
                      "overlord": {"life_source": 1_000}})
        player = PlayerDoc(uid="winner", name="归宿裁定者", exp=0, stones=0,
                           ext={"true_world": {"active": True, "q": 0, "r": 0}})

        with self.assertRaisesRegex(ValueError, "返回事件大星"):
            threat.execute_decision(world, "winner", "kill", player, 1_100, "0,0")
        self.assertEqual(event["phase"], "decision")

    def test_overlord_decision_starts_purge_only_after_returning_to_event_star(self):
        world = other_shore_world.create_other_shore_world("threat-fate-position-ok")
        event = threat._event(world, 1_000)
        event.update({"phase": "decision", "star_id": "1,-1",
                      "decision": {"authorized_player": "winner", "choice": None},
                      "overlord": {"life_source": 1_000}})
        player = PlayerDoc(uid="winner", name="归宿裁定者", exp=0, stones=0,
                           ext={"true_world": {"active": True, "q": 1, "r": -1}})

        message = threat.execute_decision(world, "winner", "kill", player, 1_100, "1,-1")

        self.assertIn("禁宝司", message)
        self.assertEqual(event["phase"], "purge")

    def test_envoy_scales_attack_defense_and_hp_with_pressure_and_escalation(self):
        class FixedRng:
            def random(self):
                return 0.5

        source = {"atk": 100, "defense": 200, "hp": 1_000, "speed": 50,
                  "bao": 0.1, "techniques": ["裂界斩"], "linggen": {"orb": 0.3}}
        base = threat.purge_envoy_variant(
            source, "甲", "e1", "p1", "0,0", 0, {}, 100.0, FixedRng())
        top = threat.purge_envoy_variant(
            source, "甲", "e1", "p1", "0,0", 99, {}, 100.0, FixedRng())
        lord = threat.purge_envoy_variant(
            source, "甲", "e1", "p1", "0,0", 0, {"era_lord": True}, 100.0, FixedRng())
        hyper = threat.purge_envoy_variant(
            source, "甲", "e1", "p1", "0,0", 0, {"hyperdimensional": True},
            100.0, FixedRng())

        self.assertEqual((1, 10), (base["pressure"], top["pressure"]))
        self.assertEqual(base["atk"], max(1, int(100 * (1.15 + 1 * 0.05))))
        self.assertGreater(top["atk"], base["atk"])
        self.assertGreater(top["defense"], base["defense"])
        self.assertGreater(top["hp"], base["hp"])
        self.assertGreater(lord["atk"], base["atk"])
        self.assertGreater(hyper["atk"], lord["atk"])
        self.assertEqual(("purge", "era_lord", "hyperdimensional"),
                         (base["escalationStage"], lord["escalationStage"],
                          hyper["escalationStage"]))
        self.assertEqual(("禁宝律令",), base["abilities"])
        self.assertIn("维度封锁", hyper["abilities"])

    def test_purge_arrival_marks_escalation_for_the_next_envoy(self):
        world = other_shore_world.create_other_shore_world("threat-escalation")
        event = threat._event(world, 1_000)
        event["phase"] = "purge"
        event["purge"] = {"route": ["0,0", "1,-1", "2,-2", "3,-3"],
                          "route_index": 0, "current_star": "0,0",
                          "next_at": 1_300, "occupied": False,
                          "pressure": 1, "defense": 0, "defense_required": 6}

        threat._advance_purge(world, 1_300 + 3 * threat.PURGE_INTERVAL)

        self.assertTrue(event["escalation"]["era_lord"])
        self.assertTrue(event["escalation"]["hyperdimensional"])
        self.assertEqual(event["purge"]["pressure"], 4)
        envoy = threat.purge_envoy_variant(
            {"atk": 100, "defense": 100, "hp": 1_000}, "甲", event["event_id"],
            "p1", "3,-3", event["purge"]["pressure"], event["escalation"],
            2_200.0, __import__("random").Random(1))
        self.assertEqual(envoy["escalationStage"], "hyperdimensional")


if __name__ == "__main__":
    unittest.main()
