import random
import unittest

from core import endless
from core.endless import MAX_LAYERS, make_starmap

ROW_COUNTS = [2, 3, 3, 3, 3, 3, 3, 3, 2, 1]


class EndlessProgressionTests(unittest.TestCase):
    def test_each_difficulty_tier_has_150_layers_and_boss_every_ten(self):
        self.assertEqual(MAX_LAYERS, 150)
        content = {"worlds": [{"id": "w", "boss": [{"name": "Boss"}],
                               "normal": [], "elite": []}]}
        for current in range(0, 30):
            st = {"layer": current, "world": "w"}
            nodes = make_starmap(st, content, random.Random(0))
            next_layer = current + 1
            offset = (next_layer - 1) % 10
            self.assertEqual(ROW_COUNTS[offset], len(nodes),
                             f"layer {next_layer} row count")
            types = [node["type"] for node in nodes]
            if offset == 9:
                self.assertEqual(["boss"], types)
                self.assertTrue(all(n["typeId"] == "heaven_gate" for n in nodes))
            else:
                self.assertNotIn("boss", types)
                self.assertTrue(all(n["typeId"] in endless.STAR_NODE_TYPES for n in nodes))
                self.assertTrue(all(n.get("gambit") for n in nodes))

    def test_first_row_and_cycle_metadata_follow_original(self):
        content = {"worlds": [{"id": "a"}, {"id": "b"}]}
        st = {"layer": 0, "world": "a", "run_id": "u:1"}
        nodes = make_starmap(st, content, random.Random(7))
        self.assertEqual("conquest", nodes[0]["typeId"], "第一行首位固定征伐")
        self.assertEqual(2, len(nodes))
        sm = st["star_map"]
        self.assertEqual(1, sm["cycle"])
        self.assertEqual(3, sm["version"])
        self.assertIn(sm["sky"]["id"], {s["id"] for s in endless.STAR_SKIES})
        self.assertEqual(["slaughter", "cause", "boundary", "defiance"],
                         list(sm["seals"]))

        st2 = {"layer": 9, "world": "a", "run_id": "u:1"}
        boss_row = make_starmap(st2, content, random.Random(7))
        self.assertEqual(1, len(boss_row))
        self.assertEqual("heaven_gate", boss_row[0]["typeId"])
        self.assertIsNone(boss_row[0]["gambit"])

        st3 = {"layer": 10, "world": "a", "run_id": "u:1"}
        second = make_starmap(st3, content, random.Random(3))
        self.assertEqual(2, st3["star_map"]["cycle"])
        self.assertEqual(2, len(second))

    def test_selection_locks_node_and_restricts_next_row(self):
        content = {"worlds": [{"id": "w", "normal": [{"name": "mob"}]}]}
        st = {"layer": 0, "world": "w", "phase": "ready", "run_id": "r"}
        nodes = make_starmap(st, content, random.Random(1))
        ok, msg, st = endless.select_node(st, 1)
        self.assertTrue(ok, msg)
        self.assertEqual(nodes[0]["id"], st["star_selected_id"])
        selected = st["starmap"][0]
        self.assertIn("decision", selected)
        self.assertIn("calamity", selected)

        endless.complete_star_node(st, 1, True)
        st["layer"] = 1
        next_nodes = make_starmap(st, content, random.Random(1))
        reachable = set(st["star_map"]["rows"][0]["nodes"][0]["nextNodeIds"])
        self.assertEqual({n["id"] for n in next_nodes}, reachable)

    def test_encounter_multipliers_match_original(self):
        node = dict(endless.STAR_NODE_TYPES["prodigy"])
        node.update({"typeId": "prodigy", "layer": 30, "stage": "elite",
                     "kind": "danger", "id": "n1",
                     "gambit": {"id": "greed", "name": "逐利之契",
                                "enemyHpMultiplier": 1.15,
                                "enemyAttackMultiplier": 1.15,
                                "enemyDefenseMultiplier": 1.15,
                                "rewardMultiplier": 1.25},
                     "decision": {"rewardMultiplier": 1.0}})
        st = {"star_map": {"sky": {"id": "red_moon", "name": "赤月凌空",
                                   "enemyHpMultiplier": 1.0,
                                   "enemyAttackMultiplier": 1.12,
                                   "enemyDefenseMultiplier": 1.0,
                                   "rewardMultiplier": 1.15},
                           "seals": {}}}
        enc = endless.star_encounter(st, node)
        self.assertAlmostEqual(enc["enemyHpMultiplier"], 1.18 * 1.0 * 1.15)
        self.assertAlmostEqual(enc["enemyAttackMultiplier"], 1.14 * 1.12 * 1.15)
        self.assertAlmostEqual(enc["enemyDefenseMultiplier"], 1.1 * 1.0 * 1.15)
        self.assertAlmostEqual(enc["rewardMultiplier"], 1.5 * 1.15 * 1.25)
        self.assertEqual(1.0, enc["tokenMultiplier"])
        self.assertFalse(enc["skipAbilityReward"])

    def test_boss_seal_and_nameless_calamity(self):
        node = dict(endless.STAR_NODE_TYPES["heaven_gate"])
        node.update({"typeId": "heaven_gate", "layer": 10, "stage": "boss", "id": "b"})
        st = {"star_map": {"sky": {}, "seals": {"slaughter": 3, "cause": 2}},
              "run_id": "r"}
        enc = endless.star_encounter(st, node)
        self.assertAlmostEqual(enc["enemyHpMultiplier"], 1 + 0.2)
        self.assertAlmostEqual(enc["rewardMultiplier"], 1 + 0.2)

        nameless = dict(endless.STAR_NODE_TYPES["nameless"])
        nameless.update({"typeId": "nameless", "layer": 40, "stage": "elite",
                         "id": "c1-l40-n3", "kind": "danger"})
        cal = endless._calamity_for({"run_id": "r"}, nameless)
        self.assertIsNotNone(cal)
        self.assertEqual(1, cal["chance"])
        self.assertIn(cal["name"], {e["name"] for e in endless.NAMELESS_CALAMITIES})

    def test_taizun_needs_thirty_layers_and_server_first(self):
        heaven = endless.TITLE_MAP["无尽劫境天尊"]
        st = {"layer": 30, "best_total_layer": 30, "best_layers": {"1": 30}}
        self.assertFalse(endless.title_owned(st, heaven))
        self.assertFalse(endless.taizun_eligible(st, 31), "他人进度更高时不授予")
        ok, st2 = endless.grant_taizun(st, 30)
        self.assertTrue(ok)
        self.assertTrue(st2["taizun_earned"])
        self.assertTrue(endless.title_owned(st2, heaven))
        ok, _ = endless.grant_taizun(st2, 30)
        self.assertFalse(ok, "已授予不重复")
        ok, _ = endless.grant_taizun({**st, "layer": 29, "best_total_layer": 29}, 29)
        self.assertFalse(ok, "未打穿三十层不授予")
        ten_clears = {"layer": 10, "clears": list(range(1, 11)),
                      "best_layers": {str(i): 10 for i in range(1, 11)},
                      "best_total_layer": 1000}
        self.assertFalse(endless.title_owned(ten_clears, heaven), "十档通关不再直接授予")

    def test_board_max_layer_reads_all_players(self):
        players = [
            {"uid": "a", "ext": {"endless": {"best_total_layer": 45, "best_layers": {"1": 45}}}},
            {"uid": "b", "ext": {"endless": {"best_total_layer": 30, "best_layers": {"1": 30}}}},
        ]
        self.assertEqual(45, endless.board_max_layer(players))


if __name__ == "__main__":
    unittest.main()
