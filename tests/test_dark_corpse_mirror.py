import ast
import copy
import random
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import boss, extra_cultivation
from core.combat import opening, run_1v1
from core.combat.engine import Fighter
from core.combat.loadout import build_fighter as real_build_fighter
from core.player import PlayerDoc
from infra.number_format import format_large_number as _format_game_number
from source_analysis import main_ast

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


class _DropRelativeImports(ast.NodeTransformer):
    def visit_ImportFrom(self, node):
        return None if node.level else node


def load_dark_fight(captures):
    nodes = [copy.deepcopy(node) for node in ast.walk(main_ast())
             if isinstance(node, ast.AsyncFunctionDef)
             and node.name == "handle_dark_fight"]
    for node in nodes:
        node.decorator_list = []
        _DropRelativeImports().visit(node)
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")],
                       level=0),
        *nodes,
    ], type_ignores=[])

    def spy_build_fighter(doc, name, atk, defense, hp, bao, item_lookup, *a, **kw):
        captures.append({"name": name, "atk": atk, "defense": defense,
                         "hp": hp, "bao": bao})
        return real_build_fighter(doc, name, atk, defense, hp, bao,
                                  item_lookup, *a, **kw)

    namespace = {
        "_format_game_number": _format_game_number,
        "boss": boss,
        "extra_mod": extra_cultivation,
        "build_fighter": spy_build_fighter,
        "run_1v1": run_1v1,
        "Fighter": Fighter,
        "opening": opening,
        "PlayerDoc": PlayerDoc,
        "time": time,
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    return namespace["handle_dark_fight"]


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _DB:
    def __init__(self, dark, calamity):
        self.dark = dark
        self.calamity = calamity
        self.saved_players = []

    async def get_dark_revolt(self):
        return self.dark

    async def get_calamity(self):
        return self.calamity

    def transaction(self):
        return _Tx()

    async def save_player(self, player):
        self.saved_players.append(player)

    async def save_dark_revolt(self, _state):
        pass

    async def save_calamity(self, _cal):
        pass


TARGET = {
    "id": "boss-1", "名号": "禁区至尊", "health": 10_000, "hp_max": 10_000,
    "health_max": 10_000, "atk": 1_000, "defense": 1_000, "angry": 0,
    "weak": 0, "defeated": False, "origin_health": 0, "harvest": "",
    "battle": "", "root": {}, "techniques": [],
}


class _Host:
    item_index = {}
    content = SimpleNamespace(table=lambda _key: [])

    def __init__(self, state):
        self.db = _DB(state, {"dark_revolt": {}})

    def _allowed(self, _event):
        return True

    async def _require_player(self, _event):
        return PlayerDoc(uid="dark-corpse", name="甲", realm_index=63,
                         physique_index=63,
                         ext={"linggen": {}, "gongfa": []}), None

    def _hp_pair(self, _doc):
        return 100_000, 100_000

    def _stats(self, _doc):
        return SimpleNamespace(atk=10, defense=10, hp=5_000, bao=0.5)

    def _dark_boss_at(self, _state, _phase=None):
        return TARGET

    async def _era_state(self):
        return {"years_total": 0}

    async def _dark_finish(self, *_args):
        return ""

    async def _smart(self, event, text, *_args):
        yield event.plain_result(text)


class DarkCorpseMirrorTests(unittest.IsolatedAsyncioTestCase):
    def event(self):
        return SimpleNamespace(plain_result=lambda text: text)

    def state(self, corpse=True):
        state = {"alive": True, "phase": 0, "event_id": "e1",
                 "bosses": [dict(TARGET)], "ledger": {},
                 "destruction": {}}
        if corpse:
            state["corpse_uses"] = {"dark-corpse": {"event_id": "e1", "uses": 1}}
        return state

    async def run_fight(self, state):
        captures = []
        handler = load_dark_fight(captures)
        host = _Host(state)
        results = [item async for item in handler(host, self.event())]
        return captures, results[-1]

    async def test_corpse_mirror_uses_max_of_self_and_ninety_two_percent_boss(self):
        captures, text = await self.run_fight(self.state(corpse=True))

        player = captures[0]
        boss_stats = boss.original_dark_combat_stats(TARGET)
        self.assertEqual(player["atk"],
                         max(1, 10, int(boss_stats["atk"] * 0.92)))
        self.assertEqual(player["defense"],
                         max(1, 10, int(boss_stats["defense"] * 0.92)))
        self.assertEqual(player["hp"],
                         max(1, min(max(1, 5_000, int(10_000 * 0.92)), 100_000,
                                    int(int(10_000 * 0.92) * 0.72))))
        self.assertEqual(player["bao"], 2.4)
        self.assertIn("大成圣体尸骸金血", text)

    async def test_without_corpse_low_authority_keeps_the_thirty_percent_suppression(self):
        captures, text = await self.run_fight(self.state(corpse=False))

        authority = boss.original_dark_authority_level(
            PlayerDoc(uid="dark-corpse", realm_index=63, physique_index=63, ext={}))
        multiplier = 0.3 if authority < 16 else 1.0
        player = captures[0]
        self.assertEqual(player["atk"], max(1, int(10 * multiplier)))
        self.assertEqual(player["hp"],
                         max(1, min(max(1, int(5_000 * multiplier)),
                                    int(100_000 * multiplier))))
        if multiplier == 0.3:
            self.assertIn("帝道/皇道规则降临", text)


if __name__ == "__main__":
    unittest.main()
