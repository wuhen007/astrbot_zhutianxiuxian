"""玩家悬赏参与方失档：撤销托管并退款，而不是跳过或拒绝结算。"""

from __future__ import annotations

import ast
import contextlib
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace

from core import bounty as bt_mod
from core import calamity
from core.player import PlayerDoc
from infra.db import DataBase
from infra.number_format import format_large_number as _format_game_number

CMD_PLAYER_BG_LIST = "#玩家悬赏榜"
CMD_BG_POST = "#悬赏"
CMD_BG_HUNT = "#讨伐目标"


def load_handlers():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
    wanted = {"handle_player_bounty_list", "handle_bg_post", "handle_bg_hunt"}
    methods = [node for node in ast.walk(tree)
               if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted]
    assert {m.name for m in methods} == wanted
    for method in methods:
        method.decorator_list = []
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *methods,
    ], type_ignores=[])
    env = {
        "_format_game_number": _format_game_number,
        "PlayerDoc": PlayerDoc, "bt_mod": bt_mod, "calamity": calamity,
        "time": time, "re": re, "AsyncExitStack": contextlib.AsyncExitStack,
        "CMD_PLAYER_BG_LIST": CMD_PLAYER_BG_LIST, "CMD_BG_POST": CMD_BG_POST,
        "CMD_BG_HUNT": CMD_BG_HUNT,
    }
    exec(compile(ast.fix_missing_locations(module), "main.py:bounty", "exec"), env)
    return {name: env[name] for name in wanted}


class PlayerBountyMissingSaveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = DataBase(Path(self.temp.name) / "bounty.sqlite")
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)

        self.host = SimpleNamespace(db=self.db, winner=1)
        self.host._allowed = lambda event: True
        self.host._msg_of = lambda event: event.message_str
        self.host._hp_pair = lambda doc: (100, 100)
        self.host._at_target = lambda event: getattr(event, "target_uid", None)

        @contextlib.asynccontextmanager
        async def pl_lock(uid: str):
            yield

        self.host._pl_lock = pl_lock

        async def require_player(event):
            raw = await self.db.get_player(event.uid)
            return (PlayerDoc(**raw), None) if raw else (None, "missing")

        self.host._require_player = require_player

        async def pvp_battle(doc, foe, now, name_a, name_b):
            hunter_hp = 100 if self.host.winner == 0 else 0
            return (self.host.winner, ["回合日志"],
                    SimpleNamespace(hp=hunter_hp), SimpleNamespace(hp=100), None, None)

        self.host._pvp_battle = pvp_battle
        self.host._pl_locks_for = pl_lock
        self.host._msg_of = lambda event: event.message_str
        for name, method in load_handlers().items():
            setattr(self.host, name, MethodType(method, self.host))

    async def save(self, doc: PlayerDoc) -> None:
        await self.db.save_player(doc.model_dump())

    async def delete(self, uid: str) -> None:
        assert self.db.conn is not None
        await self.db.conn.execute("DELETE FROM players WHERE uid = ?", (uid,))
        await self.db.conn.commit()

    async def post(self, issuer_uid: str, target_uid: str, reward: int = 10_000_000) -> dict:
        issuer = PlayerDoc(uid=issuer_uid, name=f"发布者{issuer_uid}",
                           stones=reward * 2)
        state = calamity.ensure(await self.db.get_calamity())
        ok, message = bt_mod.post_player_bounty(issuer, state, target_uid, reward, 100.0)
        self.assertTrue(ok, message)
        await self.save(issuer)
        await self.db.save_calamity(state)
        return state

    async def invoke_list(self, viewer: str, message: str = CMD_PLAYER_BG_LIST) -> str:
        event = SimpleNamespace(uid=viewer, message_str=message,
                                plain_result=lambda text: text)
        results = [r async for r in self.host.handle_player_bounty_list(event)]
        return "\n".join(str(r) for r in results)

    async def invoke_hunt(self, hunter: str, index: str = "1") -> str:
        event = SimpleNamespace(uid=hunter, message_str=f"{CMD_BG_HUNT} {index}",
                                plain_result=lambda text: text)
        results = [r async for r in self.host.handle_bg_hunt(event, index)]
        return "\n".join(str(r) for r in results)

    async def test_list_cancels_lost_target_and_refunds_issuer(self):
        await self.save(PlayerDoc(uid="t", name="目标"))
        await self.save(PlayerDoc(uid="v", name="看客"))
        await self.post("i", "t")

        await self.delete("t")
        text = await self.invoke_list("v")

        issuer = PlayerDoc(**(await self.db.get_player("i")))
        self.assertEqual(issuer.stones, 20_000_000)
        self.assertEqual(bt_mod.player_bounty_rows(
            calamity.ensure(await self.db.get_calamity())), [])
        self.assertIn("档案已失联", text)
        self.assertIn("退还发布者", text)

    async def test_list_keeps_live_bounty_numbering_after_cancel(self):
        await self.save(PlayerDoc(uid="gone", name="失踪者"))
        await self.save(PlayerDoc(uid="live", name="活口"))
        await self.save(PlayerDoc(uid="v", name="看客"))
        await self.post("i1", "gone")
        await self.post("i2", "live")

        await self.delete("gone")
        text = await self.invoke_list("v")

        self.assertIn("1. 活口", text)
        self.assertNotIn("2.", text)
        rows = bt_mod.player_bounty_rows(calamity.ensure(await self.db.get_calamity()))
        self.assertEqual([row["target_uid"] for row in rows], ["live"])

    async def test_hunt_on_lost_target_cancels_and_refunds(self):
        await self.save(PlayerDoc(uid="t", name="目标"))
        await self.save(PlayerDoc(uid="h", name="侠客",
                                  ext={"occupation": "侠客", "occupation_level": 1}))
        await self.post("i", "t")
        await self.delete("t")

        text = await self.invoke_hunt("h")

        issuer = PlayerDoc(**(await self.db.get_player("i")))
        self.assertEqual(issuer.stones, 20_000_000)
        self.assertEqual(bt_mod.player_bounty_rows(
            calamity.ensure(await self.db.get_calamity())), [])
        self.assertIn("悬赏目标档案已不存在", text)
        self.assertIn("退还发布者", text)
        hunter = PlayerDoc(**(await self.db.get_player("h")))
        self.assertEqual(hunter.stones, 0)

    async def test_lost_issuer_does_not_block_defeat_settlement(self):
        await self.save(PlayerDoc(uid="t", name="目标"))
        await self.save(PlayerDoc(uid="h", name="侠客",
                                  ext={"occupation": "侠客", "occupation_level": 1}))
        await self.post("i", "t")
        await self.delete("i")
        self.host.winner = 1

        text = await self.invoke_hunt("h")

        self.assertNotIn("暂不能结算", text)
        self.assertIn("发布者档案已不存在", text)
        self.assertEqual(bt_mod.player_bounty_rows(
            calamity.ensure(await self.db.get_calamity())), [])
        hunter = PlayerDoc(**(await self.db.get_player("h")))
        self.assertEqual(hunter.ext.get("hp"), 0)
        self.assertIn("player_bounty_ts", hunter.ext)
