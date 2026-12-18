"""Manual dungeon entries must preserve the shared settlement's persisted result."""

from __future__ import annotations

import ast
import contextlib
import copy
import random
import re
import sys
import unittest
from pathlib import Path
from collections.abc import Mapping
from types import MethodType, SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import addict, dungeon, xtzb
from core.player import PlayerDoc
from infra.number_format import format_large_number as _format_game_number


NOW = 1_000.0
ITEM = "结算灵砂"
ROW = {"name": "试炼荒原", "one": [], "two": [],
       "three": [{"name": ITEM, "class": "材料"}]}
HANDLERS = {"handle_plane_addiction", "handle_sect_addiction",
            "handle_addict_claim", "_handle_xianfu_expedition"}


def _handlers():
    main = Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(main.read_text(encoding="utf-8"))
    methods = [node for node in ast.walk(tree)
               if isinstance(node, ast.AsyncFunctionDef) and node.name in HANDLERS]
    assert {node.name for node in methods} == HANDLERS
    for method in methods:
        method.decorator_list = []
        for node in ast.walk(method):
            if isinstance(node, ast.ImportFrom) and node.level:
                node.level = 0
                node.module = "core"
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *methods,
    ], type_ignores=[])
    env = {"copy": copy, "Mapping": Mapping,
           "_format_game_number": _format_game_number,
           "PlayerDoc": PlayerDoc, "random": random, "re": re,
           "time": SimpleNamespace(time=lambda: NOW), "CMD_ADDICT": "#沉迷秘境",
           "addict": addict}
    exec(compile(ast.fix_missing_locations(module), "main.py:manual-dungeon", "exec"), env)
    return {name: env[name] for name in HANDLERS}


class _MemoryDb:
    def __init__(self, doc):
        self.player = doc.model_dump()
        self.inventory = {}

    async def get_player(self, uid):
        return copy.deepcopy(self.player) if uid == self.player["uid"] else None

    async def save_player(self, raw):
        self.player = copy.deepcopy(raw)

    async def get_inventory(self, _uid):
        return dict(self.inventory)

    async def add_items(self, _uid, gains):
        for name, amount in gains.items():
            self.inventory[name] = self.inventory.get(name, 0) + amount

    @contextlib.asynccontextmanager
    async def transaction(self, **_kwargs):
        before = copy.deepcopy((self.player, self.inventory))
        try:
            yield
        except BaseException:
            self.player, self.inventory = before
            raise


class ManualDungeonSettlementTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.handlers = _handlers()

    def make_host(self, *, expedition=False, sect=False):
        ext = {"hp": 500, "xueqi": 0,
               "xtzb": {"flags": {"盘古开天待用": NOW + 100}},
               "plane": {"current": "下界八域"}}
        if expedition:
            ext["original_expedition"] = {
                "kind": "仙府", "place": ROW["name"], "row": copy.deepcopy(ROW),
                "ends_at": 100, "settlement_id": "manual-expedition-1"}
        else:
            ext[dungeon.PLANE_ADDICT_KEY] = {
                "kind": "宗门秘境" if sect else "下界八域", "place": ROW["name"],
                "row": copy.deepcopy(ROW), "rounds_total": 1, "rounds_done": 0,
                "interval": 60, "start_at": 1, "end_at": 61,
                "settlement_seed": "manual-addiction-1"}
        db = _MemoryDb(PlayerDoc(uid="manual-player", name="道友", exp=100,
                                 state="历练中", state_start=1, ext=ext))
        host = SimpleNamespace(db=db, content=SimpleNamespace(table=lambda _key: []))
        host._allowed = lambda _event: True
        host._msg_of = lambda event: event.message

        async def require_player(_event):
            return PlayerDoc(**(await db.get_player("manual-player"))), None

        async def preview_innate(doc):
            return int(xtzb.consume_dungeon_multiplier(doc, {}, NOW, consume=False)), {}

        async def smart(_event, text, _title):
            yield text

        async def push(*_args):
            return None

        async def deliver_addiction_notices(_uid, *, player_lock_held=False):
            return True

        async def settle(doc, now, _rng, *, event=None):
            # Execute the real domain settlement, then persist exactly as the shared
            # service does. Reusing the entry's original PlayerDoc would undo this.
            latest = PlayerDoc(**(await db.get_player(doc.uid)))
            if expedition:
                ok, text, gains, _result = dungeon.settle_original_expedition(
                    latest, now, random.Random(1),
                    loot_rates=(1.0, 1.0, 1.0),
                    battle_runner=lambda *_args: {"winner": 0, "hp": 123})
            else:
                ok, text, gains = dungeon.settle_plane_addiction(
                    latest, now, random.Random(1),
                    loot_rates=(1.0, 1.0, 1.0),
                    battle_runner=lambda *_args: {"winner": 0, "hp": 123})
            if ok:
                latest.ext["shared_settlement_marker"] = "persisted-new-state"
                async with db.transaction():
                    await db.save_player(latest.model_dump())
                    await db.add_items(latest.uid, gains)
            return ok, text, ""

        host._require_player = require_player
        host._innate_dungeon_mult = preview_innate
        host._commit_innate_dungeon_mult = lambda *_args: None
        host._settle_player_dungeon_action = settle
        host._deliver_addiction_round_notifications = deliver_addiction_notices
        host._smart = smart
        host._push_to_subscribers = push
        for name, method in self.handlers.items():
            setattr(host, name, MethodType(method, host))
        return host

    @staticmethod
    def event(message):
        return SimpleNamespace(message=message, plain_result=lambda text: text,
                               get_sender_id=lambda: "manual-player",
                               get_platform_id=lambda: "test", get_group_id=lambda: "group")

    async def invoke(self, host, name, message):
        event = self.event(message)
        args = (event, PlayerDoc(**host.db.player), "") if name.startswith("_") else (event,)
        return "\n".join(str(value) for value in [
            value async for value in getattr(host, name)(*args)
        ])

    def assert_settled(self, host, *, expedition=False):
        saved = PlayerDoc(**host.db.player)
        self.assertGreater(saved.exp, 100)
        self.assertEqual(saved.ext["hp"], 123)
        self.assertEqual(saved.ext.get("shared_settlement_marker"), "persisted-new-state")
        self.assertNotIn("original_expedition" if expedition else dungeon.PLANE_ADDICT_KEY,
                         saved.ext)
        self.assertTrue(saved.ext.get("dungeon_action_receipts"))
        self.assertEqual(host.db.inventory.get(ITEM), 2)
        self.assertNotIn("盘古开天待用", xtzb.state_of(saved, NOW)["flags"])

    async def test_plane_progress_entry_keeps_settled_rewards_and_latest_document(self):
        host = self.make_host()
        text = await self.invoke(host, "handle_plane_addiction", "#沉迷下界八域")
        self.assert_settled(host)
        self.assertIn("胜利", text)

    async def test_sect_progress_entry_runs_real_battle_settlement_and_keeps_results(self):
        host = self.make_host(sect=True)
        text = await self.invoke(host, "handle_sect_addiction", "#沉迷宗门秘境")
        self.assert_settled(host)
        self.assertIn("胜利", text)

    async def test_manual_plane_claim_settles_without_old_keyword_or_duplicate_rewards(self):
        host = self.make_host()
        text = await self.invoke(host, "handle_addict_claim", "#沉迷收获")
        self.assert_settled(host)
        self.assertIn("胜利", text)
        before = copy.deepcopy((host.db.player, host.db.inventory))
        async def no_duplicate_settlement(_uid, _now, **_kwargs):
            return False, ""
        host._settle_ordinary_addiction = no_duplicate_settlement
        await self.invoke(host, "handle_addict_claim", "#沉迷收获")
        self.assertEqual((host.db.player, host.db.inventory), before)

    async def test_xianfu_empty_argument_persists_due_settlement_and_is_repeat_safe(self):
        host = self.make_host(expedition=True)
        text = await self.invoke(host, "_handle_xianfu_expedition", "#探索仙府")
        self.assert_settled(host, expedition=True)
        self.assertIn("胜利", text)
        before = copy.deepcopy((host.db.player, host.db.inventory))
        await self.invoke(host, "_handle_xianfu_expedition", "#探索仙府")
        self.assertEqual((host.db.player, host.db.inventory), before)


if __name__ == "__main__":
    unittest.main()
