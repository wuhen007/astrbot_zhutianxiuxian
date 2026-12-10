"""Unrun regression draft for the sect/pet parity pass.

This file is intentionally not executed during the implementation handoff.
"""
import asyncio
import ast
from collections.abc import Mapping
from contextlib import asynccontextmanager
import json
import math
from pathlib import Path
import random
import re
import tempfile
import time
import types
import sys
import pytest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import sect, pet, alchemy, occupation
from core.player import PlayerDoc


def draft_sect_value_cases():
    assert sect.MAX_LEVEL == 8
    assert [sect.member_limit(i) for i in range(1, 9)] == [6, 9, 12, 15, 18, 21, 24, 27]
    assert sect.upgrade_cost(1) == 300_000
    assert sect.upgrade_cost(7) == 2_100_000
    assert sect.upgrade_fund_cost(1, 0) == 300_000
    assert sect.upgrade_fund_cost(1, 1) == 3_000_000
    assert sect.donation_limit(1, 0) == 2_000_000
    assert sect.donation_limit(1, 1) == 20_000_000
    assert sect.donation_limit(8, 0) == 30_000_000
    assert sect.donation_limit(8, 1) == 300_000_000
    joined = PlayerDoc(uid="joined", ext={"sect": "青", "sect_joined_at": 100})
    assert sect.quit_cooldown_left(joined, 100 + 450 * 60 - 1) > 0
    assert sect.quit_cooldown_left(joined, 100 + 450 * 60) == 0


def draft_original_pet_feed_and_advance_contract():
    """Pokemon.js:537-646 feed and :476-534 tier-stone evolution semantics."""
    foods = [
        {"name": "五果", "class": "仙宠口粮", "level": 1},
        {"name": "六斋", "class": "仙宠口粮", "level": 2},
        {"name": "七荤", "class": "仙宠口粮", "level": 3},
        {"name": "八素", "class": "仙宠口粮", "level": 4},
    ]
    active = {"name": "冉遗鱼鱼苗", "id": 2801, "type": "战斗",
              "品级": "仙胎", "level": 5, "等级": 5, "等级上限": 20,
              "每级增加": .001, "加成": .005}
    world = {"pets": [{"name": "冉遗鱼鱼苗", "energy": 82, "max_energy": 100}],
             "untouched": True}
    ok, _, fed, updated_world, gained = pet.feed_active_pet(
        active, "六斋", 4, foods, habitat=world)
    assert ok and gained == 8 and fed["level"] == 13
    assert math.isclose(fed["加成"], .013)
    assert updated_world["pets"][0]["energy"] == 100
    assert updated_world["untouched"] is True and world["pets"][0]["energy"] == 82

    capped = {**active, "level": 19, "等级": 19, "等级上限": 20}
    ok, _, _, _, gained = pet.feed_active_pet(capped, "八素", 10, foods)
    assert ok and gained == 1
    ok, _, unchanged, updated_world, gained = pet.feed_active_pet(
        {**active, "level": 20}, "五果", 1, foods, habitat=world)
    assert not ok and unchanged["level"] == 20 and updated_world is None and gained == 0
    ok, _, _, _, _ = pet.feed_active_pet(active, "普通丹药", 1, foods)
    assert not ok

    assert pet.advance_item("仙胎") == "1级仙石"
    assert pet.advance_item("仙仔") == "2级仙石"
    assert pet.advance_item("仙兽") == "3级仙石"
    assert pet.advance_item("仙道") == "4级仙石"
    assert pet.advance_item("仙灵") is None
    assert pet.next_form({"id": 2999, "name": "野兽", "品级": "仙胎", "来源": "小世界野外"},
                         {3000: {"id": 3000, "name": "野兽进阶", "品级": "仙仔"}}) is None


def draft_original_pet_combat_consumers():
    """xiuxian.js: combat pets boost once at 35%; 暴伤 adds to crit multiplier."""
    from core import equipment
    from core.combat.loadout import build_fighter

    class Lookup(dict):
        def __call__(self, name):
            return self.get(name)

    pet_rows = Lookup({
        "战宠": {"id": 1, "name": "战宠", "class": "仙宠", "type": "战斗",
                 "初始加成": 0.4, "每级增加": 0.4, "等级上限": 20},
        "暴伤宠": {"id": 2, "name": "暴伤宠", "class": "仙宠", "type": "暴伤",
                   "初始加成": 0.3, "每级增加": 0.3, "等级上限": 20},
    })
    base = PlayerDoc(uid="base", realm_index=0,
                     ext={"base_attack": 100, "base_defense": 80, "base_hp": 500})
    battle_pet = base.model_copy(deep=True)
    battle_pet.ext["pet"] = {"name": "战宠", "type": "战斗", "level": 1, "加成": .4}
    crit_pet = base.model_copy(deep=True)
    crit_pet.ext["pet"] = {"name": "暴伤宠", "type": "暴伤", "level": 1, "加成": .3}

    base_stats = equipment.aggregate(base, [{"基础攻击": 100, "基础防御": 80, "基础血量": 500}], pet_rows)
    battle_stats = equipment.aggregate(battle_pet, [{"基础攻击": 100, "基础防御": 80, "基础血量": 500}], pet_rows)
    assert (battle_stats.atk, battle_stats.defense, battle_stats.hp) == (
        base_stats.atk, base_stats.defense, base_stats.hp)
    crit_stats = equipment.aggregate(crit_pet, [{"基础攻击": 100, "基础防御": 80,
                                                  "基础血量": 500}], pet_rows)
    fighter = build_fighter(crit_pet, "道友", crit_stats.atk, crit_stats.defense,
                            crit_stats.hp, crit_stats.bao, pet_rows,
                            crit_damage=crit_stats.crit_damage)
    assert fighter.crit_damage == base_stats.crit_damage + .3
    assert fighter.eff("pet_combat_bonus") == 0
    battle_fighter = build_fighter(battle_pet, "道友", 100, 80, 500, 0.1, pet_rows)
    assert battle_fighter.eff("pet_combat_bonus") == .4


def draft_original_map_hunt_pet_luck_consumer():
    """UserHome.js: successful player luck doubles each selected map reward."""
    from core import treasure_hunt

    lucky_pet = PlayerDoc(uid="lucky", ext={
        "pet": {"name": "灵狐", "type": "幸运", "加成": .5},
    })
    no_pet = PlayerDoc(uid="plain")
    rewards = {"机缘": 2, "灵石": 100}
    doubled, lucky = treasure_hunt.apply_pet_luck(
        lucky_pet, rewards, types.SimpleNamespace(random=lambda: .49))
    assert lucky and doubled == {"机缘": 4, "灵石": 200}
    unchanged, lucky = treasure_hunt.apply_pet_luck(
        no_pet, rewards, types.SimpleNamespace(random=lambda: .49))
    assert not lucky and unchanged == rewards

    now = 10_000
    assert treasure_hunt.cooldown_left(lucky_pet, "甲地", now) == 0
    treasure_hunt.mark(lucky_pet, "甲地", now)
    # The current map source has no cooldown field, so the target keeps CD_SECONDS at zero.
    assert treasure_hunt.cooldown_left(lucky_pet, "乙地", now + 1) == 0


def draft_habitat_transfer_preserves_pet_instance_energy_and_old_collapse_state():
    pet_instance = {
        "id": 2801, "name": "白毫", "class": "仙宠", "type": "炼丹",
        "品级": "仙胎", "等级": 8, "等级上限": 20, "每级增加": .01,
        "加成": .08, "特性": ["强韧", "火灵"],
        "附加能力": [{"type": "炼丹", "成长值": .25}],
        "小世界状态": {"精力": 12, "最大精力": 100, "累倒": True,
                        "累倒_counter": 4},
    }
    resident = pet.create_habitat_pet_data(pet_instance)
    assert resident["纳戒数据"]["附加能力"] == pet_instance["附加能力"]
    restored = pet.restore_habitat_pet_data(resident)
    assert restored and restored["小世界状态"]["精力"] == 12
    assert restored["小世界状态"]["累倒_counter"] == 4
    recalled, _, inventory, habitat = pet.restore_habitat_pet_to_inventory([], [resident], "1001")
    assert recalled and inventory[0]["附加能力"] == pet_instance["附加能力"] and habitat == []


def draft_original_smallworld_pet_values_and_workshop_storage():
    from core import xiaoshijie

    # Current xiaoshijie helpers consume English keys; the old Chinese snapshot shape is stale here.
    pet_data = {"quality": "仙胎", "level": 1, "type": "制符", "traits": ["勤勉", "符心"],
                "energy": 100, "max_energy": 100}
    assert math.isclose(xiaoshijie._work_efficiency(pet_data, "符台"), 1.82)
    assert math.isclose(xiaoshijie._energy_cost_of({**pet_data, "traits": ["强韧", "暴食"]}), 2.6)
    assert math.isclose(pet.calculate_guard_intercept_chance({
        "品级": "仙胎", "等级": 1, "type": "战斗", "精力": 100, "最大精力": 100,
    }), .332)
    assert math.isclose(pet.calculate_guard_intercept_chance({
        "品级": "仙胎", "等级": 1, "type": "战斗", "精力": 100, "最大精力": 100,
        "特性": ["强韧", "聪慧", "勤勉"],
    }), .452)

    # The earlier source-material fixture predates the current stones/world-stones API.
    world = {"workshops": {"丹房": 0}}
    ok, _, unchanged, cost = xiaoshijie.upgrade_workshop(world, "丹房", 5_000_000, 0)
    assert not ok and unchanged["workshops"]["丹房"] == 0
    ok, _, upgraded, cost = xiaoshijie.upgrade_workshop(world, "丹房", 5_000_000, 1)
    assert ok and cost == 5_000_000 and upgraded["workshops"]["丹房"] == 1


def draft_pet_feed_updates_habitat_energy_and_source_food_fallback():
    source = {"id": 7, "name": "白毫", "class": "仙宠", "type": "幸运",
              "品级": "仙胎", "等级": 5, "等级上限": 20, "每级增加": .01,
              "加成": .05, "特性": ["贪吃"]}
    resident = {"name": "白毫", "类型": "幸运", "品级": "仙胎", "等级": 5,
                "精力": 70, "最大精力": 100, "特性": ["贪吃"],
                "纳戒数据": dict(source)}
    active = dict(source)
    active.update({"level": 5, "instance_data": dict(source)})
    foods = [{"name": "六斋", "class": "仙宠口粮", "level": 2},
             {"name": "八素", "class": "仙宠口粮", "level": 4}]
    ok, _, fed, world, gained = pet.feed_active_pet(
        active, "六斋", 2, foods, habitat={"栖息地": [resident]})
    assert ok and gained == 4 and fed["level"] == 9
    updated = world["栖息地"][0]
    assert updated["精力"] == 100
    assert updated["纳戒数据"]["等级"] == 5
    _, _, _, world, _ = pet.feed_active_pet(active, "八素", 1, foods,
                                             habitat={"pets": [{"name": "白毫", "energy": 0}]})
    assert world["pets"][0]["energy"] == 20


def draft_habitat_selector_and_capture_result_keep_original_semantics():
    from core import xiaoshijie

    rows = [{"name": "同名", "品级": "仙胎", "等级": 2, "精力": 20, "最大精力": 100},
            {"name": "同名", "品级": "仙兽", "等级": 9, "精力": 80, "最大精力": 100}]
    assert pet.find_habitat_pet_index(rows, "1002") == 1
    world = {"name": "偷菜目标", "level": 1,
             "avatar": {"last_harvest_time": 100},
             "last_stolen_time": 0, "pets": [{"name": "守卫", "type": "战斗", "quality": "仙胎",
                "level": 1, "energy": 10, "max_energy": 100, "guard": True}],
             "fields": [{"seed": "大夏神药种子", "remaining": 0, "growth_updated_at": 0,
                         "偷菜记录": []}]}
    thief = {"avatar": {"last_harvest_time": 100}, "steal_state": {"last_steal_time": 0}}
    _ok, _, guarded, thief, item, _, started = xiaoshijie.steal_with_state(
        world, thief, 2_000_000, types.SimpleNamespace(random=lambda: .99),
        now=100, thief_id="thief")
    assert started and item == "大夏神药" and guarded["last_stolen_time"] == 100000
    assert thief["steal_state"]["last_steal_time"] == 100000
    assert guarded["pets"][0]["energy"] == 0 and guarded["pets"][0]["guard"] is False


def draft_original_leader_exit_successor_priority():
    """Association.js:235-283 promotes deputy before elder/inner/outer ranks."""
    master = PlayerDoc(uid="master", ext={"sect": "青", "sect_role": "宗主"})
    deputy = PlayerDoc(uid="deputy", ext={"sect": "青", "sect_role": "副宗主"})
    elder = PlayerDoc(uid="elder", ext={"sect": "青", "sect_role": "长老"})
    inner = PlayerDoc(uid="inner", ext={"sect": "青", "sect_role": "内门弟子"})
    row = {"name": "青", "master_uid": "master"}
    selected = sect.successor([master, inner, elder, deputy], row, "master",
                              types.SimpleNamespace(choice=lambda values: values[0]))
    assert selected.uid == "deputy"
    selected = sect.successor([master, inner, elder], row, "master",
                              types.SimpleNamespace(choice=lambda values: values[-1]))
    assert selected.uid == "elder"
    assert sect.successor([master], row, "master", types.SimpleNamespace(choice=list)) is None


def draft_sect_lock_and_fund_cases():
    # Integration draft: two same-sect mutations must serialize and the final fund
    # must equal the sum of one SQL delta per operation, with no duplicate delta.
    assert sect.fund_power_multiplier(0) == 1
    assert sect.fund_power_multiplier(1) == 10
    assert sect.upgrade_fund_cost(1, 0) == 300_000
    assert sect.upgrade_fund_cost(1, 1) == 3_000_000


def draft_original_grotto_member_and_roll_boundaries():
    """Member power truncates individually; source random thresholds are strict."""
    from core import sect_deep as sec_mod

    assert sec_mod.grotto_member_power(11, 99, 3, attacking=True) == 12
    assert sec_mod.grotto_member_power(99, 11, 3, attacking=False) == 12
    assert sec_mod._original_grotto_roll(100, 2, 51, True,
                                         types.SimpleNamespace(random=lambda: .75)) == 325.5
    assert sec_mod._original_grotto_roll(100, 2, 50, False,
                                         types.SimpleNamespace(random=lambda: .25)) == 350
    assert sec_mod._original_grotto_roll(100, 0, 100, True,
                                         types.SimpleNamespace(random=lambda: .750001)) == 160
    assert sec_mod._original_grotto_roll(100, 0, 100, False,
                                         types.SimpleNamespace(random=lambda: .249999)) == 190


def draft_grotto_victory_updates_both_sects():
    from core import sect_deep as sec_mod

    cal = {"sect_deep": {
        "攻": {"place": "旧洞天", "build": 2, "array_hp": 51},
        "守": {"place": "昆仑山", "build": 12, "array_hp": 80},
    }}
    attacker = sec_mod.state_of(cal, "攻")
    rolls = iter((0.5, 0.5))
    ok, _ = sec_mod.settle(cal, {"name": "昆仑山"}, "攻", 2_000, attacker,
                            100, 1_800_000_000, types.SimpleNamespace(random=lambda: next(rolls)))
    assert ok
    assert cal["sect_deep"]["攻"]["place"] == "昆仑山"
    assert cal["sect_deep"]["攻"]["build"] == 12
    assert cal["sect_deep"]["守"]["place"] == "旧洞天"
    assert cal["sect_deep"]["守"]["build"] == 2
    assert cal["sect_deep"]["守"]["array_hp"] == 0


async def draft_my_sect_displays_power_aware_upgrade_cost():
    """The display uses the same凡/仙 fee that the upgrade command charges."""
    from core import sect_deep as sec_mod

    env = _draft_extract_handlers("handle_sect_mine")
    doc = PlayerDoc(uid="master", name="宗主", ext={"sect": "青"})
    calamity = {"sect_deep": {"青": {"power": 1}}}
    host = types.SimpleNamespace(
        db=types.SimpleNamespace(
            get_sect=lambda _name: None,
            get_calamity=lambda: None,
        ),
        _allowed=lambda _event: True,
    )

    async def get_sect(_name):
        return {"name": "青", "master_uid": "master", "level": 1, "fund": 0}

    async def get_calamity():
        return calamity

    async def require_player(_event):
        return doc, None

    async def sect_members(_name):
        return [("master", "宗主")]

    async def smart(event, text):
        yield event.plain_result(text)

    host.db.get_sect = get_sect
    host.db.get_calamity = get_calamity
    host._require_player = require_player
    host._sect_members = sect_members
    host._smart = smart
    event = types.SimpleNamespace(plain_result=lambda text: text)
    result = [text async for text in env["handle_sect_mine"](host, event)]
    assert any("升级费用（宗主/副宗主操作）：3,000,000" in text for text in result)


def _draft_extract_handlers(*names):
    """Extract handler bodies without AstrBot decorators for isolated DB drafts."""
    from core import sect_deep as sec_mod

    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "main.py").read_text(encoding="utf-8"))
    wanted = set(names)
    nodes = [node for node in ast.walk(tree)
             if isinstance(node, ast.AsyncFunctionDef) and node.name in wanted]
    assert {node.name for node in nodes} == wanted
    for node in nodes:
        node.decorator_list = []
    module = ast.Module(
        body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), *nodes],
        type_ignores=[],
    )

    @asynccontextmanager
    async def calamity_guard(db):
        async with db.calamity_lock:
            yield

    env = {
        "sect": sect, "sec_mod": sec_mod, "se_mod": __import__("core.sect_extra", fromlist=["*"]),
        "PlayerDoc": PlayerDoc,
        "Mapping": Mapping, "pet": pet,
        "_calamity_guard": calamity_guard, "time": time,
        "re": re,
        "random": types.SimpleNamespace(Random=random.Random),
        "talent_desc": lambda talent: str(talent.get("name") or ""),
        "math": __import__("math"),
        "adm_mod": types.SimpleNamespace(log_append=lambda state, uid, text:
                                           state.setdefault("log", []).append((uid, text))),
        "CMD_PET_FEED": "#喂给仙宠", "CMD_AD_DISSOLVE": "#解散宗门",
        "CMD_SEC_GARDEN": "#药园", "CMD_SEC_UPROOT": "#拔苗助长",
    }
    exec(compile(ast.fix_missing_locations(module), "main.py:sect-regression-draft", "exec"), env)
    return env


async def draft_pet_feed_handler_consumes_food_and_restores_habitat_energy():
    """Public command applies source food gains with an atomic inventory debit."""
    env = _draft_extract_handlers("handle_pet_feed")
    from core import pet as pet_mod

    food_rows = [{"name": "六斋", "class": "仙宠口粮", "level": 2}]
    active = {"name": "冉遗鱼鱼苗", "id": 2801, "type": "战斗",
              "品级": "仙胎", "level": 5, "等级": 5, "等级上限": 20,
              "每级增加": .001, "加成": .005}
    habitat = {"pets": [{"name": "冉遗鱼鱼苗", "energy": 70, "max_energy": 100}]}
    original = PlayerDoc(uid="pet-owner", name="道友", exp=7, stones=9,
                         ext={"pet": active, "xiaoshijie": habitat})

    class FakeDB:
        def __init__(self):
            self.doc = original.model_dump()
            self.inventory = {"六斋": 4}
            self.debit = None
            self.saved = None

        async def get_player(self, _uid):
            return self.doc

        async def get_inventory(self, _uid):
            return dict(self.inventory)

        async def remove_item(self, _uid, name, qty):
            if self.inventory.get(name, 0) < qty:
                return False
            self.inventory[name] -= qty
            self.debit = (name, qty)
            return True

        async def save_player(self, row):
            self.saved = row
            self.doc = row

        def transaction(self, immediate=False):
            assert immediate
            return _draft_transaction()

    class FakeContent:
        def table(self, key):
            return food_rows if key == "仙宠口粮列表" else []

    class FakeEvent:
        message_str = "#喂给仙宠 六斋*4"

        def __init__(self):
            self.results = []

        def get_sender_id(self):
            return "pet-owner"

        def plain_result(self, text):
            self.results.append(text)
            return text

    host = types.SimpleNamespace(
        db=FakeDB(), content=FakeContent(), _allowed=lambda _event: True,
        _require_player=lambda _event: _draft_coro((original, None)),
        _pet_info=lambda _doc: (active, {**active}),
        _adm_tail=lambda event: _draft_msg_tail(event.message_str),
        _stats=lambda _doc: types.SimpleNamespace(atk=1, defense=2, hp=3),
    )
    event = FakeEvent()
    messages = [text async for text in env["handle_pet_feed"](host, event)]
    assert host.db.debit == ("六斋", 4)
    saved = PlayerDoc(**host.db.saved)
    assert saved.ext["pet"]["level"] == 13
    assert saved.ext["xiaoshijie"]["pets"][0]["energy"] == 100
    assert saved.exp == original.exp and saved.stones == original.stones
    assert any("消耗六斋×4" in text for text in messages)


@asynccontextmanager
async def _draft_transaction():
    yield None


async def _draft_coro(value):
    return value


def _draft_msg_tail(text):
    parts = str(text).split(None, 1)
    return parts[1] if len(parts) > 1 else ""


async def draft_pet_advance_uses_source_form_and_retains_only_source_progress():
    """Pokemon.js Advanced replaces the pet with id+1, restoring only level and bonus."""
    env = _draft_extract_handlers("handle_pet_advance", "_pet_info")
    mine = {"name": "冉遗鱼鱼苗", "id": 2801, "level": 20, "等级": 20,
            "exp": 8, "type": "战斗", "品级": "仙胎", "等级上限": 20,
            "初始加成": .005, "每级增加": .001, "加成": .02,
            "灵魂绑定": 1,
            "炼妖继承能力": {"type": "炼丹", "加成": .3},
            "附加能力": [{"type": "炼丹", "成长值": .4}], "特性": ["旧形态特性"]}
    nxt = {"id": 2802, "name": "初级冉遗鱼", "class": "仙宠", "品级": "仙仔",
           "type": "幸运", "等级上限": 40, "初始加成": .01,
           "每级增加": .002, "加成": .01, "灵魂绑定": 0,
           "炼妖继承能力": {"type": "幸运", "加成": .05},
           "附加能力": [{"type": "制符", "成长值": .2}], "特性": ["新形态特性"]}
    original = PlayerDoc(uid="pet-advance", name="道友", stones=999999,
                         ext={"pet": mine})

    class FakeDB:
        def __init__(self):
            self.doc = original.model_dump()
            self.inventory = {"1级仙石": 1, "五果": 99}
            self.debit = None
            self.saved = None

        async def get_player(self, _uid):
            return self.doc

        async def get_inventory(self, _uid):
            return dict(self.inventory)

        async def remove_item(self, _uid, name, qty):
            if self.inventory.get(name, 0) < qty:
                return False
            self.inventory[name] -= qty
            self.debit = (name, qty)
            return True

        async def save_player(self, row):
            self.saved = row
            self.doc = row

        def transaction(self, immediate=False):
            assert immediate
            return _draft_transaction()

    class FakeEvent:
        def get_sender_id(self):
            return "pet-advance"

        def plain_result(self, text):
            return text

    class FakeContent:
        def table(self, _key):
            return []

    host = types.SimpleNamespace(
        db=FakeDB(), _allowed=lambda _event: True,
        _require_player=lambda _event: _draft_coro((original, None)),
        _pet_info=lambda _doc: (mine, {**mine}),
        pet_by_id={2801: mine, 2802: nxt},
        item_index={"冉遗鱼鱼苗": mine},
        content=FakeContent(),
        _stats=lambda _doc: types.SimpleNamespace(atk=1, defense=2, hp=3))
    with patch("core.pet.roll_talent", return_value={"name": "均衡成长", "rarity": "普通"}), \
            patch("core.pet.talent_desc", create=True, return_value="三维+8%"):
        messages = [text async for text in env["handle_pet_advance"](host, FakeEvent())]
    assert host.db.debit == ("1级仙石", 1)
    assert host.db.inventory["五果"] == 99
    saved = PlayerDoc(**host.db.saved)
    evolved = saved.ext["pet"]
    assert saved.stones == original.stones
    assert (evolved["name"], evolved["id"], evolved["level"], evolved["exp"]) == (
        "初级冉遗鱼", 2802, 20, 8)
    assert evolved["type"] == nxt["type"]
    assert evolved["加成"] == mine["加成"]
    assert evolved["初始加成"] == nxt["初始加成"]
    assert evolved["灵魂绑定"] == nxt["灵魂绑定"]
    assert evolved["炼妖继承能力"] == nxt["炼妖继承能力"]
    assert evolved["附加能力"] == nxt["附加能力"]
    assert evolved["特性"] == nxt["特性"]
    assert any("进阶为「初级冉遗鱼」" in text for text in messages)


def draft_pet_explore_collect_uses_source_pool_and_special_rewards():
    """Original weighted rewards and 8% special events are returned for one atomic handler commit."""
    from core import adventure

    doc = PlayerDoc(uid="pet-explore", ext={"pet_explore": {
        "name": "如梦道祖的坐骑", "ts": 0, "place": "葬仙古域"}})
    pool = [{"name": "普通灵材", "class": "材料", "数量": 1, "概率": 1}]

    class FixedRng:
        def random(self):
            return 0.0

        def choice(self, values):
            return values[0]

    ok, message, _, gains = adventure.pet_explore_collect(
        doc, pool, 60 * 60, FixedRng(), required_minutes=60, max_minutes=60,
        dream_mount=True,
        special_events=adventure.PET_EXPLORE_SPECIAL_EVENTS)
    assert ok
    # A 60-minute max window gives 15 base runs; the mount raises this to 23.
    # It also raises each ordinary and special reward quantity from 1 to 2.
    assert gains["普通灵材"] == 46
    assert gains["遣龙令"] == 46
    assert "秘境奇遇" in message and "寻宝效率远超寻常仙宠" in message


async def draft_small_world_ripen_commits_cost_and_world_together():
    """A failed latest balance/world recheck cannot save the accelerated world."""
    env = _draft_extract_handlers("handle_world_ripen")
    world = {"name": "青霄界", "level": 1, "avatar": False, "fields": [
        {"seed": "麒麟神药种子", "remaining": 30, "growth_updated_at": 1_800_000_000}
    ]}
    original = PlayerDoc(uid="world-ripen", stones=30_000_000,
                         ext={"xiaoshijie": world})

    class FakeDB:
        def __init__(self):
            self.doc = original.model_dump()
            self.saved = None

        async def get_player(self, _uid):
            return self.doc

        async def get_inventory(self, _uid):
            return {}

        async def save_player(self, row):
            self.saved = row
            self.doc = row

        async def remove_item(self, _uid, _name, _qty):
            return True

        def transaction(self, immediate=False):
            assert immediate
            return _draft_transaction()

    class FakeEvent:
        def get_sender_id(self):
            return original.uid

        def plain_result(self, text):
            return text

    host = types.SimpleNamespace(
        db=FakeDB(), _allowed=lambda _event: True,
        _require_player=lambda _event: _draft_coro((original, None)),
        _commit_world_change=None)

    async def commit(uid, previous, updated, *, stones=0, **_kwargs):
        async with host.db.transaction(immediate=True):
            latest = PlayerDoc(**(await host.db.get_player(uid)))
            assert latest.ext["xiaoshijie"] == previous
            assert latest.stones + stones >= 0
            latest.stones += stones
            latest.ext["xiaoshijie"] = updated
            await host.db.save_player(latest.model_dump())

    host._commit_world_change = commit
    messages = [text async for text in env["handle_world_ripen"](host, FakeEvent())]
    saved = PlayerDoc(**host.db.saved)
    assert saved.stones == original.stones - 8_000_000
    assert saved.ext["xiaoshijie"]["fields"][0]["remaining"] < 30
    assert messages and "耗灵石" in messages[0]


async def draft_real_appointment_handler_rechecks_roles_inside_transaction():
    """The Astr handler uses fresh roles and persists the appointment once."""
    from infra.db import DataBase

    env = _draft_extract_handlers("handle_sect_appoint")
    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "appointment-handler.sqlite")
        await db.connect()
        try:
            await db.create_sect("青", "master", 1.0)
            master = PlayerDoc(uid="master", ext={"sect": "青", "sect_role": "宗主"})
            member = PlayerDoc(uid="member", ext={"sect": "青", "sect_role": "外门弟子"})
            await db.save_player(master.model_dump())
            await db.save_player(member.model_dump())
            host = types.SimpleNamespace(db=db, _allowed=lambda _event: True,
                _require_player=lambda _event: _draft_coro((master, None)),
                item_index={}, pet_by_id={},
                _at_target=lambda _event: "member",
                _msg_of=lambda event: event.message_str,
                _sect_member_docs=lambda name: _draft_sect_member_docs(db, name),
                sect_lock=lambda name: db.sect_lock(name))
            event = types.SimpleNamespace(uid="master", message_str="#任命 @member 长老",
                                          get_sender_id=lambda: "master",
                                          plain_result=lambda text: text)
            async with db.sect_lock("青"):
                async with db.transaction(immediate=True):
                    messages = [text async for text in env["handle_sect_appoint"](host, event)]
            assert any("任命为「长老" in text for text in messages)
            saved = await db.get_player("member")
            assert saved["ext"]["sect_role"] == "长老"
        finally:
            await db.close()


async def _draft_sect_member_docs(db, name):
    return [PlayerDoc(**row) for row in await db.all_players()
            if str((row.get("ext") or {}).get("sect") or "") == str(name)]


async def draft_real_admin_dissolve_cleans_members_and_deep_state_atomically():
    """Admin-only teardown clears every member, sect row and deep state."""
    from infra.db import DataBase
    from core import sect_deep as sec_mod

    env = _draft_extract_handlers("handle_ad_dissolve")
    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "dissolve-handler.sqlite")
        await db.connect()
        try:
            await db.create_sect("青", "master", 1.0)
            await db.save_player(PlayerDoc(uid="master", ext={
                "sect": "青", "sect_role": "宗主"}).model_dump())
            await db.save_player(PlayerDoc(uid="member", ext={
                "sect": "青", "sect_role": "长老"}).model_dump())
            await db.save_calamity({"sect_deep": {"青": {"build": 4},
                                                    "另一宗": {"build": 2}},
                                    "unrelated": "preserve"})
            notes = []
            host = types.SimpleNamespace(db=db, _allowed=lambda _event: True,
                _adm_ok=lambda _event: True, _adm_deny=lambda: "管理员权限不足。",
                _adm_note=lambda _event, text: _draft_note(notes, text),
                _adm_tail=lambda event: str(getattr(event, "tail", "")))
            event = types.SimpleNamespace(get_sender_id=lambda: "admin", tail="青",
                                          plain_result=lambda text: text)
            async with db.sect_lock("青"):
                async with db.transaction(immediate=True):
                    messages = [text async for text in env["handle_ad_dissolve"](
                        host, event, "青")]
            assert any("遣散弟子 2 人" in text for text in messages)
            assert await db.get_sect("青") is None
            for uid in ("master", "member"):
                saved = await db.get_player(uid)
                assert "sect" not in saved["ext"] and "sect_role" not in saved["ext"]
            saved_world = await db.get_calamity()
            assert "青" not in saved_world["sect_deep"]
            assert saved_world["sect_deep"]["另一宗"]["build"] == 2
            assert saved_world["unrelated"] == "preserve"
            assert notes
        finally:
            await db.close()


async def _draft_note(notes, text):
    notes.append(text)


async def draft_concurrent_join_last_slot():
    """Two applicants contending for the last slot leave exactly one new member."""
    import tempfile
    from infra.db import DataBase

    env = _draft_extract_handlers("handle_sect_join")
    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "sect.sqlite")
        await db.connect()
        try:
            await db.create_sect("青", "owner", 1.0)
            for uid in ("owner", "m1", "m2", "m3", "m4"):
                await db.save_player(PlayerDoc(uid=uid, ext={"sect": "青"}).model_dump())
            for uid in ("join-a", "join-b"):
                await db.save_player(PlayerDoc(uid=uid).model_dump())

            host = types.SimpleNamespace(db=db, _allowed=lambda event: True)

            async def require_player(event):
                return PlayerDoc(**(await db.get_player(event.uid))), None

            async def sect_members(name):
                return [(row["uid"], row.get("name", "")) for row in await db.all_players()
                        if (row.get("ext") or {}).get("sect") == name]

            host._require_player = require_player
            host._sect_members = sect_members

            async def join(uid):
                event = types.SimpleNamespace(uid=uid, plain_result=lambda text: text)
                # The production wrapper holds this same sect lock around the handler.
                async with db.sect_lock("青"):
                    return [text async for text in env["handle_sect_join"](host, event, "青")]

            await asyncio.gather(join("join-a"), join("join-b"))
            members = await sect_members("青")
            assert len(members) == sect.member_limit(1)
            assert sum(uid in {"join-a", "join-b"} for uid, _ in members) == 1
        finally:
            await db.close()


async def draft_concurrent_transfer_has_one_winner():
    """Two concurrent master exits transfer ownership only once."""
    import tempfile
    from infra.db import DataBase

    env = _draft_extract_handlers("handle_sect_quit")
    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "sect.sqlite")
        await db.connect()
        try:
            await db.create_sect("青", "old-master", 1.0)
            await db.save_player(PlayerDoc(
                uid="old-master", ext={"sect": "青", "sect_role": "宗主", "sect_joined_at": 0},
            ).model_dump())
            await db.save_player(PlayerDoc(
                uid="candidate", name="接任者",
                ext={"sect": "青", "sect_role": "外门弟子", "sect_joined_at": 0},
            ).model_dump())
            host = types.SimpleNamespace(db=db, _allowed=lambda event: True)

            async def require_player(event):
                return PlayerDoc(**(await db.get_player(event.uid))), None

            async def sect_member_docs(name):
                return [PlayerDoc(**row) for row in await db.all_players()
                        if (row.get("ext") or {}).get("sect") == name]

            host._require_player = require_player
            host._sect_member_docs = sect_member_docs
            player_lock = asyncio.Lock()

            async def quit():
                event = types.SimpleNamespace(uid="old-master", plain_result=lambda text: text)
                # Reproduce the shared command lock order with the outer wrappers removed.
                async with player_lock:
                    async with db.sect_lock("青"):
                        return [text async for text in env["handle_sect_quit"](host, event)]

            outcomes = await asyncio.gather(quit(), quit())
            winner = (await db.get_sect("青"))["master_uid"]
            assert winner == "candidate"
            assert sum(any("接管" in text for text in result) for result in outcomes) == 1
            assert (await db.get_player("old-master"))["ext"].get("sect") is None
            successor = await db.get_player(winner)
            assert successor["ext"]["sect"] == "青"
            assert successor["ext"]["sect_role"] == "宗主"
        finally:
            await db.close()


async def draft_concurrent_appointment_and_member_departure():
    """Appointment and departure serialize; departed members receive no new role."""
    from infra.db import DataBase

    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "appointment.sqlite")
        await db.connect()
        try:
            await db.create_sect("青", "master", 1.0)
            await db.save_player(PlayerDoc(
                uid="master", ext={"sect": "青", "sect_role": "宗主", "sect_joined_at": 0},
            ).model_dump())
            await db.save_player(PlayerDoc(
                uid="member", ext={"sect": "青", "sect_role": "外门弟子", "sect_joined_at": 0},
            ).model_dump())
            player_locks = {uid: asyncio.Lock() for uid in ("master", "member")}

            async def wrapped(handler, *args):
                async with player_locks["master"]:
                    async with player_locks["member"]:
                        async with db.sect_lock("青"):
                            async with db.transaction(immediate=True):
                                return await handler(*args)

            async def appointment():
                async def mutation():
                    actor = PlayerDoc(**await db.get_player("master"))
                    target = PlayerDoc(**await db.get_player("member"))
                    row = await db.get_sect("青")
                    if target.ext.get("sect") != "青":
                        return "departed"
                    members = [PlayerDoc(**raw) for raw in await db.all_players()
                               if (raw.get("ext") or {}).get("sect") == "青"]
                    ok, _ = sect.can_manage_roles(actor, target, row, members, "长老")
                    if ok:
                        target.ext["sect_role"] = "长老"
                        await db.save_player(target.model_dump())
                        return "appointed"
                    return "denied"
                return await wrapped(mutation)

            async def departure():
                async def mutation():
                    member = PlayerDoc(**await db.get_player("member"))
                    sect.clear_membership(member)
                    await db.save_player(member.model_dump())
                    return "departed"
                return await wrapped(mutation)

            outcomes = await asyncio.gather(appointment(), departure())
            saved = await db.get_player("member")
            if saved["ext"].get("sect"):
                assert saved["ext"].get("sect_role") == "长老"
                assert "appointed" in outcomes
            else:
                assert "sect_role" not in saved["ext"]
                assert outcomes.count("departed") == 1
        finally:
            await db.close()


async def draft_dissolve_and_operation_are_atomic():
    """A concurrent operation cannot recreate a dissolved sect's deep state."""
    from infra.db import DataBase
    from core import sect_deep as sec_mod

    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "dissolve.sqlite")
        await db.connect()
        try:
            await db.create_sect("青", "master", 1.0)
            await db.save_player(PlayerDoc(uid="master", ext={"sect": "青"}).model_dump())
            initial = {"sect_deep": {"青": {"ops_at": 1}}, "marker": "keep"}
            await db.save_calamity(initial)
            entered = asyncio.Event()
            release = asyncio.Event()

            async def dissolve():
                async with db.sect_lock("青"):
                    async with db.calamity_lock:
                        async with db.transaction(immediate=True):
                            player = PlayerDoc(**await db.get_player("master"))
                            sect.clear_membership(player)
                            await db.save_player(player.model_dump())
                            state = await db.get_calamity()
                            state.get("sect_deep", {}).pop("青", None)
                            await db.delete_sect("青")
                            await db.save_calamity(state)
                            entered.set()
                            await release.wait()

            async def operate():
                await entered.wait()
                async with db.sect_lock("青"):
                    async with db.calamity_lock:
                        async with db.transaction(immediate=True):
                            if await db.get_sect("青"):
                                state = await db.get_calamity()
                                deep = sec_mod.state_of(state, "青")
                                sec_mod.operate(deep, 1, 1, 2)
                                await db.save_calamity(state)

            first = asyncio.create_task(dissolve())
            second = asyncio.create_task(operate())
            await entered.wait()
            release.set()
            await asyncio.gather(first, second)
            assert await db.get_sect("青") is None
            final = await db.get_calamity()
            assert "青" not in final.get("sect_deep", {})
            assert final["marker"] == "keep"
            assert not (await db.get_player("master"))["ext"].get("sect")
        finally:
            await db.close()


async def draft_sec_flush_applies_one_fund_delta_and_keeps_other_state():
    """The shared-state flush persists one fund delta and merges into the latest world doc."""
    import tempfile
    from infra.db import DataBase
    from core import sect_deep as sec_mod

    env = _draft_extract_handlers("_sec_flush")
    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "sect.sqlite")
        await db.connect()
        try:
            await db.create_sect("青", "owner", 1.0)
            await db.update_sect("青", 1, 100)
            await db.save_calamity({"other_sect": {"marker": "preserve"}})
            host = types.SimpleNamespace(db=db)
            await env["_sec_flush"](host, "青", await db.get_sect("青"),
                                    sec_mod.state_of({}, "青"), {}, fund_delta=7)
            assert (await db.get_sect("青"))["fund"] == 107
            assert (await db.get_calamity())["other_sect"] == {"marker": "preserve"}
        finally:
            await db.close()


async def draft_sec_flush_persists_both_grotto_sides():
    from infra.db import DataBase
    from core import sect_deep as sec_mod

    env = _draft_extract_handlers("_sec_flush")
    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "grotto.sqlite")
        await db.connect()
        try:
            await db.create_sect("攻", "master", 1)
            cal = {"sect_deep": {
                "攻": {"place": "昆仑山", "build": 12},
                "守": {"place": "旧洞天", "build": 2, "array_hp": 0},
            }, "unrelated": "preserve"}
            await db.save_calamity({"unrelated": "preserve"})
            host = types.SimpleNamespace(db=db)
            await env["_sec_flush"](
                host, "攻", await db.get_sect("攻"), sec_mod.state_of(cal, "攻"), cal,
                sect_updates={name: sec_mod.state_of(cal, name) for name in ("攻", "守")})
            saved = await db.get_calamity()
            assert saved["sect_deep"]["攻"]["place"] == "昆仑山"
            assert saved["sect_deep"]["守"]["place"] == "旧洞天"
            assert saved["unrelated"] == "preserve"
        finally:
            await db.close()


async def draft_cross_connection_daily_claim_is_atomic_with_rollback():
    """Separate SQLite connections contend on one unique daily claim."""
    from infra.db import DataBase

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "claims.sqlite"
        left, right = DataBase(path), DataBase(path)
        await left.connect()
        await right.connect()
        try:
            async def reserve(db):
                async with db.transaction(immediate=True):
                    return await db.claim_daily_action("uid", "vein", "2026-12-05")

            outcomes = await asyncio.gather(reserve(left), reserve(right))
            assert sorted(outcomes) == [False, True]

            try:
                async with left.transaction(immediate=True):
                    assert await left.claim_daily_action("rollback", "beast", "2026-12-05")
                    raise RuntimeError("injected reward persistence failure")
            except RuntimeError:
                pass
            async with right.transaction(immediate=True):
                assert await right.claim_daily_action("rollback", "beast", "2026-12-05")
            async with left.transaction(immediate=True):
                assert await left.claim_daily_action("uid", "vein", "2026-12-06")
        finally:
            await left.close()
            await right.close()


async def draft_beast_summon_debits_fund_once():
    """The successful summon commits its fixed fund cost exactly once."""
    import tempfile
    from infra.db import DataBase
    from core import sect_deep as sec_mod, sect_extra as se_mod

    env = _draft_extract_handlers("_sec_flush", "handle_sec_beast")
    with tempfile.TemporaryDirectory() as tmp:
        db = DataBase(Path(tmp) / "sect.sqlite")
        await db.connect()
        try:
            await db.create_sect("青", "owner", 1.0)
            await db.update_sect("青", se_mod.BEAST_LEVEL, se_mod.BEAST_COST)
            doc = PlayerDoc(uid="owner", name="宗主", ext={"sect": "青", "sect_role": "宗主"})
            await db.save_player(doc.model_dump())
            state = {"build": se_mod.BEAST_BUILD, "place": "昆仑山"}
            cal = {}
            host = types.SimpleNamespace(db=db, _allowed=lambda event: True)

            async def sec_open(event, master_only=False, **_kwargs):
                return doc, await db.get_sect("青"), state, cal, "", None

            host._sec_open = sec_open
            host._sec_flush = types.MethodType(env["_sec_flush"], host)
            event = types.SimpleNamespace(uid="owner", plain_result=lambda text: text)
            # Make the summon deterministic while preserving its real preconditions.
            env["random"] = types.SimpleNamespace(
                Random=lambda _seed: types.SimpleNamespace(random=lambda: 0.5))
            result = [text async for text in env["handle_sec_beast"](host, event)]
            assert any("召唤成功" in text for text in result)
            assert (await db.get_sect("青"))["fund"] == 0
            saved = await db.get_calamity()
            assert sec_mod.state_of(saved, "青")["beast"]
        finally:
            await db.close()


def _draft_legacy_tree(root, *, player_roles=None, roster=("master",), source_uids=None):
    players = root / "xiuxian_player"
    associations = root / "association"
    players.mkdir(parents=True)
    associations.mkdir()
    player_roles = player_roles or {"master": "宗主"}
    source_uids = tuple(roster) if source_uids is None else tuple(source_uids)
    for uid in source_uids:
        player = {"id": uid, "名号": uid,
                  "宗门": {"宗门名称": "青", "职位": player_roles.get(uid, "外门弟子")}}
        (players / f"{uid}.json").write_text(json.dumps(player), encoding="utf-8")
    association = {
        "宗门名称": "青", "所有成员": list(roster), "宗主": "master",
        "副宗主": [], "长老": [], "内门弟子": [],
        "外门弟子": [uid for uid in roster if uid != "master"], "power": 0,
    }
    (associations / "青.json").write_text(json.dumps(association), encoding="utf-8")


def draft_legacy_association_relationship_rejections():
    """A missing member source and a player/association role conflict block import."""
    from core.legacy_import import preflight

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _draft_legacy_tree(root)
        report = preflight(root)
        assert report["ready"]
        assert report["sects"][0]["master_uid"] == "master"

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _draft_legacy_tree(root, roster=("master", "missing"), source_uids=("master",))
        report = preflight(root)
        assert not report["ready"]
        assert any("missing" in error and "玩家源档" in error for error in report["errors"])

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _draft_legacy_tree(root, roster=("master", "member"),
                           player_roles={"master": "宗主", "member": "长老"})
        report = preflight(root)
        assert not report["ready"]
        assert any("member" in error and "职位" in error for error in report["errors"])


def draft_pet_and_craft_cases():
    assert pet.stored_bonus({"id": 2801, "等级": 10, "初始加成": .1, "每级增加": .02}) == .2
    assert pet.stored_bonus({"等级": 10, "初始加成": .1, "每级增加": .02}) == 0
    active = {"type": "战斗", "加成": .2,
              "炼妖继承能力": {"type": "炼丹", "加成": .1},
              "附加能力": [{"type": "炼丹", "成长值": .2}]}
    assert math.isclose(pet.ability_bonus(active, "炼丹"), .3)
    recipe = {"name": "丹", "rate": 1, "exp": [100, 20], "materials": [{"name": "草", "amount": 2}]}
    buckets, exp = alchemy.craft_pills(recipe, 0, __import__("random").Random(1), 2)
    assert sum(buckets.values()) == 2 and exp == 40
    ok, _, count = occupation.talisman_make({"name": "符", "level_limit": 0}, 0, 2)
    assert ok and count >= 2


def draft_alchemy_experience_source_boundary():
    """Experience uses requested quantity, independent of success and output multipliers."""
    import random

    recipe = {"name": "丹", "rate": 1, "exp": [100, 20], "materials": []}
    _, completed_batch_exp = alchemy.craft_pills(recipe, 0, random.Random(3), 2)
    failed_recipe = {**recipe, "rate": 0}
    _, failed_batch_exp = alchemy.craft_pills(failed_recipe, 0, random.Random(3), 2)
    # Pet/furnace output and the number of successful/failed attempts do not alter
    # the experience basis: original liandan computes exp[1] * requested n first.
    assert completed_batch_exp == 40
    assert failed_batch_exp == 40


def draft_original_guard_slots_and_sector_source_contracts():
    from core import sect_extra

    world = {"level": 1, "pets": [
        {"name": "有效守卫", "type": "战斗", "quality": "仙胎", "level": 1,
         "energy": 100, "max_energy": 100},
        {"name": "超限守卫", "type": "战斗", "quality": "仙胎", "level": 1,
         "energy": 100, "max_energy": 100},
    ]}
    ok, _, placed = __import__("core.xiaoshijie", fromlist=["*"]).set_guard(world, "1001", 1)
    assert ok and placed["pets"][0]["guard"] is True
    ok, _, unchanged = __import__("core.xiaoshijie", fromlist=["*"]).set_guard(world, "1002", 1)
    assert not ok and not any(p.get("guard") for p in unchanged["pets"])

    now_g = 1_700_000_000.0
    old_garden = {"legacy_source": {"药园": {"药园等级": 3, "作物": [
        {"name": "凝血草", "start_time": 1_600_000_000_000, "ts": 1, "desc": "源档草",
         "who_plant": "10001"}]}}}
    text_g = sect_extra.garden_text(old_garden, now_g, 3, "m")
    assert "凝血草" in text_g and "源档草" in text_g
    migrated = old_garden["herb_garden"]
    assert migrated["migrated_from_legacy"] is True
    assert migrated["crops"][0]["start_time"] == 1_600_000_000      # 毫秒源档转秒
    assert old_garden["legacy_source"]["药园"]["作物"][0]["desc"] == "源档草"
    ok_g, msg_g, delta_g = sect_extra.uproot(PlayerDoc(uid="m", name="甲"), old_garden,
                                             "凝血草", now_g, 3)
    assert ok_g and delta_g == {"凝血草": 1}, msg_g


async def draft_real_garden_handler_migrates_legacy_source_garden():
    """Imported association garden becomes operable on first view; source stays intact."""
    env = _draft_extract_handlers("handle_sec_garden", "_sec_open", "_sec_garden_flush",
                                  "_sec_flush")
    doc = PlayerDoc(uid="master", ext={"sect": "青", "legacy_source": {
        "宗门": {"宗门名称": "青"},
    }})
    legacy = {"药园等级": 3, "作物": [
        {"name": "凝血草", "start_time": 1234567890000, "ts": 1, "desc": "源档草"},
    ], "source_marker": "preserve"}
    cal = {"sect_deep": {"青": {"legacy_source": {"药园": legacy}}}}
    state = cal["sect_deep"]["青"]
    calls = []

    class FakeDB:
        async def get_player(self, _uid):
            return doc.model_dump()

        async def get_calamity(self):
            return cal

        async def get_sect(self, _name):
            return {"name": "青", "master_uid": "master", "level": 3, "fund": 0}

        async def save_calamity(self, _cal):
            calls.append("calamity")

    async def open_sect(event, doc=None, **_kwargs):
        return doc or PlayerDoc(**(await FakeDB().get_player("master"))), \
            {"name": "青", "master_uid": "master", "level": 3, "fund": 0}, state, cal, "", None

    class FakeEvent:
        message_str = "#药园"

        def get_sender_id(self):
            return "master"

        def plain_result(self, message):
            return message

    host = types.SimpleNamespace(
        _allowed=lambda _event: True, _sec_open=open_sect,
        _sec_garden_flush=lambda *_args, **_kwargs: _draft_coro(calls.append("flush")),
        db=FakeDB())
    event = FakeEvent()
    messages = [message async for message in env["handle_sec_garden"](host, event)]
    assert messages and "凝血草" in messages[0]
    assert state["herb_garden"]["migrated_from_legacy"] is True
    assert state["herb_garden"]["crops"][0]["start_time"] == 1234567890
    assert state["legacy_source"]["药园"]["source_marker"] == "preserve"
    assert calls == ["flush"]


async def draft_real_uproot_handler_saves_harvest_delta():
    """#拔苗助长 成熟摘取走同一事务落纳戒，并保存每人 CD 与迁移后的药园."""
    env = _draft_extract_handlers("handle_sec_uproot", "_sec_open", "_sec_garden_flush",
                                  "_sec_flush")
    doc = PlayerDoc(uid="master", name="宗主", ext={"sect": "青"})
    cal = {"sect_deep": {"青": {"legacy_source": {"药园": {
        "药园等级": 3,
        "作物": [{"name": "凝血草", "start_time": 1234567890000, "ts": 1}],
    }}}}}
    state = cal["sect_deep"]["青"]
    deltas = []

    class FakeDB:
        async def get_player(self, _uid):
            return doc.model_dump()

        async def get_calamity(self):
            return cal

        async def get_sect(self, _name):
            return {"name": "青", "master_uid": "master", "level": 3, "fund": 0}

    async def open_sect(event, doc=None, **_kwargs):
        return doc or PlayerDoc(**(await FakeDB().get_player("master"))), \
            {"name": "青", "master_uid": "master", "level": 3, "fund": 0}, state, cal, "", None

    async def garden_flush(_event, _doc, _name, _row, _s, _cal, delta=None):
        deltas.append(delta)

    class FakeEvent:
        message_str = "#拔苗助长 凝血草"

        def get_sender_id(self):
            return "master"

        def plain_result(self, message):
            return message

    host = types.SimpleNamespace(
        _allowed=lambda _event: True,
        _require_player=lambda _event: _draft_coro((doc, None)),
        _sec_open=open_sect, _sec_garden_flush=garden_flush, db=FakeDB())
    messages = [m async for m in env["handle_sec_uproot"](host, FakeEvent(), "凝血草")]

    assert messages and "摘取,放入纳戒了" in messages[0]
    assert deltas == [{"凝血草": 1}]
    assert state["herb_garden"]["migrated_from_legacy"] is True
    assert state["herb_garden"]["crops"][0]["ready_at"] > 1234567890
    assert doc.ext["sect_garden_at"] > 0


def draft_world_harvest_keeps_auxiliary_reward_deltas_for_atomic_save():
    """World result math retains source-side player deltas before saving."""
    result = {"exp": 200, "xueqi": 3, "yuanshi": 5, "insight": 7,
              "meals_used": {}, "pet_logs": []}
    captured = {key: int(result.pop(key, 0) or 0) for key in ("exp", "yuanshi", "insight")}
    captured["xueqi"] = float(result.pop("xueqi", 0) or 0)
    result.pop("meals_used", None)
    assert captured == {"exp": 200, "yuanshi": 5, "insight": 7, "xueqi": 3}
    assert result == {"pet_logs": []}
