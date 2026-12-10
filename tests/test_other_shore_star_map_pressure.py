import ast
import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import other_shore_true_world as tw_mod
from core import other_shore_world as osw
from core import yuanshen as ysh_mod
from core.player import PlayerDoc, realm_entry

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


class _DropRelativeImports(ast.NodeTransformer):
    def visit_ImportFrom(self, node):
        return None if node.level else node


def load_handlers():
    tree = ast.parse(MAIN_PATH.read_text(encoding="utf-8"))
    wanted = {"handle_other_shore_goto", "handle_other_shore_explore",
              "handle_other_shore_anchor"}
    nodes = [node for node in ast.walk(tree)
             if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted]
    for node in nodes:
        node.decorator_list = []
        _DropRelativeImports().visit(node)
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        *nodes,
    ], type_ignores=[])
    namespace = {
        "other_shore_world": osw,
        "other_shore_true_world": tw_mod,
        "realm_entry": realm_entry,
        "PlayerDoc": PlayerDoc,
        "ysh_mod": ysh_mod,
        "time": time,
        "float": float,
        "int": int,
        "str": str,
        "CMD_OSW_GOTO": "#前往星辰",
        "CMD_OSW_EXPLORE": "#贡献探索",
        "CMD_OSW_ANCHOR": "#建立道标",
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    return namespace


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _DB:
    def __init__(self):
        self.saved_worlds = []
        self.saved_players = 0
        self.players = {}
        self.world = None

    def transaction(self):
        return _Tx()

    async def save_other_shore(self, world):
        self.saved_worlds.append(world)

    async def save_player(self, doc):
        self.saved_players += 1
        self.players[str(doc.get("uid") or "")] = doc

    async def get_player(self, uid):
        return self.players.get(uid)

    async def get_other_shore(self):
        return self.world


class _Host:
    def __init__(self, world, coord):
        self.db = _DB()
        self._other_shore_lock = asyncio.Lock()
        self.world = world
        self.db.world = world
        self.coord = coord
        self.content = SimpleNamespace(
            table=lambda _name: [{"level": "凡人"}])

    def _allowed(self, _event):
        return True

    async def _require_player(self, _event):
        return self.doc, None

    async def _osw_ensure(self):
        return self.world

    async def _osw_save(self, world):
        await self.db.save_other_shore(world)

    def _osw_explicit_coord(self, _msg, _cmd):
        return self.coord

    def _osw_remain(self, _msg, _cmd):
        return ""

    def _osw_center(self):
        return {"q": 0, "r": 0}

    def _osw_player_position(self, _doc, _world=None):
        return "0,0"

    def _osw_is_resident(self, doc):
        return bool((doc.ext.get("other_shore_session") or {}).get("active"))

    def _osw_resident_error(self, _doc):
        return "你尚未进入彼岸世界。"

    def _osw_shared_resident(self, world, doc):
        session = doc.ext.get("other_shore_session") or {}
        resident = (world.get("residents") or {}).get(doc.uid) or {}
        return self._osw_is_resident(doc) and resident.get("session_id") == session.get("session_id")

    def _pl_lock(self, _uid):
        return self._other_shore_lock

    def _osw_nearest(self, _state, prefer_visited=True):
        return self.coord

    async def _smart(self, *_args, **_kwargs):
        if False:
            yield None


def _event():
    return SimpleNamespace(message_str="", plain_result=lambda text: text)


class StarMapPressureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.handlers = load_handlers()

    def _host(self, world, coord, doc=None):
        host = _Host(world, coord)
        host.doc = doc or PlayerDoc(uid="traveler", name="旅者", ext={})
        host.doc.ext.setdefault("other_shore_session", {
            "active": True, "world_id": "canglan-prime-v1",
            "session_id": f"session:{host.doc.uid}"})
        host.doc.ext.setdefault("plane", {"current": "彼岸世界"})
        world.setdefault("residents", {})[host.doc.uid] = {
            "session_id": host.doc.ext["other_shore_session"]["session_id"]}
        host.db.players[host.doc.uid] = host.doc.model_dump()
        return host

    async def test_goto_consumes_heart_and_raises_pressure(self):
        world = osw.create_other_shore_world("travel")
        host = self._host(world, {"q": 1, "r": 0})
        results = [item async for item in self.handlers["handle_other_shore_goto"](host, _event())]
        self.assertEqual(results, [])
        saved_doc = PlayerDoc(**host.db.players[host.doc.uid])
        tw = tw_mod.state_of(saved_doc)
        self.assertEqual((tw["q"], tw["r"]), (1, 0))
        self.assertEqual(tw["pressure"], 3)
        self.assertEqual(tw["mind_remainder"], 0)
        self.assertEqual(tw["mind_tier"], "below_emperor")
        self.assertEqual(ysh_mod.heart_of(saved_doc)[0], 30 - 5)
        self.assertEqual(host.db.saved_players, 1)
        self.assertEqual(host.db.saved_worlds[-1]["states"]["1,0"]["phase"], "visited")

    async def test_goto_blocks_when_heart_is_insufficient(self):
        world = osw.create_other_shore_world("travel")
        now = time.time()
        doc = PlayerDoc(uid="poor", name="枯心者", ext={
            "yuanshen": {"heart": {"cur": 0, "max": 30, "last": now}}})
        host = self._host(world, {"q": 1, "r": 0}, doc=doc)
        results = [item async for item in self.handlers["handle_other_shore_goto"](host, _event())]
        self.assertEqual(results, ["心神不足：需要 5 点，当前 0/30。"])
        self.assertEqual(host.db.saved_worlds, [])
        self.assertEqual((tw_mod.state_of(doc)["q"], tw_mod.state_of(doc)["r"]), (0, 0))

    async def test_explore_adds_risk_pressure_after_contribution(self):
        world = osw.create_other_shore_world("travel")
        world = osw.observe_other_shore_stars(world, {"q": 0, "r": 0}, 1)
        world = osw.visit_other_shore_star(world, {"q": 1, "r": 0})
        risk = int(next(s for s in world["stars"] if s["id"] == "1,0").get("risk", 1) or 1)
        doc = PlayerDoc(uid="explorer", name="探索者", ext={
            "true_world": {"q": 1, "r": 0, "pressure": 10}})
        host = self._host(world, {"q": 1, "r": 0}, doc=doc)
        results = [item async for item in self.handlers["handle_other_shore_explore"](host, _event())]
        self.assertEqual(results, [])
        saved_doc = PlayerDoc(**host.db.players[doc.uid])
        self.assertEqual(tw_mod.state_of(saved_doc)["pressure"], 10 + risk)
        self.assertEqual(host.db.saved_worlds[-1]["states"]["1,0"]["contribution"], 1)
        self.assertEqual(host.db.saved_players, 1)

    async def test_anchor_lowers_pressure_by_eight(self):
        world = osw.create_other_shore_world("travel")
        star = next(s for s in world["stars"] if s["id"] == "1,0")
        world = osw.observe_other_shore_stars(world, {"q": 0, "r": 0}, 1)
        world = osw.visit_other_shore_star(world, {"q": 1, "r": 0})
        world["states"]["1,0"]["contribution"] = star["anchorRequirement"]
        doc = PlayerDoc(uid="anchor", name="锚者", ext={
            "true_world": {"q": 1, "r": 0, "pressure": 20}})
        host = self._host(world, {"q": 1, "r": 0}, doc=doc)
        results = [item async for item in self.handlers["handle_other_shore_anchor"](host, _event())]
        self.assertEqual(results, [])
        saved_doc = PlayerDoc(**host.db.players[doc.uid])
        self.assertEqual(tw_mod.state_of(saved_doc)["pressure"], 12)
        self.assertEqual(host.db.saved_worlds[-1]["states"]["1,0"]["phase"], "anchored")

    def test_true_world_state_keeps_session_fields(self):
        doc = PlayerDoc(uid="persist", name="续程", ext={})
        st = tw_mod.state_of(doc)
        st.update({"mind_remainder": 2, "mind_tier": "immortal_king", "pressure": 9})
        tw_mod.save(doc, st)
        loaded = tw_mod.state_of(doc)
        self.assertEqual(loaded["mind_remainder"], 2)
        self.assertEqual(loaded["mind_tier"], "immortal_king")
        self.assertEqual(loaded["pressure"], 9)

    def test_threat_aliases_and_status_line_exist(self):
        source = MAIN_PATH.read_text(encoding="utf-8")
        self.assertIn('CMD_OS_THREAT_ALIAS = "#彼岸灾厄"', source)
        self.assertIn('CMD_OS_THREAT_KILL_ALIAS = "#迎战彼岸威胁"', source)
        self.assertIn("alias={CMD_OS_THREAT_ALIAS}", source)
        self.assertIn("alias={CMD_OS_THREAT_KILL_ALIAS}", source)
        self.assertIn("余程：{int(tw_st.get('mind_remainder'", source)


if __name__ == "__main__":
    unittest.main()
