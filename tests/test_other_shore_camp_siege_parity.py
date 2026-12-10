import unittest

from core import other_shore_expedition as expedition
from core.player import PlayerDoc


class OtherShoreCampSiegeParityTests(unittest.TestCase):
    def make_player(self, build=30, reserve=4, stress=0):
        return PlayerDoc(uid="camp-owner", ext={"tw_expedition": {
            "runs": {}, "camps": {"1,-1": {
                "build": build,
                "defense_reserve": reserve,
                "siege_stress": stress,
            }},
            "first_clears": [], "pending_rewards": [],
        }})

    def test_route_pressure_projects_through_global_defense_reserve_and_stress(self):
        doc = self.make_player()
        siege = {"pressure": 3, "defense": 2,
                 "defenseRequirement": 6, "occupied": True}

        result = expedition.apply_camp_siege(doc, "1,-1", siege, "purge:e1:0", 100)
        camp = expedition.camp_state(doc, "1,-1")

        # ceil((3 + occupied bonus 4) * (1 - 2/6)) = 5;
        # reserve absorbs four, leaving one point of camp stress.
        self.assertEqual(result["raw_attack"], 7)
        self.assertEqual(result["attack"], 5)
        self.assertEqual(result["absorbed"], 4)
        self.assertEqual(result["stress_gained"], 1)
        self.assertEqual(camp["defense_reserve"], 0)
        self.assertEqual(camp["siege_stress"], 1)
        self.assertEqual(camp["status"], "besieged")

    def test_replayed_route_operation_returns_receipt_without_second_attack(self):
        doc = self.make_player()
        args = (doc, "1,-1", {"pressure": 4, "defense": 0,
                               "defenseRequirement": 6, "occupied": False},
                "purge:e2:1", 200)

        first = expedition.apply_camp_siege(*args)
        replay = expedition.apply_camp_siege(*args)
        camp = expedition.camp_state(doc, "1,-1")

        self.assertEqual(replay, first)
        self.assertEqual(camp["siege_stress"], 0)
        self.assertEqual(camp["defense_reserve"], 0)
        self.assertEqual(camp["siege_receipts"], ["purge:e2:1"])

    def test_unbuilt_camp_has_no_resilience_and_no_attack_stress(self):
        doc = PlayerDoc(uid="camp-owner", ext={"tw_expedition": {
            "runs": {}, "camps": {}, "first_clears": [], "pending_rewards": [],
        }})

        result = expedition.apply_camp_siege(
            doc, "1,-1", {"pressure": 4, "defense": 0,
                          "defenseRequirement": 6, "occupied": True},
            "purge:e3:0", 300)
        camp = expedition.camp_state(doc, "1,-1")

        self.assertEqual(result["attack"], 8)
        self.assertEqual(result["stress_gained"], 0)
        self.assertEqual(camp["status"], "unbuilt")
        self.assertEqual(camp["siege_receipts"], ["purge:e3:0"])

    def test_reserve_is_consumed_before_stress_and_stress_threshold_disables_camp(self):
        doc = self.make_player(build=10, reserve=6, stress=5)

        first = expedition.apply_camp_siege(
            doc, "1,-1", {"pressure": 2, "defense": 0,
                          "defenseRequirement": 6, "occupied": False},
            "purge:e4:0", 400)
        camp = expedition.camp_state(doc, "1,-1")

        self.assertEqual(first["absorbed"], 2)
        self.assertEqual(first["stress_gained"], 0)
        self.assertEqual(camp["defense_reserve"], 4)
        self.assertEqual(camp["siege_stress"], 5)

        second = expedition.apply_camp_siege(
            doc, "1,-1", {"pressure": 4, "defense": 0,
                          "defenseRequirement": 6, "occupied": False},
            "purge:e4:1", 500)
        camp = expedition.camp_state(doc, "1,-1")

        self.assertEqual(second["absorbed"], 4)
        self.assertEqual(second["stress_gained"], 0)
        self.assertEqual(camp["siege_stress"], 5)
        self.assertEqual(camp["status"], "besieged")

        final = expedition.apply_camp_siege(
            doc, "1,-1", {"pressure": 5, "defense": 0,
                          "defenseRequirement": 6, "occupied": False},
            "purge:e4:2", 600)
        camp = expedition.camp_state(doc, "1,-1")
        self.assertEqual(final["stress_gained"], 5)
        self.assertEqual(camp["siege_stress"], 10)
        self.assertEqual(camp["status"], "disabled")

    def test_reinforcement_repairs_stress_before_refilling_reserve_idempotently(self):
        doc = self.make_player(build=10, reserve=0, stress=6)

        ok, result = expedition.reinforce_camp(doc, "1,-1", 5, "repair-1", 600)
        replay_ok, replay = expedition.reinforce_camp(doc, "1,-1", 5, "repair-1", 601)
        camp = expedition.camp_state(doc, "1,-1")

        self.assertTrue(ok)
        self.assertTrue(replay_ok)
        self.assertEqual(replay, result)
        self.assertEqual(result["repaired"], 5)
        self.assertEqual(result["reserve_added"], 0)
        self.assertEqual(camp["siege_stress"], 1)
        self.assertEqual(camp["status"], "active")

    def test_original_camp_action_reinforces_before_build_and_tracks_contribution_cap(self):
        doc = PlayerDoc(uid="camp-owner", ext={"tw_expedition": {
            "runs": {"1,-1": {"status": "active", "camp_build": 10}},
            "camps": {"1,-1": {"build": 10, "defense_reserve": 0,
                                "siege_stress": 2}},
            "first_clears": [], "pending_rewards": [],
        }})

        ok, message, reinforced = expedition.camp_action(doc, "1,-1", "camp-owner", "a1", 700)
        self.assertTrue(ok)
        self.assertEqual(reinforced["action"], "reinforce")
        self.assertEqual(reinforced["repaired"], 2)
        self.assertEqual(reinforced["reserve_added"], 3)

        ok, message, built = expedition.camp_action(doc, "1,-1", "camp-owner", "a2", 701)
        self.assertTrue(ok)
        self.assertEqual(built["action"], "build")
        self.assertEqual(built["granted"], 10)
        self.assertEqual(built["build"], 20)
        self.assertFalse(expedition.camp_action(doc, "1,-1", "camp-owner", "a3", 702)[0])

    def test_replayed_camp_action_does_not_build_or_reinforce_twice(self):
        doc = PlayerDoc(uid="camp-owner", ext={"tw_expedition": {
            "runs": {}, "camps": {}, "first_clears": [], "pending_rewards": [],
        }})
        first = expedition.camp_action(doc, "1,-1", "camp-owner", "build-1", 800)
        replay = expedition.camp_action(doc, "1,-1", "camp-owner", "build-1", 801)

        self.assertEqual(replay, first)
        self.assertEqual(expedition.camp_state(doc, "1,-1")["build"], 10)

    def test_camp_can_be_built_on_an_explored_star_without_active_run(self):
        doc = PlayerDoc(uid="camp-owner", ext={
            "true_world": {
                "active": True, "q": 1, "r": -1,
                "sectors": {"1,-1": {"explored": True}},
            },
        })

        ok, message = expedition.build_camp(doc, None)

        self.assertTrue(ok)
        self.assertIn("共建", message)
        self.assertEqual(expedition.camp_state(doc, "1,-1")["build"], 10)

    def test_camp_build_requires_player_to_have_explored_current_campaign_star(self):
        doc = PlayerDoc(uid="camp-owner", ext={
            "true_world": {
                "active": True, "q": 1, "r": -1,
                "sectors": {"1,-1": {"explored": False}},
            },
        })

        ok, message = expedition.build_camp(doc, None)

        self.assertFalse(ok)
        self.assertIn("探明", message)

    def test_camp_can_be_built_on_an_explored_non_campaign_star(self):
        doc = PlayerDoc(uid="camp-owner", ext={
            "true_world": {
                "active": True, "q": 2, "r": -2,
                "sectors": {"2,-2": {"explored": True}},
            },
        })

        ok, message = expedition.build_camp(doc, None)

        self.assertTrue(ok)
        self.assertIn("共建", message)
        self.assertEqual(expedition.camp_state(doc, "2,-2")["build"], 10)

    def test_disabled_camp_blocks_normal_deposit_and_evacuation_but_allows_forced_exit(self):
        doc = PlayerDoc(uid="camp-owner", ext={"tw_expedition": {
            "runs": {"1,-1": {"status": "active", "stage_index": 0,
                               "carried": [{"name": "真界源晶", "mid": "source", "qty": 10}],
                               "stored": [], "camp_build": 10}},
            "camps": {"1,-1": {"build": 10, "defense_reserve": 0,
                                "siege_stress": 6}},
            "first_clears": [], "pending_rewards": [],
        }})

        self.assertFalse(expedition.deposit(doc)[0])
        self.assertFalse(expedition.evacuate(doc, forced=False)[0])
        self.assertTrue(expedition.evacuate(doc, forced=True)[0])

    def test_expedition_panel_reports_camp_siege_state_without_active_run(self):
        doc = PlayerDoc(uid="camp-owner", ext={"tw_expedition": {
            "runs": {}, "camps": {"1,-1": {"build": 10,
                                               "defense_reserve": 0,
                                               "siege_stress": 6}},
            "first_clears": [], "pending_rewards": [],
        }})

        text = expedition.panel(doc)

        self.assertIn("前线营地 1,-1", text)
        self.assertIn("disabled", text)
        self.assertIn("压力 6/6", text)

    def test_panel_reads_shared_world_camp_for_active_personal_run(self):
        doc = PlayerDoc(uid="panel-owner", ext={"tw_expedition": {
            "runs": {"1,-1": {"status": "active", "stage_index": 0,
                               "camp_build": 0, "carried": [], "stored": []}},
            "camps": {}, "first_clears": [], "pending_rewards": [],
        }})
        world = {"expedition": {"camps": {"1,-1": {
            "build": 30, "defense_reserve": 0, "siege_stress": 12,
        }}}}

        text = expedition.panel(doc, world)

        self.assertIn("前线营地：L2", text)
        self.assertIn("压力 12/12", text)
        self.assertIn("disabled", text)
        self.assertEqual(doc.ext["tw_expedition"]["runs"]["1,-1"]["camp_build"], 0)

    def test_camp_construction_does_not_reset_depleted_defense_reserve(self):
        doc = self.make_player(build=10, reserve=0, stress=0)
        doc.ext["tw_expedition"]["camps"]["1,-1"]["contributors"] = {"other": 10}

        ok, _message, result = expedition.camp_action(
            doc, "1,-1", "new-player", "build-level-two", 900)
        camp = expedition.camp_state(doc, "1,-1")

        self.assertTrue(ok)
        self.assertEqual(result["level"], 1)
        self.assertEqual(camp["defense_reserve"], 0)

    def test_legacy_camp_migration_keeps_best_snapshot_per_star_without_merging_runs(self):
        first = PlayerDoc(uid="camp-a", ext={"tw_expedition": {
            "runs": {"1,-1": {"status": "active", "stage_index": 2,
                               "carried": [{"name": "甲", "qty": 1}], "stored": []}},
            "camps": {"1,-1": {"build": 30, "defense_reserve": 4},
                      "4,-4": {"build": 10, "defense_reserve": 2}},
            "first_clears": [], "pending_rewards": [],
        }})
        second = PlayerDoc(uid="camp-b", ext={"tw_expedition": {
            "runs": {"4,-4": {"status": "waiting_boss", "stage_index": 4,
                               "carried": [{"name": "乙", "qty": 2}], "stored": []}},
            "camps": {"1,-1": {"build": 10, "defense_reserve": 6},
                      "4,-4": {"build": 30, "defense_reserve": 8}},
            "first_clears": [], "pending_rewards": [],
        }})
        world = {"stars": [{"id": "1,-1"}, {"id": "4,-4"}], "expedition": {}}

        expedition.migrate_legacy_camps(world, [first.model_dump(), second.model_dump()])

        camps = world["expedition"]["camps"]
        self.assertEqual(camps["1,-1"]["build"], 30)
        self.assertEqual(camps["4,-4"]["build"], 30)
        self.assertEqual(first.ext["tw_expedition"]["runs"]["1,-1"]["stage_index"], 2)
        self.assertEqual(second.ext["tw_expedition"]["runs"]["4,-4"]["stage_index"], 4)

    def test_shared_world_camp_actions_and_siege_receipts_are_global(self):
        world = {"expedition": {}}
        first = PlayerDoc(uid="camp-a")
        second = PlayerDoc(uid="camp-b")

        built = expedition.camp_action(world, "1,-1", first.uid, "build-a", 1_000)
        reinforced = expedition.reinforce_camp(world, "1,-1", 5, "reinforce-b", 1_001)
        siege = expedition.apply_camp_siege(
            world, "1,-1", {"pressure": 4, "defense": 0,
                            "defenseRequirement": 6, "occupied": False},
            "purge:e5:route:1,-1", 1_002)
        replay = expedition.apply_camp_siege(
            world, "1,-1", {"pressure": 4, "defense": 0,
                            "defenseRequirement": 6, "occupied": False},
            "purge:e5:route:1,-1", 1_003)

        self.assertTrue(built[0])
        self.assertTrue(reinforced[0])
        self.assertEqual(replay, siege)
        self.assertEqual(expedition.shared_camp_state(world, "1,-1"),
                         expedition.shared_camp_state(world, "1,-1"))
        self.assertNotIn("tw_expedition", first.ext)
        self.assertNotIn("tw_expedition", second.ext)

    def test_legacy_migration_preserves_each_star_and_leaves_player_runs_local(self):
        first = PlayerDoc(uid="legacy-a", ext={"tw_expedition": {
            "runs": {"1,-1": {"status": "active", "stage_index": 1,
                               "carried": [{"name": "甲", "qty": 2}]}},
            "camps": {"1,-1": {"build": 30, "defense_reserve": 4},
                      "4,-4": {"build": 10, "defense_reserve": 1}},
            "camp_action_receipts": {}, "first_clears": [], "pending_rewards": [],
        }})
        second = PlayerDoc(uid="legacy-b", ext={"tw_expedition": {
            "runs": {"4,-4": {"status": "waiting_boss", "stage_index": 4,
                               "carried": [{"name": "乙", "qty": 3}]}},
            "camps": {"1,-1": {"build": 10, "defense_reserve": 6},
                      "4,-4": {"build": 30, "defense_reserve": 8}},
            "camp_action_receipts": {}, "first_clears": [], "pending_rewards": [],
        }})
        world = {"expedition": {}}

        changed = expedition.migrate_legacy_camps(
            world, [first.model_dump(), second.model_dump()])

        camps = world["expedition"]["camps"]
        self.assertEqual(camps["1,-1"]["build"], 30)
        self.assertEqual(camps["4,-4"]["build"], 30)
        self.assertEqual([row["uid"] for row in changed], ["legacy-a", "legacy-b"])
        first_row = changed[0]["ext"][expedition.EXT_KEY]
        second_row = changed[1]["ext"][expedition.EXT_KEY]
        self.assertEqual(first_row["runs"]["1,-1"]["stage_index"], 1)
        self.assertEqual(second_row["runs"]["4,-4"]["carried"][0]["qty"], 3)
        self.assertNotIn("camps", first_row)
        self.assertNotIn("camps", second_row)

    def test_shared_run_projection_is_idempotent_and_excludes_bag(self):
        doc = PlayerDoc(uid="run-owner", name="遠征者", ext={"tw_expedition": {
            "runs": {"1,-1": {"run_id": "r1", "status": "active", "stage_index": 2,
                               "started_at": 100, "carried": [{"name": "源晶", "qty": 7}],
                               "stored": []}},
            "first_clears": [], "pending_rewards": [],
        }})
        world = {"states": {"1,-1": {"phase": "anchored"}}, "expedition": {}}

        first = expedition.sync_shared_run(world, doc, 200)
        receipts = len(world["expedition"]["receipts"])
        replay = expedition.sync_shared_run(world, doc, 201)

        self.assertEqual(first, replay)
        self.assertEqual(len(world["expedition"]["receipts"]), receipts)
        self.assertEqual(expedition.shared_run_of(world, doc.uid)["status"], "active")
        self.assertNotIn("carried", expedition.shared_run_of(world, doc.uid))
        self.assertEqual(doc.ext["tw_expedition"]["runs"]["1,-1"]["carried"][0]["qty"], 7)

    def test_shared_run_status_changes_cover_boss_settlement_and_claim(self):
        doc = PlayerDoc(uid="run-owner", ext={"tw_expedition": {
            "runs": {"1,-1": {"run_id": "r2", "status": "waiting_boss", "stage_index": 4,
                               "started_at": 100, "carried": [{"name": "源晶", "qty": 2}],
                               "stored": []}},
            "first_clears": [], "pending_rewards": [],
        }})
        world = {"states": {"1,-1": {"phase": "anchored"}}, "expedition": {}}

        expedition.sync_shared_run(world, doc, 200)
        self.assertEqual(expedition.shared_run_of(world, doc.uid)["status"], "waiting_boss")
        doc.ext["tw_expedition"]["runs"]["1,-1"]["status"] = "evac_ready"
        doc.ext["tw_expedition"]["pending_rewards"] = [{"star": "1,-1", "materials": {}}]
        expedition.sync_shared_run(world, doc, 300)
        self.assertTrue(expedition.shared_run_of(world, doc.uid)["pending_settlement"])
        self.assertFalse(expedition.can_leave_shared_world(world, doc)[0])
        doc.ext["tw_expedition"]["runs"]["1,-1"]["status"] = "evacuated"
        expedition.sync_shared_run(world, doc, 400)
        self.assertEqual(expedition.shared_run_of(world, doc.uid)["status"], "evacuated")


if __name__ == "__main__":
    unittest.main()
