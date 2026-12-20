import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from core import plane, rift
from core.player import PlayerDoc
from tests.plugin_test_support import load_plugin_entrypoint


class _ZeroRng:
    @staticmethod
    def random():
        return 0.0

    @staticmethod
    def randrange(_length):
        return 0


class _Event:
    @staticmethod
    def plain_result(text):
        return str(text)


def test_failed_strong_route_reports_battle_result_without_chance_claim():
    now = 1_700_000_123.0
    state, opened, _ = rift.admin_open({}, now, _ZeroRng(), "仙界")
    doc = PlayerDoc(uid="strong-route", name="强攻修士", realm_index=63)
    current = plane.state_of(doc)
    current["current"] = opened["plane"]
    current["coords"][opened["plane"]] = {"x": opened["x"], "y": opened["y"]}
    joined, _ = rift.join(state, doc, now)
    assert joined

    with patch.object(rift.battle, "spar_full", return_value=(1, ["守卫反击"], 70, 90)):
        ok, message = rift.explore(
            state, doc, "强攻",
            {"atk": 100, "defense": 100, "hp": 100, "hp_cur": 100, "bao": 0.0},
            _ZeroRng(), now,
        )

    assert ok
    assert "战斗未能击破裂界守卫" in message
    assert "成功率" not in message
    assert "远征失败" in message


def test_strong_route_low_health_gate_keeps_expedition_and_skips_battle():
    async def run():
        plugin, _metadata, _filters = load_plugin_entrypoint(
            "numeric_rift_gate_plugin")
        host = plugin.ZhutianPlugin.__new__(plugin.ZhutianPlugin)
        doc = PlayerDoc(uid="low-health-rift", name="重伤道友")
        host._allowed = lambda _event: True

        async def require_player(_event):
            return doc, None

        async def get_rift():
            return {"rift": {"active": True}}

        async def settle(_g, _doc, _now):
            return None

        host._require_player = require_player
        host.db = SimpleNamespace(get_rift=get_rift)
        host._rift_lock = asyncio.Lock()
        host._rift_settle = settle
        host._stats = lambda _doc: SimpleNamespace(
            atk=100, defense=100, hp=100, bao=0.0)
        host._hp_pair = lambda _doc: (10, 100)
        host._rift_guardian_average = lambda: (_ for _ in ()).throw(
            AssertionError("low-health gate must run before sample construction"))

        replies = [reply async for reply in host._rift_explore(_Event(), "强攻")]
        assert any("当前气血不足" in str(reply) for reply in replies)
        assert doc.ext.get("rift") is None

    asyncio.run(run())
