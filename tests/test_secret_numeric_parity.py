from __future__ import annotations

import asyncio
import random
from functools import lru_cache
from types import SimpleNamespace
from unittest.mock import patch

from core import battle, secret
from core.combat import Fighter
from core.player import PlayerDoc
from tests.plugin_test_support import PLUGIN_ROOT, load_plugin_entrypoint


def test_named_dungeon_monster_factory_uses_fixed_enemy_instead_of_player_mirror():
    session = secret.Session(place="永恒海尽头", factor=3.2, dungeon="永恒海尽头")
    player = battle.Unit("道友", 10**10, 10**10, 10**15, 0.0)
    fixed_enemy = battle.Unit("原表怪物", 700, 800, 900, 0.1)
    fixed_fighter = Fighter("原表怪物", 700, 800, 900, 900, bao=0.1)
    calls = []

    def factory(floor, is_elite, _rng):
        calls.append((floor, is_elite))
        return fixed_enemy, fixed_fighter

    with patch.object(secret, "roll_encounter", return_value="monster"), \
            patch.object(secret, "run_1v1", return_value=SimpleNamespace(
                winner=0, log=["胜利"], a_hp=10**15, b_hp=0)) as run:
        updated, _me, _text, fled = secret.explore(
            session, (10**10, 10**10, 10**15), player, [],
            random.Random(7), monster_factory=factory)

    assert not fled
    assert updated.floor == 1
    assert calls == [(1, False)]
    foe = run.call_args.args[1]
    assert (foe.atk, foe.defense, foe.hp_max) == (700, 800, 900)


def test_original_monster_location_mapping_includes_maintained_low_tier_places():
    assert secret.original_monster_table("九寨沟") == "item/怪物/怪物列表筑基"
    assert secret.original_monster_table("灵通山") == "item/怪物/怪物列表筑基"


def test_named_dungeon_factory_loads_original_enemy_row_and_preserves_its_stats():
    plugin, _metadata, _filters = load_plugin_entrypoint(
        "numeric_named_dungeon_plugin")
    host = plugin.ZhutianPlugin.__new__(plugin.ZhutianPlugin)
    host.content = plugin.ContentStore(plugin.PLUGIN_DIR / "data")
    host.item_index = {}
    host._dynamic_battle_skill_rows = []
    found = plugin.dungeon.find("永恒海尽头", host.content.table)
    assert found is not None

    seed = 19
    expected = secret.original_monster(
        "永恒海尽头", random.Random(seed), host.content.table)
    factory = host._named_dungeon_monster_factory(found[0])
    built = factory(1, False, random.Random(seed))

    assert expected is not None and built is not None
    unit, fighter = built
    assert unit.name == expected["名号"]
    assert (unit.atk, unit.defense, unit.hp) == (
        int(expected["攻击"]), int(expected["防御"]), int(expected["当前血量"]))
    assert (fighter.atk, fighter.defense, fighter.hp_max) == (
        int(expected["攻击"]), int(expected["防御"]),
        int(expected.get("血量上限", expected["当前血量"])))


def test_sect_session_forces_guard_boss_every_fifth_layer_and_applies_sect_factor():
    session = secret.Session(place="试炼宗门·宗门秘境", floor=4,
                             factor=2.9, sect_name="试炼宗门")
    player = battle.Unit("宗门弟子", 1000, 1000, 10_000, 0.0)
    factors = []

    def make_guard(_place, _floor, _base, _rng, **kwargs):
        factors.append(kwargs.get("factor_override"))
        return battle.Unit("宗门守关Boss", 10, 10, 10, 0.0)

    with patch.object(secret, "roll_encounter", return_value="calm"), \
            patch.object(secret, "make_monster", side_effect=make_guard), \
            patch.object(secret, "run_1v1", return_value=SimpleNamespace(
                winner=0, log=["胜利"], a_hp=9000, b_hp=0)):
        updated, _me, _text, fled = secret.explore(
            session, (1000, 1000, 10_000), player, [], random.Random(8),
            sect_mode=bool(session.sect_name))

    assert not fled
    assert updated.floor == 5
    assert factors == [secret.SECT_GUARD_FACTOR]


@lru_cache(maxsize=1)
def _main_module():
    module, _metadata, _filters = load_plugin_entrypoint(
        "numeric_named_dungeon_plugin")
    return module


def test_named_dungeon_factory_loads_original_enemy_row_and_preserves_its_stats():
    main = _main_module()
    host = main.ZhutianPlugin.__new__(main.ZhutianPlugin)
    host.content = main.ContentStore(PLUGIN_ROOT / "data")
    host.item_index = {}
    host._dynamic_battle_skill_rows = []
    found = main.dungeon.find("永恒海尽头", host.content.table)
    assert found is not None

    seed = 19
    expected = secret.original_monster(
        "永恒海尽头", random.Random(seed), host.content.table)
    factory = host._named_dungeon_monster_factory(found[0])
    built = factory(1, False, random.Random(seed))

    assert expected is not None and built is not None
    unit, fighter = built
    assert unit.name == expected["名号"]
    assert (unit.atk, unit.defense, unit.hp) == (
        int(expected["攻击"]), int(expected["防御"]), int(expected["当前血量"]))
    assert (fighter.atk, fighter.defense, fighter.hp_max) == (
        int(expected["攻击"]), int(expected["防御"]),
        int(expected.get("血量上限", expected["当前血量"])))


class _Event:
    @staticmethod
    def plain_result(text):
        return text


class _WorstAffixRng:
    @staticmethod
    def choice(values):
        return "远古的" if values is secret.MONSTER_PREFIX else "妖狼"

    @staticmethod
    def random():
        return 0.5


def test_procedural_depth_affix_saturates_and_elite_keeps_twenty_percent_bonus():
    expected_location_factors = (0.6, 0.75, 0.9, 1.05)
    for (place, _entry), expected in zip(
            secret.PLACES.items(), expected_location_factors):
        monster = secret.make_monster(
            place, 9, (1000, 1000, 1000), _WorstAffixRng(), elite=True,
            factor_override=expected)
        expected_stat = int(1000 * (
            (expected * secret.PROCEDURAL_DEPTH_AFFIX_SCALE_CAP) * secret.ELITE_MULT))
        assert (monster.atk, monster.defense, monster.hp) == (
            expected_stat, expected_stat, expected_stat)
    assert tuple(secret.place_factor(place) for place in secret.PLACES) == (
        0.6, 1.0, 1.8, 3.0)

    # The sect guardian uses a separate bounded combat multiplier instead of
    # multiplying an already-high sect location factor by three.
    monster = secret.make_monster(
        "试炼宗门·宗门秘境", 9, (1000, 1000, 1000), _WorstAffixRng(),
        elite=False, factor_override=secret.SECT_GUARD_FACTOR)
    expected_stat = int(1000 * (secret.SECT_GUARD_FACTOR
                               * secret.PROCEDURAL_DEPTH_AFFIX_SCALE_CAP))
    assert (monster.atk, monster.defense, monster.hp) == (
        expected_stat, expected_stat, expected_stat)


def test_sect_secret_entry_persists_sect_marker_used_by_fifth_layer_guard():
    async def run():
        plugin, _metadata, _filters = load_plugin_entrypoint(
            "numeric_sect_secret_test_plugin")
        host = plugin.ZhutianPlugin.__new__(plugin.ZhutianPlugin)
        doc = PlayerDoc(uid="sect-player", name="宗门弟子", ext={"sect": "试炼宗门"})
        saved = []

        async def require_player(_event):
            return doc, None

        async def get_sect(_name):
            return {"level": 3}

        async def save_player(record):
            saved.append(record)

        host._allowed = lambda _event: True
        host._require_player = require_player
        host._session = plugin.ZhutianPlugin._session.__get__(host)
        host._hp_pair = lambda _doc: (100, 100)
        host.db = SimpleNamespace(get_sect=get_sect, save_player=save_player)

        replies = [reply async for reply in host.handle_sect_secret(_Event())]

        assert replies
        assert saved
        assert saved[0]["ext"]["explore"]["sect_name"] == "试炼宗门"
        assert host._session(PlayerDoc(**saved[0])).sect_name == "试炼宗门"

    asyncio.run(run())
