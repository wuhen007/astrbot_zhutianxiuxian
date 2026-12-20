from __future__ import annotations

from functools import lru_cache
from types import SimpleNamespace

from core.calamity import average_stats
from core.player import PlayerDoc
from tests.plugin_test_support import load_plugin_entrypoint


@lru_cache(maxsize=1)
def _main_module():
    module, _metadata, _filters = load_plugin_entrypoint(
        "numeric_sample_filter_plugin")
    return module


def test_calamity_average_excludes_explicit_test_only_rows():
    average = average_stats([
        {"atk": 10, "defense": 20, "hp": 100, "bao": 0.1},
        {"atk": 1_000_000, "defense": 2_000_000, "hp": 10**15,
         "bao": 1.0, "test_only": True},
    ])

    assert average["samples"] == 1
    assert average["atk"] == 10
    assert average["hp"] == 100


async def _guardian_average_with_test_account():
    main = _main_module()
    host = main.ZhutianPlugin.__new__(main.ZhutianPlugin)
    host.db = SimpleNamespace(all_players=lambda: _players())
    host._stats = lambda doc: SimpleNamespace(
        atk=100 if doc.uid == "normal" else 1_000_000,
        defense=200 if doc.uid == "normal" else 2_000_000,
        hp=1_000 if doc.uid == "normal" else 10**15,
        bao=0.1, speed=100, crit_damage=1.5,
    )

    result = await host._rift_guardian_average()
    return result


async def _players():
    return [
        PlayerDoc(uid="normal", realm_index=1, ext={}).model_dump(),
        PlayerDoc(uid="e2e-account", realm_index=63,
                  ext={"test_only": True}).model_dump(),
    ]


def test_rift_guardian_average_ignores_marked_test_only_accounts():
    import asyncio

    result = asyncio.run(_guardian_average_with_test_account())
    assert result["samples"] == 1
    assert result["hp"] == 1_000


def test_healing_after_meditation_to_half_is_affordable_for_report_snapshot():
    import asyncio

    async def run():
        main = _main_module()
        host = main.ZhutianPlugin.__new__(main.ZhutianPlugin)
        hp_max = 1_769_866_364_851_760
        doc = PlayerDoc(uid="heal-numeric", name="重伤修士",
                        stones=974_388_080_373, ext={"hp": 0})
        saved = []

        async def require_player(_event):
            return doc, None

        async def save_player(record):
            saved.append(record)

        host._allowed = lambda _event: True
        host._require_player = require_player
        host._hp_pair = lambda current: (int(current.ext.get("hp", hp_max)), hp_max)
        host.db = SimpleNamespace(save_player=save_player)
        event = SimpleNamespace(plain_result=lambda text: str(text))

        first = [reply async for reply in host.handle_heal(event)]
        assert any("灵石不足" in reply for reply in first)
        assert any("恢复至上限 50%" in reply for reply in first)

        doc.ext["hp"] = hp_max // 2
        second = [reply async for reply in host.handle_heal(event)]
        assert any("气血尽复" in reply for reply in second)
        assert saved
        assert saved[-1]["stones"] > 0
        expected_cost = (hp_max - hp_max // 2 + 999) // 1000
        assert 974_388_080_373 - expected_cost == saved[-1]["stones"]

    asyncio.run(run())
