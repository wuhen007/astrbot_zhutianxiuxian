"""Focused integration contracts for the public pet and grotto handlers."""

from __future__ import annotations

import ast
import copy
import random
import re
import time
import unittest
from collections.abc import Mapping
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import patch

from core import pet, sect_deep
from core.command_args import command_tail, parse_name_quantity
from core.player import PlayerDoc
from source_analysis import main_ast


MAIN_PATH = Path(__file__).resolve().parents[1] / "main.py"


@lru_cache(maxsize=1)
def _load_handlers():
    names = {
        "_adm_tail", "_pet_info", "handle_pet_feed", "handle_pet_advance",
        "_sect_grotto_power", "handle_sec_settle",
    }
    nodes = [copy.deepcopy(node) for node in ast.walk(main_ast())
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name in names]
    for node in nodes:
        node.decorator_list = []
        for child in ast.walk(node):
            if isinstance(child, ast.ImportFrom) and child.level:
                child.level = 0
                child.module = "core"
    env = {
        "CMD_PET_FEED": "#喂给仙宠",
        "command_tail": command_tail,
        "parse_name_quantity": parse_name_quantity,
        "PlayerDoc": PlayerDoc,
        "Mapping": Mapping,
        "pet": pet,
        "sec_mod": sect_deep,
        "random": SimpleNamespace(Random=random.Random),
        "re": re,
        "time": SimpleNamespace(time=lambda: 1_800_000_000.0),
        "talent_desc": lambda talent: str(talent.get("name") or ""),
    }
    module = ast.Module(
        body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
              *nodes],
        type_ignores=[],
    )
    exec(compile(ast.fix_missing_locations(module), str(MAIN_PATH), "exec"), env)
    return env


class _MemoryDb:
    def __init__(self, doc: PlayerDoc, inventory: dict[str, int], players=()):
        self.doc = doc.model_dump()
        self.inventory = dict(inventory)
        self.players = [copy.deepcopy(row) for row in players]
        self.saved = []
        self.debits = []

    async def get_player(self, _uid):
        return copy.deepcopy(self.doc)

    async def get_inventory(self, _uid):
        return dict(self.inventory)

    async def remove_item(self, _uid, name, amount):
        if self.inventory.get(name, 0) < amount:
            return False
        self.inventory[name] -= amount
        self.debits.append((name, amount))
        return True

    async def save_player(self, row):
        self.doc = copy.deepcopy(row)
        self.saved.append(copy.deepcopy(row))

    async def all_players(self):
        return copy.deepcopy(self.players)

    def transaction(self, immediate=False):
        return _transaction()


class _Event:
    def __init__(self, uid, message=""):
        self.uid = uid
        self.message_str = message
        self.results = []

    def get_sender_id(self):
        return self.uid

    def plain_result(self, text):
        self.results.append(text)
        return text


@asynccontextmanager
async def _transaction():
    yield None


def _food_rows():
    return [{"name": "六斋", "class": "仙宠口粮", "level": 2}]


def _feeding_fixture(inventory):
    active = {
        "name": "冉遗鱼鱼苗", "id": 2801, "type": "战斗", "品级": "仙胎",
        "level": 5, "等级": 5, "等级上限": 20, "每级增加": .001, "加成": .005,
    }
    habitat = {"pets": [{"name": active["name"], "energy": 70, "max_energy": 100}]}
    doc = PlayerDoc(uid="pet-owner", name="道友", exp=7, stones=9,
                    ext={"pet": active, "xiaoshijie": habitat})
    db = _MemoryDb(doc, inventory)
    host = SimpleNamespace(db=db, item_index={active["name"]: active})
    host._allowed = lambda _event: True

    async def require_player(_self, _event):
        return PlayerDoc(**await db.get_player(doc.uid)), None

    host._require_player = MethodType(require_player, host)
    host._msg_of = lambda event: event.message_str
    methods = _load_handlers()
    host._adm_tail = methods["_adm_tail"]
    host._pet_info = MethodType(methods["_pet_info"], host)
    host.handle_pet_feed = MethodType(methods["handle_pet_feed"], host)
    host.content = SimpleNamespace(table=lambda _key: _food_rows())
    host._stats = lambda _doc: SimpleNamespace(atk=1, defense=2, hp=3)
    return host, doc


class PetHandlerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_feeding_spends_food_grows_pet_restores_energy_and_keeps_player_resources(self):
        host, original = _feeding_fixture({"六斋": 4})
        messages = [text async for text in host.handle_pet_feed(
            _Event(original.uid, "#喂给仙宠 六斋*4"))]

        saved = PlayerDoc(**host.db.saved[-1])
        self.assertEqual(host.db.debits, [("六斋", 4)])
        self.assertEqual(host.db.inventory["六斋"], 0)
        self.assertEqual(saved.ext["pet"]["level"], 13)
        self.assertAlmostEqual(saved.ext["pet"]["加成"], .013)
        self.assertEqual(saved.ext["xiaoshijie"]["pets"][0]["energy"], 100)
        self.assertEqual((saved.stones, saved.exp), (original.stones, original.exp))
        self.assertTrue(any("六斋" in message for message in messages))

    async def test_insufficient_food_makes_no_debit_and_no_save(self):
        host, original = _feeding_fixture({"六斋": 3})
        async for _ in host.handle_pet_feed(_Event(original.uid, "#喂给仙宠 六斋*4")):
            pass

        self.assertEqual(host.db.debits, [])
        self.assertEqual(host.db.saved, [])
        self.assertEqual(host.db.inventory["六斋"], 3)
        self.assertEqual(host.db.doc["ext"], original.model_dump()["ext"])

    async def test_advancement_inherits_the_complete_next_form_and_only_source_progress(self):
        mine = {
            "name": "冉遗鱼鱼苗", "id": 2801, "level": 20, "等级": 20, "exp": 8,
            "type": "战斗", "品级": "仙胎", "等级上限": 20, "初始加成": .005,
            "每级增加": .001, "加成": .02, "灵魂绑定": 1,
            "炼妖继承能力": {"type": "炼丹", "加成": .3},
            "附加能力": [{"type": "炼丹", "成长值": .4}], "特性": ["旧形态特性"],
        }
        next_form = {
            "id": 2802, "name": "初级冉遗鱼", "class": "仙宠", "品级": "仙仔",
            "type": "幸运", "等级上限": 40, "初始加成": .01,
            "每级增加": .002, "加成": .01, "灵魂绑定": 0,
            "炼妖继承能力": {"type": "幸运", "加成": .05},
            "附加能力": [{"type": "制符", "成长值": .2}], "特性": ["新形态特性"],
        }
        doc = PlayerDoc(uid="pet-advance", name="道友", stones=999_999, ext={"pet": mine})
        db = _MemoryDb(doc, {"1级仙石": 1, "五果": 99})
        methods = _load_handlers()
        host = SimpleNamespace(
            db=db, item_index={mine["name"]: mine}, pet_by_id={2801: mine, 2802: next_form},
            content=SimpleNamespace(table=lambda _key: []),
        )
        host._allowed = lambda _event: True

        async def require_player(_self, _event):
            return PlayerDoc(**await db.get_player(doc.uid)), None

        host._require_player = MethodType(require_player, host)
        host._pet_info = MethodType(methods["_pet_info"], host)
        host.handle_pet_advance = MethodType(methods["handle_pet_advance"], host)
        host._stats = lambda _doc: SimpleNamespace(atk=1, defense=2, hp=3)

        with patch("core.pet.roll_talent", return_value={"name": "均衡成长", "rarity": "普通"}):
            async for _ in host.handle_pet_advance(_Event(doc.uid)):
                pass

        saved = PlayerDoc(**db.saved[-1])
        evolved = saved.ext["pet"]
        self.assertEqual(db.debits, [("1级仙石", 1)])
        self.assertEqual(db.inventory["五果"], 99)
        self.assertEqual(saved.stones, doc.stones)
        self.assertEqual((evolved["level"], evolved["exp"], evolved["加成"]), (20, 8, .02))
        for key in ("id", "name", "class", "type", "品级", "等级上限", "初始加成",
                    "每级增加", "灵魂绑定", "炼妖继承能力", "附加能力", "特性"):
            self.assertEqual(evolved[key], next_form[key], key)
        self.assertEqual(evolved["talent"], "均衡成长")

    async def test_grotto_settlement_uses_member_attack_and_defense_contributions(self):
        methods = _load_handlers()
        self.assertIn("_sect_grotto_power", methods)

        members = [
            PlayerDoc(uid="a", name="攻一", ext={"sect": "攻宗"}).model_dump(),
            PlayerDoc(uid="b", name="攻二", ext={"sect": "攻宗"}).model_dump(),
            PlayerDoc(uid="c", name="守一", ext={"sect": "守宗"}).model_dump(),
            PlayerDoc(uid="d", name="守二", ext={"sect": "守宗"}).model_dump(),
            PlayerDoc(uid="x", name="旁观者", ext={"sect": "外宗"}).model_dump(),
        ]
        stats = {
            "a": SimpleNamespace(atk=11, defense=99, hp=3),
            "b": SimpleNamespace(atk=11, defense=99, hp=3),
            "c": SimpleNamespace(atk=99, defense=11, hp=3),
            "d": SimpleNamespace(atk=99, defense=11, hp=3),
            "x": SimpleNamespace(atk=1000, defense=1000, hp=1000),
        }
        cal = {"sect_deep": {
            "攻宗": {"place": "旧洞天"},
            "守宗": {"place": "昆仑山"},
        }}
        doc = PlayerDoc(uid="a", name="宗主", ext={"sect": "攻宗"})
        host = SimpleNamespace(
            db=_MemoryDb(doc, {}, members), _sec_rows=lambda: [{"name": "昆仑山", "level": 5}],
            _stats=lambda player: stats[player.uid], _adm_tail=lambda _event: "昆仑山",
        )
        host._allowed = lambda _event: True
        host._sect_grotto_power = MethodType(methods["_sect_grotto_power"], host)

        async def sec_open(_self, _event, **_kwargs):
            return doc, {"master_uid": doc.uid}, cal["sect_deep"]["攻宗"], cal, "", None

        async def sec_flush(*_args, **_kwargs):
            return None

        host._sec_open = MethodType(sec_open, host)
        host._sec_flush = sec_flush
        host.handle_sec_settle = MethodType(methods["handle_sec_settle"], host)
        event = _Event(doc.uid)

        with patch.object(sect_deep, "settle", return_value=(True, "settled")) as settle:
            async for _ in host.handle_sec_settle(event):
                pass

        self.assertEqual((settle.call_args.args[3], settle.call_args.args[5]), (24, 24))


class PetEvolutionHelperTests(unittest.TestCase):
    def test_evolve_instance_inherits_next_form_fields_and_keeps_only_growth_progress(self):
        current = {
            "id": 2801, "name": "冉遗鱼鱼苗", "level": 20, "exp": 8,
            "加成": .02, "type": "战斗", "品级": "仙胎", "灵魂绑定": 1,
            "炼妖继承能力": {"type": "炼丹", "加成": .3},
            "附加能力": [{"type": "炼丹", "成长值": .4}], "特性": ["旧形态特性"],
        }
        next_form = {
            "id": 2802, "name": "初级冉遗鱼", "class": "仙宠", "品级": "仙仔",
            "type": "幸运", "等级上限": 40, "初始加成": .01,
            "每级增加": .002, "灵魂绑定": 0,
            "炼妖继承能力": {"type": "幸运", "加成": .05},
            "附加能力": [{"type": "制符", "成长值": .2}], "特性": ["新形态特性"],
        }

        evolved = pet.evolve_instance(current, next_form, "均衡成长")

        self.assertEqual((evolved["level"], evolved["等级"], evolved["exp"]), (20, 20, 8))
        self.assertEqual(evolved["加成"], .02)
        for key, value in next_form.items():
            if key not in {"加成"}:
                self.assertEqual(evolved[key], value, key)
        self.assertEqual(evolved["talent"], "均衡成长")
