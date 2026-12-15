import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import plane
from core.player import PlayerDoc
from core.extra_cultivation import SCHEMA_VERSION


MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


def load_plane_mark_handler():
    tree = ast.parse(MAIN_PATH.read_text(encoding="utf-8"))
    handler = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "handle_plane_mark"
    )
    handler.decorator_list = []
    module = ast.Module(
        body=[
            ast.ImportFrom(
                module="__future__", names=[ast.alias(name="annotations")], level=0
            ),
            handler,
        ],
        type_ignores=[],
    )
    namespace = {
        "AstrMessageEvent": object,
        "CMD_PLANE_MARK": "#刻画坐标",
        "plane": plane,
        "time": SimpleNamespace(time=lambda: 1_800_000_000),
    }
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), namespace)
    return namespace["handle_plane_mark"]


class PlaneTravelCommandFixTests(unittest.IsolatedAsyncioTestCase):
    def test_begin_travel_with_available_portal_token_starts_without_scope_error(self):
        now = 1_800_000_000
        doc = PlayerDoc(
            uid="portal-traveler",
            name="星路行者",
            realm_index=41,
            physique_index=41,
            exp=100_000_000,
            ext={
                "xueqi": 100_000_000,
                # Keep route authority below the instant-travel threshold while
                # retaining the minimum realm indices required for normal travel.
                "extra_cultivation": {
                    "version": SCHEMA_VERSION,
                    "levels": {"mijing": 1, "xiangu": 2, "huafen": 1},
                    "synced": {"mijing": 20, "xiangu": 11, "huafen": 1},
                    "overrides": {"mijing": True, "xiangu": True, "huafen": True},
                    "selected_track": None,
                },
                "plane": {
                    "current": "凡间",
                    "known": ["凡间", "仙界"],
                    "coords": {"凡间": {"x": 10, "y": 10}, "仙界": {"x": 20, "y": 20}},
                    "marks": {"仙界": {"at": now}},
                    "portal_uses": {"low": 0, "high": 1},
                },
            },
        )

        ok, message = plane.begin_travel(doc, "仙界", {}, now, {})

        self.assertTrue(ok, message)
        self.assertEqual(doc.state, "穿梭中")
        self.assertEqual(plane.state_of(doc)["travel"]["to"], "仙界")
        self.assertTrue(plane.state_of(doc)["travel"]["used_token"])
        self.assertEqual(plane.state_of(doc)["portal_uses"]["high"], 0)

    async def test_mark_coordinate_accepts_legacy_xy_syntax_but_engraves_remembered_anchor(self):
        doc = PlayerDoc(
            uid="coordinate-player",
            name="识路人",
            stones=100_000_000,
            ext={
                "plane": {
                    "current": "凡间",
                    "known": ["凡间", "太初星墟"],
                    "coords": {
                        "凡间": {"x": 1, "y": 1},
                        "太初星墟": {"x": 820, "y": 180},
                    },
                    "marks": {},
                },
            },
        )

        class FakeDB:
            def __init__(self):
                self.saved = []

            async def save_player(self, player):
                self.saved.append(player)

        class Host:
            def __init__(self):
                self.db = FakeDB()

            def _allowed(self, _event):
                return True

            async def _require_player(self, _event):
                return doc, None

        message = "[At:bot] #刻画坐标 太初星墟 820，180"
        event = SimpleNamespace(
            get_message_str=lambda: message,
            plain_result=lambda text: text,
        )

        replies = [
            reply async for reply in load_plane_mark_handler()(Host(), event)
        ]

        self.assertEqual(len(replies), 1)
        self.assertIn("坐标已镌", replies[0])
        self.assertIn("二维坐标未写入", replies[0])
        self.assertEqual(doc.stones, 50_000_000)
        self.assertIn("太初星墟", plane.state_of(doc)["marks"])


if __name__ == "__main__":
    unittest.main()
