import ast
import math
import unittest
from pathlib import Path

from core import forbidden_event as fe
from core import plane, xtzb
from core.player import PlayerDoc

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


def fixed(value):
    return lambda: value


def doc_with_plane(uid="10001", name="测试者", plane_name="凡间", coord=None):
    ext = {"plane": {"current": plane_name, "coords": {}}}
    if coord is not None:
        ext["plane"]["coords"][plane_name] = coord
    return PlayerDoc(uid=uid, name=name, ext=ext)


class ForbiddenEventStateTests(unittest.TestCase):
    def test_state_defaults_are_idempotent_and_history_is_capped(self):
        calamity = {}
        state = fe.state_of(calamity)
        self.assertIs(calamity["forbidden_event"], state)
        self.assertEqual(state["version"], 1)
        self.assertEqual(state["active"], {"cleansing": None, "daoSighting": None})
        self.assertEqual(state["history"], [])
        self.assertEqual(fe.state_of(calamity), state)

        for index in range(105):
            fe.append_history(state, {"type": "t", "index": index}, now=index)
        self.assertEqual(len(state["history"]), 100)
        self.assertEqual(state["history"][0]["index"], 5)
        self.assertEqual(state["history"][-1]["at"], 104)

    def test_normalize_repairs_bad_shapes(self):
        state = fe.normalize_forbidden_event_state({
            "active": {"cleansing": "bad", "daoSighting": {"id": "e"}},
            "history": [{"i": index} for index in range(150)],
            "lastTickAt": "12.5",
        })
        self.assertIsNone(state["active"]["cleansing"])
        self.assertEqual(state["active"]["daoSighting"], {"id": "e"})
        self.assertEqual(len(state["history"]), 100)
        self.assertEqual(state["lastTickAt"], 12.5)
        self.assertEqual(state["lastAutoSpawnAt"], 0.0)

    def test_expire_stale_records_history_and_clears_active(self):
        state = fe.state_of({})
        event = fe.create_dao_sighting_event(
            {"plane": "凡间", "location": "血色禁地", "coordinate": {"x": 1, "y": 2}},
            world_year=0, now=100, rng=fixed(0))
        state["active"]["daoSighting"] = event
        self.assertTrue(fe.expire_stale(state, 1000, 100))
        self.assertIsNone(state["active"]["daoSighting"])
        self.assertEqual(event["status"], "expired")
        self.assertEqual(state["history"][-1]["type"], "daoSighting-expired")
        self.assertFalse(fe.expire_stale(state, 1000, 100))


class ForbiddenEventCreationTests(unittest.TestCase):
    def test_cleansing_event_fields_and_deterministic_id(self):
        event = fe.create_forbidden_cleansing_event(
            treasure_name="混沌珠", owner_id=10001, owner_name="持宝者",
            plane_name="仙界", coordinate={"x": 10, "y": 20},
            world_year=500, now=100, rng=fixed(0),
            pursuer={"name": "道天", "title": "超维强者", "threat": 2, "law": "抹除"})
        self.assertEqual(event["id"], "cleansing-100000-0")
        self.assertEqual(event["target"]["treasureName"], "混沌珠")
        self.assertEqual(event["target"]["ownerId"], "10001")
        self.assertEqual(event["target"]["coordinate"], {"x": 10, "y": 20})
        self.assertEqual(event["pursuer"]["name"], "道天")
        self.assertEqual(event["createdAt"], 100.0)
        self.assertEqual(event["expiresAt"], 100 + fe.FORBIDDEN_CLEANSING_REAL_TTL)
        self.assertEqual(event["createdWorldYear"], 500)
        self.assertEqual(event["status"], "active")

    def test_cleansing_event_uses_default_pursuers_and_validates_target(self):
        event = fe.create_forbidden_cleansing_event(
            treasure_name="混沌珠", owner_id="1", now=1, rng=fixed(0))
        self.assertIn(event["pursuer"], [dict(item) for item in fe.PURSUERS])
        self.assertIsNone(event["target"]["coordinate"])
        with self.assertRaises(ValueError):
            fe.create_forbidden_cleansing_event(owner_id="1")
        with self.assertRaises(ValueError):
            fe.create_forbidden_cleansing_event(treasure_name="混沌珠")

    def test_dao_sighting_event_fields_and_world_expiry(self):
        event = fe.create_dao_sighting_event(
            {"plane": "仙界", "location": "古地", "coordinate": {"x": 1, "y": 2}},
            world_year=1000, now=100, rng=fixed(0),
            treasure={"name": "岁月天碑", "title": "时间大道显化"})
        self.assertEqual(event["id"], "dao-sighting-100000-0")
        self.assertEqual(event["expiresWorldYear"], 2000)
        self.assertEqual(event["treasure"]["name"], "岁月天碑")
        self.assertEqual(event["location"],
                         {"plane": "仙界", "name": "古地", "coordinate": {"x": 1, "y": 2}})
        self.assertEqual(event["seekers"], {})
        with self.assertRaises(ValueError):
            fe.create_dao_sighting_event({"plane": "仙界"})


class ForbiddenEventRemainingTests(unittest.TestCase):
    def test_cleansing_uses_real_ttl_only(self):
        event = fe.create_forbidden_cleansing_event(
            treasure_name="混沌珠", owner_id="1", now=100, rng=fixed(0))
        self.assertTrue(fe.get_event_remaining(event, 9999, 100)["active"])
        self.assertIsNone(fe.get_event_remaining(event, 9999, 100)["worldYears"])
        remaining = fe.get_event_remaining(event, 9999,
                                          100 + fe.FORBIDDEN_CLEANSING_REAL_TTL)
        self.assertFalse(remaining["active"])
        self.assertEqual(remaining["realSeconds"], 0.0)

    def test_dao_sighting_needs_both_real_and_world_window(self):
        event = fe.create_dao_sighting_event(
            {"plane": "仙界", "location": "古地", "coordinate": {"x": 1, "y": 2}},
            world_year=1000, now=100, rng=fixed(0))
        self.assertTrue(fe.get_event_remaining(event, 1500, 100)["active"])
        self.assertFalse(fe.get_event_remaining(event, 2000, 100)["active"])
        self.assertFalse(fe.get_event_remaining(
            event, 1500, 100 + fe.DAO_SIGHTING_REAL_TTL)["active"])

    def test_non_active_status_is_inactive(self):
        event = fe.create_dao_sighting_event(
            {"plane": "仙界", "location": "古地", "coordinate": {"x": 1, "y": 2}},
            world_year=0, now=100, rng=fixed(0))
        event["status"] = "claimed"
        self.assertFalse(fe.get_event_remaining(event, 0, 100)["active"])

    def test_remaining_minutes_formatting(self):
        self.assertEqual(fe.format_remaining_minutes(0), "0分钟")
        self.assertEqual(fe.format_remaining_minutes(1), "1分钟")
        self.assertEqual(fe.format_remaining_minutes(3600), "1小时0分")
        self.assertEqual(fe.format_remaining_minutes(5400), "1小时30分")


class ForbiddenEventOutcomeTests(unittest.TestCase):
    def test_outcome_threshold_boundaries(self):
        cases = [
            (0.0, "sealed"), (0.499999, "sealed"), (0.5, "fled"),
            (0.749999, "fled"), (0.75, "shattered"),
            (0.949999, "shattered"), (0.95, "vanished"),
            (0.999999, "vanished"), (5, "vanished"), (-1, "sealed"),
        ]
        for roll, expected in cases:
            with self.subTest(roll=roll):
                self.assertEqual(fe.resolve_cleansing_outcome(fixed(roll)), expected)

    def test_holder_score_formula_and_floor(self):
        self.assertEqual(fe.holder_score(10, 20, 100, 25), 62.5)
        self.assertAlmostEqual(fe.holder_score(0, 0, 0, 0), 2.222)
        self.assertAlmostEqual(fe.holder_score(-5, -5, -5, -5), 2.222)

    def test_win_chance_clamps_between_034_and_072(self):
        self.assertAlmostEqual(
            fe.cleansing_win_chance(10, 10, 10, 0, {"threat": 10 ** 9}), 0.34)
        self.assertAlmostEqual(
            fe.cleansing_win_chance(10, 10, 10, 0, {"threat": -0.5}), 0.72)
        # threat 0 在原版按 || 1.5 处理
        zero = fe.cleansing_win_chance(10, 10, 10, 0, {"threat": 0})
        default = fe.cleansing_win_chance(10, 10, 10, 0, {"threat": 1.5})
        self.assertEqual(zero, default)
        self.assertGreater(zero, 0.34)
        self.assertLess(zero, 0.72)

    def test_win_chance_matches_original_ratio(self):
        holder = fe.holder_score(100, 50, 500, 10)
        threat = holder * 1.55
        expected = min(0.72, max(0.34, holder / (holder + threat) + 0.08))
        self.assertAlmostEqual(
            fe.cleansing_win_chance(100, 50, 500, 10, {"threat": 1.55}), expected)


class DaoSightingAttemptTests(unittest.TestCase):
    def _state(self, now=100, rng=None):
        state = fe.state_of({})
        event = fe.create_dao_sighting_event(
            {"plane": "凡间", "location": "血色禁地", "coordinate": {"x": 1, "y": 2}},
            world_year=0, now=now, rng=rng or fixed(0))
        state["active"]["daoSighting"] = event
        return state, event

    def test_same_player_can_only_try_once(self):
        state, event = self._state()
        first = fe.reserve_dao_sighting_attempt(
            state, event["id"], "uid-1", "甲", rng=fixed(0.9), now=101)
        self.assertEqual(first, {"ok": True, "claimed": False})
        self.assertIn("uid-1", event["seekers"])
        self.assertIs(state["active"]["daoSighting"], event)
        second = fe.reserve_dao_sighting_attempt(
            state, event["id"], "uid-1", "甲", rng=fixed(0), now=102)
        self.assertEqual(second, {"ok": False, "reason": "already-tried"})

    def test_different_player_may_still_claim(self):
        state, event = self._state()
        fe.reserve_dao_sighting_attempt(state, event["id"], "uid-1", "甲",
                                        rng=fixed(0.9), now=101)
        result = fe.reserve_dao_sighting_attempt(
            state, event["id"], "uid-2", "乙", rng=fixed(0), now=102)
        self.assertEqual(result, {"ok": True, "claimed": True})
        self.assertIsNone(state["active"]["daoSighting"])
        self.assertEqual(event["status"], "claimed")
        self.assertEqual(event["claimant"]["uid"], "uid-2")
        self.assertEqual(state["history"][-1]["type"], "dao-sighting-claimed")

    def test_claim_boundary_is_strictly_below_half_percent(self):
        state, event = self._state()
        below = fe.reserve_dao_sighting_attempt(
            state, event["id"], "u1", "甲", rng=fixed(0.0049), now=101)
        self.assertTrue(below["claimed"])
        state2, event2 = self._state()
        above = fe.reserve_dao_sighting_attempt(
            state2, event2["id"], "u1", "甲", rng=fixed(0.005), now=101)
        self.assertFalse(above["claimed"])

    def test_expired_or_mismatched_event_is_rejected(self):
        state, event = self._state()
        result = fe.reserve_dao_sighting_attempt(state, "other-id", "u1", "甲",
                                                 rng=fixed(0), now=101)
        self.assertEqual(result, {"ok": False, "reason": "expired"})
        state["active"]["daoSighting"] = None
        result = fe.reserve_dao_sighting_attempt(state, event["id"], "u1", "甲",
                                                 rng=fixed(0), now=101)
        self.assertEqual(result, {"ok": False, "reason": "expired"})


class RealmEventLocationTests(unittest.TestCase):
    def test_fixed_location_and_coordinate_range(self):
        event = fe.create_realm_event_location(
            plane_name="遮天位面", location="busishan", rng=fixed(0))
        self.assertEqual(event, {"plane": "遮天位面", "location": "不死山",
                                 "coordinate": {"x": 295, "y": 250}})
        event = fe.create_realm_event_location(
            plane_name="遮天位面", location="qinlingqinmen", rng=fixed(0))
        self.assertEqual(event, {"plane": "遮天位面", "location": "秦岭·秦门后山",
                                 "coordinate": {"x": 600, "y": 40}})

    def test_random_location_only_lands_in_site_bounds(self):
        data = fe.load_plane_data()
        event = fe.create_realm_event_location(plane_data=data, rng=fixed(0.42))
        self.assertIsNotNone(event)
        site = fe.get_plane_location(data, event["plane"], event["location"])
        self.assertIsNotNone(site)
        self.assertEqual(site["type"], "site")
        bounds = site["bounds"]
        self.assertTrue(bounds["x1"] <= event["coordinate"]["x"] <= bounds["x2"])
        self.assertTrue(bounds["y1"] <= event["coordinate"]["y"] <= bounds["y2"])

    def test_shengxu_planes_are_excluded_by_default(self):
        data = fe.load_plane_data()
        event = fe.create_realm_event_location(plane_data=data, rng=fixed(0.999))
        self.assertNotIn(event["plane"], plane.SHENGXU_PLANES)
        self.assertEqual(event["plane"], "仙域")
        allowed = fe.create_realm_event_location(
            plane_data=data, rng=fixed(0), plane_name="阳间", allow_shengxu=True)
        self.assertEqual(allowed["plane"], "阳间")
        # 未允许圣墟时，即使是请求位面也不落
        excluded = fe.create_realm_event_location(
            plane_data=data, rng=fixed(0), plane_name="阳间")
        self.assertEqual(excluded["plane"], "凡间")

    def test_unknown_location_falls_back_to_random_site(self):
        event = fe.create_realm_event_location(
            plane_name="凡间", location="不存在的地点", rng=fixed(0.5))
        self.assertIsNotNone(event)
        self.assertEqual(event["plane"], "凡间")

    def test_empty_plane_data_returns_none(self):
        self.assertIsNone(fe.create_realm_event_location(plane_data={}, rng=fixed(0)))


class RealmEventTextAndReachTests(unittest.TestCase):
    def test_format_location_and_travel(self):
        event = {"plane": "凡间", "location": "血色禁地",
                 "coordinate": {"x": 200, "y": 30}}
        self.assertEqual(fe.format_realm_event_location(event),
                         "凡间·血色禁地（坐标 200,30）")
        self.assertEqual(fe.format_realm_event_travel(event),
                         "先穿梭至凡间，再发送 #前往200,30")

    def test_legacy_location_without_coordinate(self):
        event = {"location": "通天古星禁地"}
        self.assertEqual(fe.format_realm_event_location(event), "通天古星禁地")
        self.assertEqual(fe.format_realm_event_travel(event), "")
        self.assertEqual(fe.format_realm_event_location({}), "未知地点")

    def test_numeric_strings_are_treated_as_integers(self):
        event = {"plane": "凡间", "location": "血色禁地",
                 "coordinate": {"x": "200", "y": "30"}}
        self.assertEqual(fe.format_realm_event_location(event),
                         "凡间·血色禁地（坐标 200,30）")
        self.assertEqual(fe.format_realm_event_travel(event),
                         "先穿梭至凡间，再发送 #前往200,30")

    def test_non_integer_coordinate_is_ignored(self):
        event = {"plane": "凡间", "location": "血色禁地",
                 "coordinate": {"x": 200.5, "y": 30}}
        self.assertEqual(fe.format_realm_event_location(event), "凡间·血色禁地")
        self.assertEqual(fe.format_realm_event_travel(event), "")

    def test_reach_requires_plane_and_exact_coordinate(self):
        event = {"plane": "凡间", "coordinate": {"x": 200, "y": 30}}
        self.assertTrue(fe.realm_event_reach(doc_with_plane(coord={"x": 200, "y": 30}),
                                             event)["ok"])
        self.assertEqual(
            fe.realm_event_reach(doc_with_plane(coord={"x": 201, "y": 30}), event)["reason"],
            "coordinate")
        self.assertEqual(
            fe.realm_event_reach(doc_with_plane(plane_name="仙界"), event)["reason"], "plane")
        legacy = {"plane": "凡间"}
        self.assertTrue(fe.realm_event_reach(doc_with_plane(plane_name="凡间"), legacy)["ok"])


class CleansingSealGateTests(unittest.TestCase):
    def test_seal_blocks_all_xtzb_authorities_until_deadline(self):
        doc = PlayerDoc(uid="1", name="甲", ext={
            "xtzb": {"current": "混沌珠"},
            "equipment": {"至宝": "混沌珠"},
            "先天权柄": {"违禁品清算封禁截止": 2000,
                      "违禁品清算封禁至宝": "混沌珠"},
        })
        world = xtzb.world_of({})
        ok, message, _ = xtzb._gate(doc, "混沌珠", world, 1000, "混沌复制")
        self.assertFalse(ok)
        self.assertIn("正被道天清算封禁", message)
        self.assertIn("混沌珠", message)
        ok, message, _ = xtzb._gate(doc, "混沌珠", world, 2000, "混沌复制")
        self.assertTrue(ok, message)

    def test_no_seal_or_bad_value_does_not_block(self):
        doc = PlayerDoc(uid="1", ext={"xtzb": {"current": "混沌珠"},
                                      "equipment": {"至宝": "混沌珠"}})
        self.assertEqual(xtzb.cleansing_seal_until(doc), 0.0)
        doc.ext["先天权柄"] = {"违禁品清算封禁截止": "n/a"}
        self.assertEqual(xtzb.cleansing_seal_until(doc), 0.0)
        ok, message, _ = xtzb._gate(doc, "混沌珠", xtzb.world_of({}), 1000)
        self.assertTrue(ok, message)


class ForbiddenEventHandlerWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree = ast.parse(MAIN_PATH.read_text(encoding="utf-8"))
        cls.assignments = {}
        for node in cls.tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                    cls.assignments[target.id] = node.value.value
        cls.functions = {node.name: node for node in ast.walk(cls.tree)
                         if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        cls.calls = {}
        for name, node in cls.functions.items():
            cls.calls[name] = {
                (call.func.attr if isinstance(call.func, ast.Attribute) else
                 (call.func.id if isinstance(call.func, ast.Name) else ""))
                for call in ast.walk(node) if isinstance(call, ast.Call)
            }

    def test_command_constants_match_original_strings(self):
        expected = {
            "CMD_FORBID_CLEANSING": "#违禁品清算",
            "CMD_FORBID_FIGHT": "#迎战违禁品清算",
            "CMD_FORBID_DAO": "#大道至宝惊鸿",
            "CMD_FORBID_SEEK": "#追寻大道至宝",
            "CMD_FORBID_OPEN_CLEANSING": "#开启违禁品清算",
            "CMD_FORBID_OPEN_DAO": "#开启大道至宝惊鸿",
        }
        for name, value in expected.items():
            self.assertEqual(self.assignments.get(name), value)

    def test_six_handlers_registered_with_filter_command(self):
        mapping = {
            "handle_forbidden_cleansing_show": "CMD_FORBID_CLEANSING",
            "handle_forbidden_cleansing_fight": "CMD_FORBID_FIGHT",
            "handle_forbidden_dao_show": "CMD_FORBID_DAO",
            "handle_forbidden_dao_open": "CMD_FORBID_OPEN_DAO",
            "handle_forbidden_cleansing_open": "CMD_FORBID_OPEN_CLEANSING",
            "handle_forbidden_dao_seek": "CMD_FORBID_SEEK",
        }
        for handler, constant in mapping.items():
            self.assertIn(handler, self.functions)
            node = self.functions[handler]
            commands = []
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call):
                    continue
                func = decorator.func
                if isinstance(func, ast.Attribute) and func.attr == "command":
                    commands.append(decorator.args[0])
            self.assertTrue(any(isinstance(arg, ast.Name) and arg.id == constant
                                for arg in commands),
                            f"{handler} 缺少 {constant} 的 filter.command 注册")

    def test_handlers_use_transactions_and_persist_calamity_and_player(self):
        for handler in ("handle_forbidden_cleansing_fight", "handle_forbidden_dao_seek"):
            calls = self.calls[handler]
            self.assertIn("transaction", calls)
            self.assertIn("save_calamity", calls)
            self.assertIn("save_player", calls)
        fight = self.calls["handle_forbidden_cleansing_fight"]
        self.assertIn("set_world", fight)
        self.assertIn("add_items", fight)
        self.assertIn("save", fight)  # xt_mod.save 清空 current
        seek = self.calls["handle_forbidden_dao_seek"]
        self.assertIn("reserve_dao_sighting_attempt", seek)
        self.assertIn("realm_event_reach", seek)

    def test_admin_handlers_check_master_or_xiuxian_admin(self):
        for handler in ("handle_forbidden_cleansing_open", "handle_forbidden_dao_open"):
            self.assertIn("_adm_ok", self.calls[handler])
        self.assertIn("_event_admin", self.calls["_adm_ok"])
        self.assertIn("_event_admin", self.functions)

    def test_tick_is_wired_in_era_loop_after_dark_world_tick(self):
        self.assertIn("_forbidden_event_tick", self.calls["_era_push_loop"])
        self.assertIn("_dark_world_tick", self.calls["_era_push_loop"])
        tick = self.functions["_forbidden_event_tick"]
        source = ast.get_source_segment(MAIN_PATH.read_text(encoding="utf-8"), tick)
        self.assertIn("lastTickAt", source)
        self.assertIn("0.025", source)
        self.assertIn("0.08", source)
        self.assertIn("600", source)
        self.assertIn("save_calamity", self.calls["_forbidden_event_tick"])
        self.assertIn("create_forbidden_cleansing_event",
                      self.calls["_forbidden_event_tick"])
        self.assertIn("create_dao_sighting_event", self.calls["_forbidden_event_tick"])

    def test_help_panel_lists_forbidden_commands(self):
        text = MAIN_PATH.read_text(encoding="utf-8")
        for command in ("CMD_FORBID_CLEANSING", "CMD_FORBID_FIGHT", "CMD_FORBID_DAO",
                        "CMD_FORBID_SEEK", "CMD_FORBID_OPEN_CLEANSING",
                        "CMD_FORBID_OPEN_DAO"):
            self.assertGreaterEqual(text.count(command), 2, command)


if __name__ == "__main__":
    unittest.main()
