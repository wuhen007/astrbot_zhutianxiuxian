"""Focused regressions for Endless combat skill consumers."""

import random

from core.combat.engine import (
    Fighter, _raid_strike, _team_strike, _try_revive, run_raid,
)
from core.combat.loadout import build_fighter
from core.player import PlayerDoc
from core.tuanben import player_fighter


def _player(name="道友"):
    skill = {
        "name": "涅槃经", "class": "功法", "复活技能": 1, "恢复比例": .6,
        "pr": 1, "cnt": -1,
    }
    doc = PlayerDoc(uid="u1", name=name, ext={
        "gongfa": ["涅槃经"], "combat_skill_loadout": {
            "攻击": [], "防御": [], "生机": "涅槃经",
        },
    })
    return doc, skill


def test_endless_equip_skill_pool_installs_canonical_lethal_revive():
    doc, skill = _player()
    fighter = build_fighter(doc, doc.name, 100, 50, 500, 0, {"涅槃经": skill},
                            skill_tables={"atk": [], "def": [], "heal": [],
                                          "boost": [], "revive": [skill]})
    hp = [0]

    assert _try_revive(fighter, hp, 0, [], random.Random(1))
    assert hp[0] == 300


def test_wanxiang_and_emperor_builders_preserve_configured_skills_and_zhezi():
    doc, skill = _player()
    doc.ext["combat_skill_loadout"]["生机"] = "涅槃经"
    doc.ext["prof"] = {"者字秘": 1000}
    doc.ext["gongfa"].append("者字秘")
    zhezi = {"name": "者字秘", "class": "功法", "复活技能": 1,
             "恢复比例": .1, "pr": 1, "cnt": -1}
    tables = {"atk": [], "def": [], "heal": [], "boost": [], "revive": [skill]}
    tomb_fighter = build_fighter(doc, doc.name, 100, 50, 500, 0,
                                 {"涅槃经": skill, "者字秘": zhezi},
                                 skill_tables={**tables, "revive": [skill, zhezi]})
    doc.ext["combat_skill_loadout"]["生机"] = "者字秘"
    raid_fighter = player_fighter(
        "u1", doc.name, 100, 50, 500, 500, 0, speed=100, doc=doc,
        item_lookup={"涅槃经": skill, "者字秘": zhezi}.get,
        skill_tables={**tables, "revive": [skill, zhezi]})

    assert tomb_fighter.effects["revive"]["name"] == "涅槃经"
    assert raid_fighter.effects["revive"]["name"] == "者字秘"
    assert [row["name"] for row in raid_fighter.tags["raid_revive_skills"]] == ["者字秘"]
    assert raid_fighter.tags["raid_memory_death_tier"] == 0
    assert raid_fighter.tags["raid_suiyun_revives"] == 0


def test_emperor_raid_uses_only_the_equipped_vitality_skill_sequence():
    player = Fighter(
        name="道友", atk=1, defense=1, hp=100, hp_max=100,
        tags={"key": "u1", "speed": 100, "raid_revive_skills": [{
            "name": "涅槃经", "class": "功法", "复活技能": 1,
            "恢复比例": .3, "恢复比例上限": .9,
        }]},
    )
    boss = Fighter(name="帝尊", atk=1_000_000, defense=1, hp=10**12, hp_max=10**12,
                   speed=5000, tags={"key": "boss", "speed": 5000})

    result = run_raid([player], boss, random.Random(7), max_rounds=8)

    assert sum("【涅槃经】" in line for line in result.log) == 1


def test_legacy_zhezi_argument_does_not_add_a_raid_revive_source():
    doc, _ = _player()
    doc.ext["combat_skill_loadout"]["生机"] = ""
    fighter = player_fighter(
        "u1", doc.name, 100, 50, 500, 500, 0, 2, speed=100,
        doc=doc, item_lookup=lambda name: None,
        skill_tables={"atk": [], "def": [], "heal": [], "boost": [], "revive": []},
    )

    assert fighter.tags["raid_revive_skills"] == []


def test_failed_revive_skill_continues_to_next_equipped_skill():
    player = Fighter(
        name="道友", atk=1, defense=1, hp=100, hp_max=100,
        tags={"key": "u1", "speed": 100, "raid_revive_skills": [
            {"name": "失败功法", "class": "功法", "复活技能": 1,
             "恢复比例": .4, "pr": 1, "_trigger_suppression": 1.0},
            {"name": "后续功法", "class": "功法", "复活技能": 1, "恢复比例": .6, "pr": 1},
        ]},
    )
    boss = Fighter(name="帝尊", atk=1_000_000, defense=1, hp=10**12, hp_max=10**12,
                   speed=5000, tags={"key": "boss", "speed": 5000})

    result = run_raid([player], boss, random.Random(8), max_rounds=4)

    assert not any("【失败功法】" in line for line in result.log)
    assert any("【后续功法】" in line for line in result.log)


def test_raid_revive_missing_or_zero_pr_uses_original_default_chance():
    for seed, skill in enumerate((
        {"name": "缺省触发率", "class": "功法", "复活技能": 1, "恢复比例": .5},
        {"name": "零值触发率", "class": "功法", "复活技能": 1,
         "恢复比例": .5, "pr": 0},
    ), 20):
        player = Fighter(name="道友", atk=1, defense=1, hp=100, hp_max=100,
                         tags={"key": f"u{seed}", "speed": 100,
                               "raid_revive_skills": [skill]})
        boss = Fighter(name="帝尊", atk=1_000_000, defense=1, hp=10**12,
                       hp_max=10**12, speed=5000,
                       tags={"key": "boss", "speed": 5000})

        result = run_raid([player], boss, random.Random(seed), max_rounds=4)

        assert any(f"【{skill['name']}】" in line for line in result.log)


def test_memory_death_factor_precedes_equipped_revive_skill():
    player = Fighter(name="记忆命途", atk=1, defense=1, hp=100, hp_max=100,
                     tags={"key": "u1", "speed": 5000, "raid_is_player": True,
                           "raid_memory_death_tier": 1,
                           "raid_revive_skills": [{"name": "涅槃经", "class": "功法",
                               "复活技能": 1, "恢复比例": .6, "pr": 1}]})
    boss = Fighter(name="帝尊", atk=1_000_000, defense=1, hp=10**12, hp_max=10**12,
                   speed=5000, tags={"key": "boss", "speed": 5000})

    result = run_raid([player], boss, random.Random(9), max_rounds=1)

    assert any("【死亡·拒绝终结】" in line for line in result.log)
    assert not any("【涅槃经】" in line for line in result.log)


def test_zhezi_exhaustion_closes_later_skill_revives_without_an_extra_source():
    player = Fighter(name="道友", atk=1, defense=1, hp=100, hp_max=100,
                     tags={"key": "u1", "speed": 100, "gongfa_prof": {"者字秘": 1000},
                           "raid_revive_skills": [
                               {"name": "者字秘", "class": "功法",
                                "复活技能": 1, "恢复比例": .1, "pr": 1},
                               {"name": "额外复活技", "class": "功法",
                                "复活技能": 1, "恢复比例": 1, "pr": 1},
                           ]})
    boss = Fighter(name="帝尊", atk=1_000_000, defense=1, hp=10**12, hp_max=10**12,
                   speed=5000, tags={"key": "boss", "speed": 5000})

    result = run_raid([player], boss, random.Random(10), max_rounds=8)

    assert sum("【者字秘】" in line for line in result.log) == 2
    # Once both Zhezi charges have been used, the later ordinary skill is closed too.
    assert not any("【额外复活技】" in line for line in result.log)


def test_ordinary_revive_does_not_consume_remaining_zhezi_charges():
    player = Fighter(
        name="道友", atk=1, defense=1, hp=100, hp_max=100,
        tags={"key": "u1", "speed": 100, "gongfa_prof": {"者字秘": 1000},
              "raid_revive_skills": [
                  {"name": "普通复活技", "class": "功法", "复活技能": 1,
                   "恢复比例": 1, "pr": 1},
                  {"name": "者字秘", "class": "功法", "复活技能": 1,
                   "恢复比例": .1, "pr": 1},
              ]},
    )
    boss = Fighter(name="帝尊", atk=1_000_000, defense=1, hp=10**12,
                   hp_max=10**12, speed=5000,
                   tags={"key": "boss", "speed": 5000})

    result = run_raid([player], boss, random.Random(21), max_rounds=8)

    assert sum("【普通复活技】" in line for line in result.log) == 1
    assert sum("【者字秘】" in line for line in result.log) == 2


def test_unconfigured_raid_revive_loadout_uses_original_auto_selection():
    doc, skill = _player()
    doc.ext.pop("combat_skill_loadout")
    other = {"name": "候补复活技", "class": "功法", "复活技能": 1,
             "恢复比例": .4, "pr": 1, "cnt": -1}
    fighter = player_fighter(
        "u1", doc.name, 100, 50, 500, 500, 0, doc=doc,
        item_lookup={"涅槃经": skill, "候补复活技": other}.get,
        skill_tables={"atk": [], "def": [], "heal": [], "boost": [],
                      "revive": [skill, other]},
    )

    assert [row["name"] for row in fighter.tags["raid_revive_skills"]] == ["涅槃经"]


def test_emperor_raid_ticks_memory_attack_and_max_hp_growth_each_round():
    player = Fighter(
        name="记忆命途", atk=100, defense=10, hp=100_000, hp_max=100_000,
        speed=1000, tags={"key": "u1", "speed": 1000,
                          "raid_is_player": True,
                          "raid_memory_negative_tier": 2,
                          "raid_memory_conflict_tier": 1},
    )
    boss = Fighter(name="帝尊", atk=1, defense=10**9, hp=10**12, hp_max=10**12,
                   speed=1, tags={"key": "boss", "speed": 1, "raid_is_boss": True})

    run_raid([player], boss, random.Random(11), max_rounds=3)

    assert player.atk == 106
    assert player.hp_max == 102_000


def test_emperor_raid_records_memory_before_a_dodged_attack():
    class DodgeRandom(random.Random):
        def __init__(self):
            self.values = iter((0.99, 0.5, 0.0))

        def random(self):
            return next(self.values)

    player = Fighter(
        name="记忆命途", atk=100, defense=10, hp=100_000, hp_max=100_000,
        speed=5000, tags={"key": "u1", "speed": 5000,
                          "raid_is_player": True, "raid_memory_trick_tier": 3},
    )
    boss = Fighter(name="帝尊", atk=1, defense=10**9, hp=10**12, hp_max=10**12,
                   speed=1, tags={"key": "boss", "speed": 1, "raid_is_boss": True,
                                  }, effects={"dodge_chance": 0.45})

    result = run_raid([player], boss, DodgeRandom(), max_rounds=1)

    assert player.tags["raid_memory"]["attacks"] == 1
    assert boss.hp == 10**12
    assert any("看穿攻势，避开一击" in line for line in result.log)


def test_emperor_raid_memory_death_treats_boss_as_protected_from_execution():
    player = Fighter(name="记忆命途", atk=1, defense=10, hp=100_000, hp_max=100_000,
                     speed=5000, tags={"key": "u1", "speed": 5000,
                                       "raid_is_player": True,
                                       "raid_memory_death_tier": 3})
    boss = Fighter(name="帝尊", atk=1, defense=10**9, hp=10**12, hp_max=10**12,
                   speed=1, tags={"key": "boss", "speed": 1, "raid_is_boss": True})

    result = run_raid([player], boss, random.Random(13), max_rounds=32)

    assert any("承受生命上限25%的伤害，未触发直接处决" in line for line in result.log)


def test_emperor_raid_continues_ordinary_revive_after_memory_survival_is_spent():
    player = Fighter(
        name="记忆命途", atk=1, defense=1, hp=10, hp_max=100,
        tags={"key": "u1", "speed": 100, "raid_is_player": True,
              "raid_memory_death_tier": 1,
              "raid_revive_skills": [{"name": "涅槃经", "class": "功法",
                                      "恢复比例": 1, "pr": 1}]},
    )
    boss = Fighter(name="帝尊", atk=1000, defense=1, hp=10**12, hp_max=10**12,
                   speed=5000, tags={"key": "boss", "speed": 5000, "raid_is_boss": True})

    result = run_raid([player], boss, random.Random(14), max_rounds=8)

    assert any("【死亡·拒绝终结】" in line for line in result.log)
    assert sum("【涅槃经】" in line for line in result.log) == 1


def test_push_750_displaces_a_real_team_action_bar_without_control_flag():
    attacker = Fighter(name="推条者", atk=100, defense=50, hp=500, hp_max=500,
                       speed=1000, tags={"atk_skills": [{
                           "name": "千钧推条", "class": "功法", "pr": 1, "cnt": -1,
                           "beilv": 1, "推条": 750,
                       }]})
    defender = Fighter(name="目标", atk=100, defense=50, hp=5000, hp_max=5000,
                       speed=1000, tags={"key": "defender"})
    bars = [500, 1000]

    attacker.tags["key"] = "attacker"
    _team_strike(attacker, defender, random.Random(1), 1, [], [500, 5000],
                 {id(attacker): 0, id(defender): 1}, {id(attacker): 0, id(defender): 0},
                 0, bars)

    assert bars[1] == 250


def test_push_750_displaces_a_real_single_battle_action_bar_without_control_flag():
    attacker = Fighter(name="推条者", atk=100, defense=50, hp=500, hp_max=500,
                       tags={"atk_skills": [{
                           "name": "千钧推条", "class": "功法", "pr": 1, "cnt": -1,
                           "beilv": 1, "推条": 750,
                       }]})
    defender = Fighter(name="目标", atk=100, defense=50, hp=5000, hp_max=5000)
    bars = [1000, 2000]

    from core.combat.engine import roll_attack_skills
    roll_attack_skills(attacker, defender, 100, random.Random(1),
                       action_bars=bars, attacker_index=0, defender_index=1)

    assert bars[1] == 1250


def test_push_750_displaces_raid_action_bar_without_control_flag():
    attacker = Fighter(name="推条者", atk=100, defense=50, hp=500, hp_max=500,
                       tags={"key": "player", "atk_skills": [{
                           "name": "千钧推条", "class": "功法", "pr": 1, "cnt": -1,
                           "beilv": 1, "推条": 750,
                       }]})
    boss = Fighter(name="Boss", atk=100, defense=50, hp=5000, hp_max=5000,
                   tags={"key": "boss"})
    bars = {"player": 0, "boss": 1000}

    _raid_strike(attacker, boss, {"player": 500, "boss": 5000},
                 random.Random(1), [], 1, bars)

    assert bars["boss"] == 250


def test_emperor_raid_records_unique_attack_and_defense_gongfa_triggers():
    attack_owner = "斗字秘"
    defense_owner = "皆字秘"
    player = Fighter(
        name="功法触发者", atk=100, defense=100, hp=1_000_000, hp_max=1_000_000,
        speed=5000,
        tags={"key": "u1", "speed": 5000, "raid_is_player": True,
              "raid_learned_gongfa": {attack_owner, defense_owner},
              "raid_revive_skills": [],
              "gongfa_prof": {attack_owner: 0, defense_owner: 0},
              "atk_skills": [{"name": "斗字秘", "熟练度归属": attack_owner,
                              "class": "功法", "pr": 1, "cnt": -1, "beilv": 1}],
              "def_skills": [{"name": "皆字秘", "熟练度归属": defense_owner,
                              "class": "功法", "pr": 1, "cnt": -1,
                              "beilv": 0.9}]},
    )
    boss = Fighter(name="帝尊", atk=10, defense=100, hp=10**12, hp_max=10**12,
                   speed=5000, tags={"key": "boss", "speed": 5000,
                                     "raid_is_boss": True})

    run_raid([player], boss, random.Random(17), max_rounds=1)

    assert player.tags["raid_triggered_gongfa"] == {attack_owner, defense_owner}


def test_emperor_raid_records_a_learned_revive_gongfa_for_proficiency():
    owner = "涅槃经"
    player = Fighter(
        name="将死的修士", atk=1, defense=1, hp=1, hp_max=100,
        tags={"key": "u1", "speed": 100, "raid_is_player": True,
              "raid_learned_gongfa": {owner}, "gongfa_prof": {owner: 0},
              "raid_revive_skills": [{"name": owner, "熟练度归属": owner,
                                       "class": "功法", "恢复比例": 0.5,
                                       "pr": 1}]},
    )
    boss = Fighter(name="帝尊", atk=1000, defense=1, hp=10**12, hp_max=10**12,
                   speed=5000, tags={"key": "boss", "speed": 5000,
                                     "raid_is_boss": True})

    run_raid([player], boss, random.Random(18), max_rounds=2)

    assert player.tags["raid_triggered_gongfa"] == {owner}


def test_emperor_raid_records_attack_skill_trigger_before_dodge_resolution():
    class AlwaysProcRandom(random.Random):
        def random(self):
            return 0.0

    owner = "破势秘术"
    player = Fighter(
        name="团本道友", atk=10_000, defense=1, hp=100_000, hp_max=100_000,
        speed=5000, tags={
            "key": "u1", "speed": 5000, "raid_is_player": True,
            "raid_learned_gongfa": {owner}, "raid_revive_skills": [],
            "atk_skills": [{"name": owner, "class": "功法", "熟练度归属": owner,
                            "pr": 1, "cnt": -1, "beilv": 1,
                            "不可防御": 0}],
        },
    )
    boss = Fighter(
        name="帝尊", atk=1, defense=1, hp=10**12, hp_max=10**12, speed=1,
        tags={"key": "boss", "speed": 1, "raid_is_boss": True},
        effects={"dodge_chance_once": 1},
    )

    result = run_raid([player], boss, AlwaysProcRandom(23), max_rounds=1)

    assert result.triggered_gongfa["u1"] == [owner]
    assert boss.hp == boss.hp_max
    assert any("看穿攻势，避开一击" in line for line in result.log)


def test_emperor_raid_excludes_unlearned_triggered_skill_owners():
    player = Fighter(
        name="功法触发者", atk=100, defense=100, hp=100_000, hp_max=100_000,
        speed=5000,
        tags={"key": "u1", "speed": 5000, "raid_is_player": True,
              "raid_learned_gongfa": {"已学功法"}, "raid_revive_skills": [],
              "atk_skills": [{"name": "未学攻击功法", "熟练度归属": "未学攻击功法",
                               "class": "功法", "pr": 1, "cnt": -1, "beilv": 1}],
              "def_skills": [{"name": "未学防御功法", "熟练度归属": "未学防御功法",
                               "class": "功法", "pr": 1, "cnt": -1,
                               "beilv": 0.9}]},
    )
    boss = Fighter(name="帝尊", atk=10, defense=10**9, hp=10**12, hp_max=10**12,
                   speed=1000, tags={"key": "boss", "speed": 1000,
                                     "raid_is_boss": True, "aoe": True})

    result = run_raid([player], boss, random.Random(19), max_rounds=4)

    assert result.triggered_gongfa["u1"] == []


def test_emperor_raid_keeps_madoka_innate_revive_after_skill_sequence():
    revived = None
    for seed in range(20):
        player = Fighter(
            name="鹿目圆道友", atk=7, defense=9, hp=1, hp_max=100,
            speed=1000, tags={"key": "madoka", "speed": 1000,
                             "raid_is_player": True, "raid_learned_gongfa": set(),
                             "raid_revive_skills": [], "linggen_name": "鹿目圆"},
        )
        boss = Fighter(
            name="帝尊", atk=1_000_000, defense=1, hp=10**12, hp_max=10**12,
            speed=5000, tags={"key": "boss", "speed": 5000, "raid_is_boss": True},
        )
        result = run_raid([player], boss, random.Random(seed), max_rounds=1)
        if any("化身为「圆神」" in line for line in result.log):
            revived = (player, result)
            break

    assert revived is not None
    player, result = revived
    assert player.tags["linggen_name"] == "圆神"
    assert (player.atk, player.defense, player.hp_max) == (700, 900, 10_000)
    assert result.player_hp["madoka"] == 10_000
    assert result.triggered_gongfa["madoka"] == []


def test_battle_proficiency_has_original_daily_and_total_caps():
    from core import trib

    doc = PlayerDoc(uid="prof-cap", ext={
        "gongfa": ["斗字秘", "皆字秘"],
        "prof": {"斗字秘": 999, "皆字秘": 0},
        "prof_daily": {"date": "2026-12-09", "gains": {"皆字秘": 19}},
    })

    gains = trib.settle_battle_proficiency(
        doc, {"斗字秘", "皆字秘", "未学功法", "皆字秘"},
        1_796_800_000,
    )

    assert gains == {"斗字秘": 1, "皆字秘": 1}
    assert doc.ext["prof"] == {"斗字秘": 1000, "皆字秘": 1}
    assert doc.ext["prof_daily"]["gains"] == {"皆字秘": 20, "斗字秘": 1}


def test_imported_legacy_mastery_reaches_team_raid_consumers_without_overwrite():
    from core.legacy_import import normalize_player

    raw = {
        "名号": "旧档团本道友", "学习的功法": ["斗字秘"],
        "功法熟练度": {"斗字秘": 750},
    }
    imported, _ = normalize_player(raw, "legacy-raid-prof")
    doc = PlayerDoc(**imported)
    skill = {"name": "斗字秘", "class": "功法", "pr": 0.5, "cnt": -1,
             "beilv": 1, "熟练度归属": "斗字秘"}

    fighter = player_fighter(
        doc.uid, doc.name, 100, 50, 500, 500, 0, doc=doc,
        item_lookup={}, skill_tables={"atk": [skill], "def": [], "heal": [],
                                      "boost": [], "revive": []},
    )

    assert fighter.tags["gongfa_prof"]["斗字秘"] == 750
    from core import trib
    assert trib.prof_of(doc)["斗字秘"] == 750

    doc.ext["prof"]["斗字秘"] = 900
    merged = PlayerDoc(**doc.model_dump())
    assert trib.prof_of(merged)["斗字秘"] == 900
