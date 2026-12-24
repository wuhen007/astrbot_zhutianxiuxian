"""法身圣墟/界海/时间长河到期由定时轮询自动结算（shijianchangheTask.js / ShengxuExploreTask / SecretPlaceplusTask）。"""

import ast
import asyncio
import copy
import random
import time
import unittest
from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core import dungeon, fashan
from core.player import PlayerDoc
from infra.number_format import format_large_number as _format_game_number
from source_analysis import main_ast, main_source


class _FakeDB:
    def __init__(self, docs):
        self.docs = {str(doc.uid): doc.model_dump() for doc in docs}

    async def all_player_uids(self):
        return list(self.docs)

    async def get_player(self, uid):
        return dict(self.docs[str(uid)]) if str(uid) in self.docs else None

    async def qq_group_categories(self, _platform_id, _group_id):
        return ["game"]


class _At:
    def __init__(self, qq):
        self.qq = qq


class _Plain:
    def __init__(self, text):
        self.text = text


class _MessageChain:
    def __init__(self, chain):
        self.chain = chain


def _astrbot_message_modules():
    root = __import__("types").ModuleType("astrbot")
    root.__path__ = []
    api = __import__("types").ModuleType("astrbot.api")
    api.__path__ = []
    event = __import__("types").ModuleType("astrbot.api.event")
    event.MessageChain = _MessageChain
    components = __import__("types").ModuleType("astrbot.api.message_components")
    components.At = _At
    components.Plain = _Plain
    api.event = event
    api.message_components = components
    root.api = api
    return {"astrbot": root, "astrbot.api": api,
            "astrbot.api.event": event,
            "astrbot.api.message_components": components}


def _load_settle_due():
    wanted = {"_settle_due_dungeon_actions", "_settle_ordinary_addiction",
              "_settle_dark_suppression"}
    methods = [copy.deepcopy(node) for node in ast.walk(main_ast())
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name in wanted]
    for method in methods:
        for child in ast.walk(method):
            if isinstance(child, ast.ImportFrom) and child.level:
                child.level = 0
                child.module = "core"
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *methods,
    ], type_ignores=[])
    env = {"copy": copy, "Mapping": Mapping,
           "_format_game_number": _format_game_number,
           "PlayerDoc": PlayerDoc, "dungeon": dungeon, "fashan": fashan,
           "random": random, "time": time,
           "AsyncExitStack": __import__("contextlib").AsyncExitStack,
           "logger": SimpleNamespace(warning=lambda *_args, **_kwargs: None)}
    exec(compile(ast.fix_missing_locations(module), "main.py:fashan-poll", "exec"), env)
    return env["_settle_due_dungeon_actions"]


def _doc(uid, action):
    return PlayerDoc(uid=uid, ext={"fashan": {"owned": True, "state": "行动中",
                                              "hp": 1000, "hp_max": 1000,
                                              "action": action}})


def _host(docs):
    specials: list[tuple[str, dict]] = []
    legacy: list[str] = []
    pushed: list[tuple[str, str]] = []
    pushed_groups: list[tuple[str, str, str, str]] = []
    pushed_users: list[tuple[str, str, str]] = []

    @asynccontextmanager
    async def _lock(_uid):
        yield

    async def _settle_special(doc, now, rng, state, action):
        specials.append((str(doc.uid), dict(action)))
        current = fashan.state_of(doc)
        current["action"] = None
        current["state"] = "空闲"
        return True, "法身特殊行动结算完成"

    async def _settle_legacy(doc, now, rng):
        legacy.append(str(doc.uid))
        return True, "legacy", ""

    async def _settle_ordinary(_uid, _now):
        return False, ""

    async def _settle_dark(_uid, _now):
        return False

    async def _deliver_addiction_notification(_uid, *, clear=False):
        return True

    async def _deliver_addiction_round_notifications(_uid):
        return True

    async def _push(category, text):
        pushed.append((category, text))

    async def _push_group(platform_id, group_id, category, text):
        pushed_groups.append((platform_id, group_id, category, text))

    async def _push_user(platform_id, user_id, text):
        pushed_users.append((platform_id, user_id, text))

    sent_messages = []

    async def _send_message(target, message):
        sent_messages.append((target, message))

    async def _notify_group_users(platform_id, group_id, user_ids, text,
                                  category="game"):
        from astrbot.api.event import MessageChain
        from astrbot.api.message_components import At, Plain
        chain = [At(qq=str(uid)) for uid in user_ids]
        chain.append(Plain("\n" + text))
        await _send_message(
            f"{platform_id}:GroupMessage:{group_id}", MessageChain(chain=chain))
        return True

    async def _qq_group_can_push(_platform_id, _group_id):
        return True

    host = SimpleNamespace(
        db=_FakeDB(docs),
        _pl_lock=_lock,
        _settle_fashan_special=_settle_special,
        _settle_ordinary_addiction=_settle_ordinary,
        _deliver_addiction_notification=_deliver_addiction_notification,
        _deliver_addiction_round_notifications=_deliver_addiction_round_notifications,
        _settle_dark_suppression=_settle_dark,
        _settle_player_dungeon_action=_settle_legacy,
        _push_to_subscribers=_push,
        _push_to_group=_push_group,
        _push_to_user=_push_user,
        _notify_group_users=_notify_group_users,
        _qq_group_can_push=_qq_group_can_push,
        _remember_qq_group_scene=lambda *_args: None,
        context=SimpleNamespace(send_message=_send_message),
        _test_sent_messages=sent_messages,
    )
    host._settle_due_dungeon_actions = _load_settle_due().__get__(host, type(host))
    return host, specials, legacy, pushed, pushed_groups, pushed_users


class FashanSpecialPollingTests(unittest.TestCase):
    def test_due_shengxu_action_settles_without_manual_claim(self):
        now = time.time()
        action = {"kind": "圣墟", "plane": "下界八域", "dungeon": "天皇坟",
                  "count": 10, "end": now - 5}
        host, specials, legacy, pushed, _groups, _users = _host([_doc("u1", action)])

        asyncio.run(host._settle_due_dungeon_actions())

        self.assertEqual(specials, [("u1", action)])
        self.assertEqual(legacy, [])
        self.assertEqual(pushed, [("game", "法身特殊行动结算完成")])

    def test_due_jiehai_and_river_actions_are_polled(self):
        now = time.time()
        for kind in ("界海", "时间长河"):
            with self.subTest(kind=kind):
                host, specials, _legacy, _pushed, _groups, _users = _host(
                    [_doc("u1", {"kind": kind, "plane": "界海", "end": now - 1})])
                asyncio.run(host._settle_due_dungeon_actions())
                self.assertEqual(len(specials), 1)
                self.assertEqual(specials[0][1]["kind"], kind)

    def test_pending_special_action_is_left_alone(self):
        action = {"kind": "界海", "plane": "界海", "end": time.time() + 600}
        host, specials, legacy, pushed, _groups, _users = _host([_doc("u1", action)])

        asyncio.run(host._settle_due_dungeon_actions())

        self.assertEqual(specials, [])
        self.assertEqual(legacy, [])
        self.assertEqual(pushed, [])

    def test_shangcang_action_is_included_in_due_action_polling(self):
        action = {"kind": "上苍之上", "plane": "上苍之上", "end": time.time() - 1}
        host, specials, legacy, _pushed, _groups, _users = _host([_doc("u1", action)])

        source = main_source()
        poll = source[source.index("    async def _settle_due_dungeon_actions("):
                      source.index("    async def _settle_ordinary_addiction(")]
        self.assertIn('("圣墟", "界海", "时间长河", "上苍之上")', poll)
        self.assertIn("await self._settle_fashan_special(", poll)

    def test_due_special_action_routes_to_originating_group_or_private_user(self):
        now = time.time()
        group_action = {"kind": "界海", "plane": "界海", "end": now - 1,
                        "platform_id": "qq", "group_id": "group-1", "user_id": "u1"}
        host, _specials, _legacy, pushed, groups, users = _host([_doc("u1", group_action)])
        with patch.dict("sys.modules", _astrbot_message_modules()):
            asyncio.run(host._settle_due_dungeon_actions())
        self.assertEqual(groups, [])
        self.assertEqual(len(host._test_sent_messages), 1)
        target, chain = host._test_sent_messages[0]
        self.assertEqual(target, "qq:GroupMessage:group-1")
        self.assertIsInstance(chain.chain[0], _At)
        self.assertEqual(chain.chain[0].qq, "u1")
        self.assertIn("法身特殊行动结算完成", chain.chain[1].text)
        self.assertEqual(pushed, [])
        self.assertEqual(users, [])

        private_action = {"kind": "圣墟", "plane": "下界八域", "end": now - 1,
                          "platform_id": "qq", "group_id": "", "user_id": "u2"}
        host, _specials, _legacy, pushed, groups, users = _host([_doc("u2", private_action)])
        asyncio.run(host._settle_due_dungeon_actions())
        self.assertEqual(users, [("qq", "u2", "法身特殊行动结算完成")])
        self.assertEqual(groups, [])
        self.assertEqual(pushed, [])

    def test_due_legacy_special_action_without_route_keeps_legacy_fallback(self):
        action = {"kind": "时间长河", "plane": "时间长河", "end": time.time() - 1}
        host, _specials, _legacy, pushed, groups, users = _host([_doc("u1", action)])
        asyncio.run(host._settle_due_dungeon_actions())
        self.assertEqual(pushed, [("game", "法身特殊行动结算完成")])
        self.assertEqual(groups, [])
        self.assertEqual(users, [])

    def test_new_special_action_entries_persist_originating_route(self):
        source = main_source()
        fashan_run = source[source.index("    async def _fashan_run("):
                            source.index("    @filter.command(CMD_FASHAN_CREATE)")]
        self.assertIn('"platform_id": str(event.get_platform_id() or "")', fashan_run)
        self.assertIn('"group_id": str(event.get_group_id() or "")', fashan_run)
        self.assertIn('"user_id": str(event.get_sender_id() or "")', fashan_run)
        jiehai = source[source.index("    async def handle_fashan_jiehai("):
                        source.index("    @filter.command(CMD_FASHAN_JIEHAI_ADDICT)")]
        self.assertIn("route_action=True", jiehai)
        helper = source[source.index("    async def _fashan_run("):
                         source.index("    async def _innate_dungeon_mult(")]
        self.assertIn('"platform_id": str(event.get_platform_id() or "")', helper)
        self.assertIn('"group_id": str(event.get_group_id() or "")', helper)
        self.assertIn('"user_id": str(event.get_sender_id() or "")', helper)

    def test_due_special_fashan_paths_share_player_transaction_owner_draft(self):
        source = main_source()
        poll = source[source.index("    async def _settle_due_dungeon_actions("):
                      source.index("    async def _settle_ordinary_addiction(")]
        self.assertIn("async with self._pl_lock(uid):", poll)
        self.assertIn("await self._settle_fashan_special(", poll)

    def test_time_river_fashan_uses_engine_fighters_and_full_player_loadout(self):
        source = main_source()
        marker = "    async def _settle_fashan_special(self,"
        start = source.index(marker)
        end = source.index("\n    async def ", start + len(marker))
        block = source[start:end]
        block = block[block.index('        from .core.combat import run_team_battle'):]
        self.assertIn("from .core.combat.engine import Fighter as CombatFighter", block)
        self.assertIn("return CombatFighter(", block)
        self.assertIn('"atk": self.content.table("item/技能组/攻击技能")', block)
        self.assertIn('"def": self.content.table("item/技能组/防御技能")', block)
        self.assertIn('"heal": self.content.table("item/技能组/治疗技能")', block)
        self.assertIn('"boost": self.content.table("item/技能组/灵根增幅技能")', block)
        self.assertIn("river_combat_mod.attack_rows(learned)", block)


if __name__ == "__main__":
    unittest.main()
