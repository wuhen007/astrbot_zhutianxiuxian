import ast
import copy
import random
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core import faction, sect_deep as sec_mod, suiyun as suiyun_mod, yuanshi
from core.clock import day_key
from core.player import PlayerDoc
from infra.db import DataBase
from infra.number_format import format_large_number as _format_game_number
from source_analysis import main_ast


def load_handlers():
    names = {
        "_sec_open", "handle_sec_vein", "_faction_state", "_sy_registry",
        "handle_jian_vault", "_claim_faction_vault", "_faction_reward_claimed_today",
        "_credit_faction_reward", "handle_faction_salary_named", "handle_faction_salary",
        "_claim_original_faction_salary",
    }
    path = Path(__file__).resolve().parents[1] / "main.py"
    tree = main_ast()
    nodes = [copy.deepcopy(node) for node in ast.walk(tree)
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    for node in nodes:
        node.decorator_list = []
    env = dict(globals(), AstrMessageEvent=object, time=SimpleNamespace(time=lambda: 1_800_000_000.0))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), env)
    return type("TestPlugin", (), {name: env[name] for name in names})()


class SectDailyClaimWiringTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.handlers = type(load_handlers())

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = DataBase(Path(tmp.name) / "claims.sqlite")
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)
        self.host = self.handlers()
        self.host.db = self.db
        self.host._allowed = lambda event: True
        self.host._msg_of = lambda event: event.message_str
        self.host._sec_rows = lambda: [{"name": "昆仑山", "level": 5}]
        self.lookups = 0

        async def require_player(event):
            self.lookups += 1
            return PlayerDoc(**await self.db.get_player(event.get_sender_id())), None

        async def smart(event, msg, _title):
            yield event.plain_result(msg)

        self.host._require_player = require_player
        self.host._smart = smart

    async def run_handler(self, method, message):
        event = SimpleNamespace(message_str=message, get_sender_id=lambda: "u", plain_result=str)
        return [text async for text in getattr(self.host, method)(event)]

    async def join(self, name, position):
        await self.db.save_faction({"factions": {name: {"members": {"u": {"position": position}}}}})
        doc = PlayerDoc(**await self.db.get_player("u"))
        doc.ext["势力"], doc.ext["势力职位"] = name, position
        await self.db.save_player(doc.model_dump())

    async def test_named_salary_reads_player_once_and_blocks_general_and_vault(self):
        await self.db.save_player(PlayerDoc(uid="u", ext={"yuanshi": {"amount": 30, "ledger": ["keep"]}}).model_dump())
        await self.join("摇光圣地", "外门弟子")
        self.assertIn("500,000", (await self.run_handler("handle_faction_salary_named", "#领取摇光俸禄"))[0])
        self.assertEqual(self.lookups, 1)
        self.assertIn("已领取", (await self.run_handler("handle_faction_salary", "#势力俸禄"))[0])
        await self.join("剑云海", "弟子")
        self.assertIn("已领取", (await self.run_handler("handle_jian_vault", "#开启剑云海秘库"))[0])
        saved = (await self.db.get_player("u"))["ext"]["yuanshi"]
        self.assertEqual((saved["amount"], saved["ledger"]), (500030, ["keep"]))
        self.assertEqual(await self.db.get_inventory("u"), {})

    async def test_suiyun_vault_validates_position_and_rolls_back_failed_award(self):
        original = PlayerDoc(uid="u", ext={"yuanshi": 33}).model_dump()
        await self.db.save_player(original)
        await self.join("岁云剑宫", "弟子")
        with patch.object(faction, "jian_vault_claim", return_value=(False, "奖励异常", {}, 0)):
            self.assertIn("仅宫主", (await self.run_handler("handle_jian_vault", "#开启剑宫宝库"))[0])
            await self.join("岁云剑宫", "宫主")
            self.assertEqual(await self.run_handler("handle_jian_vault", "#开启剑宫宝库"), ["奖励异常"])
        original = await self.db.get_player("u")
        with patch.object(self.db, "add_items", side_effect=RuntimeError("write failed")):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                await self.run_handler("handle_jian_vault", "#开启剑宫宝库")
        self.assertEqual((await self.db.get_player("u"))["ext"], original["ext"])
        self.assertEqual(await self.db.get_inventory("u"), {})
        self.assertIn("开启", (await self.run_handler("handle_jian_vault", "#开启剑宫宝库"))[0])
        self.assertEqual((await self.db.get_player("u"))["ext"]["yuanshi"]["amount"],
                         33 + faction.JIAN_VAULTS["vault"][1])

    async def test_vein_claim_rolls_back_fund_and_player_together(self):
        await self.db.create_sect("青云宗", "u", 1.0)
        await self.db.save_calamity({"sect_deep": {"青云宗": {"place": "昆仑山"}}})
        original = PlayerDoc(uid="u", stones=7, ext={"sect": "青云宗"}).model_dump()
        await self.db.save_player(original)
        fund = (await self.db.get_sect("青云宗"))["fund"]
        with patch.object(self.db, "save_player", side_effect=RuntimeError("write failed")):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                await self.run_handler("handle_sec_vein", "#开采灵脉")
        self.assertEqual((await self.db.get_sect("青云宗"))["fund"], fund)
        self.assertEqual((await self.db.get_player("u"))["stones"], 7)
        self.assertIn("入袋", (await self.run_handler("handle_sec_vein", "#开采灵脉"))[0])
        self.assertIn("已经开采过", (await self.run_handler("handle_sec_vein", "#开采灵脉"))[0])
