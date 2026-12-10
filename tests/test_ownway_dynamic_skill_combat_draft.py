"""Parity regressions for original self-dao combat skill consumers."""

import random

from core.combat.engine import Fighter, _try_revive, roll_attack_skills, roll_defense_skills
from core.combat.loadout import build_fighter
from core import ownway
from core.player import PlayerDoc


def test_attack_special_flags_keep_original_exact_one_gate():
    attacker = Fighter(name="A", atk=100, defense=50, hp=500, hp_max=500,
                       tags={"atk_skills": [
                           {"name": "己道", "class": "功法", "pr": 1, "cnt": -1,
                            "beilv": 1, "不可复活": 1.1, "控制": 1.1},
                       ]})
    defender = Fighter(name="B", atk=100, defense=50, hp=500, hp_max=500,
                       effects={"revive": {"name": "救命经", "ratio": .5, "pr": 1}})
    _damage, _notes = roll_attack_skills(attacker, defender, 100, random.Random(2))

    assert not defender.eff("_attack_no_revive")
    assert not defender.eff("revive_disabled")
    assert defender.effects.get("stun_turns", 0) == 0


def test_attack_unrevivable_blocks_a_lethal_hit():
    attacker = Fighter(name="A", atk=100, defense=50, hp=500, hp_max=500,
                       tags={"atk_skills": [
                           {"name": "断轮回", "class": "功法", "pr": 1, "cnt": -1,
                            "beilv": 1, "不可复活": 1},
                       ]})
    defender = Fighter(name="B", atk=100, defense=50, hp=1, hp_max=500,
                       effects={"revive": {"name": "救命经", "ratio": .5, "pr": 1}})
    _damage, _notes = roll_attack_skills(attacker, defender, 100, random.Random(2))

    assert not _try_revive(defender, [500, 0], 1, [], random.Random(3))


def test_defense_skill_reduces_and_reflects_only_on_its_trigger():
    name = "护身道"
    skill = ownway.create_own_way_skill("护体", name, "道友", uid="owner")
    doc = PlayerDoc(uid="owner", name="道友", ext={
        "gongfa": [name], "prof": {name: 0}, "ownway": {
            "name": name, "type": "护体", "skill": skill,
        },
        "combat_skill_loadout": {"攻击": [], "防御": [name], "生机": ""},
    })
    defender = build_fighter(
        doc, doc.name, 100, 50, 500, 0, {name: skill},
        skill_tables={"atk": [], "def": [skill], "heal": [], "boost": [], "revive": []},
    )
    attacker = Fighter(name="对手", atk=100, defense=50, hp=500, hp_max=500)
    hp = [500, 500]

    damage, _notes = roll_defense_skills(
        defender, 100, random.Random(31), attacker=attacker, hp=hp,
        attacker_index=0)

    assert damage == 90
    assert hp[0] == 490

    damage, notes = roll_defense_skills(
        defender, 100, random.Random(1), attacker=attacker, hp=hp,
        attacker_index=0)

    assert damage == 100
    assert hp[0] == 490
    assert notes == []


def test_revival_uses_selected_skill_growth_and_control_immunity():
    name = "轮回大道"
    skill = {
        "name": name, "class": "功法", "pr": .5, "cnt": -1, "beilv": 1,
        "复活技能": 1, "恢复比例": .2, "免控": 1,
        "攻击加成": .15, "防御加成": .15, "生命加成": 0,
        "创造者ID": "owner", "自身之道阶段": 0,
    }
    doc = PlayerDoc(uid="owner", ext={
        "gongfa": [name], "prof": {name: 0}, "ownway": {
            "name": name, "type": "轮回", "skill": skill,
        },
        "combat_skill_loadout": {"攻击": [], "防御": [], "生机": name},
    })
    fighter = build_fighter(doc, "owner", 100, 100, 1000, 0, {})

    assert fighter.effects["revive"]["name"] == name
    assert fighter.effects["revive"]["攻击加成"] == .15
    assert fighter.effects["revive"]["免控"] == 1


def test_causality_damage_ticks_at_target_action_start():
    attacker = Fighter(name="因果", atk=100, defense=50, hp=500, hp_max=500,
                       tags={"atk_skills": [
                           {"name": "因果道", "class": "功法", "pr": 1, "cnt": -1,
                            "beilv": 1.1, "负面效果": True, "负面回合": 2,
                            "负面类型": "因果反噬"},
                       ]})
    defender = Fighter(name="受术者", atk=100, defense=50, hp=500, hp_max=500)

    roll_attack_skills(attacker, defender, 100, random.Random(1))

    assert defender.effects["gongfa_negative"]["name"] == "因果反噬"
    assert defender.effects["gongfa_negative"]["turns"] == 2
