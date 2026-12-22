"""独立试炼宇宙规则引擎；状态与主线玩家文档完全分离。"""
from __future__ import annotations

import copy
import json
import math
import random as random_mod
import re
import time
from collections.abc import Mapping
from typing import Any

KEY = "trial_universe"
LEGACY_KEYS = (KEY, "试炼宇宙", "trialUniverse")
VERSION = 1
TRIAL_UNIVERSE_LOCATION = 0.6
TRIAL_COMMAND_PATTERN = r"^#试炼宇宙(?:\s+.*|帮助(?:\s+.*)?|$)$"
MAX_POINTS = 1_000_000_000
TRIAL_HELP_THEMES = (
    {"id": "terminal", "name": "主神终端", "index": 1},
    {"id": "dossier", "name": "禁忌档案", "index": 2},
    {"id": "astral", "name": "诸界星图", "index": 3},
)
TRIAL_ENTRY_BLOCK = (
    "【试炼宇宙·入口维护】该路线暂缓接纳新角色，已有角色照常游玩。"
    "请选择 #降临 修仙界 或 #降临 剑与魔法。"
)

TRIAL_WORLDS: dict[str, dict[str, Any]] = {
    "末日": {"name": "灰烬长夜", "danger": 22, "wounds": 24, "horror": 8,
            "intro": "太阳熄灭后的第七日，地下避难城开始按体温清点活人。",
            "tasks": ["穿越灰雪街区，取得避难城坐标", "修复生命维持核心，护送最后一组幸存者", "守住黎明闸门，抵达回归信标"]},
    "灵异": {"name": "空号病院", "danger": 26, "wounds": 10, "horror": 22,
            "intro": "废弃病院每夜多出一张床，广播正在呼叫尚未出生之人的名字。",
            "tasks": ["核对病房名册，识别虚构床位", "追查午夜广播，封存索命录音", "护送仍有影子的病人离开七号门"]},
    "科幻": {"name": "寂星协议", "danger": 24, "wounds": 22, "horror": 12,
            "intro": "远航舰队抵达了一颗由人类求救信号拼成的行星，舰载智能宣布全员已经死亡。",
            "tasks": ["穿越失压甲板，恢复离线生命扫描", "夺回导航权限，识别复制船员", "关闭同化核心，发射逃生舱"]},
    "不可名状": {"name": "逆月之海", "danger": 32, "wounds": 8, "horror": 30,
                  "intro": "月亮沉在海底，潮汐却从每个人的梦里上涨。直视真相的人逐渐忘记自己属于人类。",
                  "tasks": ["记录不会改写的潮汐刻度", "收集三枚沉梦锚，拒绝深海呼名", "遮蔽逆月，守住自我并点亮归航灯"]},
    "魔幻": {"name": "食誓王庭", "danger": 25, "wounds": 20, "horror": 16,
             "intro": "王国依靠吞食誓言延续，城中每座雕像都保留着上一位许愿者的心跳。",
             "tasks": ["进入无声城，寻回被夺走的姓名", "破坏食誓祭坛，解开活人石化契约", "携带王庭罪证穿越断誓之门"]},
    "修仙": {"name": "葬仙药园", "danger": 28, "wounds": 26, "horror": 12,
             "intro": "仙宗药园里种着历代飞升者，所谓天赐仙露，正沿天穹裂隙一滴滴落下。",
             "tasks": ["辨认活人药田，取得守园符令", "斩断采生阵脉，救出将被炼化的同伴", "熄灭接引仙灯，逃离伪飞升大阵"]},
}
TYPES = tuple(TRIAL_WORLDS)
GOODS = {"医疗包": 60, "定神剂": 60, "界障护符": 100}
MODES = {
    "谨慎": {"progress": 1, "ticks": 2, "hp": 4, "sanity": 3, "danger": -8},
    "强攻": {"progress": 2, "ticks": 1, "hp": 12, "sanity": 4, "danger": 15},
    "调查": {"progress": 1, "ticks": 1, "hp": 3, "sanity": 10, "danger": 0},
}
TRIAL_HELP = "\n".join([
    "【试炼宇宙·主神空间】进入诸界，完成任务，活着回归；以积分强化，直至成神。",
    "#试炼宇宙 状态 / 世界 / 任务 / 规则 / 帮助",
    "#试炼宇宙 进入 末日|灵异|科幻|不可名状|魔幻|修仙 确认",
    "#试炼宇宙 行动 谨慎|强攻|调查；#试炼宇宙 结算",
    "#试炼宇宙 兑换 [医疗包|定神剂|界障护符]；#试炼宇宙 使用 [物品]",
    "#试炼宇宙 强化 [体魄|精神]；#试炼宇宙 成神 确认；#试炼宇宙 重生 确认",
    "新角色入口维护中；已有试炼档案继续开放。每种世界三阶段任务各需4点进度，时限12格。",
])
TRIAL_RULES = "\n".join([
    "【试炼规则与死亡代价】",
    "三阶段各需4点进度，最多12格行动时限；仅主动行动或使用物品推进时限，离线不扣生命。",
    "谨慎：进度+1、时限+2；强攻：进度+2、时限+1，有情报时消耗1情报额外+1；调查：进度+1、情报+1、时限+1、消耗精神10点。情报上限3，阶段完成后保留。",
    "每次行动先付固定生命/精神代价，再判定额外遭遇；风险按世界基础危险度+阶段×3+该类型历史通关增幅+行动修正-情报×6-精神等级计算，并限制在10%~70%。",
    "同类型每次历史通关使遇险率+2个百分点（最高+15），遭遇的额外生命/精神损伤各+2（最高+60）；重生后历史难度保留。",
    "生命、精神归零或任务超时而未完成，本世死亡；任务面板显示当前精确风险和遭遇伤害。",
    "活着结算获得350积分；首次通关该类型另得500积分及本世凭证。主神空间免费修复生命与精神。",
    "死亡清空本世积分、强化、物品与凭证；保留历史通关、死亡与最近履历。重生时以凡躯和两份基础补给开始。",
    "医疗包/定神剂恢复45点；界障护符令下一次遭遇的额外损伤减半，不抵消固定代价。使用物品占1格时限。",
    "成神需本世六类凭证、体魄/精神各5级及3000积分；扣除积分后成为真神，对应无境，不改变主线境界。",
    "新角色入口由原版 openingArrival 暂停；此路线只持有独立试炼档案，不写入主线角色状态、位置或财产。",
])
_MUTATIONS = {"入界", "进入", "行动", "结算", "重生", "使用", "兑换", "强化", "成神"}


def _ensure(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _integer(value: Any, maximum: int = MAX_POINTS) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= maximum


def _maximum(state: dict, key: str) -> int:
    return 100 + state["body"]["体魄" if key == "hp" else "精神"] * 8


def _body() -> dict:
    return {"体魄": 0, "精神": 0, "hp": 100, "sanity": 100}


def _starter_bag() -> dict:
    return {"医疗包": 1, "定神剂": 1, "界障护符": 0}


def create_trial_state(now: int | None = None) -> dict:
    now = int(time.time() * 1000) if now is None else now
    _ensure(_integer(now, 9_007_199_254_740_991), "时间参数异常。")
    return {
        "version": VERSION, "revision": 0, "createdAt": now,
        "status": "active", "place": "主神空间", "body": _body(),
        "credits": 0, "bag": _starter_bag(), "run": None, "seals": [],
        "clears": 0, "deaths": 0, "clearedTypes": {kind: 0 for kind in TYPES},
        "divinity": "凡躯", "realm": "", "history": [], "deathRecords": [], "receipts": [],
    }


def _validate_tree(value: Any, depth: int = 0) -> None:
    _ensure(depth <= 8, "试炼存档结构异常。")
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, int):
        _ensure(_integer(value, 9_007_199_254_740_991), "试炼数值异常。")
        return
    if isinstance(value, str):
        _ensure(len(value) <= 6000, "试炼文本过长。")
        return
    _ensure(isinstance(value, (dict, list)) and len(value) <= 100, "试炼存档结构异常。")
    entries = value.items() if isinstance(value, dict) else enumerate(value)
    for key, child in entries:
        _ensure(not isinstance(value, dict) or isinstance(key, str), "试炼存档键名异常。")
        _ensure(key not in ("__proto__", "constructor", "prototype"), "试炼存档键名异常。")
        _validate_tree(child, depth + 1)


def validate_trial_state(state: dict) -> None:
    _validate_tree(state)
    _ensure(isinstance(state, dict) and state.get("version") == VERSION, "试炼存档版本异常。")
    _ensure(state.get("status") in {"active", "dead", "ascended"}, "试炼存档状态异常。")
    for key in ("revision", "createdAt", "credits", "clears", "deaths"):
        maximum = 9_007_199_254_740_991 if key in {"revision", "createdAt"} else MAX_POINTS
        _ensure(_integer(state.get(key), maximum), f"试炼字段{key}异常。")
    body = state.get("body")
    _ensure(isinstance(body, dict) and _integer(body.get("体魄"), 5) and _integer(body.get("精神"), 5), "试炼强化数据异常。")
    _ensure(_integer(body.get("hp"), _maximum(state, "hp"))
            and _integer(body.get("sanity"), _maximum(state, "sanity")), "试炼生命或精神数据异常。")
    bag = state.get("bag")
    _ensure(isinstance(bag, dict) and set(bag) <= set(GOODS)
            and all(_integer(count, 99) for count in bag.values()), "试炼物品数据异常。")
    seals = state.get("seals")
    _ensure(isinstance(seals, list) and len(seals) <= len(TYPES)
            and len(set(seals)) == len(seals) and all(kind in TRIAL_WORLDS for kind in seals), "试炼凭证数据异常。")
    cleared = state.get("clearedTypes")
    _ensure(isinstance(cleared, dict) and set(cleared) == set(TYPES)
            and all(_integer(value) for value in cleared.values())
            and sum(cleared.values()) == state["clears"], "试炼通关记录异常。")
    _ensure(all(cleared[kind] > 0 for kind in seals), "试炼凭证缺少通关记录。")
    for key, limit in (("history", 24), ("receipts", 64), ("deathRecords", 20)):
        _ensure(isinstance(state.get(key), list) and len(state[key]) <= limit, f"试炼字段{key}异常。")
    _ensure(all(isinstance(record, dict) and _integer(record.get("at"), 9_007_199_254_740_991)
                and isinstance(record.get("command"), str) and isinstance(record.get("message"), str)
                for record in state["history"]), "试炼履历异常。")
    _ensure(all(isinstance(record, dict) and isinstance(record.get("id"), str)
                and 0 < len(record["id"]) <= 200 and isinstance(record.get("message"), str)
                for record in state["receipts"]), "试炼消息记录异常。")
    _ensure(len({record["id"] for record in state["receipts"]}) == len(state["receipts"]), "试炼消息记录异常。")
    _ensure(all(isinstance(record, dict) and _integer(record.get("life"))
                and 0 < record["life"] <= state["deaths"]
                and _integer(record.get("at"), 9_007_199_254_740_991)
                and isinstance(record.get("reason"), str) for record in state["deathRecords"]), "试炼死亡记录异常。")
    run = state.get("run")
    valid_run = run is None or (isinstance(run, dict) and run.get("type") in TRIAL_WORLDS
        and _integer(run.get("stage"), 3) and _integer(run.get("progress"), 3)
        and _integer(run.get("ticks"), 12) and _integer(run.get("intel"), 3)
        and isinstance(run.get("ward"), bool) and _integer(run.get("enteredAt"), 9_007_199_254_740_991)
        and (run["stage"] < 3 or run["progress"] == 0)
        and (run["stage"] == 3 or run["ticks"] < 12))
    _ensure(valid_run, "试炼任务数据异常。")
    _ensure(state.get("place") == (TRIAL_WORLDS[run["type"]]["name"] if run else "主神空间"), "试炼位置数据异常。")
    if state["status"] == "dead":
        _ensure(run is None and body["hp"] == 0 and body["sanity"] == 0 and state["credits"] == 0
                and body["体魄"] == 0 and body["精神"] == 0 and not seals
                and all(value == 0 for value in bag.values()), "试炼死亡状态异常。")
    else:
        _ensure(body["hp"] > 0 and body["sanity"] > 0, "试炼生命或精神数据异常。")
    if state["status"] == "ascended":
        _ensure(run is None and state["divinity"] == "真神" and state["realm"] == "无境"
                and body["体魄"] == 5 and body["精神"] == 5 and len(seals) == 6, "试炼神阶数据异常。")
    else:
        _ensure(state.get("divinity") == "凡躯" and state.get("realm") == "", "试炼神阶数据异常。")


def encode_trial_state(state: Mapping) -> dict:
    """Return a validated detached JSON-compatible record for the trial-only store."""
    result = copy.deepcopy(dict(state))
    validate_trial_state(result)
    json.dumps(result, ensure_ascii=False, allow_nan=False)
    return result


def decode_trial_state(raw: Any) -> dict | None:
    """Decode the original v1 JSON schema without resetting or changing its fields."""
    try:
        if isinstance(raw, str):
            raw = json.loads(raw)
        if not isinstance(raw, Mapping):
            return None
        state = copy.deepcopy(dict(raw))
        validate_trial_state(state)
        return state
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return None


def import_legacy_trial_state(main_profile: Any, *, source_revision: int | None = None,
                              trial_revision: int | None = None) -> dict | None:
    """Clone an existing trial record once; never create or alter main-player fields."""
    if isinstance(main_profile, Mapping):
        profile = main_profile
    else:
        profile = {name: getattr(main_profile, name, None) for name in ("uid", "ext")}
    ext = profile.get("ext") if isinstance(profile.get("ext"), Mapping) else {}
    legacy = ext.get("legacy_source") if isinstance(ext.get("legacy_source"), Mapping) else {}
    has_current_marker = "power_place" in ext or "power_place" in profile
    current_marker = ext.get("power_place", profile.get("power_place"))
    for source in (ext, legacy, profile):
        if source is legacy and has_current_marker and _number(current_marker) != TRIAL_UNIVERSE_LOCATION:
            continue
        for key in LEGACY_KEYS:
            if key in source:
                state = decode_trial_state(source[key])
                if state is None:
                    continue
                source_rev = (source_revision if source_revision is not None else
                              profile.get("revision", profile.get("record_revision")))
                old_trial_rev = trial_revision
                if old_trial_rev is None and isinstance(source[key], Mapping):
                    old_trial_rev = source[key].get("revision")
                state["legacyImport"] = {
                    "sourceRevision": source_rev if _integer(source_rev, 9_007_199_254_740_991) else None,
                    "trialRevision": old_trial_rev if _integer(old_trial_rev, 9_007_199_254_740_991) else None,
                }
                return state
    return None


def get_trial_help_data(theme_index: int = 1) -> dict[str, Any]:
    theme = next((value for value in TRIAL_HELP_THEMES if value["index"] == theme_index), None)
    _ensure(theme is not None, "帮助模板请选择1、2或3。")
    return {
        "theme": dict(theme),
        "intro": "全球众生被传送至主神空间。进入诸界，完成任务，活着回归；以积分换取力量，直到成为神。",
        "quickstart": {"command": "#试炼宇宙 状态", "text": "已有角色继续试炼；新角色入口维护中。"},
        "worlds": [{"type": kind, "name": world["name"], "intro": world["intro"]}
                   for kind, world in TRIAL_WORLDS.items()],
        "groups": [
            {"id": "01", "title": "选择世界", "kicker": "投放前准备", "items": [
                {"command": "#试炼宇宙 世界", "desc": "查看六类世界背景与三阶段任务。"},
                {"command": "#试炼宇宙 进入 末日 确认", "desc": "将末日替换为所选类型；确认后开始试炼。"},
                {"command": "#试炼宇宙 任务", "desc": "查看阶段进度、时限和每种行动的实际风险。"},
            ]},
            {"id": "02", "title": "行动与回归", "kicker": "在期限内存活", "items": [
                {"command": "#试炼宇宙 行动 谨慎", "desc": "进度+1，时限+2；风险较低。"},
                {"command": "#试炼宇宙 行动 强攻", "desc": "进度+2，时限+1；有情报时消耗1点再多推进1点。"},
                {"command": "#试炼宇宙 行动 调查", "desc": "进度+1，情报+1，时限+1；精神消耗较高。"},
                {"command": "#试炼宇宙 结算", "desc": "三段任务完成后回归，领取积分并修复生命与精神。"},
            ]},
            {"id": "03", "title": "物品与强化", "kicker": "只为下一次活着回来", "items": [
                {"command": "#试炼宇宙 兑换 医疗包", "desc": "医疗包/定神剂各60积分，界障护符100积分。"},
                {"command": "#试炼宇宙 使用 医疗包", "desc": "试炼内使用物品，占1格时限；药剂恢复45点对应状态。"},
                {"command": "#试炼宇宙 强化 体魄", "desc": "可选体魄/精神，各5级；花费120×目标等级积分。"},
            ]},
            {"id": "04", "title": "记录与重生", "kicker": "记住每一次代价", "items": [
                {"command": "#试炼宇宙 状态", "desc": "查看生命、精神、积分、物品、强化与本世凭证。"},
                {"command": "#试炼宇宙 规则", "desc": "查看风险、重复世界难度、物品效果与死亡清零范围。"},
                {"command": "#试炼宇宙 履历", "desc": "回看最近24次行动与20次死亡。"},
                {"command": "#试炼宇宙 重生 确认", "desc": "死亡后以凡躯重来，保留历史通关和死亡记录。"},
            ]},
        ],
        "rules": [
            {"label": "任务时限", "text": "三阶段各需4点进度，最多12格时限；离线不扣生命。"},
            {"label": "回归收益", "text": "活着结算350积分；本世首次通关该类型另加500积分与凭证。"},
            {"label": "死亡代价", "text": "本世积分、物品、强化与凭证清空，历史与重复世界难度保留。"},
        ],
        "ascension": {"title": "终局·成神", "requirements": "本世六类通关凭证 · 体魄与精神各5级 · 消耗3000积分",
                      "command": "#试炼宇宙 成神 确认", "note": "独立神阶对应修仙无境，保留主线境界。"},
        "footer": "帮助1 主神终端 / 帮助2 禁忌档案 / 帮助3 诸界星图 · 指令前缀均为 #试炼宇宙",
    }


def help_text(theme_index: int = 1) -> str:
    data = get_trial_help_data(theme_index)
    lines = [f"【试炼宇宙·{data['theme']['name']}】", data["intro"], TRIAL_ENTRY_BLOCK]
    for group in data["groups"]:
        lines.append(f"【{group['title']}】{group['kicker']}")
        lines.extend(f"{item['command']}：{item['desc']}" for item in group["items"])
    lines.extend(f"【{rule['label']}】{rule['text']}" for rule in data["rules"])
    lines.extend([f"【{data['ascension']['title']}】{data['ascension']['requirements']}",
                  data["ascension"]["command"], data["ascension"]["note"], data["footer"]])
    return "\n".join(lines)


def assert_trial_write_current(previous: Mapping, next_state: Mapping, *, expected_revision: int) -> None:
    """Validate the revision transition before a trial-store compare-and-swap."""
    before = decode_trial_state(previous)
    after = decode_trial_state(next_state)
    _ensure(before is not None and after is not None
            and _integer(expected_revision, 9_007_199_254_740_991)
            and before["revision"] == expected_revision
            and after["revision"] == expected_revision + 1,
            "试炼宇宙存档已变化，请重新读取后操作。")


def _cost(state: dict, mode: str, key: str) -> int:
    attr = "体魄" if key == "hp" else "精神"
    return max(1, MODES[mode][key] - state["body"][attr] // 2)


def _risk(state: dict, mode: str) -> int:
    run = state["run"]
    repeated = min(15, state["clearedTypes"][run["type"]] * 2)
    return max(10, min(70, TRIAL_WORLDS[run["type"]]["danger"] + run["stage"] * 3 + repeated
                       + MODES[mode]["danger"] - run["intel"] * 6 - state["body"]["精神"]))


def _encounter_damage(state: dict, key: str) -> int:
    return TRIAL_WORLDS[state["run"]["type"]][key] + min(60, state["clearedTypes"][state["run"]["type"]] * 2)


def format_trial_task(state: Mapping) -> str:
    state = decode_trial_state(state)
    _ensure(state is not None, "试炼存档异常。")
    if state["status"] == "dead":
        return "本世已死亡；发送 #试炼宇宙 重生 阅读清零规则，确认后再度降临。"
    if state["status"] == "ascended":
        return "六道凭证已铸成神位：真神，对应修仙境界「无境」。本篇终局已达成。"
    run = state["run"]
    if not run:
        return "你在主神空间。查看「世界」，准备物品与强化后选择进入一场试炼。"
    world = TRIAL_WORLDS[run["type"]]
    tasks = [f"{'✓' if index < run['stage'] else '→' if index == run['stage'] else '·'} 阶段{index + 1}：{task}"
             + (f"（{run['progress']}/4）" if index == run["stage"] else "")
             for index, task in enumerate(world["tasks"])]
    if run["stage"] == 3:
        action_lines = ["三段任务已完成，停止行动，发送 #试炼宇宙 结算 活着回归并领取奖励。"]
    else:
        action_lines = [f"{mode}：进度+{MODES[mode]['progress'] + (1 if mode == '强攻' and run['intel'] else 0)}、"
                        f"时限+{MODES[mode]['ticks']}、生命-{_cost(state, mode, 'hp')}、精神-{_cost(state, mode, 'sanity')}；遇险{_risk(state, mode)}%"
                        for mode in MODES]
    return "\n".join([
        f"【{world['name']}·{run['type']}】{world['intro']}", *tasks,
        f"时限{run['ticks']}/12｜情报{run['intel']}/3｜护符{'生效中' if run['ward'] else '未启用'}",
        *action_lines,
        f"遭遇追加：生命-{_encounter_damage(state, 'wounds')}、精神-{_encounter_damage(state, 'horror')}"
        f"{'（已启用护符减半）' if run['ward'] else ''}；此类型历史通关{state['clearedTypes'][run['type']]}次。",
    ])


def format_trial_status(state: Mapping | None) -> str:
    if state is None:
        return f"{TRIAL_HELP}\n已有旧试炼记录可继续使用；新角色入口维护中。"
    state = decode_trial_state(state)
    _ensure(state is not None, "试炼存档异常。")
    life = state["deaths"] + (0 if state["status"] == "dead" else 1)
    items = "、".join(f"{name}×{count}" for name, count in state["bag"].items()) or "无"
    return "\n".join([
        f"【试炼宇宙】{state['place']}｜第{life}世｜{'等待重生' if state['status'] == 'dead' else state['divinity']}",
        f"生命{state['body']['hp']}/{_maximum(state, 'hp')}｜精神{state['body']['sanity']}/{_maximum(state, 'sanity')}｜积分{state['credits']}",
        f"强化：体魄{state['body']['体魄']}/5、精神{state['body']['精神']}/5｜历史通关{state['clears']}｜死亡{state['deaths']}",
        f"本世凭证{len(state['seals'])}/6：{'、'.join(state['seals']) or '尚无'}｜物品：{items}",
        "神阶：真神｜对应修仙境界：无境（独立神位，不改主角色境界）" if state["status"] == "ascended"
        else "终极目标：六类凭证 + 体魄/精神各5级 + 3000积分，成神对应「无境」。",
        format_trial_task(state), "发送 #试炼宇宙 帮助 查看命令；#试炼宇宙 规则 查看死亡代价。",
    ])


def _die(state: dict, reason: str, now: int) -> str:
    state["deaths"] += 1
    record = {"life": state["deaths"], "at": now, "reason": reason,
              "world": state["run"]["type"], "credits": state["credits"],
              "body": dict(state["body"]), "seals": list(state["seals"])}
    state["deathRecords"] = (state["deathRecords"] + [record])[-20:]
    state.update(status="dead", place="主神空间", credits=0,
                 bag={}, run=None, seals=[],
                 body={"体魄": 0, "精神": 0, "hp": 0, "sanity": 0})
    return f"【本世死亡】{reason}\n本轮奖励、本世积分、强化、物品和凭证已清空，历史记录保留；主线角色未受影响。发送 #试炼宇宙 重生 确认 重新开始。"


def _survive(state: dict, now: int) -> str:
    if state["body"]["hp"] <= 0:
        return _die(state, "生命耗尽，试炼终止。", now)
    if state["body"]["sanity"] <= 0:
        return _die(state, "精神崩溃，自我被世界吞没。", now)
    if state["run"]["ticks"] >= 12 and state["run"]["stage"] < 3:
        return _die(state, "任务时限耗尽，回归信标永久熄灭。", now)
    return ""


def _perform(state: dict, command: str, now: int, random: Any) -> str:
    parts = command.split()
    verb = parts[0] if parts else ""
    arg = parts[1] if len(parts) > 1 else ""
    confirm = parts[2] if len(parts) > 2 else ""
    _ensure(len(parts) <= 3, "命令参数过多，请查看 #试炼宇宙 帮助。")
    if verb == "重生":
        _ensure(state["status"] == "dead", "当前仍活着，请继续本世旅程。")
        _ensure(arg == "确认" and not confirm,
                "重生会清空本世进度，以凡躯和两份基础补给重来；保留历史。发送 #试炼宇宙 重生 确认。")
        state.update(status="active", body=_body(), bag=_starter_bag())
        return "你再次在主神空间睁眼。过去的死亡仍记在档案里，此世从凡躯开始。查看「世界」，谨慎选择下一场试炼。"
    _ensure(state["status"] != "dead", "本世已死亡，请发送 #试炼宇宙 重生 确认。")
    _ensure(state["status"] != "ascended", "你已成神，对应无境；本篇终局已达成，独立神位永久保留。")
    if verb == "进入":
        _ensure(not state["run"], "已有进行中的试炼，请先完成任务并结算。")
        kind = next((name for name in TYPES if name not in state["seals"]), "末日") if arg in ("", "确认") else arg
        _ensure(kind in TRIAL_WORLDS, "世界类型：末日、灵异、科幻、不可名状、魔幻、修仙。")
        _ensure((arg == "确认" and not confirm) or confirm == "确认",
                f"{TRIAL_WORLDS[kind]['intro']}\n进入后完成三段任务才能回归；生命、精神或时限耗尽即本世死亡。发送 #试炼宇宙 进入 {kind} 确认。")
        state["run"] = {"type": kind, "stage": 0, "progress": 0, "ticks": 0,
                        "intel": 0, "ward": False, "enteredAt": now}
        state["place"] = TRIAL_WORLDS[kind]["name"]
        return f"【强制投放开始】你的编号从主神光幕上隐去。\n{format_trial_task(state)}"
    if verb == "行动":
        _ensure(state["run"] is not None and state["run"]["stage"] < 3, "先进入试炼；任务完成后请结算回归。")
        _ensure(arg in MODES and not confirm, "行动选择：谨慎、强攻、调查。发送 #试炼宇宙 任务 查看代价。")
        mode, run = MODES[arg], state["run"]
        risk = _risk(state, arg)
        roll = random()
        _ensure(isinstance(roll, (int, float)) and not isinstance(roll, bool)
                and math.isfinite(roll) and 0 <= roll < 1,
                "随机参数异常，本次行动未结算。")
        incident = roll < risk / 100
        progress = mode["progress"] + (1 if arg == "强攻" and run["intel"] else 0)
        if arg == "强攻" and run["intel"]:
            run["intel"] -= 1
        if arg == "调查":
            run["intel"] = min(3, run["intel"] + 1)
        protection = 0.5 if run["ward"] and incident else 1
        state["body"]["hp"] = max(0, state["body"]["hp"] - _cost(state, arg, "hp")
                                    - (math.ceil(_encounter_damage(state, "wounds") * protection) if incident else 0))
        state["body"]["sanity"] = max(0, state["body"]["sanity"] - _cost(state, arg, "sanity")
                                        - (math.ceil(_encounter_damage(state, "horror") * protection) if incident else 0))
        if incident:
            run["ward"] = False
        run["ticks"] += mode["ticks"]
        run["progress"] += progress
        completed = ""
        if run["progress"] >= 4:
            completed = f"阶段{run['stage'] + 1}完成：{TRIAL_WORLDS[run['type']]['tasks'][run['stage']]}。"
            run["stage"] += 1
            run["progress"] = 0
        if run["ticks"] > 12:
            return _die(state, "行动越过任务时限，回归信标熄灭。", now)
        dead = _survive(state, now)
        if dead:
            return dead
        next_task = ("全部任务完成！发送 #试炼宇宙 结算 回归。" if run["stage"] == 3 else
                     f"下一步：{TRIAL_WORLDS[run['type']]['tasks'][run['stage']]}（{run['progress']}/4），可查看「任务」再行动。")
        return f"{arg}推进{progress}点，遇险概率{risk}%：{'遭遇灾厄，受到额外伤害' if incident else '暂时避开异常'}。{completed}\n生命{state['body']['hp']}｜精神{state['body']['sanity']}｜时限{run['ticks']}/12。\n{next_task}"
    if verb == "结算":
        _ensure(not arg and state["run"] is not None and state["run"]["stage"] == 3,
                "尚未完成三段任务，奖励暂未到账。")
        kind = state["run"]["type"]
        first = kind not in state["seals"]
        reward = 350 + (500 if first else 0)
        state["credits"] += reward
        state["clears"] += 1
        state["clearedTypes"][kind] += 1
        if first:
            state["seals"].append(kind)
        state["run"] = None
        state["place"] = "主神空间"
        state["body"]["hp"] = _maximum(state, "hp")
        state["body"]["sanity"] = _maximum(state, "sanity")
        return f"你活着回到了主神空间。{kind}试炼结算：积分+{reward}{f'，获得本世「{kind}」通关凭证' if first else ''}；生命与精神已修复。当前积分{state['credits']}。"
    if verb == "使用":
        _ensure(state["run"] is not None and state["run"]["stage"] < 3, "物品仅能用于进行中的试炼。")
        _ensure(arg in GOODS and not confirm, "可用物品：医疗包、定神剂、界障护符。")
        _ensure(state["bag"].get(arg, 0) > 0, f"缺少{arg}，回归后可兑换。")
        if arg == "界障护符":
            _ensure(not state["run"]["ward"], "已有生效中的界障护符。")
            state["run"]["ward"] = True
        else:
            key = "hp" if arg == "医疗包" else "sanity"
            _ensure(state["body"][key] < _maximum(state, key), "当前状态已满，保留补给。")
            state["body"][key] = min(_maximum(state, key), state["body"][key] + 45)
        state["bag"][arg] -= 1
        state["run"]["ticks"] += 1
        return _survive(state, now) or f"使用{arg}，占用1格时限。生命{state['body']['hp']}｜精神{state['body']['sanity']}｜时限{state['run']['ticks']}/12。"
    _ensure(state["run"] is None, "此操作需回归主神空间后进行。")
    if verb == "兑换":
        _ensure(arg in GOODS and not confirm, "兑换物品：医疗包60积分、定神剂60积分、界障护符100积分。")
        _ensure(state["credits"] >= GOODS[arg], f"积分不足：兑换{arg}需要{GOODS[arg]}积分。")
        _ensure(state["bag"].get(arg, 0) < 99, "该物品持有上限99。")
        state["credits"] -= GOODS[arg]
        state["bag"][arg] = state["bag"].get(arg, 0) + 1
        return f"兑换{arg}×1，扣除{GOODS[arg]}积分；剩余{state['credits']}积分。"
    if verb == "强化":
        _ensure(arg in {"体魄", "精神"} and not confirm, "强化方向：体魄、精神；升到下一等级消耗120×目标等级积分，最高5级。")
        _ensure(state["body"][arg] < 5, "该方向强化已达5级上限。")
        price = 120 * (state["body"][arg] + 1)
        _ensure(state["credits"] >= price, f"积分不足：下一级{arg}强化需要{price}积分。")
        state["credits"] -= price
        state["body"][arg] += 1
        state["body"]["hp"] = _maximum(state, "hp")
        state["body"]["sanity"] = _maximum(state, "sanity")
        return f"{arg}强化至{state['body'][arg]}级，扣除{price}积分；生命与精神修复。每级对应上限+8，每两级减少对应固定行动消耗1点；精神每级还降低遇险1个百分点。"
    if verb == "成神":
        _ensure(arg == "确认" and not confirm, "成神将消耗3000积分，须本世六类凭证与体魄/精神各5级。发送 #试炼宇宙 成神 确认。")
        _ensure(len(state["seals"]) == 6 and state["body"]["体魄"] == 5
                and state["body"]["精神"] == 5 and state["credits"] >= 3000,
                f"神位尚缺：本世凭证{len(state['seals'])}/6、体魄{state['body']['体魄']}/5、精神{state['body']['精神']}/5、积分{state['credits']}/3000。")
        state["credits"] -= 3000
        state.update(status="ascended", divinity="真神", realm="无境")
        return "六道世界凭证在虚空中燃成神环。你不再是等待投放的编号，而是立于诸界灾厄尽头的真神。\n【终局·成神】修仙境界对应「无境」。独立神位已封存；原修仙境界与财产保留。"
    raise ValueError("未知试炼命令，请发送 #试炼宇宙 帮助。")


def run_trial_command(state: Mapping | None, command: str = "状态", *, now: int | None = None,
                      random: Any = None, request_id: str = "") -> dict[str, Any]:
    """Apply a command to an independent trial record; never accepts or mutates PlayerDoc."""
    try:
        _ensure(isinstance(command, str) and len(command) <= 200, "试炼命令格式异常。")
        command = re.sub(r"^#试炼宇宙(?=\s|帮助|$)", "", command).strip()
        command = re.sub(r"\s+", " ", command) or "状态"
        now = int(time.time() * 1000) if now is None else now
        _ensure(_integer(now, 9_007_199_254_740_991), "时间参数异常。")
        _ensure(isinstance(request_id, str) and len(request_id) <= 200, "消息标识异常。")
        _ensure(random is None or callable(random), "随机参数异常。")
        if command.startswith("帮助"):
            match = re.fullmatch(r"帮助(?: ([123]))?", command)
            _ensure(match is not None, "用法：#试炼宇宙 帮助 [1/2/3]，或 #试炼宇宙帮助 [1/2/3]。")
            return {"ok": True, "changed": False, "state": decode_trial_state(state),
                    "message": help_text(int(match.group(1) or 1))}
        if command == "规则":
            return {"ok": True, "changed": False, "state": decode_trial_state(state), "message": TRIAL_RULES}
        current = decode_trial_state(state)
        _ensure(state is None or current is not None, "试炼存档异常，请保留记录并联系管理员；本次未作改动。")
        if command == "状态" and current is None:
            return {"ok": True, "changed": False, "state": None,
                    "message": f"{TRIAL_ENTRY_BLOCK}\n无现存试炼档案，不能新建路线。"}
        if command == "状态":
            return {"ok": True, "changed": False, "state": current,
                    "message": format_trial_status(current)}
        if command == "世界":
            message = "\n\n".join(f"【{kind}·{world['name']}】{world['intro']}\n三段任务：{' → '.join(world['tasks'])}"
                                   for kind, world in TRIAL_WORLDS.items())
            return {"ok": True, "changed": False, "state": current, "message": message}
        if command in {"任务", "履历"}:
            _ensure(current is not None, "尚无既有试炼记录；新角色入口维护中。")
            message = format_trial_task(current) if command == "任务" else (
                "【最近试炼履历】\n" + "\n".join(f"{entry['at']}｜{entry['command']}\n{entry['message']}"
                                                    for entry in current["history"])
                + "\n【死亡记录】\n" + "\n".join(f"第{entry['life']}世·{entry['world']}：{entry['reason']}"
                                                    for entry in current["deathRecords"]))
            return {"ok": True, "changed": False, "state": current, "message": message}
        if command in {"兑换", "强化"}:
            message = ("【兑换】医疗包60积分：恢复45生命；定神剂60积分：恢复45精神；界障护符100积分：下一次遭遇额外损伤减半。兑换仅在主神空间。"
                       if command == "兑换" else "【强化】体魄提升生命上限，精神提升精神上限并降低遇险；每级上限+8，每两级减少固定行动消耗1。下一级价格120×目标等级积分，两方向最高5级。")
            return {"ok": True, "changed": False, "state": current, "message": message}
        parts = command.split()
        _ensure(parts[0] in _MUTATIONS, "未知试炼命令，请发送 #试炼宇宙 帮助。")
        receipt = next((row for row in current["receipts"]
                        if request_id and row["id"] == request_id), None) if current else None
        if receipt:
            return {"ok": True, "changed": False, "state": current,
                    "message": f"【已处理消息】{receipt['message']}"}
        if parts[0] == "入界":
            return {"ok": False, "changed": False, "state": current,
                    "message": "已有试炼宇宙记录，请查看状态。" if current else TRIAL_ENTRY_BLOCK}
        _ensure(current is not None, "已有存档方可继续；新角色入口维护中。")
        next_state = copy.deepcopy(current)
        message = _perform(next_state, command, now, random if random is not None else random_mod.random)
        next_state["revision"] += 1
        next_state["history"] = (next_state["history"] + [{"at": now, "command": command,
                                                            "message": message}])[-24:]
        if request_id:
            next_state["receipts"] = (next_state["receipts"] + [{"id": request_id,
                                                                   "message": message}])[-64:]
        validate_trial_state(next_state)
        return {"ok": True, "changed": True, "state": next_state, "message": message}
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        return {"ok": False, "changed": False, "state": decode_trial_state(state),
                "message": str(error) or "试炼命令参数异常。"}


def is_trial_universe_active(profile: Any, trial_state: Mapping | None = None) -> bool:
    """Route from the separate trial record or legacy location marker, without writes."""
    if trial_state is not None:
        return True
    if not isinstance(profile, Mapping):
        profile = {"ext": getattr(profile, "ext", {})}
    if isinstance(profile, Mapping):
        ext = profile.get("ext") if isinstance(profile.get("ext"), Mapping) else {}
        legacy = ext.get("legacy_source") if isinstance(ext.get("legacy_source"), Mapping) else {}
        marker = ext.get("power_place", profile.get("power_place", legacy.get("power_place", 0)))
        current_record = any(isinstance(source.get(key), Mapping)
                             for source in (ext, profile) for key in LEGACY_KEYS)
        legacy_record = any(isinstance(legacy.get(key), Mapping) for key in LEGACY_KEYS)
        explicit_marker = "power_place" in ext or "power_place" in profile
        return (current_record or _number(marker) == TRIAL_UNIVERSE_LOCATION
                or (legacy_record and not explicit_marker))
    return False


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0


def is_trial_universe_location(profile: Any) -> bool:
    """Match the source's power_place == 0.6 numeric-coercion boundary."""
    if not isinstance(profile, Mapping):
        profile = {"ext": getattr(profile, "ext", {})}
    ext = profile.get("ext") if isinstance(profile.get("ext"), Mapping) else {}
    legacy = ext.get("legacy_source") if isinstance(ext.get("legacy_source"), Mapping) else {}
    marker = ext.get("power_place", profile.get("power_place", legacy.get("power_place")))
    return _number(marker) == TRIAL_UNIVERSE_LOCATION


def is_trial_universe_command(message: str) -> bool:
    return re.match(TRIAL_COMMAND_PATTERN, str(message or "").strip()) is not None


def is_trial_read_only_command(command: str) -> bool:
    normalized = re.sub(r"^#试炼宇宙(?=\s|帮助|$)", "", str(command or "")).strip()
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized in {"", "帮助", "帮助 1", "帮助 2", "帮助 3",
                          "规则", "状态", "世界", "任务", "履历", "兑换", "强化"}


def get_trial_command_block(profile: Any, message: str, trial_state: Mapping | None = None) -> str:
    if not is_trial_universe_active(profile, trial_state):
        return ""
    text = str(message or "").strip()
    if re.match(r"^#(?:试炼宇宙(?:\s|帮助(?:\s|$)|$)|我的练气$|我$|世界(?:\s|$)|背包$|修仙帮助(?:\s|$)|诸天帮助(?:\s|$))", text):
        return ""
    if re.match(r"^#帮助(?:\s|$)", text):
        return ""
    return "你已进入试炼宇宙，使用独立生命、积分与强化。普通修仙和穿梭暂停；发送 #试炼宇宙 状态 或 #试炼宇宙 帮助。"
