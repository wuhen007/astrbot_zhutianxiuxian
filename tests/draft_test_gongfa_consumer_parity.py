"""Unrun source-parity drafts for learning and transmission consumer differences."""

import copy
from core import extra_cultivation, gongfa_teaching as teaching
from core import daotreasure, ownway
from core.player import PlayerDoc


def draft_authored_technique_rows_match_both_producers_and_shared_consumers():
    author = PlayerDoc(uid="sutra-author", name="帝经作者", realm_index=18,
                       ext={"ownway": {"sutra": "岁月剑经",
                                        "sutra_created_at": 1_800_000_000_000}})
    treasure_owner = PlayerDoc(uid="treasure-author", name="器主", ext={
        "dt": {"technique": {"name": "万法终章", "type": "攻伐",
                              "createdAt": 1_800_000_000_100}},
    })
    world = {}

    changed = teaching.add_authored_gongfa(author, world, 1_800_000_000)
    changed = teaching.add_authored_gongfa(treasure_owner, world, 1_800_000_000) or changed

    rows = teaching.dynamic_gongfa_index(world)
    assert changed
    assert rows["岁月剑经"]["type"] == "帝经"
    assert rows["岁月剑经"]["修炼加成"] == 5
    assert rows["万法终章"]["type"] == "终极功法"
    assert rows["万法终章"]["修炼加成"] == 20
    assert teaching.add_authored_gongfa(author, world, 1_800_000_000) is False
    assert len(world[teaching.DYNAMIC_GONGFA_KEY]) == 2
    # User-created scripts follow source metadata's transfer default (transferable).
    assert teaching.check_teaching_requirement(
        "万法终章", "终极功法", "无演无尽", gongfa_data=rows["万法终章"],
        purpose="transfer")["ok"]


def draft_unique_treasure_creation_includes_dynamic_learning_row():
    owner = PlayerDoc(uid="treasure-owner", name="器主", ext={
        "dt": {"owned": "万法炉", "authority": "万法", "technique": None},
        "dt_authorities": {"万法": "完整"},
        "equipment": {"至宝": "万法炉"},
    })
    world = {"treasure": {"name": "万法炉", "owner_id": owner.uid,
                           "origin": 12, "uses": {}, "authorities": {"万法": "完整"}}}

    ok, _message, _delta = daotreasure.deduce(owner, "万法终章 攻伐", world, now=1_800_000_000)

    row = teaching.dynamic_gongfa_index(world)["万法终章"]
    assert ok
    assert row["type"] == "终极功法" and row["修炼加成"] == 20
    assert "万法终章" in owner.ext["gongfa"]
    assert owner.ext["dt"]["technique"]["createdAt"] == 1_800_000_000_000
    assert world["treasure"]["ultimate_technique"]["createdAt"] == 1_800_000_000_000
    old_origin = world["treasure"]["origin"]
    duplicate, _message, _delta = daotreasure.deduce(
        owner, "第二终极经", world, now=1_800_000_100)
    assert not duplicate
    assert world["treasure"]["origin"] == old_origin


def draft_runtime_catalog_conflict_does_not_overwrite_existing_metadata():
    world = {teaching.DYNAMIC_GONGFA_KEY: [
        {"name": "冲突经", "class": "功法", "type": "仙王法", "修炼加成": 7},
    ]}
    owner = PlayerDoc(uid="conflict", name="冲突作者",
                      ext={"ownway": {"sutra": "冲突经", "sutra_created_at": 1_800_000_000_000}})

    teaching.add_authored_gongfa(owner, world, 1_800_000_000)

    assert world[teaching.DYNAMIC_GONGFA_KEY] == [
        {"name": "冲突经", "class": "功法", "type": "仙王法", "修炼加成": 7},
    ]


def draft_legacy_catalog_owner_cannot_create_a_second_emperor_sutra():
    owner = PlayerDoc(uid="legacy-author", name="旧档作者", ext={})
    world = {teaching.DYNAMIC_GONGFA_KEY: [{
        "name": "旧档帝经", "class": "功法", "type": "帝经", "修炼加成": 5,
        "创造者ID": owner.uid,
    }]}

    assert teaching.authored_emperor_sutra_name(owner, world) == "旧档帝经"


def draft_dynamic_training_bonus_uses_catalog_and_preserves_disabled_legacy_rule():
    player = PlayerDoc(uid="learner", ext={"gongfa": ["动态帝经", "六相冰封"]})
    registry = {
        "动态帝经": {"name": "动态帝经", "class": "功法", "修炼加成": 5},
        "六相冰封": {"name": "六相冰封", "class": "功法", "修炼加成": 20},
    }

    assert teaching.cultivation_bonus(player, registry) == 5


def draft_ultimate_technique_requires_full_manha_authority_before_spending():
    owner = PlayerDoc(uid="treasure-owner", ext={
        "dt": {"owned": "万法炉", "authority": "万法"},
        "dt_authorities": {"万法": "残缺"},
        "equipment": {"至宝": "万法炉"},
    })
    world = {"treasure": {"name": "万法炉", "owner_id": owner.uid,
                           "origin": 12, "uses": {}, "authorities": {"万法": "残缺"}}}

    ok, message, _delta = daotreasure.deduce(owner, "万法终章 攻伐", world, now=1_800_000_000)

    assert not ok and "权柄残缺" in message
    assert world["treasure"]["origin"] == 12
    assert world["treasure"]["uses"] == {}
    assert teaching.dynamic_gongfa_index(world) == {}


def draft_original_runtime_catalog_rows_keep_all_producer_metadata():
    rows = [
        {"id": 10, "name": "旧帝经", "class": "功法", "type": "帝经",
         "修炼加成": 5, "出售价": 180_000_000, "创造者": "甲", "创造者ID": "1",
         "创造时间": "旧时间"},
        {"id": 11, "name": "终极法", "class": "功法", "type": "终极功法",
         "修炼加成": 20, "终极路线": "轮回", "出售价": 0, "稀有度": 10,
         "创造者": "乙", "创造者ID": "2", "创造时间": "新时间"},
    ]
    world = {}

    added = teaching.merge_dynamic_gongfa_registry(world, rows)

    assert added == 2
    assert teaching.dynamic_gongfa_index(world) == {row["name"]: row for row in rows}
    assert teaching.merge_dynamic_gongfa_registry(world, rows) == 0


def draft_dynamic_untransferable_applies_only_to_transmission():
    technique = {"name": "动态帝经", "class": "功法", "type": "帝经", "不可外传": True}
    learner = PlayerDoc(uid="learner", ext={"linggen": {"name": "普通", "type": "普通"}})
    before = copy.deepcopy(learner.model_dump())
    assert teaching.check_teaching_requirement(
        technique["name"], technique["type"], "万古无双", learner,
        gongfa_data=technique)["ok"]
    assert teaching.check_teaching_requirement(
        technique["name"], technique["type"], "万古无双", learner,
        gongfa_data=technique, batch=True)["ok"]
    for batch in (False, True):
        result = teaching.check_teaching_requirement(
            technique["name"], technique["type"], "万古无双", learner,
            gongfa_data=technique, batch=batch, purpose="transfer")
        assert not result["ok"] and result["reason"] == "untransferable"
    assert learner.model_dump() == before


def draft_single_and_bulk_yautai_roots_keep_source_field_difference():
    for name in ("妖帝古经", "万龙古经"):
        by_name = {"name": "小成妖体", "type": "普通"}
        assert not teaching.check_teaching_requirement(
            name, "帝经", "旷世奇才", target_root=by_name)["ok"]
        assert teaching.check_teaching_requirement(
            name, "帝经", "旷世奇才", target_root=by_name, batch=True)["ok"]
        assert not teaching.check_teaching_requirement(
            name, "帝经", "旷世奇才", target_root=by_name, purpose="transfer")["ok"]
        by_type = {"name": "转生化身", "type": "小成妖体"}
        assert teaching.check_teaching_requirement(
            name, "帝经", "旷世奇才", target_root=by_type)["ok"]
        assert not teaching.check_teaching_requirement(
            name, "帝经", "旷世奇才", target_root=by_type, batch=True)["ok"]
        assert teaching.check_teaching_requirement(
            name, "帝经", "旷世奇才", target_root=by_type, purpose="transfer")["ok"]


def draft_bulk_transmission_only_specials_do_not_leak_into_book_learning():
    for name, reason in (("愚钝真经", "foolish_script_aptitude"), ("混沌道经", "chaos_root")):
        args = (name, "帝经", "万古无双")
        ordinary = {"name": "普通", "type": "普通"}
        assert teaching.check_teaching_requirement(*args, target_root=ordinary)["ok"]
        assert teaching.check_teaching_requirement(*args, target_root=ordinary, batch=True)["ok"]
        assert teaching.check_teaching_requirement(*args, target_root=ordinary, purpose="transfer")["ok"]
        denied = teaching.check_teaching_requirement(
            *args, target_root=ordinary, purpose="transfer", batch=True)
        assert not denied["ok"] and denied["reason"] == reason


def draft_foolish_limited_learning_and_single_flower_gate():
    limited = teaching.check_teaching_requirement("限定古卷", "限定功法", "生而愚痴")
    assert not limited["ok"] and limited["reason"] == "foolish_aptitude"
    idle = PlayerDoc(uid="ordinary", realm_index=0, ext={})
    denied = teaching.check_teaching_requirement("基础呼吸法", "修炼功法", "万古无双", idle)
    assert not denied["ok"] and denied["reason"] == "flower_path_required"
    # Maintained UserSellAll.all_learn has no breathing-method route gate.
    assert teaching.check_teaching_requirement(
        "基础呼吸法", "修炼功法", "万古无双", idle, batch=True)["ok"]
    flower = PlayerDoc(uid="flower", realm_index=0, ext={})
    extra_cultivation.set_level(flower, "huafen", 2)
    extra_cultivation.select_track(flower, "huafen")
    assert teaching.check_teaching_requirement(
        "基础呼吸法", "修炼功法", "万古无双", flower)["ok"]


def draft_single_and_bulk_category_tables_keep_source_zero_fallback():
    assert teaching.check_teaching_requirement("拳谱", "武学", "天弃之人")["level"] == 0
    assert teaching.check_teaching_requirement("拳谱", "武学", "天弃之人", batch=True)["level"] == 8
    assert teaching.check_teaching_requirement("静心诀", "精神法门", "超凡资质")["ok"]
    assert not teaching.check_teaching_requirement("静心诀", "精神法门", "超凡资质", batch=True)["ok"]
