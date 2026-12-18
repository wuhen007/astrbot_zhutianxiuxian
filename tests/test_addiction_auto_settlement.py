import copy
from contextlib import asynccontextmanager
import importlib
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


PLUGIN = Path(__file__).resolve().parents[1]


def _load_plugin_main():
    package_name = "addiction_auto_plugin"
    for name in list(sys.modules):
        if name == package_name or name.startswith(package_name + "."):
            sys.modules.pop(name, None)
    package = types.ModuleType(package_name)
    package.__path__ = [str(PLUGIN)]
    package.__package__ = package_name
    sys.modules[package_name] = package
    importlib.import_module(package_name + ".core")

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
    name = package_name + ".main"
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "main.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    module.__package__ = package_name
    sys.modules[name] = module
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class AddictionAutomaticSettlementTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = _load_plugin_main()

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addAsyncCleanup(self._cleanup_temp)
        self.db = self.main.DataBase(Path(self.temp.name) / "addiction.sqlite")
        await self.db.connect()
        self.plugin = self.main.ZhutianPlugin.__new__(self.main.ZhutianPlugin)
        self.plugin.db = self.db
        self.plugin.drop_pool = []

        @asynccontextmanager
        async def player_lock(_uid):
            yield

        self.plugin._pl_lock = player_lock
        self.plugin._stats = lambda _doc: SimpleNamespace(
            atk=100, defense=50, hp=100, bao=0.0, speed=100,
            crit_damage=None, action_bar=0)
        self.plugin._hp_pair = lambda _doc: (100, 100)
        self.notifications = []

        async def notify(rec, text):
            self.notifications.append((copy.deepcopy(dict(rec)), text))
            return True

        self.plugin._notify_addiction_result = notify

    async def _cleanup_temp(self):
        await self.db.close()
        self.temp.cleanup()

    async def _create_addiction(self, *, rounds: int, group_id: str = "group-1"):
        now = 10_000.0
        rec = self.main.addict.make("青冥山", 1, now=now)
        rec.update({
            "rounds": rounds,
            "total_count": rounds,
            "end": now + rounds * 60,
            "end_time": now + rounds * 60,
            "interval": 60.0,
            "next_settle_time": now + 60,
            "platform_id": "test-platform",
            "group_id": group_id,
            "user_id": "player-1",
        })
        doc = self.main.PlayerDoc(
            uid="player-1", name="测试道友", stones=100, exp=5,
            state="沉迷中", state_start=now,
            ext={"hp": 100, "xueqi": 2, "addiction": rec})
        await self.db.save_player(doc.model_dump())
        return rec

    @staticmethod
    def _round_result(rec, hp, now, *, status, stone_gain):
        out = copy.deepcopy(dict(rec))
        next_count = int(out.get("settled_count", 0)) + 1
        out["done"] = next_count
        out["settled_count"] = next_count
        out["stones"] = int(out.get("stones", 0)) + stone_gain
        out["exp"] = int(out.get("exp", 0)) + 20
        out["xiuwei_gained"] = out["exp"]
        out["xueqi_gained"] = int(out.get("xueqi_gained", 0)) + 7
        items = dict(out.get("items_gained") or {})
        items["灵草"] = int(items.get("灵草", 0)) + 1
        out["items"] = dict(items)
        out["items_gained"] = dict(items)
        out["status"] = status
        out["deaths"] = int(out.get("deaths", 0)) + (status == "died")
        out["death_count"] = out["deaths"]
        out["log"] = list(out.get("log") or []) + [status]
        if status in ("completed", "died"):
            out["end"] = now
            out["end_time"] = now
            out["settled_at"] = now
        delta = {
            "stones": stone_gain, "exp": 20, "xueqi": 7,
            "items": {"灵草": 1}, "fled": status == "died", "log": status,
        }
        return out, max(0, hp - 10), delta

    async def test_expiration_credits_rewards_and_notifies_only_once(self):
        rec = await self._create_addiction(rounds=2)
        calls = []

        def simulate_round(working, _base, hp, _bao, _pool, _rng, now, **_kwargs):
            calls.append(working["settled_count"] + 1)
            status = "completed" if calls[-1] == 2 else "running"
            return self._round_result(working, hp, now, status=status,
                                      stone_gain=10 * calls[-1])

        with patch.object(self.main.addict, "simulate_round", side_effect=simulate_round):
            settled, text = await self.plugin._settle_ordinary_addiction(
                "player-1", rec["end"], notify=True)
            duplicate, _ = await self.plugin._settle_ordinary_addiction(
                "player-1", rec["end"], notify=True)

        player = await self.db.get_player("player-1")
        self.assertTrue(settled)
        self.assertFalse(duplicate)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(player["stones"], 130)
        self.assertEqual(player["exp"], 45)
        self.assertEqual(player["ext"]["xueqi"], 16)
        self.assertEqual(player["state"], "空闲")
        self.assertNotIn("addiction", player["ext"])
        self.assertEqual(await self.db.get_inventory("player-1"), {"灵草": 2})
        self.assertEqual(player["ext"]["addiction_history"][0]["status"], "completed")
        self.assertIn("已完成", text)
        self.assertEqual(len(self.notifications), 1)
        self.assertEqual(self.notifications[0][0]["user_id"], "player-1")

    async def test_battle_loss_keeps_round_rewards_stops_queue_and_notifies(self):
        rec = await self._create_addiction(rounds=5, group_id="group-loss")
        calls = []

        def simulate_round(working, _base, hp, _bao, _pool, _rng, now, **_kwargs):
            calls.append(working["settled_count"] + 1)
            status = "died" if calls[-1] == 2 else "running"
            return self._round_result(working, hp, now, status=status,
                                      stone_gain=10 * calls[-1])

        with patch.object(self.main.addict, "simulate_round", side_effect=simulate_round):
            settled, text = await self.plugin._settle_ordinary_addiction(
                "player-1", rec["end"], notify=True)

        player = await self.db.get_player("player-1")
        self.assertTrue(settled)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(player["stones"], 130)
        self.assertEqual(player["exp"], 45)
        self.assertEqual(player["ext"]["xueqi"], 16)
        self.assertEqual(player["ext"]["hp"], 80)
        self.assertEqual(player["state"], "空闲")
        self.assertNotIn("addiction", player["ext"])
        self.assertEqual(await self.db.get_inventory("player-1"), {"灵草": 2})
        history = player["ext"]["addiction_history"][0]
        self.assertEqual(history["status"], "died")
        self.assertEqual(history["settled_count"], 2)
        self.assertEqual(history["items_gained"], {"灵草": 2})
        self.assertIn("战败中断", text)
        self.assertEqual(len(self.notifications), 1)
        self.assertEqual(self.notifications[0][0]["group_id"], "group-loss")

    async def test_group_notification_mentions_the_originating_player(self):
        sent = []

        class Context:
            async def send_message(self, session, message):
                sent.append((session, message))

        async def can_push(_platform, _group):
            return None

        self.plugin.context = Context()
        self.plugin._qq_group_can_push = can_push
        self.plugin._remember_qq_group_scene = lambda *_args: None
        rec = {"platform_id": "test-platform", "group_id": "group-1",
               "user_id": "player-1"}

        astrbot = types.ModuleType("astrbot")
        astrbot.__path__ = []
        api = types.ModuleType("astrbot.api")
        api.__path__ = []
        event_module = types.ModuleType("astrbot.api.event")
        event_module.MessageChain = lambda chain: SimpleNamespace(chain=chain)
        component_module = types.ModuleType("astrbot.api.message_components")

        class At:
            def __init__(self, qq):
                self.qq = qq

        component_module.At = At
        component_module.Plain = lambda text: SimpleNamespace(text=text)
        api.event = event_module
        api.message_components = component_module
        astrbot.api = api
        with patch.dict(sys.modules, {
                "astrbot": astrbot, "astrbot.api": api,
                "astrbot.api.event": event_module,
                "astrbot.api.message_components": component_module}):
            sent_ok = await self.main.ZhutianPlugin._notify_addiction_result(
                self.plugin, rec, "测试结算")

        self.assertTrue(sent_ok)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "test-platform:GroupMessage:group-1")
        self.assertEqual(type(sent[0][1].chain[0]).__name__, "At")
        self.assertEqual(getattr(sent[0][1].chain[0], "qq", None), "player-1")


if __name__ == "__main__":
    unittest.main()
