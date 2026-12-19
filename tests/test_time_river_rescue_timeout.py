import asyncio
import ast
import copy
import random
import sys
import time
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import river_team
from core import worldline as wl_mod
from core.player import PlayerDoc
from infra.number_format import format_large_number as _format_game_number
from source_analysis import main_ast, main_source

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


def load_advance():
    tree = main_ast()
    wanted = {"_advance_time_river", "_time_river_award_text"}
    nodes = [copy.deepcopy(node) for node in ast.walk(tree)
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name in wanted]
    for node in nodes:
        node.decorator_list = []
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")],
                       level=0),
        *nodes,
    ], type_ignores=[])
    namespace = {"river_team": river_team, "wl_mod": wl_mod,
                 "AsyncExitStack": AsyncExitStack,
                 "PlayerDoc": PlayerDoc, "time": time, "random": random,
                 "Mapping": __import__("collections.abc", fromlist=["Mapping"]).Mapping,
                 "_format_game_number": _format_game_number}
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    _Host._time_river_award_text = staticmethod(namespace["_time_river_award_text"])
    return namespace["_advance_time_river"]


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _DB:
    def __init__(self, players):
        self.players = players
        self.calamity_lock = asyncio.Lock()
        self.saved_players = []
        self.saved_calamity = []

    async def get_player(self, uid):
        return self.players.get(str(uid))

    def transaction(self):
        return _Tx()

    async def save_player(self, player):
        self.saved_players.append(player)

    async def save_calamity(self, state):
        self.saved_calamity.append(state)


class _Host:
    def __init__(self, state, players):
        self.world = state
        self.db = _DB(players)
        self.pushes = []
        self.item_index = {}

    def _pl_lock(self, _uid):
        return _Tx()

    async def _river_world(self):
        return self.world

    async def _push_to_group(self, platform_id, group_id, kind, text):
        self.pushes.append((platform_id, group_id, kind, text))

    async def _notify_group_users(self, platform_id, group_id, _user_ids,
                                  text, *, category="game"):
        self.pushes.append((platform_id, group_id, category, text))


class TimeRiverRescueTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_rescue_frees_members_and_notifies_the_team_group(self):
        state = {"time_river": {
            "teams": {"t1": {"status": "rescue", "rescue_end": 1,
                             "members": ["u1", "u2"],
                             "group_id": "g1", "platform_id": "qq"}},
            "player_team": {"u1": "t1", "u2": "t1"},
        }}
        players = {
            "u1": PlayerDoc(uid="u1", name="一", state="时间长河中",
                            ext={"time_river_action": {"team_id": "t1"}}).model_dump(),
            "u2": PlayerDoc(uid="u2", name="二", state="时间长河中",
                            ext={"time_river_action": {"team_id": "t1"}}).model_dump(),
        }
        host = _Host(state, players)

        await load_advance()(host)

        self.assertEqual(len(host.db.saved_players), 2)
        for saved in host.db.saved_players:
            self.assertEqual(saved["state"], "黑暗镇压中")
            self.assertNotIn("time_river_action", saved["ext"])
            self.assertFalse(saved["ext"]["time_river_dark_suppression"]["applied"])
            suppression = saved["ext"]["time_river_dark_suppression"]
            self.assertEqual(suppression["ends_at"] - suppression["started_at"], 3600)
        self.assertEqual(len(host.pushes), 1)
        platform_id, group_id, kind, message = host.pushes[0]
        self.assertEqual(("qq", "g1", "game"), (platform_id, group_id, kind))
        self.assertIn("待援时限已过", message)
        team = state["time_river"]["teams"]["t1"]
        self.assertEqual(team["status"], "recruiting")
        self.assertNotIn("rescue_end", team)
        self.assertTrue(host.db.saved_calamity)

    async def test_timeout_applies_original_past_artifact_collapse_in_player_transaction_draft(self):
        state = {"time_river": {
            "teams": {"t1": {"status": "rescue", "rescue_end": 1,
                             "members": ["u1"]}},
            "player_team": {"u1": "t1"},
        }}
        player = PlayerDoc(uid="u1", name="一", state="时间长河中", ext={
            "time_river_action": {"team_id": "t1"},
            "equipment": {"至宝": "先天宝物"},
            "xtzb": {"current": "先天宝物"},
        })
        host = _Host(state, {"u1": player.model_dump()})
        host.item_index = {"先天宝物": {"name": "先天宝物", "class": "装备"}}

        with patch("random.random", side_effect=(0.1, 0.0)):
            await load_advance()(host)

        saved = host.db.saved_players[0]
        self.assertNotIn("至宝", saved["ext"]["equipment"])
        self.assertEqual(saved["ext"]["xtzb"]["current"], "")
        collapse = saved["ext"]["time_river_dark_suppression"]["worldline_collapse"]
        self.assertEqual((collapse["destroyed"], collapse["slot"], collapse["name"]),
                         (True, "至宝", "先天宝物"))

    async def test_timeout_records_worldline_wound_once_per_member_draft(self):
        state = {"time_river": {
            "teams": {"t1": {"status": "rescue", "rescue_end": 1,
                             "members": ["u1"]}},
            "player_team": {"u1": "t1"},
        }}
        player = PlayerDoc(uid="u1", name="一", state="时间长河中",
                           ext={"time_river_action": {"team_id": "t1"}})
        host = _Host(state, {"u1": player.model_dump()})

        await load_advance()(host)

        saved = host.db.saved_players[0]
        self.assertEqual(saved["ext"]["ancient_wound"], 1)
        self.assertEqual(len(saved["ext"]["worldline"]["destroyed_lines"]), 1)

    async def test_sacrifice_drops_only_the_source_selected_extra_route_draft(self):
        donor = PlayerDoc(uid="donor", name="献祭者", realm_index=12,
                          physique_index=9,
                          ext={"linggen": {"name": "木"},
                               "xiangu": {"extremes": [2], "shenhuo": {
                                   "极境达成": True, "极境名称": "神火极境·真我"},
                                   "xianqi": 80, "xianqi_detail": ["一道仙气"]}})
        target = PlayerDoc(uid="target", name="战败者", ext={"linggen": {"name": "木"}})
        from core import extra_cultivation
        extra_cultivation.set_level(donor, "mijing", 1)
        extra_cultivation.set_level(donor, "xiangu", 17)
        extra_cultivation.set_level(donor, "huafen", 1)
        team = {"status": "rescue", "rescue_end": 200,
                "members": ["target"], "retry_stage": "initial"}

        info, _message = river_team.accept_sacrifice(team, donor, target, now=100)

        self.assertEqual(info["path"], "xiangu")
        self.assertEqual(extra_cultivation.level_of(donor, "xiangu"), 16)
        self.assertEqual((donor.realm_index, donor.physique_index), (0, 0))
        self.assertEqual(donor.ext["xiangu"]["extremes"], [2])
        self.assertEqual(donor.ext["xiangu"]["shenhuo"], {
            "极境达成": True, "极境名称": "神火极境·真我"})
        self.assertEqual(donor.ext["xiangu"]["xianqi"], 80)
        self.assertEqual(donor.ext["xiangu"]["xianqi_detail"], ["一道仙气"])

    async def test_river_tick_uses_sorted_player_then_calamity_lock_order_draft(self):
        source = main_source()
        tree = main_ast()
        method = next(node for node in ast.walk(tree)
                      if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "_advance_time_river")
        block = "\n".join(source.splitlines()[method.lineno - 1:method.end_lineno])
        self.assertIn("member_ids = sorted", block)
        self.assertIn("await stack.enter_async_context(self._pl_lock(uid))", block)
        self.assertLess(block.index("await stack.enter_async_context(self._pl_lock(uid))"),
                        block.index("async with self.db.calamity_lock:"))

    async def test_river_party_lock_callers_have_no_reverse_nesting_draft(self):
        source = main_source()
        tree = main_ast()
        method = next(node for node in ast.walk(tree)
                      if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "_advance_time_river")
        calamity_blocks = [node for node in ast.walk(method)
                           if isinstance(node, ast.AsyncWith)
                           and any("self.db.calamity_lock" in ast.unparse(item.context_expr)
                                   for item in node.items)]
        for lock_block in calamity_blocks:
            self.assertFalse(any(isinstance(node, ast.Call)
                                and "self._pl_lock" in ast.unparse(node.func)
                                for node in ast.walk(lock_block)))
        start_node = next(node for node in ast.walk(tree)
                          if isinstance(node, ast.AsyncFunctionDef)
                          and node.name == "handle_river_team_start")
        start = "\n".join(source.splitlines()[start_node.lineno - 1:start_node.end_lineno])
        self.assertLess(start.index("self._pl_lock(uid)"),
                        start.index("async with self.db.calamity_lock:"))
        sacrifice_node = next(node for node in ast.walk(tree)
                              if isinstance(node, ast.AsyncFunctionDef)
                              and node.name == "handle_river_sacrifice")
        sacrifice = "\n".join(source.splitlines()[sacrifice_node.lineno - 1:sacrifice_node.end_lineno])
        self.assertLess(sacrifice.index("self._pl_lock(uid)"),
                        sacrifice.index("async with self.db.calamity_lock:"))

    async def test_team_join_regex_alias_does_not_reacquire_calamity_lock_draft(self):
        source = main_source()
        tree = main_ast()
        alias = next(node for node in ast.walk(tree)
                     if isinstance(node, ast.AsyncFunctionDef)
                     and node.name == "handle_river_team_join_regex")
        decorators = [ast.unparse(item) for item in alias.decorator_list]
        self.assertTrue(any(item.startswith("filter.regex") for item in decorators))
        self.assertFalse(any("_serialized_calamity_command" in item for item in decorators))
        body = "\n".join(source.splitlines()[alias.lineno - 1:alias.end_lineno])
        self.assertIn("self.handle_river_team_join(event)", body)


if __name__ == "__main__":
    unittest.main()
