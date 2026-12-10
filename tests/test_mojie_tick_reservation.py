import ast
import random
import sys
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import motou
from core.player import PlayerDoc

MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


class _DropRelativeImports(ast.NodeTransformer):
    def visit_ImportFrom(self, node):
        return None if node.level else node


def load_tick(fake_abilities):
    tree = ast.parse(MAIN_PATH.read_text(encoding="utf-8"))
    nodes = [node for node in ast.walk(tree)
             if isinstance(node, ast.AsyncFunctionDef) and node.name == "_mojie_tick"]
    for node in nodes:
        node.decorator_list = []
        _DropRelativeImports().visit(node)
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")],
                       level=0),
        *nodes,
    ], type_ignores=[])
    namespace = {
        "abilities_mod": fake_abilities,
        "motou": motou,
        "random": random,
        "time": time,
        "uuid": uuid,
        "PlayerDoc": PlayerDoc,
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    return namespace["_mojie_tick"]


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _DB:
    def __init__(self, player):
        self.player = player
        self.reserved = []
        self.released = []

    async def all_player_uids(self):
        return [self.player["uid"]]

    async def reserve_action_reservation(self, key, token, now, ttl):
        self.reserved.append((key, token))
        return True

    async def release_action_reservation(self, key, token):
        self.released.append((key, token))
        return True

    def transaction(self, immediate=False):
        return _Tx()

    async def get_player(self, uid):
        return self.player if str(uid) == self.player["uid"] else None

    async def get_inventory(self, _uid):
        return {}


class _Host:
    content = SimpleNamespace(table=lambda _key: [])

    def __init__(self, player):
        self.db = _DB(player)

    def _pl_lock(self, _uid):
        import asyncio
        return asyncio.Lock()


class MojieTickReservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_deferred_tick_releases_its_lease_before_continuing(self):
        now = 1_000.0
        player = PlayerDoc(uid="mojie-lease", ext={"mojie_action": {
            "next_tick_at": now - 60, "ends_at": now + 600, "runs_left": 5,
        }}).model_dump()
        fake = SimpleNamespace(
            restore_legacy_mojie_action=lambda _doc, _now: False,
            settle_mojie_tick=lambda *_args: (False, "", {}, {}, False))
        host = _Host(player)

        settled = await load_tick(fake)(host, now, fake)

        self.assertEqual(settled, 0)
        self.assertEqual(len(host.db.reserved), 1)
        self.assertEqual(host.db.released, host.db.reserved)


if __name__ == "__main__":
    unittest.main()
