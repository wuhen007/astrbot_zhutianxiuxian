"""Handler-level regression coverage for consent-gated divorce and marriage rejection."""

from __future__ import annotations

import ast
import contextlib
import tempfile
import time
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace

from core import social as soc_mod
from core.player import PlayerDoc
from infra.db import DataBase

CMD_START = "#踏入仙途"
CMD_MARRY_NO = "我拒绝"
CMD_DIVORCE = "#断绝姻缘"
CMD_DIVORCE_YES = "我同意"
CMD_DIVORCE_NO = "#拒绝离缘"


def load_handlers():
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
    wanted = {"handle_divorce", "_resolve_divorce", "handle_divorce_yes",
              "handle_divorce_no", "handle_marry_no"}
    methods = [node for node in ast.walk(tree)
               if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted]
    assert {method.name for method in methods} == wanted
    for method in methods:
        method.decorator_list = []
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *methods,
    ], type_ignores=[])
    env = {
        "PlayerDoc": PlayerDoc,
        "soc_mod": soc_mod,
        "time": time,
        "Mapping": __import__("collections.abc", fromlist=["Mapping"]).Mapping,
        "AsyncExitStack": contextlib.AsyncExitStack,
        "CMD_START": CMD_START,
        "CMD_DIVORCE_YES": CMD_DIVORCE_YES,
        "CMD_DIVORCE_NO": CMD_DIVORCE_NO,
    }
    exec(compile(ast.fix_missing_locations(module), "main.py:divorce", "exec"), env)
    return {name: env[name] for name in wanted}


class DivorceHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = DataBase(Path(self.temp.name) / "social.sqlite")
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)
        self.host = SimpleNamespace(db=self.db, _pending_marriage=None)
        self.host._allowed = lambda _event: True

        @contextlib.asynccontextmanager
        async def player_lock(_uid: str):
            yield

        self.host._pl_lock = player_lock

        async def require_player(event):
            raw = await self.db.get_player(event.uid)
            return (PlayerDoc(**raw), None) if raw else (None, "档案不存在")

        self.host._require_player = require_player
        for name, handler in load_handlers().items():
            setattr(self.host, name, MethodType(handler, self.host))

    async def save_pair(self):
        await self.db.save_player(PlayerDoc(uid="requester", name="发起者",
                                            ext={"daolv": "partner"}).model_dump())
        await self.db.save_player(PlayerDoc(uid="partner", name="道侣",
                                            ext={"daolv": "requester"}).model_dump())

    @staticmethod
    def event(uid: str, message: str = ""):
        return SimpleNamespace(
            uid=uid,
            message_str=message,
            get_sender_id=lambda: uid,
            plain_result=lambda text: text,
        )

    async def invoke(self, name: str, event):
        return "\n".join(str(result) for result in [
            result async for result in getattr(self.host, name)(event)
        ])

    async def test_divorce_request_persists_on_both_players_without_breaking_relationship(self):
        await self.save_pair()

        result = await self.invoke("handle_divorce", self.event("requester", CMD_DIVORCE))

        requester = PlayerDoc(**(await self.db.get_player("requester")))
        partner = PlayerDoc(**(await self.db.get_player("partner")))
        self.assertEqual(requester.ext["daolv"], "partner")
        self.assertEqual(partner.ext["daolv"], "requester")
        self.assertEqual(requester.ext["daolv_divorce_pending"]["to"], "partner")
        self.assertEqual(partner.ext["daolv_divorce_request"]["from"], "requester")
        self.assertIn("30 秒", result)

    async def test_recipient_rejection_keeps_relationship_and_clears_request(self):
        await self.save_pair()
        await self.invoke("handle_divorce", self.event("requester", CMD_DIVORCE))

        result = await self.invoke("handle_divorce_no", self.event("partner", CMD_DIVORCE_NO))

        requester = PlayerDoc(**(await self.db.get_player("requester")))
        partner = PlayerDoc(**(await self.db.get_player("partner")))
        self.assertEqual(requester.ext["daolv"], "partner")
        self.assertEqual(partner.ext["daolv"], "requester")
        self.assertNotIn("daolv_divorce_pending", requester.ext)
        self.assertNotIn("daolv_divorce_request", partner.ext)
        self.assertIn("关系保持不变", result)

    async def test_only_recipient_can_accept_and_acceptance_clears_both_sides(self):
        await self.save_pair()
        await self.invoke("handle_divorce", self.event("requester", CMD_DIVORCE))

        requester_attempt = await self.invoke(
            "handle_divorce_yes", self.event("requester", CMD_DIVORCE_YES))
        self.assertTrue(requester_attempt)
        self.assertEqual((await self.db.get_player("requester"))["ext"]["daolv"], "partner")
        self.assertIsNotNone((await self.db.get_player("requester"))["ext"].get(
            "daolv_divorce_pending"))

        result = await self.invoke("handle_divorce_yes", self.event("partner", CMD_DIVORCE_YES))

        requester = PlayerDoc(**(await self.db.get_player("requester")))
        partner = PlayerDoc(**(await self.db.get_player("partner")))
        self.assertIsNone(requester.ext["daolv"])
        self.assertIsNone(partner.ext["daolv"])
        self.assertNotIn("daolv_divorce_pending", requester.ext)
        self.assertNotIn("daolv_divorce_request", partner.ext)
        self.assertIn("和平解除", result)

    async def test_expired_request_clears_pending_but_does_not_break_relationship(self):
        await self.save_pair()
        await self.invoke("handle_divorce", self.event("requester", CMD_DIVORCE))
        requester = PlayerDoc(**(await self.db.get_player("requester")))
        partner = PlayerDoc(**(await self.db.get_player("partner")))
        requester.ext["daolv_divorce_pending"]["expires_at"] = time.time() - 1
        partner.ext["daolv_divorce_request"]["expires_at"] = time.time() - 1
        await self.db.save_player(requester.model_dump())
        await self.db.save_player(partner.model_dump())

        result = await self.invoke("handle_divorce_yes", self.event("partner", CMD_DIVORCE_YES))

        requester = PlayerDoc(**(await self.db.get_player("requester")))
        partner = PlayerDoc(**(await self.db.get_player("partner")))
        self.assertEqual(requester.ext["daolv"], "partner")
        self.assertEqual(partner.ext["daolv"], "requester")
        self.assertNotIn("daolv_divorce_pending", requester.ext)
        self.assertNotIn("daolv_divorce_request", partner.ext)
        self.assertIn("已过期", result)

    async def test_existing_marriage_rejection_command_stays_compatible(self):
        self.host._pending_marriage = {"from": "suitor", "to": "partner", "ts": time.time()}

        result = await self.invoke("handle_marry_no", self.event("partner", CMD_MARRY_NO))

        self.assertIn("婉拒", result)
        self.assertIsNone(self.host._pending_marriage)


if __name__ == "__main__":
    unittest.main()
