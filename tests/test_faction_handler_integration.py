"""SQLite-backed regression tests for the player-facing faction handlers."""

from __future__ import annotations

import ast
import asyncio
import copy
import random
import re
import secrets
import tempfile
import time
import unittest
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch

from core import activity, dispatch, extra_cultivation, faction, plane, suiyun, yuanshi
from core.command_args import command_tail, parse_name_quantity
from core.player import PlayerDoc
from infra.db import DataBase
from infra.number_format import format_large_number as _format_game_number
from infra.player_locks import PlayerLockPool
from source_analysis import main_ast


MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


@lru_cache(maxsize=1)
def _extract_handlers():
    names = {
        "_faction_state", "handle_faction_join", "handle_faction_leave",
        "handle_faction_quit_yes", "handle_faction_quit_no",
        "handle_faction_exchange", "handle_faction_promote", "handle_jian_vault",
        "_claim_faction_vault", "_faction_reward_claimed_today",
        "_credit_faction_reward", "_sy_registry",
    }
    nodes = [copy.deepcopy(node) for node in ast.walk(main_ast())
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name in names]
    assert {node.name for node in nodes} == names
    for node in nodes:
        node.decorator_list = []
        for child in ast.walk(node):
            if isinstance(child, ast.ImportFrom) and child.level:
                child.level = 0
                child.module = "core"
    module = ast.Module(
        body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
              *nodes],
        type_ignores=[],
    )
    env = {
        "_format_game_number": _format_game_number,
        "PlayerDoc": PlayerDoc,
        "activity": activity,
        "ac_mod": activity,
        "dispatch_mod": dispatch,
        "extra_cultivation": extra_cultivation,
        "faction": faction,
        "plane": plane,
        "suiyun_mod": suiyun,
        "yuanshi": yuanshi,
        "random": random,
        "re": re,
        "command_tail": command_tail,
        "parse_name_quantity": parse_name_quantity,
        "secrets": secrets,
        "time": time,
        "day_key": __import__("core.clock", fromlist=["day_key"]).day_key,
        "CMD_FACTION_JOIN": "#加入势力",
        "CMD_FACTION_LEAVE": "#退出势力",
        "CMD_FACTION_QUIT_CONFIRM": "#确认脱离势力",
        "CMD_FACTION_QUIT_CANCEL": "#取消脱离势力",
        "CMD_YC_EXCHANGE": "#瑶池兑换",
        "CMD_YG_EXCHANGE": "#摇光兑换",
        "_uk_btn": lambda *args, **kwargs: {"args": args, **kwargs},
        "_uk_row": lambda buttons, **kwargs: {"buttons": buttons, **kwargs},
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), env)
    return env


class _Event:
    def __init__(self, uid: str, message: str = ""):
        self.uid = uid
        self.message_str = message
        self.results: list[str] = []

    def get_sender_id(self) -> str:
        return self.uid

    def get_message_str(self) -> str:
        return self.message_str

    def plain_result(self, text: str) -> str:
        self.results.append(text)
        return text


@asynccontextmanager
async def _no_lock(_uid: str):
    yield


class FactionHandlerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = DataBase(Path(self.temp.name) / "faction.sqlite")
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)
        self.now = 1_800_000_000.0
        self.handlers = _extract_handlers()
        self.host = SimpleNamespace(
            db=self.db,
            whitelist_groups=[],
            content=SimpleNamespace(table=self._shop_rows),
            _BTN_MSGS={},
            _player_locks=PlayerLockPool(),
        )
        self.host._allowed = lambda _event: True
        self.host._msg_of = lambda event: event.message_str
        self.host._pl_lock = MethodType(lambda _self, uid: self.host._player_locks.hold(uid), self.host)
        self.host._faction_state = MethodType(self.handlers["_faction_state"], self.host)
        self.host._sy_registry = MethodType(self.handlers["_sy_registry"], self.host)
        self.host._faction_reward_claimed_today = MethodType(
            self.handlers["_faction_reward_claimed_today"], self.host)
        self.host._credit_faction_reward = MethodType(
            self.handlers["_credit_faction_reward"], self.host)
        for name in self.handlers:
            if name.startswith("handle_") or name == "_claim_faction_vault":
                setattr(self.host, name, MethodType(self.handlers[name], self.host))

        async def require_player(_self, event):
            raw = await self.db.get_player(event.get_sender_id())
            return (PlayerDoc(**raw), None) if raw else (None, "角色不存在。")

        self.host._require_player = MethodType(require_player, self.host)

        def kb(_self, event, text, *_rows):
            return event.plain_result(text)

        self.host._kb = MethodType(kb, self.host)

        async def smart(_self, event, text, _title):
            yield event.plain_result(text)

        self.host._smart = MethodType(smart, self.host)

    @staticmethod
    def _shop_rows(path: str):
        if path == "item/势力商店/摇光商店":
            return [{"name": "摇光灵丹", "出售价": 25, "要求": ["真传弟子"]}]
        if path == "item/势力商店/瑶池商店":
            return [{"name": "瑶池灵丹", "出售价": 25, "要求": ["真传女弟子"]}]
        return []

    async def save_player(self, doc: PlayerDoc) -> None:
        await self.db.save_player(doc.model_dump())

    async def set_membership(self, doc: PlayerDoc, name: str, position: str,
                             role: str = "门人") -> None:
        state = faction.ensure(await self.db.get_faction())
        state["factions"].setdefault(name, {
            "name": name, "icon": "", "desc": "", "focus": "",
            "requirement": 0, "level": 1, "contribution": 0, "fund": 0,
            "members": {},
        })
        members = dict(state["factions"][name]["members"])
        members[doc.uid] = {"name": doc.name or doc.uid, "position": position,
                            "role": role, "contrib": 0}
        state["factions"][name]["members"] = members
        await self.db.save_faction(state)
        await self.save_player(doc)

    async def call(self, name: str, event: _Event, *args):
        return [value async for value in getattr(self.host, name)(event, *args)]

    async def test_join_applies_place_gender_and_aptitude_gates_then_grants_once_under_race(self):
        doc = PlayerDoc(uid="joiner", name="瑶池新秀", realm_index=8,
                        ext={"plane": {"current": "遮天位面"}, "sex": "1",
                             "aptitude": "超凡资质"})
        await self.save_player(doc)
        event = _Event(doc.uid, "#加入势力 瑶池")

        with patch("core.faction.random.random", return_value=0.99):
            first, second = await asyncio.gather(
                self.call("handle_faction_join", event, "瑶池"),
                self.call("handle_faction_join", event, "瑶池"),
            )

        state = await self.db.get_faction()
        saved = PlayerDoc(**(await self.db.get_player(doc.uid)))
        self.assertEqual(faction.faction_of(state, doc.uid), "瑶池圣地")
        self.assertEqual(saved.ext["势力职位"], "记名女弟子")
        self.assertEqual(await self.db.get_inventory(doc.uid),
                         {"西皇经·轮海卷": 1, "下品源石": 100,
                          "瑶池筑基丹": 3, "百草液": 5})
        self.assertTrue(any("已在" in text for text in first + second))

        wrong_place = PlayerDoc(uid="wrong-place", name="异界修士", realm_index=8,
                                ext={"plane": {"current": "仙界"}, "sex": "1",
                                     "aptitude": "超凡资质"})
        male = PlayerDoc(uid="male", name="男修", realm_index=8,
                         ext={"plane": {"current": "遮天位面"}, "sex": "男",
                              "aptitude": "超凡资质"})
        low_talent = PlayerDoc(uid="low", name="资质不足", realm_index=8,
                               ext={"plane": {"current": "遮天位面"}, "sex": "1",
                                    "aptitude": "先天不足"})
        for invalid in (wrong_place, male, low_talent):
            await self.save_player(invalid)
            with patch("core.faction.random.random", return_value=0.99):
                replies = await self.call("handle_faction_join", _Event(invalid.uid), "瑶池")
            self.assertFalse(faction.faction_of(await self.db.get_faction(), invalid.uid))
            self.assertTrue(replies)

    async def test_leave_requires_live_confirmation_bound_to_identity_and_position(self):
        doc = PlayerDoc(uid="leaver", name="待离门人", ext={"势力": "瑶池圣地",
                                                           "势力职位": "正式女弟子"})
        await self.set_membership(doc, "瑶池圣地", "正式女弟子")
        missing = await self.call("handle_faction_quit_yes", _Event(doc.uid), "")
        self.assertTrue(missing)
        self.assertEqual(faction.faction_of(await self.db.get_faction(), doc.uid), "瑶池圣地")

        self.now = 1_800_000_000.0
        with patch("time.time", return_value=self.now):
            await self.call("handle_faction_leave", _Event(doc.uid, "#退出势力"))
        saved = PlayerDoc(**(await self.db.get_player(doc.uid)))
        confirmation = saved.ext["faction_leave_confirmation"]
        token = confirmation["token"]
        wrong_token = await self.call("handle_faction_quit_yes", _Event(doc.uid), "wrong-token")
        self.assertIn("已失效", wrong_token[0])

        switched = PlayerDoc(**(await self.db.get_player(doc.uid)))
        switched.ext["势力职位"] = "圣女"
        await self.save_player(switched)
        state = await self.db.get_faction()
        state["factions"]["瑶池圣地"]["members"][doc.uid]["position"] = "圣女"
        await self.db.save_faction(state)
        changed_identity = await self.call("handle_faction_quit_yes", _Event(doc.uid), token)
        self.assertEqual(faction.faction_of(await self.db.get_faction(), doc.uid), "瑶池圣地")
        switched.ext["势力职位"] = "正式女弟子"
        await self.save_player(switched)
        state = await self.db.get_faction()
        state["factions"]["瑶池圣地"]["members"][doc.uid]["position"] = "正式女弟子"
        await self.db.save_faction(state)

        state = await self.db.get_faction()
        state["factions"]["瑶池圣地"]["members"].pop(doc.uid)
        state["factions"]["摇光圣地"]["members"][doc.uid] = {
            "name": doc.name, "position": "记名弟子", "role": "门人", "contrib": 0,
        }
        switched.ext["势力"] = "摇光圣地"
        switched.ext["势力职位"] = "记名弟子"
        await self.db.save_faction(state)
        await self.save_player(switched)
        changed_faction = await self.call("handle_faction_quit_yes", _Event(doc.uid), token)
        self.assertEqual(faction.faction_of(await self.db.get_faction(), doc.uid), "摇光圣地")

        state = await self.db.get_faction()
        state["factions"]["摇光圣地"]["members"].pop(doc.uid)
        state["factions"]["瑶池圣地"]["members"][doc.uid] = {
            "name": doc.name, "position": "正式女弟子", "role": "门人", "contrib": 0,
        }
        switched.ext["势力"] = "瑶池圣地"
        switched.ext["势力职位"] = "正式女弟子"
        await self.db.save_faction(state)
        await self.save_player(switched)

        await self.save_player(PlayerDoc(uid="different-platform-id", name="其他玩家"))
        changed_sender = await self.call("handle_faction_quit_yes", _Event("different-platform-id"), token)
        self.assertTrue(changed_sender)
        self.assertEqual(faction.faction_of(await self.db.get_faction(), doc.uid), "瑶池圣地")

        self.now += 61
        with patch("time.time", return_value=self.now):
            expired = await self.call("handle_faction_quit_yes", _Event(doc.uid), token)
        self.assertIn("已失效", expired[0])
        self.assertEqual(faction.faction_of(await self.db.get_faction(), doc.uid), "瑶池圣地")

        self.now += 1
        with patch("time.time", return_value=self.now):
            await self.call("handle_faction_leave", _Event(doc.uid, "#退出势力"))
            saved = PlayerDoc(**(await self.db.get_player(doc.uid)))
            valid_token = saved.ext["faction_leave_confirmation"]["token"]
            confirmed = await self.call("handle_faction_quit_yes", _Event(doc.uid), valid_token)
            repeated = await self.call("handle_faction_quit_yes", _Event(doc.uid), valid_token)

        self.assertIn("已脱离", confirmed[0])
        self.assertTrue(any(marker in repeated[0] for marker in ("尚未加入", "确认已失效")))
        self.assertIsNone(faction.faction_of(await self.db.get_faction(), doc.uid))
        after = PlayerDoc(**(await self.db.get_player(doc.uid)))
        self.assertNotIn("faction_leave_confirmation", after.ext)

    async def test_leave_plain_text_confirmation_without_token_is_valid_for_same_identity(self):
        doc = PlayerDoc(uid="plain-leaver", name="文本确认", ext={"势力": "瑶池圣地",
                                                                   "势力职位": "正式女弟子"})
        await self.set_membership(doc, "瑶池圣地", "正式女弟子")
        with patch("time.time", return_value=self.now):
            await self.call("handle_faction_leave", _Event(doc.uid, "#退出势力"))
            confirmed = await self.call("handle_faction_quit_yes", _Event(doc.uid), "")

        self.assertIn("已脱离", confirmed[0])
        self.assertIsNone(faction.faction_of(await self.db.get_faction(), doc.uid))

    async def test_yaoguang_failed_exam_debits_yuanshi_fee_not_stones(self):
        doc = PlayerDoc(uid="exam", name="摇光弟子", realm_index=8, stones=777,
                        ext={"plane": {"current": "遮天位面"}, "aptitude": "超凡资质",
                             "yuanshi": {"amount": 300_000, "ledger": ["保留"]},
                             "势力": "摇光圣地", "势力职位": "记名弟子"})
        await self.set_membership(doc, "摇光圣地", "记名弟子")

        with patch("time.time", return_value=self.now), patch("random.random", return_value=0.999):
            replies = await self.call("handle_faction_promote", _Event(doc.uid, "#职位晋升"))

        saved = PlayerDoc(**(await self.db.get_player(doc.uid)))
        member = faction.member_of(await self.db.get_faction(), "摇光圣地", doc.uid)
        self.assertEqual(saved.stones, 777)
        self.assertEqual((saved.ext["yuanshi"]["amount"], saved.ext["yuanshi"]["ledger"]),
                         (270_000, ["保留"]))
        self.assertEqual(member["position"], "记名弟子")
        self.assertIn("手续费 30,000 源石", replies[0])

    async def test_exchange_debits_full_quantity_and_rejects_external_member(self):
        doc = PlayerDoc(uid="buyer", name="真传弟子", ext={
            "yuanshi": {"amount": 100, "ledger": ["untouched"]},
            "势力": "摇光圣地", "势力职位": "真传弟子",
        })
        await self.set_membership(doc, "摇光圣地", "真传弟子")
        event = _Event(doc.uid, "#摇光兑换 摇光灵丹*3")

        replies = await self.call("handle_faction_exchange", event, "摇光灵丹*3")

        saved = PlayerDoc(**(await self.db.get_player(doc.uid)))
        self.assertEqual((saved.ext["yuanshi"]["amount"], saved.ext["yuanshi"]["ledger"]),
                         (25, ["untouched"]))
        self.assertEqual(await self.db.get_inventory(doc.uid), {"摇光灵丹": 3})
        self.assertIn("×3", replies[0])

        outsider = PlayerDoc(uid="outsider", name="外门弟子", ext={
            "yuanshi": {"amount": 100}, "势力": "摇光圣地", "势力职位": "外门弟子",
        })
        await self.set_membership(outsider, "摇光圣地", "外门弟子")
        denied = await self.call("handle_faction_exchange", _Event(outsider.uid), "摇光灵丹*3")
        self.assertIn("要求职位", denied[0])
        self.assertEqual((await self.db.get_player(outsider.uid))["ext"]["yuanshi"]["amount"], 100)
        self.assertEqual(await self.db.get_inventory(outsider.uid), {})

    async def test_exchange_rolls_back_debit_when_inventory_write_fails(self):
        doc = PlayerDoc(uid="rollback-buyer", name="真传弟子", ext={
            "yuanshi": {"amount": 100, "ledger": ["keep"]},
            "势力": "摇光圣地", "势力职位": "真传弟子",
        })
        await self.set_membership(doc, "摇光圣地", "真传弟子")
        original = await self.db.get_player(doc.uid)
        with patch.object(self.db, "add_items", side_effect=RuntimeError("write failed")):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                await self.call("handle_faction_exchange",
                                _Event(doc.uid, "#摇光兑换 摇光灵丹*3"), "摇光灵丹*3")

        self.assertEqual(await self.db.get_player(doc.uid), original)
        self.assertEqual(await self.db.get_inventory(doc.uid), {})

    async def test_exchange_rechecks_membership_inside_transaction(self):
        doc = PlayerDoc(uid="changed-buyer", name="真传弟子", ext={
            "yuanshi": {"amount": 100},
            "势力": "摇光圣地", "势力职位": "真传弟子",
        })
        await self.set_membership(doc, "摇光圣地", "真传弟子")
        original = await self.db.get_player(doc.uid)
        before = await self.host._faction_state()
        after = faction.default_state()
        with patch.object(self.host, "_faction_state",
                          side_effect=[before, after]) as reads:
            replies = await self.call("handle_faction_exchange",
                                      _Event(doc.uid, "#摇光兑换 摇光灵丹*3"), "摇光灵丹*3")

        self.assertEqual(reads.call_count, 2)
        self.assertIn("非本门弟子", replies[0])
        self.assertEqual(await self.db.get_player(doc.uid), original)
        self.assertEqual(await self.db.get_inventory(doc.uid), {})

    async def test_vaults_accept_their_registered_identities_and_remnant_may_claim_palace_cache(self):
        sword = PlayerDoc(uid="sword", name="剑云海传人", ext={
            "势力": "剑云海", "势力职位": "传人", "yuanshi": {"amount": 10},
        })
        await self.set_membership(sword, "剑云海", "传人", role="传人")
        secret = await self.host._claim_faction_vault(sword.uid, "secret")
        self.assertTrue(secret[0], secret[1])
        sword_saved = PlayerDoc(**(await self.db.get_player(sword.uid)))
        self.assertEqual(sword_saved.ext["势力"], "剑云海")
        self.assertGreater(sword_saved.ext["yuanshi"]["amount"], 10)

        palace_master = PlayerDoc(uid="palace-master", name="岁云宫主", ext={
            "势力": "岁云剑宫", "势力职位": "宫主", "yuanshi": {"amount": 17},
        })
        await self.set_membership(palace_master, "岁云剑宫", "宫主", role="宫主")
        palace_claim = await self.host._claim_faction_vault(palace_master.uid, "vault")
        self.assertTrue(palace_claim[0], palace_claim[1])
        self.assertEqual(PlayerDoc(**(await self.db.get_player(palace_master.uid))).ext["势力"],
                         "岁云剑宫")

        remnant = PlayerDoc(uid="remnant", name="残念承继者", ext={
            "yuanshi": {"amount": 17},
            "suiyun": {"awake": True, "stage": 1},
        })
        await self.save_player(remnant)
        await self.db.save_calamity({"suiyun_registry": {"remnant": remnant.uid}})
        palace = await self.host._claim_faction_vault(remnant.uid, "vault")
        self.assertTrue(palace[0], palace[1])
        remnant_saved = PlayerDoc(**(await self.db.get_player(remnant.uid)))
        self.assertNotIn("势力", remnant_saved.ext)
        self.assertGreater(remnant_saved.ext["yuanshi"]["amount"], 17)
        self.assertTrue(await self.db.get_inventory(remnant.uid))


if __name__ == "__main__":
    unittest.main()
