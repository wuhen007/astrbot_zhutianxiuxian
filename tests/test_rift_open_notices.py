import asyncio
import contextlib
import importlib
import importlib.util
import inspect
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


PLUGIN = Path(__file__).resolve().parents[1]


def _load_plugin_main():
    """Import the complete plugin entrypoint under an isolated package name.

    RIFT_SOURCE_MAIN/CORE let the pre-fix baseline run against the source files
    captured before the fix while every other relative module still comes from
    the real checkout. This executes main.py's real AstrBot imports/decorators.
    """
    package_name = "rift_notice_plugin"
    for name in list(sys.modules):
        if name == package_name or name.startswith(package_name + "."):
            sys.modules.pop(name, None)
    package = types.ModuleType(package_name)
    package.__path__ = [str(PLUGIN)]
    package.__package__ = package_name
    sys.modules[package_name] = package

    core = importlib.import_module(package_name + ".core")
    core_source = os.environ.get("RIFT_SOURCE_CORE", "").strip()
    if core_source:
        name = package_name + ".core.rift"
        spec = importlib.util.spec_from_file_location(name, core_source)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        setattr(core, "rift", module)

    source = os.environ.get("RIFT_SOURCE_MAIN", "").strip() or str(PLUGIN / "main.py")
    name = package_name + ".main"
    spec = importlib.util.spec_from_file_location(name, source)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    module.__package__ = package_name
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class _Event:
    def __init__(self, text: str = "", platform_name: str = ""):
        self.text = text
        self.platform_name = platform_name
        self.is_admin = True

    def get_message_str(self):
        return self.text

    def get_platform_name(self):
        return self.platform_name

    def plain_result(self, text):
        return str(text)


class RiftNoticeTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = _load_plugin_main()
        cls.rift = cls.main.rift
        cls.DataBase = cls.main.DataBase
        cls.PlayerDoc = cls.main.PlayerDoc

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addAsyncCleanup(self._cleanup_tmp)
        self.db = self.DataBase(Path(self.tmp.name) / "rift.sqlite")
        await self.db.connect()
        self.pushed = []
        self.saved_during_push = []
        self.host = self.main.ZhutianPlugin.__new__(self.main.ZhutianPlugin)
        self.host.db = self.db
        # Kept for revisions that still expose the short-lived lock; revisions
        # using DataBase.transaction simply ignore this fixture attribute.
        self.host._rift_lock = asyncio.Lock()
        self.host._adm_state = {}
        self.host._qq_group_push_cache = {}
        self.host._push_to_subscribers = self._push
        self.host._allowed = lambda _event: True
        self.host._adm_ok = lambda _event: True
        self.host._adm_deny = lambda: "denied"
        self.host._adm_note = self._adm_note
        self.host._msg_of = lambda event: event.text
        self.notes = []

    async def _cleanup_tmp(self):
        await self.db.close()
        self.tmp.cleanup()

    async def _push(self, category, text):
        self.saved_during_push.append(bool(self.db.conn and self.db.conn.in_transaction))
        self.pushed.append((category, text))

    async def _adm_note(self, _event, text):
        self.notes.append(text)

    async def _ensure(self, now):
        return await self.host._rift_ensure(now)

    async def test_automatic_open_saves_before_push_and_only_notifies_once(self):
        now = 1_700_000_123.0
        state = await self._ensure(now)
        self.assertIsNotNone(state["rift"])
        self.assertEqual(len(self.pushed), 1)
        self.assertEqual(self.pushed[0][0], "game")
        self.assertTrue(self.pushed[0][1].startswith("【巡界司急报·限时裂界】"))
        self.assertEqual(self.saved_during_push, [False])
        persisted = await self.db.get_rift()
        self.assertEqual(persisted["rift"]["id"], state["rift"]["id"])

        await asyncio.gather(*[self._ensure(now) for _ in range(6)])
        self.assertEqual(len(self.pushed), 1)
        restarted = self.main.ZhutianPlugin.__new__(self.main.ZhutianPlugin)
        restarted.db = self.db
        restarted._rift_lock = asyncio.Lock()
        restarted._push_to_subscribers = self._push
        restarted_state = await restarted._rift_ensure(now)
        self.assertEqual(restarted_state["rift"]["id"], state["rift"]["id"])
        self.assertEqual(len(self.pushed), 1)

    async def test_cross_window_rotates_and_notifies_once(self):
        now = 1_700_000_123.0
        first = await self._ensure(now)
        second = await self._ensure(now + self.rift.WINDOW_SECONDS + 1)
        self.assertNotEqual(first["rift"]["id"], second["rift"]["id"])
        self.assertEqual(len(self.pushed), 2)
        self.assertEqual(len(second["history"]), 1)

    async def test_closed_window_does_not_reopen(self):
        now = 1_700_000_123.0
        state = await self._ensure(now)
        state, ok, _msg = self.rift.admin_close(state, now, "")
        self.assertTrue(ok)
        await self.db.save_rift(state)
        await self._ensure(now + 10)
        self.assertEqual(len(self.pushed), 1)
        self.assertIsNone((await self.db.get_rift())["rift"])

    async def test_open_notice_uses_remaining_time(self):
        now = 1_700_000_123.0
        info = {
            "name": "测试裂界", "plane": "仙界", "location": "测试入口",
            "x": 12, "y": 34, "opened_at": now - 4_200,
            "expires_at": now + 5_400,
        }
        notice = self.host._rift_open_notice(info, now)
        self.assertIn("测试裂界", notice)
        self.assertIn("仙界", notice)
        self.assertIn("12,34", notice)
        self.assertIn("1 小时 30 分", notice)

    async def test_qq_official_rift_controls_render_for_enter_reply(self):
        now = 1_700_000_123.0
        state, opened, _message = self.rift.ensure({}, now, __import__("random").Random(2))
        await self.db.save_rift(state)
        doc = self.PlayerDoc(uid="rift-controls", name="裂界行者")
        event = _Event("#进入裂界", platform_name="qq_official")
        self.host._kb = lambda _event, text, *rows: (text, rows)

        with patch.object(self.main, "_uk_avail", return_value=True), \
                patch.object(self.main.time, "time", return_value=now):
            replies = [reply async for reply in self.host._rift_controls(
                event, doc, "handle_rift_enter")]

        self.assertEqual(len(replies), 1)
        self.assertIn(opened["name"], replies[0][0])
        self.assertTrue(replies[0][1], "QQ 官方裂界回复应包含可用的填入式按钮行")

    async def test_unexpired_manual_rift_survives_fixed_window_boundary(self):
        import random
        boundary = float(self.rift.WINDOW_SECONDS * 100 + self.rift.WINDOW_SECONDS - 60)
        state, manual, msg = self.rift.admin_open({}, boundary, random.Random(1), "仙界")
        self.assertIsNotNone(manual)
        self.assertIn("6 小时", msg)
        await self.db.save_rift(state)
        next_window = boundary + 120
        current = await self._ensure(next_window)
        self.assertEqual(current["rift"]["id"], manual["id"])
        self.assertEqual(len(self.pushed), 0)

    async def test_admin_open_close_handler_does_not_broadcast(self):
        opened = [result async for result in self.host.handle_rift_admin(_Event("#开启裂界 仙界"))]
        self.assertEqual(len(opened), 1)
        self.assertIn("已在仙界开启裂界", opened[0])
        self.assertEqual(self.pushed, [])
        closed = [result async for result in self.host.handle_rift_admin(_Event("#关闭所有裂界"))]
        self.assertEqual(len(closed), 1)
        self.assertIn("已关闭裂界", closed[0])
        self.assertEqual(self.pushed, [])

    async def test_rift_loop_checks_immediately_before_sleep(self):
        calls = []
        reached = asyncio.Event()
        blocked = asyncio.Event()

        async def fake_ensure(now):
            calls.append(now)
            reached.set()
            await blocked.wait()

        self.host._rift_ensure = fake_ensure
        task = asyncio.create_task(self.host._rift_loop())
        try:
            await asyncio.wait_for(reached.wait(), timeout=1.0)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self.assertEqual(len(calls), 1)

    async def test_explore_and_window_rotation_cannot_overwrite_each_other(self):
        now = 1_700_000_123.0
        old, opened, _created = self.rift.ensure({}, now, __import__("random").Random(4))
        doc = self.PlayerDoc(uid="rift-race", name="竞速道友", realm_index=1000)
        doc.ext.setdefault("plane", {})["current"] = opened["plane"]
        joined, msg = self.rift.join(old, doc, now)
        self.assertTrue(joined, msg)
        await self.db.save_rift(old)
        await self.db.save_player(doc.model_dump())

        async def require_player(_event):
            raw = await self.db.get_player("rift-race")
            return self.PlayerDoc(**raw), None

        self.host._require_player = require_player
        self.host._stats = lambda _doc: SimpleNamespace(
            atk=10_000_000, defense=10_000_000, hp=10_000_000, bao=0.1)
        self.host._hp_pair = lambda _doc: (10_000_000, 10_000_000)

        async def smart(event, text, _title):
            yield event.plain_result(text)

        self.host._smart = smart
        entered_settle = asyncio.Event()
        release_settle = asyncio.Event()
        original_settle = self.host._rift_settle

        async def gated_settle(state, player, at):
            self.assertEqual(state["rift"]["id"], opened["id"])
            entered_settle.set()
            await release_settle.wait()
            return await original_settle(state, player, at)

        self.host._rift_settle = gated_settle
        next_window = opened["expires_at"] + 1
        with patch.object(self.main.time, "time", return_value=now):
            async def run_exploration():
                return [item async for item in self.host._rift_explore(_Event(), "稳阵")]

            exploration = asyncio.create_task(run_exploration())
            await asyncio.wait_for(entered_settle.wait(), timeout=1.0)
            rotation = asyncio.create_task(self._ensure(next_window))
            await asyncio.sleep(0.02)
            self.assertFalse(rotation.done(), "rotation must wait for the in-flight player mutation")
            release_settle.set()
            await exploration
            latest = await rotation

        persisted = await self.db.get_rift()
        self.assertEqual(persisted["rift"]["id"], latest["rift"]["id"])
        self.assertNotEqual(persisted["rift"]["id"], opened["id"])
        self.assertEqual(persisted["history"][-1]["id"], opened["id"])

    def test_player_write_paths_have_serialized_persistence_boundary(self):
        source = inspect.getsource(self.main.ZhutianPlugin)
        for name in ("handle_rift_enter", "_rift_explore", "handle_rift_out"):
            start = source.index("async def " + name)
            end = source.find("\n    async def ", start + 1)
            body = source[start:] if end < 0 else source[start:end]
            self.assertIn("self.db.transaction", body, name)
            self.assertIn("save_rift", body, name)
            self.assertTrue(
                "get_rift" in body or "_rift_ensure_locked" in body,
                f"{name} must reload current world state within its serialized operation",
            )
            read_at = min(
                pos for marker in ("get_rift", "_rift_ensure_locked")
                if (pos := body.find(marker)) >= 0
            )
            lock_at = body.rfind("async with self._rift_lock", 0, read_at)
            transaction_at = body.rfind("async with self.db.transaction", 0, read_at)
            self.assertGreaterEqual(
                max(lock_at, transaction_at), 0,
                f"{name} must read the shared state under the rift lock or database transaction",
            )


if __name__ == "__main__":
    unittest.main()
