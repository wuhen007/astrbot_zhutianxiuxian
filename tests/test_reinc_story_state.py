import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import reinc_state as rs
from core.player import PlayerDoc


class ReincarnationStateTests(unittest.TestCase):
    def _start(self, uid="reinc-state", profession="special_forces", seed=1):
        doc = PlayerDoc(uid=uid, ext={})
        ok, _ = rs.start(doc, profession, seed=seed)
        self.assertTrue(ok)
        return doc

    def _boost_attributes(self, doc, value=30):
        state = rs.state_of(doc)
        state["attributes"] = {key: value for key in state["attributes"]}
        rs.save(doc, state)

    def test_catalog_and_seven_scene_branch_are_persisted(self):
        self.assertEqual(8, len(rs.PROFESSIONS))
        self.assertEqual(20, len(rs.NPC_TEMPLATES))
        self.assertEqual(14, len(rs.MONSTERS))
        self.assertEqual(7, len(rs.SCENES))
        doc = self._start()
        scene = rs.scene_view(doc)
        self.assertEqual("awakening", scene["id"])
        self.assertEqual(3, len(scene["choices"]))
        self.assertEqual(3, len(rs.state_of(doc)["npcs"]))

        self._boost_attributes(doc)
        self.assertTrue(rs.choose(doc, 2)[0])  # loopClue
        self.assertEqual("rule_test", rs.state_of(doc)["scene_id"])
        self.assertTrue(rs.choose(doc, 1)[0])  # ghostNumber
        self.assertEqual("child_signal", rs.state_of(doc)["scene_id"])
        self.assertTrue(rs.choose(doc, 3)[0])  # requires loopClue or ghostNumber
        state = rs.state_of(doc)
        self.assertTrue(state["flags"]["childSaved"])
        self.assertTrue(state["flags"]["loopKey"])
        self.assertEqual("black_box", state["scene_id"])

    def test_empty_command_selects_a_random_source_profession(self):
        doc = PlayerDoc(uid="reinc-random-profession", ext={})

        ok, _message = rs.start(doc, "", seed=11)

        self.assertTrue(ok)
        state = rs.state_of(doc)
        self.assertIn(state["job"], {profession["name"] for profession in rs.PROFESSIONS})
        self.assertEqual(state["job"], state["profession"]["name"])

    def test_start_does_not_replace_an_active_run(self):
        doc = self._start("reinc-active-run")
        state_before = rs.state_of(doc)

        ok, _message = rs.start(doc, "")

        self.assertFalse(ok)
        self.assertEqual(state_before["scene_id"], rs.state_of(doc)["scene_id"])

    def test_encounters_and_tasks_reflect_persistent_original_state(self):
        doc = self._start("reinc-monster")
        self._boost_attributes(doc)
        rs.choose(doc, 1)
        scene = rs.scene_view(doc)
        self.assertEqual("rule_test", scene["id"])
        self.assertIsNotNone(scene["encounter"])
        self.assertEqual("active", scene["encounter"]["status"])
        self.assertEqual(6, len(rs.tasks(doc)))
        self.assertEqual("active", rs.tasks(doc)[0]["status"])

        rs.choose(doc, 1)
        state = rs.state_of(doc)
        self.assertEqual("child_signal", state["scene_id"])
        encounter = next(row for row in state["encounters"] if row["scene_id"] == "rule_test")
        self.assertIn(encounter["status"], {"defeated", "repelled"})
        self.assertIn("信任", rs.squad_text(doc))
        self.assertIn("已击败", rs.monster_text(doc))

    def test_failed_encounter_damages_player_and_party(self):
        doc = self._start("reinc-fail")
        rs.choose(doc, 1)
        state = rs.state_of(doc)
        state["attributes"] = {key: 0 for key in state["attributes"]}
        rs.save(doc, state)
        hp_before = state["hp"]
        party_hp_before = [npc["hp"] for npc in state["npcs"]]
        ok, _ = rs.choose(doc, 1)
        self.assertTrue(ok)
        state = rs.state_of(doc)
        self.assertLess(state["hp"], hp_before)
        self.assertEqual("escaped", next(row for row in state["encounters"]
                                         if row["scene_id"] == "rule_test")["status"])
        self.assertTrue(any(npc["hp"] < old for npc, old in zip(state["npcs"], party_hp_before)))

    def test_completed_run_settles_original_ending_points_into_wallet(self):
        doc = self._start("reinc-ending", seed=17)
        self._boost_attributes(doc)
        for index, choice in enumerate((2, 1, 3, 1, 1, 3, 2)):
            if index == 0:
                state = rs.state_of(doc)
                state["attributes"] = {key: 30 for key in state["attributes"]}
                rs.save(doc, state)
            ok, _ = rs.choose_and_settle(doc, choice)
            self.assertTrue(ok)
            if rs.archive_of(doc)["history"]:
                break
        state = rs.state_of(doc)
        self.assertEqual("idle", state["phase"])
        self.assertFalse(rs.state_of(doc)["active"])
        self.assertGreaterEqual(rs.state_of(doc)["points"], 3400)
        self.assertEqual("deep_truth", rs.archive_of(doc)["history"][-1]["ending_id"])

    def test_abandon_discards_run_points_but_keeps_settled_archive_and_gene_lock(self):
        doc = self._start("reinc-abandon", seed=7)
        state = rs.state_of(doc)
        state["run_points"] = 800
        state["run_start_points"] = 100
        state["points"] = 250
        state["geneLockStage"] = 1
        state["geneLockAwakened"] = True
        rs.save(doc, state)
        ok, message = rs.abandon(doc)
        self.assertTrue(ok)
        self.assertIn("未获得本局轮回点", message)
        state = rs.state_of(doc)
        self.assertFalse(state["active"])
        self.assertEqual(250, state["points"])
        self.assertEqual(100, state["run_points"])
        self.assertEqual(0, state["geneLockStage"])

    def test_npc_file_and_gene_lock_query_return_real_saved_fields(self):
        doc = self._start("reinc-dossier", seed=8)
        npc = rs.state_of(doc)["npcs"][0]
        ok, dossier = rs.npc_file(doc, npc["name"])
        self.assertTrue(ok)
        self.assertIn(npc["bottomLine"], dossier)
        self.assertIn("生命", dossier)
        self.assertIn("【基因锁】", rs.gene_lock_text(doc))
        self.assertFalse(rs.npc_file(doc, "不存在的人")[0])

    def test_completed_gene_lock_progress_survives_next_run_and_is_archived(self):
        doc = self._start("reinc-gene-lock", seed=9)
        state = rs.state_of(doc)
        state["phase"] = "ending"
        state["ending"] = {"id": "escape", "name": "幸存结局", "survived": True}
        state["settlement"] = {
            "endingId": "escape", "ending": state["ending"], "evaluation": "C",
            "points": 900, "rights": {}, "worldName": "终点站·雾海市",
        }
        state["geneLockStage"] = 1
        state["geneLockAwakened"] = True
        rs.save(doc, state)
        self.assertTrue(rs.settle(doc)[0])
        self.assertEqual(1, rs.state_of(doc)["geneLockPermanentStage"])
        self.assertIn("幸存结局", rs.archive_text(doc))
        self.assertTrue(rs.start(doc, "special_forces", seed=10)[0])
        self.assertEqual(1, rs.state_of(doc)["geneLockStage"])

    def test_legacy_gene_lock_archive_is_not_overwritten_by_empty_run_fields(self):
        doc = PlayerDoc(uid="reinc-legacy-gene", ext={
            "reincarnation_archive": {
                "geneLockStage": 2, "geneLockAwakenings": 3,
                "geneLockStability": 40, "history": [], "endings": {},
                "branchRights": {grade: 0 for grade in rs.BRANCH_GRADES},
            },
            "reinc_story": {"active": False, "geneLockPermanentStage": 0,
                            "geneLockAwakenings": 0, "geneLockStability": 0},
        })
        state = rs.state_of(doc)
        rs.save(doc, state)
        archive = rs.archive_of(doc)
        self.assertEqual(2, archive["geneLockStage"])
        self.assertEqual(3, archive["geneLockAwakenings"])
        self.assertEqual(40, archive["geneLockStability"])

    def test_legacy_branch_permissions_and_purchase_counts_are_migrated(self):
        doc = PlayerDoc(uid="reinc-legacy-economy", ext={
            "legacy_source": {"无尽轮回": {
                "points": 5000,
                "branchRights": {grade: (1 if grade == "C" else 0) for grade in rs.BRANCH_GRADES},
                "purchases": {"gene_stabilizer": 1},
            }},
        })
        state = rs.state_of(doc)
        rs.save(doc, state)
        self.assertEqual(1, rs.archive_of(doc)["branchRights"]["C"])
        self.assertEqual(1, rs.state_of(doc)["original_exchanges"]["gene_stabilizer"])
        state["points"] = 4000
        rs.save(doc, state)
        self.assertTrue(rs.exchange(doc, "gene_stabilizer")[0])
        self.assertEqual(2200, rs.state_of(doc)["points"])
        self.assertEqual(0, rs.archive_of(doc)["branchRights"]["C"])

    def test_legacy_selected_ending_is_migrated_as_settled_once(self):
        doc = PlayerDoc(uid="reinc-legacy-ending", ext={
            "legacy_source": {"无尽轮回": {
                "points": 1800, "completedWorlds": 1,
                "lastEnding": {"endingId": "escape", "name": "幸存结局", "evaluation": "C"},
                "endings": {"escape": 1},
                "history": [{"ending_id": "escape", "ending_name": "幸存结局", "points": 900}],
            }},
        })
        state = rs.state_of(doc)
        self.assertEqual(1800, state["points"])
        self.assertEqual("escape", rs.archive_of(doc)["lastEnding"]["endingId"])
        self.assertEqual("escape", rs.archive_of(doc)["history"][-1]["ending_id"])

    def test_settlement_history_keeps_only_latest_ten_archived_endings(self):
        doc = self._start("reinc-history-bound", seed=29)
        archive = rs.archive_of(doc)
        archive["history"] = [
            {"ending_id": f"old-{index}", "ending_name": f"旧结局{index}", "points": index}
            for index in range(10)
        ]
        rs.save_archive(doc, archive)
        state = rs.state_of(doc)
        state["phase"] = "ending"
        state["ending"] = {"id": "escape", "name": "幸存结局", "survived": True,
                            "grade": "C", "description": "返回。"}
        state["settlement"] = {
            "endingId": "escape", "ending": state["ending"], "evaluation": "C",
            "points": 900, "rights": {},
        }
        rs.save(doc, state)
        self.assertTrue(rs.settle(doc)[0])
        history = rs.archive_of(doc)["history"]
        self.assertEqual(10, len(history))
        self.assertEqual("escape", history[-1]["ending_id"])
    def test_original_training_and_exchange_apply_permanent_attributes(self):
        doc = PlayerDoc(uid="reinc-meta", ext={})
        state = rs.state_of(doc)
        state["points"] = 600
        rs.save(doc, state)
        self.assertTrue(rs.enhance(doc, "生命力")[0])
        self.assertEqual(0, rs.state_of(doc)["points"])
        self.assertTrue(rs.start(doc, "special_forces", seed=3)[0])
        attrs = rs.state_of(doc)["attributes"]
        profession_bonus = rs._profession(rs.state_of(doc)).get("attributes", {})
        self.assertEqual(6 + int(profession_bonus.get("体力", 0)), attrs["体力"])
        self.assertEqual(6 + int(profession_bonus.get("免疫力", 0)), attrs["免疫力"])
        self.assertEqual(6 + int(profession_bonus.get("恢复力", 0)), attrs["恢复力"])

        doc = PlayerDoc(uid="reinc-exchange", ext={})
        state = rs.state_of(doc)
        state["points"] = 9000
        state["best"] = 3399
        rs.save(doc, state)
        archive = rs.archive_of(doc)
        archive["branchRights"]["S"] = 1
        rs.save_archive(doc, archive)
        self.assertTrue(rs.exchange(doc, "causality_observer")[0])
        self.assertEqual(0, rs.archive_of(doc)["branchRights"]["S"])
        self.assertTrue(rs.start(doc, "special_forces", seed=4)[0])
        attributes = rs.state_of(doc)["attributes"]
        profession_bonus = rs._profession(rs.state_of(doc)).get("attributes", {})
        self.assertTrue(all(value == 6 + int(profession_bonus.get(name, 0))
                            for name, value in attributes.items()))

    def test_exchange_purchase_limit_is_enforced(self):
        doc = PlayerDoc(uid="reinc-limit", ext={})
        state = rs.state_of(doc)
        state["points"] = 40000
        rs.save(doc, state)
        archive = rs.archive_of(doc)
        archive["branchRights"]["C"] = 5
        rs.save_archive(doc, archive)
        for _ in range(5):
            self.assertTrue(rs.exchange(doc, "gene_stabilizer")[0])
        self.assertFalse(rs.exchange(doc, "gene_stabilizer")[0])
        self.assertEqual(50, rs.state_of(doc)["geneLockStability"])

    def test_repeat_exchange_price_increases_by_fifty_percent(self):
        doc = PlayerDoc(uid="reinc-price-growth", ext={})
        state = rs.state_of(doc)
        state["points"] = 2000
        rs.save(doc, state)
        archive = rs.archive_of(doc)
        archive["branchRights"]["C"] = 2
        rs.save_archive(doc, archive)

        self.assertTrue(rs.exchange(doc, "gene_stabilizer")[0])
        self.assertEqual(800, rs.state_of(doc)["points"])
        # The second purchase costs 1200 * 1.5 = 1800 and cannot spend the balance.
        self.assertFalse(rs.exchange(doc, "gene_stabilizer")[0])
        self.assertEqual(800, rs.state_of(doc)["points"])

    def test_grade_exchange_consumes_one_branch_right_only_after_purchase(self):
        doc = PlayerDoc(uid="reinc-branch-right", ext={})
        state = rs.state_of(doc)
        state["points"] = 3000
        rs.save(doc, state)
        archive = rs.archive_of(doc)
        archive["branchRights"]["C"] = 1
        rs.save_archive(doc, archive)

        self.assertTrue(rs.exchange(doc, "gene_stabilizer")[0])
        self.assertEqual(0, rs.archive_of(doc)["branchRights"]["C"])
        self.assertFalse(rs.exchange(doc, "gene_stabilizer")[0])
        self.assertEqual(1800, rs.state_of(doc)["points"])


if __name__ == "__main__":
    unittest.main()
