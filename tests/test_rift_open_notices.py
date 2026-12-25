import asyncio
from contextlib import asynccontextmanager
import importlib
import importlib.util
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
    """Import the real entrypoint and decorators under an isolated package name."""
    from unittest.mock import patch

    class _Filter:
        EventMessageType = SimpleNamespace(ALL=0)

        @staticmethod
        def _decorator(*_args, **_kwargs):
            return lambda fn: fn

        command = regex = button_action = event_message_type = _decorator

    class _Button:
        class Style:
            DEFAULT = 0
            SUCCESS = 1

        class CallbackAction:
            def __init__(self, data=None):
                self.data = data

        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class _ActionRow:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class _Plain:
        def __init__(self, text):
            self.text = text

    astrbot = types.ModuleType("astrbot")
    astrbot.__path__ = []
    api = types.ModuleType("astrbot.api")
    api.__path__ = []
    api.AstrBotConfig = dict
    api.logger = SimpleNamespace(debug=lambda *_: None, info=lambda *_: None,
                                 warning=lambda *_: None, error=lambda *_: None)
    event = types.ModuleType("astrbot.api.event")
    event.AstrMessageEvent = object
    event.filter = _Filter()
    star = types.ModuleType("astrbot.api.star")
    star.Context = object
    star.Star = type("Star", (), {})
    star.StarTools = SimpleNamespace()
    star.register = lambda *_args, **_kwargs: lambda cls: cls
    components = types.ModuleType("astrbot.api.message_components")
    components.ActionRow = _ActionRow
    components.Button = _Button
    components.Plain = _Plain
    api.event = event
    api.star = star
    api.message_components = components
    astrbot.api = api
    modules = {"astrbot": astrbot, "astrbot.api": api,
               "astrbot.api.event": event, "astrbot.api.star": star,
               "astrbot.api.message_components": components}
    package_name = "rift_parity_plugin"
    for name in list(sys.modules):
        if name == package_name or name.startswith(package_name + "."):
            sys.modules.pop(name, None)
    package = types.ModuleType(package_name)
    package.__path__ = [str(PLUGIN)]
    package.__package__ = package_name
    sys.modules[package_name] = package
    importlib.import_module(package_name + ".core")
    name = package_name + ".main"
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "main.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    module.__package__ = package_name
    sys.modules[name] = module
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class _Seq:
    def random(self):
        return 0.0

    def randrange(self, length):
        return 0


class _Event:
    is_admin = True

    def __init__(self, text="", platform_name=""):
        self.text = text
        self.platform_name = platform_name

    def get_message_str(self):
        return self.text

    def get_platform_name(self):
        return self.platform_name

    def get_group_id(self):
        return "test-group"

    def get_sender_id(self):
        return "rift-player"

    def plain_result(self, text):
        return str(text)


class RiftOriginalParityTests(unittest.IsolatedAsyncioTestCase):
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
        self.host = self.main.ZhutianPlugin.__new__(self.main.ZhutianPlugin)
        self.host.db = self.db
        self.host._player_locks = self.main.PlayerLockPool()
        self.host._rift_lock = asyncio.Lock()
        self.host._allowed = lambda _event: True
        self.host._adm_ok = lambda _event: True
        self.host._adm_deny = lambda: "denied"
        self.host._adm_note = self._adm_note
        self.host._msg_of = lambda event: event.text
        self.host._night_quiet = lambda _now: False
        self.host._push_to_subscribers = self._push
        self.host._era_state = self._era_state
        self.host._last_tick = 1_700_000_000.0
        self.era = {"years_total": 2000, "last_tick": 1_699_999_000.0}
        self.notes = []

    async def _cleanup_tmp(self):
        await self.db.close()
        self.tmp.cleanup()

    async def _push(self, category, text):
        self.pushed.append((category, text))

    async def _adm_note(self, _event, text):
        self.notes.append(text)

    async def _era_state(self):
        return dict(self.era)

    async def _ensure(self, now):
        with patch.object(self.rift, "ensure", side_effect=self._deterministic_ensure):
            return await self.host._rift_ensure(now)

    def _deterministic_ensure(self, state, now, _rng, world_year=None):
        return self._ensure_original(state, now, _Seq(), world_year=world_year)

    async def test_world_year_open_saves_one_rift_and_notifies_once(self):
        self._ensure_original = self.rift.ensure
        now = 1_700_000_123.0
        state = await self._ensure(now)
        self.assertEqual(len(self.rift.active_rifts(state, now)), 1)
        self.assertEqual(len(state["rifts"]), 1)
        self.assertIn(state["rifts"][0]["plane"], self.rift.PLANES)
        self.assertEqual(len(self.pushed), 1)
        self.assertIn("#进入裂界", self.pushed[0][1])
        self.assertIn("#巡界签到", self.pushed[0][1])
        self.assertFalse(self.db.conn.in_transaction)
        persisted = await self.db.get_rift()
        self.assertEqual(persisted["rifts"], state["rifts"])

        await self._ensure(now + 60)
        self.assertEqual(len(self.rift.active_rifts(await self.db.get_rift(), now + 60)), 1)
        self.assertEqual(len(self.pushed), 1, "同一世界年边界不能重复推送")

    async def test_refresh_waits_five_minutes_after_even_hour_era_tick(self):
        self._ensure_original = self.rift.ensure
        now = 1_700_000_123.0
        self.era["last_tick"] = now - 60
        early = await self._ensure(now)
        self.assertEqual(early["rifts"], [])
        self.assertEqual(early["last_check_world_year"], 0)

        opened = await self._ensure(now + 301)
        self.assertEqual(len(self.rift.active_rifts(opened, now + 301)), 1)
        self.assertEqual(opened["last_check_world_year"], 2000)

    async def test_manual_open_remains_active_across_world_year_refresh(self):
        self._ensure_original = self.rift.ensure
        now = 1_700_000_123.0
        state, manual, _message = self.rift.admin_open({}, now, _Seq(), "仙界")
        await self.db.save_rift(state)
        self.era["years_total"] = 4000
        current = await self._ensure(now + 10)
        self.assertTrue(any(item["id"] == manual["id"]
                            for item in self.rift.active_rifts(current, now + 10)))

    async def test_admin_close_immediately_settles_all_active_players(self):
        now = 1_700_000_123.0
        state, opened, _message = self.rift.admin_open({}, now, _Seq(), "仙界")
        await self.db.save_rift(state)
        doc = self.PlayerDoc(uid="rift-player", name="裂界道友")
        doc.ext["plane"] = {
            "current": "仙界",
            "coords": {"仙界": {"x": opened["x"], "y": opened["y"]}},
        }
        self.assertTrue(self.rift.join(state, doc, now, has_pass=False)[0])
        await self.db.save_rift(state)
        await self.db.save_player(doc.model_dump())

        event = _Event("#关闭裂界")
        with patch.object(self.main.time, "time", return_value=now):
            replies = [reply async for reply in self.host.handle_rift_admin(event)]

        self.assertTrue(any("已关闭裂界" in reply for reply in replies))
        saved = self.PlayerDoc(**(await self.db.get_player("rift-player")))
        self.assertIsNone(saved.ext.get("rift"))
        self.assertEqual(saved.ext.get("rift_last", {}).get("status"), "expired")

    async def test_player_mutating_rift_handlers_share_player_lock(self):
        entered = []

        @asynccontextmanager
        async def player_lock(uid):
            entered.append(str(uid))
            yield

        self.host._pl_lock = player_lock
        self.host._allowed = lambda _event: False
        event = _Event(platform_name="qq_official")
        handlers = (
            self.host.handle_rift,
            self.host.handle_rift_enter,
            self.host.handle_rift_stable,
            self.host.handle_rift_loot,
            self.host.handle_rift_force,
            self.host.handle_rift_out,
            self.host.handle_rift_exchange,
        )

        for handler in handlers:
            async for _reply in handler(event):
                pass

        self.assertEqual(entered, ["rift-player"] * len(handlers))

    async def test_join_checks_exact_coordinate_first_entry_is_free_and_reentry_debits_pass_atomically(self):
        now = 1_700_000_123.0
        state, opened, _message = self.rift.admin_open({}, now, _Seq(), "仙界")
        await self.db.save_rift(state)
        doc = self.PlayerDoc(uid="rift-player", name="巡界道友")
        doc.ext["plane"] = {
            "current": "仙界",
            "coords": {"仙界": {"x": opened["x"] + 1, "y": opened["y"]}},
        }
        await self.db.save_player(doc.model_dump())

        async def require_player(_event):
            row = await self.db.get_player("rift-player")
            return self.PlayerDoc(**row), None

        async def find_player(_event):
            row = await self.db.get_player("rift-player")
            return self.PlayerDoc(**row) if row else None

        async def smart(event, text, _title):
            yield event.plain_result(text)

        self.host._require_player = require_player
        self.host._find_player = find_player
        self.host._smart = smart
        event = _Event("#进入裂界")

        with patch.object(self.main.time, "time", return_value=now):
            wrong = [reply async for reply in self.host.handle_rift_enter(event)]
            self.assertTrue(any("精确坐标" in reply for reply in wrong))
            self.assertIsNone((await self.db.get_player("rift-player"))["ext"].get("rift"))

            doc.ext["plane"]["coords"]["仙界"] = {"x": opened["x"], "y": opened["y"]}
            await self.db.save_player(doc.model_dump())
            first_entry = [reply async for reply in self.host.handle_rift_enter(event)]
            self.assertTrue(any("首次免费" in reply for reply in first_entry), first_entry)
        self.assertNotIn("巡界玉符", await self.db.get_inventory("rift-player"))
        saved = self.PlayerDoc(**(await self.db.get_player("rift-player")))
        self.assertEqual(saved.ext["rift"]["id"], opened["id"])

        # A settled expedition may be reopened only with a pass; the old run is kept in history.
        state = await self.db.get_rift()
        previous = dict(saved.ext["rift"])
        previous.update({"status": "cleared", "settled": True})
        state["rifts"][0]["expeditions"]["rift-player"] = previous
        saved.ext["rift"] = None
        saved.ext["rift_last"] = {"id": opened["id"], "status": "cleared"}
        await self.db.save_rift(state)
        await self.db.save_player(saved.model_dump())

        with patch.object(self.main.time, "time", return_value=now):
            no_pass = [reply async for reply in self.host.handle_rift_enter(event)]
            self.assertTrue(any("再次进入需消耗" in reply for reply in no_pass), no_pass)
            await self.db.add_items("rift-player", {"巡界玉符": 1})
            with patch.object(self.main, "_uk_avail", return_value=False):
                entered = [reply async for reply in self.host.handle_rift_enter(event)]
        self.assertTrue(any("重入消耗巡界玉符" in reply for reply in entered))
        self.assertNotIn("巡界玉符", await self.db.get_inventory("rift-player"))
        saved = self.PlayerDoc(**(await self.db.get_player("rift-player")))
        self.assertEqual(saved.ext["rift"]["id"], opened["id"])
        state = await self.db.get_rift()
        self.assertEqual(len(state["rifts"][0]["expedition_history"]["rift-player"]), 1)

    async def test_exchange_controls_are_separate_from_exploration_routes(self):
        now = 1_700_000_123.0
        state, opened, _message = self.rift.admin_open({}, now, _Seq(), "仙界")
        await self.db.save_rift(state)
        doc = self.PlayerDoc(uid="rift-controls", name="巡界道友")
        self.host._kb = lambda _event, text, *rows: (text, rows)
        with patch.object(self.main, "_uk_avail", return_value=True), \
                patch.object(self.main.time, "time", return_value=now):
            before_clear = [reply async for reply in self.host._rift_controls(
                _Event(platform_name="qq_official"), doc, "handle_rift")]
        self.assertEqual(len(before_clear), 1)
        self.assertFalse(any(reply[0] == "界源兑换" for reply in before_clear))

        doc.ext["rift_last"] = {"id": opened["id"], "name": opened["name"],
                                "status": "cleared", "source": 12}
        with patch.object(self.main, "_uk_avail", return_value=True), \
                patch.object(self.main.time, "time", return_value=now):
            after_clear = [reply async for reply in self.host._rift_controls(
                _Event(platform_name="qq_official"), doc, "handle_rift")]
        self.assertGreaterEqual(len(after_clear), 2)
        exchange_reply = next(reply for reply in after_clear if reply[0] == "界源兑换")
        self.assertFalse(any("稳阵" in reply[0] and "界源兑换" in reply[0]
                             for reply in after_clear))
        button = exchange_reply[1][0].buttons[0]
        self.assertEqual(button.action.data["act"], "rift.input")
        self.assertEqual(button.action.data["a1"], self.main.CMD_RIFT_EXCHANGE)
        self.assertEqual(self.main._qq_button_command(button.action.data),
                         self.main.CMD_RIFT_EXCHANGE)


if __name__ == "__main__":
    unittest.main()
