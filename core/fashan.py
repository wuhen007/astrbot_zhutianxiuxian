"""独立法身状态与单人行动（对齐原版 model/fashanProxy.js / ShengxuContent.js）。

时间长河/界海法身均提供原版单人结算 helper，仍需主入口传入战斗与数据回调；完整时间长河多阶段、镇守懒结算仍有差异。法身圣墟复用共享战斗与奖励规则；按范围不含法身同行。
"""
from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import copy
import math
import random
import re
import secrets
import time
from typing import Any, Mapping, Sequence

from . import plane, plane_travel_rules, shengxu as shengxu_mod
from .clock import day_key

GATE_AUTHORITY = 20          # 原版路线等效准仙帝权柄；法身创建按路线境界另行映射
NAMED_JIEHAI_PLANES = {"界海", "异域", "太初星墟", "彼岸世界", "厄土高原",
                       "上苍之上", "超维宇宙", "百维真界", "原初宇宙海",
                       "千维宙古界", "万维梵宇界", "神维丝线海"}
CREATE_EXP = 10_000_000      # 替代原版「纪元积累 10」（本移植无纪元积累系统）
CREATE_XUEQI = 10_000_000
INITIAL_PLANE = "仙界"       # 原版初凝绑定仙界
TRAVEL_EXP = 800_000         # 每次穿梭按位面等级差
TRAVEL_XUEQI = 1_200_000
MAX_COUNT = 12               # 沉迷次数上限（原版 1-12）
MINUTES_PER_COUNT = 3
ROUNDS_PER_COUNT = 3
HP_COST_PER_ROUND = 0.02     # 每层消耗法身最大血量的比例
ETERNAL_GUARD_PLANE = "永恒未知之地"


def state_of(doc: Any) -> dict:
    """取（并按需初始化）ext["fashan"]；直接改 doc，调用方负责保存。"""
    st = doc.ext.get("fashan")
    if not isinstance(st, dict):
        st = {"owned": False, "plane": "", "state": "空闲", "hp": 0, "hp_max": 0,
              "action": None, "created_at": 0.0}
        doc.ext["fashan"] = st
    return st


def authority_of(doc: Any) -> int:
    return max(int(getattr(doc, "realm_index", 0) or 0),
               int(getattr(doc, "physique_index", 0) or 0))


def immortal_authority(doc: Any) -> bool:
    """Original shared free-travel authority for non-local Fashan routes."""
    from .extra_cultivation import realm_authority_level
    return realm_authority_level(doc) >= 21


def _creation_route_gate(doc: Any) -> tuple[bool, str]:
    """Original Fashan creation gate: Mijing 20 or Xiangu 18."""
    from . import extra_cultivation
    mijing_level = extra_cultivation.level_of(doc, "mijing")
    xiangu_level = extra_cultivation.level_of(doc, "xiangu")
    huafen_authority = extra_cultivation.authority_level(doc, "huafen") + 1
    if mijing_level >= 20 or xiangu_level >= 18 or huafen_authority >= 21:
        return True, ""
    return False, ("未证准仙帝道果，难凝不朽法身；需人体秘境第 20 境、仙古第 18 境，"
                   f"或花粉路线等效权柄 21（当前人体秘境 {mijing_level}、仙古 {xiangu_level}、"
                   f"花粉权柄 {huafen_authority}）。")


def create(doc: Any, now: float) -> tuple[bool, str]:
    """#凝聚无上法身：准仙帝级 + 修为/血气消耗。"""
    st = state_of(doc)
    if st["owned"]:
        return False, "你已凝聚无上法身（#法身状态 查看）。"
    route_ok, route_error = _creation_route_gate(doc)
    if not route_ok:
        return False, route_error
    # 原版：扣 10 纪元积累；本移植 W6-2 起纪元积累由时间长河/镇守产出，不足时回退资源消耗
    if era_of(doc) >= 10:
        doc.ext["era_points"] = era_of(doc) - 10
        cost = "纪元积累 ×10"
    else:
        if int(doc.exp) < CREATE_EXP or int(doc.ext.get("xueqi", 0) or 0) < CREATE_XUEQI:
            return False, (f"凝聚需纪元积累 10 点，或修为 {_format_game_number(CREATE_EXP)} + 血气 {_format_game_number(CREATE_XUEQI)}"
                           f"（当前纪元 {era_of(doc)}、修为 {_format_game_number(int(doc.exp))}、"
                           f"血气 {_format_game_number(int(doc.ext.get('xueqi', 0) or 0))}）。")
        doc.exp -= CREATE_EXP
        doc.ext["xueqi"] = int(doc.ext.get("xueqi", 0) or 0) - CREATE_XUEQI
        cost = f"修为 {_format_game_number(CREATE_EXP)}、血气 {_format_game_number(CREATE_XUEQI)}"
    st.update({"owned": True, "plane": INITIAL_PLANE, "state": "空闲",
               "hp_max": 1_000_000, "hp": 1_000_000, "action": None,
               "created_at": float(now)})
    return True, (f"无上法身凝聚成功！初始驻于【{INITIAL_PLANE}】。\n"
                  f"消耗 {cost}；法身独立行动，不占真身状态。")


def travel(doc: Any, target: str, now: float) -> tuple[bool, str]:
    """#法身穿梭 位面：校验门槛，扣资源，立即抵达（不占真身 state）。"""
    st = state_of(doc)
    if not st["owned"]:
        return False, "尚未凝聚法身，请发送 #凝聚无上法身。"
    if st["state"] == "行动中":
        return False, "法身正在行动中，请先 #法身沉迷收获 结算。"
    target = (target or "").strip()
    if target not in plane.GATES:
        return False, f"未知位面「{target}」。可选：{'、'.join(plane.PLANES)}"
    if plane.is_high_dim(target):
        # 原版高维位面走维度壁垒（破界强度/仙帝通行），不走双轨境界门槛（plane.py barrier_check）。
        ok, why = plane.barrier_check(doc, st["plane"], target)
        if not ok:
            return False, why
    elif (not plane._target_realm_gate(doc, target)
          and not plane.emperor_free_travel(doc, st["plane"], target)):
        from .extra_cultivation import realm_authority_level
        return False, f"【{target}】未达到原版路线等效位面准入门槛（当前权柄 {realm_authority_level(doc)}）。"
    if target == st["plane"]:
        return False, f"法身已驻【{target}】。"
    diff = abs(float(plane.LEVELS.get(target, 0)) - float(plane.LEVELS.get(st["plane"], 0)))
    need_exp = int(TRAVEL_EXP * max(1.0, diff))
    need_xq = int(TRAVEL_XUEQI * max(1.0, diff))
    if int(doc.exp) < need_exp or int(doc.ext.get("xueqi", 0) or 0) < need_xq:
        return False, f"穿梭需修为 {_format_game_number(need_exp)}、血气 {_format_game_number(need_xq)}，资源不足。"
    doc.exp -= need_exp
    doc.ext["xueqi"] = int(doc.ext.get("xueqi", 0) or 0) - need_xq
    st["plane"] = target
    return True, f"法身已抵达【{target}】（耗修为 {_format_game_number(need_exp)}、血气 {_format_game_number(need_xq)}）。"


def begin_shangcang(doc: Any, row: Mapping, count: int, now: float) -> tuple[bool, str]:
    """#法身探索/沉迷上苍之上（原版 startFashanShangcang）：法身须在上苍之上，消耗走 shangcang 口径。"""
    from . import shangcang as sc_mod
    st = state_of(doc)
    if not st["owned"]:
        return False, "尚未凝聚法身，请发送 #凝聚无上法身。"
    if st["state"] == "行动中":
        return False, "法身正在行动中，请先 #法身沉迷收获 结算。"
    if st["plane"] != "上苍之上":
        return False, "法身当前不在上苍之上，先 #法身穿梭 上苍之上。"
    if int(st["hp"]) <= 0:
        return False, "法身血量耗尽，先 #法身疗伤。"
    from .extra_cultivation import realm_authority_level
    if realm_authority_level(doc) < 21:
        return False, (f"【{row.get('name')}】需仙帝权柄（{sc_mod.GATE_AUTHORITY} 档），"
                       f"当前路线等效权柄 {realm_authority_level(doc)}。")
    count = max(1, min(MAX_COUNT, int(count or 1)))
    unit = sc_mod.cost_of(row)
    total = {k: v * count for k, v in unit.items()}
    lack = sc_mod.shortages(doc, total)
    if lack:
        return False, "资源不足：" + "；".join(lack)
    sc_mod.pay(doc, total)
    minutes, notes = sc_mod.duration_minutes(doc)
    st["action"] = {"kind": "上苍之上", "plane": "上苍之上",
                    "place": str(row.get("name")), "count": count, "rounds": count,
                    "row": dict(row), "start": float(now),
                    "end": float(now) + minutes * count * 60}
    st["state"] = "行动中"
    tail = f"（{'｜'.join(notes)}）" if notes else ""
    return True, (f"法身降临上苍之上【{row.get('name')}】×{count}，"
                  f"消耗 {sc_mod.cost_text(total)}，预计 {minutes * count} 分钟{tail}，"
                  f"到期发 #法身沉迷收获 结算；真身仍可自由行动。")


def begin(doc: Any, plane_name: str, count: int, now: float, *,
          addiction: bool | None = None) -> tuple[bool, str]:
    """#法身探索 / #法身沉迷：法身位置必须等于目标位面。"""
    st = state_of(doc)
    if not st["owned"]:
        return False, "尚未凝聚法身，请发送 #凝聚无上法身。"
    if st["state"] == "行动中":
        return False, "法身正在行动中，请先 #法身沉迷收获 结算。"
    plane_name = (plane_name or "").strip()
    if plane_name not in plane.GATES:
        return False, f"未知位面「{plane_name}」。可选：{'、'.join(plane.PLANES)}"
    if plane_name != st["plane"]:
        return False, f"法身当前在【{st['plane']}】，需先 #法身穿梭 {plane_name}。"
    if int(st["hp"]) <= 0:
        return False, "法身血量耗尽，先 #法身疗伤。"
    count = max(1, min(MAX_COUNT, int(count or 1)))
    rounds = count * ROUNDS_PER_COUNT
    is_addiction = count > 1 if addiction is None else bool(addiction)
    st["action"] = {"kind": "沉迷" if is_addiction else "探索", "plane": plane_name,
                    "count": count, "rounds": rounds, "addiction": is_addiction,
                    "start": float(now),
                    "end": float(now) + count * MINUTES_PER_COUNT * 60}
    st["state"] = "行动中"
    kind = st["action"]["kind"]
    # ``原版地点`` is a legacy persistence value, not player-facing wording.
    # Keep old saves readable while presenting a neutral activity label.
    display_kind = "地点探索" if kind == "原版地点" else kind
    return True, (f"法身开始【{display_kind} {plane_name}】×{count}（共 {rounds} 层，"
                  f"{count * MINUTES_PER_COUNT} 分钟）。到期发 #法身沉迷收获 结算；"
                  f"真身仍可自由行动。")


NAMED_PLACE_BASE_UNITS = {"秘境": 70, "禁地": 70, "仙境": 70,
                          "遮天位面": 70, "下界八域": 100,
                          "九天十地": 70}
NAMED_PLACE_PLANES = {"秘境": "凡间", "禁地": "凡间", "仙境": "仙界", "遮天位面": "遮天位面",
                     "下界八域": "下界八域", "九天十地": "九天十地"}


def _source_seals(doc: Any) -> Mapping[str, Any]:
    """Read active Suiyun or innate-treasure Sky authority for timed movement."""
    from . import suiyun
    state = suiyun.state_of(doc)
    seals = state.get("seals") if isinstance(state, Mapping) else None
    if isinstance(seals, Mapping) and "天空" in seals:
        return seals
    dt = getattr(doc, "ext", {}).get("daotreasure")
    if isinstance(dt, Mapping) and str(dt.get("owned") or ""):
        key = str(dt.get("authority") or "")
        world = getattr(doc, "ext", {}).get("daotreasure_world")
        world = world if isinstance(world, Mapping) else {}
        treasure = world.get("treasure") if isinstance(world.get("treasure"), Mapping) else {}
        if key == "天空" and treasure.get("authorities", {}).get(key) == "完整":
            return {"天空": True}
    return seals if isinstance(seals, Mapping) else {}


def parse_named_place_request(message: str) -> dict[str, Any] | None:
    match = re.fullmatch(
        r"#法身(探索|沉迷)\s*(秘境|禁地|仙境|遮天位面|下界八域|九天十地)\s*(.+?)(?:\*(\d+))?\s*",
        str(message or "").strip())
    if not match:
        return None
    mode, category, location, count = match.groups()
    location = location.strip()
    if "*" in location:
        location, suffix = location.rsplit("*", 1)
        if not suffix.isdigit():
            return None
        count = suffix
    amount = int(count or 1)
    if not 1 <= amount <= MAX_COUNT or (mode == "探索" and amount != 1):
        return None
    return {"category": category, "place": location.strip(),
            "addiction": mode == "沉迷", "count": amount}


def can_proxy_place(doc: Any, category: str, now: float) -> bool:
    """Only source true-body entrances with an automatic Fashan branch opt in."""
    st = state_of(doc)
    body_plane = plane.current(plane.state_of(doc))
    # Only routes whose original entrance hands off to automatic handleFashanSecretPlace.
    target = {"秘境": "凡间", "仙境": "仙界", "禁地": body_plane}.get(str(category))
    return bool(target and st.get("owned") and st.get("plane") == target
                and st.get("state") != "行动中" and not st.get("action")
                and float(st.get("recover_until", 0) or 0) <= now)


def proxy_expedition(doc: Any, action: Mapping[str, Any], now: float,
                     *, original_state: str = "空闲", original_state_start: float = 0.0) -> None:
    """Move an already paid true-body expedition to its independent actor slot."""
    row = copy.deepcopy(dict(action.get("row") or {}))
    st = state_of(doc)
    category = str(action.get("category") or action.get("kind") or "")
    settlement_id = str(action.get("settlement_id") or secrets.token_hex(16))
    end = float(action.get("ends_at", now) or now)
    st["action"] = {
        "kind": "原版地点", "category": category,
        "place": str(action.get("place") or row.get("name") or ""),
        "plane": str(st.get("plane") or ""), "row": row,
        "count": 1, "rounds": 1, "rounds_done": 0,
        "start": float(now), "end": end, "interval": max(0.0, end - now),
        "addiction": False, "automatic": True, "battle_required": False,
        "fashan_single": True, "fashan_proxy": True,
        "settlement_id": settlement_id,
        "platform_id": str(action.get("platform_id") or ""),
        "group_id": str(action.get("group_id") or ""),
    }
    st["state"] = "行动中"
    doc.ext["fashan_pending_victory"] = {
        "settlement_id": settlement_id, "place": str(st["action"]["place"]),
        "kind": category}
    doc.ext.pop("original_expedition", None)
    doc.state, doc.state_start = original_state, original_state_start

def begin_named_place(doc: Any, row: Mapping[str, Any], category: str, count: int,
                      now: float, *, addiction: bool = False,
                      inventory: Mapping[str, int] | None = None,
                      destroyed_planes: Mapping[str, Any] | None = None,
                      daofa_active: bool = False,
                      automatic: bool = False) -> tuple[bool, str, dict[str, int]]:
    """Start an original ordinary-place Fashan run; return inventory debits."""
    from . import lifespan, suiyun

    st = state_of(doc)
    category = str(category)
    name = str(row.get("name") or "")
    if not st.get("owned"):
        return False, "尚未凝聚无上法身。", {}
    if st.get("state") == "行动中" or st.get("action"):
        return False, "法身已有代行行动，请先结算。", {}
    if float(st.get("recover_until", 0) or 0) > now:
        return False, "法身正在恢复中。", {}
    supported_categories = set(NAMED_PLACE_BASE_UNITS) | {"禁地"}
    if category not in supported_categories or name == "岁云殿堂":
        return False, "该地点不支持普通法身探索。", {}
    if not 1 <= int(count or 0) <= MAX_COUNT or (not addiction and int(count) != 1):
        return False, f"法身沉迷次数必须在 1-{MAX_COUNT} 之间。", {}

    current_plane = str(st.get("plane") or "")
    expected = (current_plane if category == "禁地" or automatic
                or current_plane in NAMED_JIEHAI_PLANES
                else NAMED_PLACE_PLANES.get(category, ""))
    if current_plane != expected:
        return False, f"【法身位面不符】需在【{expected}】，当前【{current_plane}】。", {}
    from . import plane as plane_mod
    if (current_plane in (destroyed_planes or {})
            or plane_mod.destroyed_of(plane_mod.state_of(doc), current_plane)):
        return False, f"【位面毁灭】{current_plane} 已毁灭，恢复前无法进入。", {}

    if category == "九天十地" and name == "岁云殿堂":
        return False, "岁云殿堂使用 #刻舟求剑 单次探索。", {}
    if category == "禁地" and row.get("Grade") == "黑暗禁区":
        return False, "黑暗禁区仅通过当前大事件路线开放。", {}
    if str(row.get("Grade") or "") == "界海":
        return False, "界海法身请使用专属界海探索指令。", {}

    rounds = 10 * int(count) if addiction else 1
    entries = int(count) if addiction else 0
    free_key = suiyun.free_entry(doc)
    inv = inventory if isinstance(inventory, Mapping) else {}
    debits: dict[str, int] = {}
    if entries and not free_key:
        debits["秘境之匙"] = entries
        if category == "秘境" and name in {"小千世界", "中千世界", "大千世界"}:
            debits["打工券"] = entries
    if category == "仙境" and not free_key:
        special = {"往世星海": ("群星秘钥", rounds), "神域星宫": ("神域令牌", rounds),
                   "瑞泽云海": ("仙舟", rounds), "仙界矿场": ("打工券", entries)}.get(name)
        if special and special[1]:
            debits[special[0]] = debits.get(special[0], 0) + special[1]
    lack = [f"{item}需 {amount}" for item, amount in debits.items()
            if int(inv.get(item, 0) or 0) < amount]
    from . import memory
    source_free_entry = suiyun.free_entry(doc)
    memory_cost_rate = max(0.0, 1.0 - float(memory.effects(doc).get("gate", 0) or 0))
    stones_each = (0 if source_free_entry else math.ceil(
        max(0, float(row.get("Price", 0) or 0)) * memory_cost_rate))
    exp_each = (0 if source_free_entry else math.ceil(
        max(0, float(row.get("experience", 0) or 0)) * memory_cost_rate))
    body_time_reduction = 0.0
    if category == "遮天位面" and row.get("Grade") == "生命禁区":
        root = doc.ext.get("linggen") if isinstance(doc.ext.get("linggen"), Mapping) else {}
        body_type = str(root.get("type") or "")
        exp_rate = {"大成圣体": 0, "大成霸体": 0, "小成圣体": .5,
                    "圣体": .77, "命运": 0, "天魔": 0,
                    "圣体道胎": 0, "混沌圣体道胎": 0, "大道体": .3}.get(body_type, 1)
        exp_each = math.ceil(exp_each * exp_rate)
        body_time_reduction = {"大成圣体": 20, "大成霸体": 20,
                               "圣体道胎": 30, "混沌圣体道胎": 40,
                               "大道体": 10}.get(body_type, 0) * (float(count) if addiction else .1)
    lifespan_each = (0 if source_free_entry else math.ceil(
        max(0, float(row.get("shouyuan", 0) or 0)) * memory_cost_rate))
    cost = {"stones": stones_each * rounds, "exp": exp_each * rounds,
            "xueqi": exp_each * rounds, "lifespan": lifespan_each * rounds}
    if int(doc.stones) < cost["stones"]: lack.append(f"灵石需 {_format_game_number(cost['stones'])}")
    if int(doc.exp) < cost["exp"]: lack.append(f"修为需 {_format_game_number(cost['exp'])}")
    if int(doc.ext.get("xueqi", 0) or 0) < cost["xueqi"]: lack.append(f"血气需 {_format_game_number(cost['xueqi'])}")
    if lifespan.shouyuan_of(doc) < cost["lifespan"]: lack.append(f"寿元需 {_format_game_number(cost['lifespan'])}")
    if lack:
        return False, "【法身探索·资源不足】\n" + "\n".join(lack), {}

    doc.stones -= cost["stones"]
    doc.exp -= cost["exp"]
    doc.ext["xueqi"] = max(0, int(doc.ext.get("xueqi", 0) or 0) - cost["xueqi"])
    lifespan.spend(doc, cost["lifespan"])

    legacy = doc.ext.get("legacy_source")
    legacy = legacy if isinstance(legacy, Mapping) else {}
    learned_raw = doc.ext.get("gongfa", legacy.get("学习的功法", []))
    learned_raw = learned_raw if isinstance(learned_raw, (list, tuple, set, Mapping)) else []
    learned = {str(item.get("name") or "") if isinstance(item, Mapping) else str(item)
               for item in learned_raw}
    scale = float(count) if addiction else 0.1
    base_minutes = float(NAMED_PLACE_BASE_UNITS[category]) * scale
    reduction = (20 if "行字秘" in learned else 10 if "天璇步法" in learned else 0) * scale
    if "行字秘" in learned:
        from . import extra_cultivation
        mijing = extra_cultivation.level_of(doc, "mijing")
        reduction += 10 * int(mijing >= 9) * scale + 10 * int(mijing >= 16) * scale
    reduction += body_time_reduction
    if daofa_active: reduction += 20 * scale
    suiyun_state = suiyun.state_of(doc)
    if suiyun_state and "天空" in (suiyun_state.get("seals") or {}): reduction += 10 * scale
    from . import mingge, trib
    reduction += max(0.0, float(mingge.signed_bonus(doc, "秘境加速"))) / 60.0
    floor = base_minutes * 0.5
    reduced = max(floor, base_minutes - min(base_minutes * 0.5, reduction))
    prof = doc.ext.get("prof", legacy.get("功法熟练度", {}))
    prof = prof if isinstance(prof, Mapping) else {}
    stage_rates = {"鲲鹏宝术": (0, .02, .04, .06, .08, .10),
                   "行字秘": (0, .01, .03, .05, .07, .08)}
    rate = 0.0
    stages = {"初窥门径": 0, "略有所成": 1, "融会贯通": 2,
              "炉火纯青": 3, "登峰造极": 4, "出神入化": 5}
    for technique, rates in stage_rates.items():
        if technique in learned:
            stage_name = trib.stage_of(float(prof.get(technique, 0) or 0))[0]
            rate = max(rate, rates[stages[stage_name]])
    reduced = max(floor, reduced - min(reduced - floor, reduced * rate))
    interval = max(1.0, reduced * 60.0 / rounds)
    settlement_id = f"fashan-place:{doc.uid}:{category}:{name}:{secrets.token_hex(12)}"
    st["action"] = {"kind": "原版地点", "category": category, "place": name,
                    "plane": current_plane, "row": copy.deepcopy(dict(row)),
                    "count": int(count), "rounds": rounds, "rounds_done": 0,
                    "start": float(now), "end": float(now) + interval * rounds,
                    "interval": interval, "addiction": bool(addiction),
                    "settlement_id": settlement_id, "paid": cost,
                    "automatic": bool(automatic), "battle_required": not automatic,
                    "fashan_single": bool(automatic), "fashan_proxy": True}
    st["state"] = "行动中"
    return True, (f"【法身{'沉迷' if addiction else '探索'}{category}·{name}】\n"
                  f"法身已开始代行，共 {rounds} 轮；每轮约 {int(math.ceil(interval / 60))} 分钟。"), debits

def _prof_daily_add(doc: Any, name: str, amount: int, now: float) -> int:
    legacy = doc.ext.get("legacy_source")
    legacy = legacy if isinstance(legacy, Mapping) else {}
    learned = doc.ext.get("gongfa", legacy.get("学习的功法", []))
    learned_names = {str(item.get("name") or "") if isinstance(item, Mapping) else str(item)
                     for item in learned} if isinstance(learned, (list, tuple, set, Mapping)) else set()
    if name not in learned_names:
        return 0
    daily = doc.ext.get("prof_daily")
    day = day_key(now)
    if not isinstance(daily, dict):
        source_daily = legacy.get("功法熟练度每日")
        source_daily = source_daily if isinstance(source_daily, Mapping) else {}
        daily = {"date": source_daily.get("日期", ""),
                 "gains": dict(source_daily.get("收益") or {})}
    if not isinstance(daily, dict) or daily.get("date") != day:
        daily = {"date": day, "gains": {}}
    gains = daily.setdefault("gains", {})
    if not isinstance(gains, dict):
        gains = daily["gains"] = {}
    used = max(0, int(gains.get(name, 0) or 0))
    prof_raw = doc.ext.get("prof", legacy.get("功法熟练度", {}))
    prof = dict(prof_raw) if isinstance(prof_raw, Mapping) else {}
    current = max(0, min(1000, int(prof.get(name, 0) or 0)))
    actual = min(max(0, int(amount)), max(0, 20 - used), max(0, 1000 - current))
    if actual:
        prof[name] = current + actual
        gains[name] = used + actual
        doc.ext["prof"] = prof
        doc.ext["prof_daily"] = daily
    return actual


def _award_fashan_dungeon_proficiency(doc: Any, now: float) -> list[str]:
    notes = []
    for name in ("鲲鹏宝术", "行字秘"):
        gained = _prof_daily_add(doc, name, 2, now)
        if gained:
            notes.append(f"功法参悟：{name} 熟练度 +{gained}。")
    return notes


_SUIYUN_GIFT_POOL = ("旧神印章", "仙王残魂", "轮回印", "如梦道痕",
                    "长相奇怪的小石头", "超越宝盒")


def _item_loot_multiplier(doc: Any, item: Mapping[str, Any] | None = None) -> int:
    """Source Suiyun/Memory multipliers apply to ordinary generated items only."""
    if isinstance(item, Mapping) and shengxu_mod._permanently_nontradeable(item):
        return 1
    from . import memory, suiyun
    return max(1, int(suiyun.loot_mult(doc))) * max(
        1, int(memory.effects(doc).get("item_mult", 1) or 1))


def _settle_fashan_suiyun_gift(doc: Any, token: str, won: bool,
                               rng: random.Random, item_lookup=None,
                               inventory: Mapping[str, int] | None = None
                               ) -> tuple[dict[str, int], str]:
    """Match the source per-token hidden-gift receipt and return staged loot."""
    from . import secret
    return secret.settle_suiyun_gift(doc, token, won, rng, item_lookup)

def settle_named_place(doc: Any, now: float, rng: random.Random, *,
                       battle_runner=None, round_callback=None, item_lookup=None,
                       inventory: Mapping[str, int] | None = None,
                       loot_rates: tuple[float, float, float] | None = None,
                       pupil_callback=None,
                       location_event_callback=None,
                       location_event_world: Mapping[str, Any] | None = None,
                       innate_state: Mapping[str, Any] | None = None
                       ) -> tuple[bool, str, dict[str, int]]:
    """Settle due rounds on a private document copy, returning signed item deltas."""
    from . import memory, secret, suiyun

    staged = doc.model_copy(deep=True)
    fashan_state = state_of(staged)
    action = fashan_state.get("action")
    if not isinstance(action, dict) or action.get("kind") != "原版地点":
        return False, "", {}
    if str(fashan_state.get("plane") or "") != str(action.get("plane") or ""):
        fashan_state.update({"action": None, "state": "空闲"})
        staged.ext.pop("fashan_pending_victory", None)
        doc.exp, doc.ext = staged.exp, staged.ext
        return True, "法身已离开副本所在位面，本次代行中止。", {}

    automatic = bool(action.get("automatic"))
    battle_required = bool(action.get("battle_required", not automatic))
    if not callable(round_callback):
        return False, "法身副本暂未完成结算，行动状态已保留，请稍后查看。", {}
    if battle_required and not callable(battle_runner):
        return False, "法身沉迷战斗暂未完成结算，行动状态已保留，请稍后查看。", {}
    if battle_required and int(action.get("rounds", 1) or 1) == 1 \
            and float(now) < float(action.get("end", now) or now):
        return False, f"法身正在代行【{action.get('place')}】，尚未到归来时间。", {}

    rounds = max(1, min(120, int(action.get("rounds", 1) or 1)))
    done = max(0, min(rounds, int(action.get("rounds_done", 0) or 0)))
    interval = max(0.0, float(action.get("interval", 0) or 0))
    started = float(action.get("start", now) or now)
    due = rounds if float(now) >= float(action.get("end", now) or now) else (
        min(rounds, max(0, int((float(now) - started) // interval))) if interval else 0)
    if due <= done:
        return False, f"法身正在代行【{action.get('place')}】，已结算 {done}/{rounds} 轮。", {}

    row = action.get("row") if isinstance(action.get("row"), Mapping) else {}
    pool = [item for item in (row.get("items") or []) if isinstance(item, Mapping)]
    if not pool:
        pool = [item for tier in ("one", "two", "three")
                for item in (row.get(tier) or []) if isinstance(item, Mapping)]
    if not pool and automatic:
        pool = [{"name": "秘境灵石", "class": "灵石"},
                {"name": "秘境草药", "class": "草药"},
                {"name": "秘境材料", "class": "材料"}]
    if not pool:
        return False, "法身副本没有可用奖励池，行动保留等待修复。", {}

    inventory = inventory if isinstance(inventory, Mapping) else {}
    available = dict(inventory)
    receipts = [str(value) for value in (fashan_state.get("receipts") or [])]
    reward_summary: dict[str, int] = {}
    item_delta: dict[str, int] = {}
    notes: list[str] = []

    def protected(item: Mapping[str, Any]) -> bool:
        name = str(item.get("name") or "")
        definition = item_lookup(name) if item_lookup else None
        if not definition:
            definition = next((x for x in pool if str(x.get("name") or "") == name), None)
        return shengxu_mod._permanently_nontradeable(definition or item)

    def token_for(index: int) -> str:
        key = str(action.get("settlement_id") or
                  f"fashan:{staged.uid}:{action.get('place')}:{action.get('start', 0)}")
        return f"{key}:{index}"

    for round_no in range(done, due):
        token = token_for(round_no)
        if token in receipts:
            continue
        base_items: dict[str, int] = {}
        malignant_items: dict[str, int] = {}
        negative_items: dict[str, int] = {}
        resources = {"exp": 0, "xueqi": 0}
        won = True
        battle_result: Mapping[str, Any] = {}
        loot_multiplier_state: dict[str, Any] = {}
        pet_food_state: Mapping[str, Any] | None = None
        loot_tier = "none"
        loot: Mapping[str, Any] | None = None
        location_items: dict[str, int] = {}
        wish_items: dict[str, int] = {}
        wish_notes: list[str] = []
        if battle_required:
            if (int(fashan_state.get("hp", 0) or 0)
                    < int(fashan_state.get("hp_max", 1) or 1) * 0.3
                    and int(available.get("起死回生丹", 0) or 0) > 0):
                fashan_state["hp"] = int(fashan_state.get("hp_max", 1) or 1)
                negative_items["起死回生丹"] = -1
            source_innate = (innate_state if isinstance(innate_state, Mapping)
                             else action.get("_innate_state"))
            actor = staged.model_copy(deep=True)
            actor.ext["hp"] = int(fashan_state.get("hp", 1) or 1)
            battle_action = {**dict(row), **dict(action),
                             "_inventory_snapshot": dict(available)}
            if isinstance(source_innate, Mapping):
                battle_action["_innate_state"] = dict(source_innate)
            if callable(pupil_callback):
                battle_action["_pupil_callback"] = pupil_callback
            result = battle_runner(actor, battle_action, rng)
            if not isinstance(result, Mapping) or result.get("winner") not in (0, 1):
                return False, "法身沉迷战斗未能判定胜负，行动保留待结算。", {}
            battle_result = dict(result)
            updates = result.get("state_updates")
            hp_from_updates = False
            if isinstance(updates, Mapping):
                for key in ("story", "legacy_source"):
                    value = updates.get(key)
                    if isinstance(value, Mapping):
                        staged.ext[key] = dict(value)
                fashan_update = updates.get("fashan")
                if isinstance(fashan_update, Mapping) and "hp" in fashan_update:
                    fashan_state["hp"] = max(0, int(fashan_update.get("hp", 0) or 0))
                    hp_from_updates = True
            if not hp_from_updates and "a_hp" in result:
                fashan_state["hp"] = max(0, min(
                    int(fashan_state.get("hp_max", 1) or 1),
                    int(result.get("a_hp", 0) or 0)))
            won = int(result["winner"]) == 0
            victory_receipts = [str(value) for value in
                                (staged.ext.get("original_dungeon_victory_receipts") or ())]
            if won and token in victory_receipts:
                receipts.append(token)
                action["rounds_done"] = round_no + 1
                continue
            from . import dungeon as dungeon_mod
            from . import era as era_mod
            current_rates = loot_rates if loot_rates is not None else secret.DEFAULT_LOOT_RATES
            effective_rates, pill_debits, _hidden_chance, pill_name = \
                era_mod.prepare_exploration_loot(staged, available, item_lookup, current_rates)
            if pill_name:
                definition = item_lookup(pill_name) if item_lookup else {}
                bonus = float((definition or {}).get("chujin", 50) or 0)
                notes.append(f"【时代出金】「{pill_name}」效果生效，最高档出金率 +{bonus:g} 个百分点。")
            for pill_name, amount in pill_debits.items():
                negative_items[pill_name] = negative_items.get(pill_name, 0) + int(amount)
                notes.append(f"【时代出金】本轮自动消耗「{pill_name}」×{-int(amount)}。")
            loot = secret.original_drop(
                row, rng, effective_rates,
                doc=staged, item_lookup=item_lookup)
            loot_tier = str((loot or {}).get("tier") or "none")
            tier_drop = loot_tier != "none"
            wish_items, wish_notes = dungeon_mod.original_dungeon_wish_items(
                staged, row, rng)
            body_hp_max = max(1, int(fashan_state.get("hp_max", 1) or 1))
            notes.append(f"第 {round_no + 1} 轮：{'胜' if won else '败'}，法身气血 {_format_game_number(fashan_state['hp'])}。")
            body_hp = staged.ext.get("hp")
            has_body_hp = "hp" in staged.ext
            staged.ext["hp"] = int(fashan_state.get("hp", 0) or 0)
            if callable(location_event_callback):
                from . import dungeon_location_events
                def event_inventory_view() -> dict[str, int]:
                    signed = dict(location_items)
                    for item_name, item_amount in negative_items.items():
                        signed[item_name] = signed.get(item_name, 0) + min(0, int(item_amount))
                    return dungeon_location_events.malignant_location_inventory(
                        available, signed)

                event_args = (
                    staged, str(action.get("place") or row.get("name") or ""),
                    float(now), rng,
                    event_inventory_view(), item_lookup,
                )
                event_kwargs = {
                    "plane_name": str(fashan_state.get("plane") or action.get("plane") or ""),
                    "loot": loot, "world": location_event_world, "raw_won": won,
                    "phase": "before_malignant"}
                event_result = location_event_callback(*event_args, **event_kwargs)
                if isinstance(event_result, Mapping):
                    location_items.update({str(name): int(amount or 0)
                                           for name, amount in (event_result.get("items") or {}).items()})
                    notes.extend(str(value) for value in (event_result.get("notes") or ()) if value)
                fashan_state["hp"] = min(body_hp_max, max(0, int(staged.ext.get("hp", 0) or 0)))
            from . import dungeon_malignant
            malignant_inventory = (event_inventory_view() if callable(location_event_callback)
                                   else available)
            malignant_items, malignant_notes = dungeon_malignant.apply_dungeon_malignant(
                staged, str(action.get("place") or ""), now, rng,
                malignant_inventory, item_lookup)
            fashan_state["hp"] = min(body_hp_max, max(0, int(staged.ext.get("hp", 0) or 0)))
            notes.extend(malignant_notes)
            if callable(location_event_callback):
                event_kwargs["phase"] = "after_malignant"
                event_result = location_event_callback(*event_args, **event_kwargs)
                if isinstance(event_result, Mapping):
                    for name, amount in (event_result.get("items") or {}).items():
                        key = str(name)
                        location_items[key] = location_items.get(key, 0) + int(amount or 0)
                    notes.extend(str(value) for value in (event_result.get("notes") or ()) if value)
                fashan_state["hp"] = min(body_hp_max, max(0, int(staged.ext.get("hp", 0) or 0)))
            if has_body_hp:
                staged.ext["hp"] = body_hp
            else:
                staged.ext.pop("hp", None)
            loot = secret.apply_original_dungeon_post_location_modifiers(
                staged, loot, row, rng, item_lookup=item_lookup) or loot
            loot_multiplier_state = dungeon_mod.prepare_original_dungeon_rewards(
                staged, now, source_innate if isinstance(source_innate, Mapping) else None,
                has_item_drop=tier_drop,
                tier_jyh_consumed=bool((loot or {}).get("tier_jyh_consumed")))
            pet_food_state = dungeon_mod.prepare_original_dungeon_pet_food(staged)
            supplied_food_state = action.get("_pet_food_state")
            if isinstance(supplied_food_state, Mapping):
                pet_food_state = dict(supplied_food_state)
            battle_result["loot_multiplier_state"] = dict(loot_multiplier_state)
            battle_result["pet_food_state"] = dict(pet_food_state or {})
            source_base_items: dict[str, int] = {}
            if won:
                selected = secret.original_settlement(
                    True, {"kind": action.get("category"), "loot": loot},
                    int(staged.realm_index) + 1, int(staged.physique_index) + 1, rng)
                source_base_items = {str(k): int(v) for k, v in
                                     (selected.get("items") or {}).items()}
                resources = {"exp": int(selected.get("exp", 0)),
                             "xueqi": int(selected.get("xueqi", 0))}
            else:
                if loot and loot.get("name"):
                    source_base_items = {str(loot["name"]): max(
                        0, int(loot.get("quantity", 1) or 1))}
                resources = secret.original_loss_rewards()
            battle_result["_source_loot"] = dict(loot or {})
            if won:
                base_items.update(source_base_items)
        else:
            draw_count = max(1, int(row.get("level", 1) or 1) // 10) * 3
            draw_count *= max(1, int(suiyun.loot_mult(staged))) * max(
                1, int(memory.effects(staged).get("item_mult", 1) or 1))
            for _ in range(draw_count):
                eligible = [item for item in pool if not protected(item)
                            or int(available.get(str(item.get("name") or ""), 0) or 0)
                            + base_items.get(str(item.get("name") or ""), 0) < 1]
                if not eligible:
                    break
                item = rng.choice(eligible)
                name = str(item.get("name") or "").strip()
                if name:
                    base_items[name] = base_items.get(name, 0) + 1
            extra_draws = max(0, int(memory.effects(staged).get("loot_bonus", 0) or 0))
            ordinary = [item for item in pool if not protected(item)]
            for _ in range(extra_draws):
                if not ordinary:
                    break
                name = str(rng.choice(ordinary).get("name") or "").strip()
                if name:
                    base_items[name] = base_items.get(name, 0) + 1

        gift, gift_note = _settle_fashan_suiyun_gift(
            staged, token, won if not battle_required else won or bool(
                battle_result.get("protected")), rng, item_lookup, available)
        if gift_note:
            notes.append(gift_note)
        tier_drop = bool(battle_required and loot_tier != "none")
        callback_result = round_callback(staged, action, token, rng, won,
                                         dict(base_items), dict(resources), tier_drop,
                                         dict(battle_result))
        if not isinstance(callback_result, Mapping):
            return False, "法身副本结算未完成，行动状态已保留，请稍后重试。", {}
        result = dict(callback_result)
        updates = result.get("state_updates")
        if isinstance(updates, Mapping):
            for key in ("story", "legacy_source"):
                value = updates.get(key)
                if isinstance(value, Mapping):
                    staged.ext[key] = dict(value)
            fashan_update = updates.get("fashan")
            if isinstance(fashan_update, Mapping) and "hp" in fashan_update:
                fashan_state["hp"] = max(0, int(fashan_update.get("hp", 0) or 0))
        resource_override = (result.get("resource_base_override")
                             if battle_required and not won else None)
        if battle_required and not won and isinstance(resource_override, Mapping):
            resources = {"exp": max(0, int(resource_override.get("exp", 0) or 0)),
                         "xueqi": max(0, int(resource_override.get("xueqi", 0) or 0))}
        elif battle_required and not won and result.get("protected"):
            resources = {"exp": 1600, "xueqi": 1200}
        elif battle_required and not won:
            from . import secret as secret_mod
            resources = secret_mod.original_loss_rewards()
        # The selected source tier is multiplied; wish/avatar and named-place
        # side rewards are granted separately before the raw A/B branch.
        tier_drops = dict(base_items)
        side_drops: dict[str, int] = {}
        for name, amount in wish_items.items():
            side_drops[name] = side_drops.get(name, 0) + int(amount)
        for name, amount in location_items.items():
            side_drops[name] = side_drops.get(name, 0) + int(amount)
        protected_saved = (battle_required and not won and bool(result.get("protected"))
                           and isinstance(resource_override, Mapping)
                           and (int(resource_override.get("exp", 0) or 0) > 800
                                or int(resource_override.get("xueqi", 0) or 0) > 0))
        if battle_required and not won:
            tier_drops = ({name: (min(quantity, max(0, 1 - int(available.get(name, 0) or 0)))
                                  if protected({"name": name}) else quantity)
                           for name, quantity in source_base_items.items()}
                          if protected_saved and tier_drop else
                          ({str(loot["name"]): max(0, int(loot.get("quantity", 1) or 1))}
                           if loot_tier == "none" and loot and loot.get("name") else {}))
        if battle_required and won:
            source_item_multiplier = (max(1, int(loot_multiplier_state.get(
                "source_item_multiplier", result.get("source_item_multiplier",
                    result.get("item_multiplier", 1))) or 1)) if tier_drop else 1)
            memory_multiplier = (max(1, int(loot_multiplier_state.get(
                "memory_multiplier", memory.effects(staged).get("item_mult", 1)) or 1))
                if tier_drop else 1)
            jyh_multiplier = (max(1, int(loot_multiplier_state.get(
                "jyh_multiplier", result.get("jyh_multiplier", 1)) or 1))
                if tier_drop else 1)
            loot_bonus = (max(0, int(memory.effects(staged).get("loot_bonus", 0) or 0))
                          if tier_drop else 0)
            for name, quantity in list(tier_drops.items()):
                if quantity <= 0:
                    continue
                if not tier_drop:
                    tier_drops[name] = quantity
                elif protected({"name": name}):
                    tier_drops[name] = min(quantity, max(0, 1 - int(available.get(name, 0) or 0)))
                else:
                    tier_drops[name] = (quantity * source_item_multiplier
                                        * memory_multiplier * jyh_multiplier + loot_bonus)
        elif protected_saved and tier_drop:
            source_item_multiplier = max(1, int(
                loot_multiplier_state.get("source_item_multiplier", 1) or 1))
            memory_multiplier = max(1, int(
                loot_multiplier_state.get("memory_multiplier", 1) or 1))
            jyh_multiplier = max(1, int(
                loot_multiplier_state.get("jyh_multiplier", 1) or 1))
            loot_bonus = max(0, int(memory.effects(staged).get("loot_bonus", 0) or 0))
            for name, quantity in list(tier_drops.items()):
                if quantity <= 0:
                    continue
                if protected({"name": name}):
                    tier_drops[name] = min(quantity, max(0, 1 - int(available.get(name, 0) or 0)))
                else:
                    tier_drops[name] = (quantity * source_item_multiplier
                                        * memory_multiplier * jyh_multiplier + loot_bonus)
        if battle_required and won:
            from . import dungeon as dungeon_mod
            food = pet_food_state.get("ped") if isinstance(pet_food_state, Mapping) else None
            ped_before = dict(food) if isinstance(food, Mapping) else None
            buffs = staged.ext.get("buffs")
            ped = buffs.get("ped") if isinstance(buffs, Mapping) else None
            if not (isinstance(ped, Mapping) and dict(ped) != ped_before):
                dungeon_mod.consume_original_dungeon_pet_food(staged)
        for name, amount in malignant_items.items():
            side_drops[str(name)] = side_drops.get(str(name), 0) + int(amount)
        for name, quantity in negative_items.items():
            side_drops[name] = side_drops.get(name, 0) + quantity
        for name, quantity in (gift.items() if won or not battle_required else ()):
            if protected({"name": name}) and int(available.get(name, 0) or 0) > 0:
                continue
            side_drops[name] = side_drops.get(name, 0) + quantity
        extra = (result.get("items") if isinstance(result.get("items"), Mapping)
                 else result.get("special_items")
                 if isinstance(result.get("special_items"), Mapping) else {})
        if not battle_required or won:
            extra_items = {str(name): int(quantity or 0) for name, quantity in extra.items()}
            for name, quantity in extra_items.items():
                key, amount = str(name), int(quantity or 0)
                if amount > 0 and protected({"name": key}):
                    if int(available.get(key, 0) or 0) + tier_drops.get(key, 0) \
                            + side_drops.get(key, 0) > 0:
                        continue
                    amount = min(1, amount)
                side_drops[key] = side_drops.get(key, 0) + amount
        notes.extend(str(value) for value in (result.get("notes") or ()) if value)

        if won and battle_required and callable(pupil_callback):
            awarded = dict(tier_drops)
            for name, amount in side_drops.items():
                awarded[name] = awarded.get(name, 0) + int(amount or 0)
            awarded = {name: amount for name, amount in awarded.items() if amount > 0}
            pupil = pupil_callback(staged, str(action.get("place") or ""),
                                   dict(base_items), awarded, rng)
            if isinstance(pupil, Mapping):
                pupil_items = pupil.get("items") if isinstance(pupil.get("items"), Mapping) else {}
                for name, amount in pupil_items.items():
                    key = str(name)
                    side_drops[key] = side_drops.get(key, 0) + int(amount or 0)
                notes.extend(str(note) for note in (pupil.get("notes") or ()) if note)
        drops = dict(tier_drops)
        for name, amount in side_drops.items():
            drops[name] = drops.get(name, 0) + amount
        if battle_required:
            resource_multiplier = max(1, int(loot_multiplier_state.get(
                "resource_multiplier", result.get("resource_multiplier", 1)) or 1))
            staged.exp += resources["exp"] * resource_multiplier
            staged.ext["xueqi"] = int(staged.ext.get("xueqi", 0) or 0) + resources["xueqi"] * resource_multiplier
        notes.extend(_award_fashan_dungeon_proficiency(staged, now))
        sim_gain = memory.add_sim(staged) if not battle_required else 0
        if sim_gain:
            notes.append(f"【记忆命途】副本模拟值 +{sim_gain}%。")
        for name, quantity in drops.items():
            amount = int(quantity or 0)
            if amount > 0:
                reward_summary[name] = reward_summary.get(name, 0) + amount
            item_delta[name] = item_delta.get(name, 0) + amount
            available[name] = int(available.get(name, 0) or 0) + amount
        receipts.append(token)
        action["rounds_done"] = round_no + 1

    action["rounds_done"] = due
    fashan_state["receipts"] = receipts[-512:]
    fashan_state["history"] = {"place": action.get("place"), "category": action.get("category"),
                                "settlement_id": action.get("settlement_id"),
                                "rounds_done": due, "rounds": rounds,
                                "status": "completed" if due >= rounds else "in_progress"}
    if due >= rounds:
        fashan_state["state"], fashan_state["action"] = "空闲", None
        staged.ext.pop("fashan_pending_victory", None)
    listing = "、".join(f"{name}×{amount}" for name, amount in reward_summary.items()
                        if amount > 0) or "本轮未获得额外道具"
    label = "法身沉迷" if action.get("addiction") else "法身探索" if battle_required else "法身·永恒不败"
    doc.exp, doc.ext = staged.exp, staged.ext
    return True, (f"【{label}】{action.get('place')} {due}/{rounds} 轮完成。\n"
                  f"法身带回：{listing}\n法身代行不消耗真身气血。"
                  + ("\n" + "\n".join(notes) if notes else "")), item_delta

def remaining(st: Mapping, now: float) -> float:
    act = st.get("action") or {}
    return max(0.0, float(act.get("end", 0) or 0) - float(now))


def heal(doc: Any) -> tuple[bool, str]:
    """#法身疗伤：花灵石回满独立血量（不占真身行动）。"""
    st = state_of(doc)
    if not st["owned"]:
        return False, "尚未凝聚法身。"
    if int(st["hp"]) >= int(st["hp_max"]):
        return False, "法身血量已满。"
    cost = max(1000, int(st["hp_max"]) // 100)
    if int(doc.stones) < cost:
        return False, f"疗伤需 {_format_game_number(cost)} 灵石。"
    doc.stones -= cost
    st["hp"] = int(st["hp_max"])
    return True, f"法身血量回满，花费 {_format_game_number(cost)} 灵石。"


def status_text(doc: Any, now: float) -> str:
    st = state_of(doc)
    if not st["owned"]:
        return (f"--- 无上法身 ---\n尚未凝聚。\n"
                f"条件：人体秘境第 20 境 / 仙古第 18 境 / 花粉等效准仙帝、"
                f"修为 {_format_game_number(CREATE_EXP)}、血气 {_format_game_number(CREATE_XUEQI)}\n"
                f"指令：#凝聚无上法身")
    guard = _guard_state(doc)
    actor_states = guard.get("actors") if isinstance(guard.get("actors"), Mapping) else {}
    guarding_fashan = (isinstance(actor_states.get("fashan"), Mapping)
                       and not actor_states["fashan"].get("ended"))
    shown_state = "镇守中" if guarding_fashan else st["state"]
    lines = ["--- 无上法身 ---",
             f"驻位面：{st['plane']}｜状态：{shown_state}",
             f"独立血量：{_format_game_number(int(st['hp']))}/{_format_game_number(int(st['hp_max']))}（与真身分离）",
             f"纪元积累：{era_of(doc)}/{ERA_CAP}"]
    act = st.get("action")
    if act:
        left = remaining(st, now)
        lines.append(f"行动：{act['kind']} {act['plane']} ×{act['count']}（{act['rounds']} 层）"
                     f"｜剩余 {int(left // 60)} 分 {int(left % 60)} 秒")
    active_guards = ["法身" if actor == "fashan" else "真身"
                     for actor, record in actor_states.items()
                     if isinstance(record, Mapping) and not record.get("ended")]
    if active_guards:
        lines.append(f"永恒镇守：{'、'.join(active_guards)}镇守中")
    lines.append("指令：#法身穿梭 位面｜#法身探索 位面｜#法身沉迷 位面*次数｜#法身沉迷收获｜#法身疗伤")
    lines.append("分支：#法身遨游时间长河｜#法身探索界海 地点｜#法身探索圣墟 位面｜#法身镇守永恒未知之地")
    return "\n".join(lines)


# ---------------------------------------------------------------- W6-2 四分支

ERA_CAP = 1000                # 原版 ERA_ACCUMULATION_CAPS 五档，本移植取单一上限
CREATE_ERA_COST = 10
GUARD_GATE = 21               # 原版权柄 21（仙帝）
GUARD_ERA_PER_HOUR = 10       # 原版 ETERNAL_GUARD_ERA_REWARD
RIVER_GATE = GATE_AUTHORITY   # 原版权柄 20（准仙帝）
RIVER_MINUTES = 15
JIEHAI_MINUTES = 30
JIEHAI_PRICE_SCALE = 0.001    # 原版 Price 1.5e8 / 1e7，按数值缩放对照表 ÷1000
JIEHAI_SITES = {
    "接引古殿": {"price": 150_000_000, "gate": 18, "best": "柳神法"},
    "终极古地": {"price": 10_000_000, "gate": 21, "best": "大罗仙剑"},
}
SHENGXU_SITES = {            # 原版圣墟三级；本移植无花粉体系，改按位面门槛
    "小阴间": {"gate": 36, "price": 2_000_000},
    "大阴间": {"gate": 39, "price": 5_000_000},
    "阳间": {"gate": 49, "price": 10_000_000},
}


def era_of(doc: Any) -> int:
    return int(doc.ext.get("era_points", 0) or 0)


def add_era(doc: Any, amount: int) -> int:
    """纪元积累封顶写入，返回实际增加量。"""
    old = era_of(doc)
    new = min(ERA_CAP, old + max(0, int(amount)))
    doc.ext["era_points"] = new
    return new - old


def spend_era(doc: Any, amount: int) -> int:
    """扣除纪元积累，最多扣到 0（原版突破处无门槛会扣成负数，按移植口径封底）。"""
    take = min(max(0, int(amount)), era_of(doc))
    doc.ext["era_points"] = era_of(doc) - take
    return take


ERA_CONVERT_BASE = 100_000_000   # 原版 zhengdaotixi.jiyuanjilei baseReward


def convert_era(doc: Any, count: int) -> tuple[bool, str]:
    """#消耗/转化纪元积累（原版 zhengdaotixi.js jiyuanjilei）：

    N 点纪元积累 → 修为与血气各 +1e8 × max(1,权柄) × 练气境界 × 炼体境界。
    """
    from .extra_cultivation import realm_authority_level
    count = max(1, int(count or 1))
    if era_of(doc) < count:
        return False, f"你的纪元积累不足！当前剩余：{era_of(doc)}，需要消耗：{count}"
    authority = max(1, int(realm_authority_level(doc)))
    realm = max(1, int(getattr(doc, "realm_index", 0) or 0) + 1)
    body = max(1, int(getattr(doc, "physique_index", 0) or 0) + 1)
    reward = int(ERA_CONVERT_BASE * authority * realm * body * count)
    doc.exp = int(getattr(doc, "exp", 0) or 0) + reward
    doc.ext["xueqi"] = int(doc.ext.get("xueqi", 0) or 0) + reward
    doc.ext["era_points"] = era_of(doc) - count
    efficiency = authority * realm * body * 100
    return True, (f"【纪元积累转化】\n消耗 {count} 个纪元积累，获得：\n"
                  f"修为：+{_format_game_number(reward)}\n血气：+{_format_game_number(reward)}\n"
                  f"当前纪元积累剩余：{era_of(doc)}\n"
                  f"（转化效率：{efficiency}%）")


def condense_breakthrough(doc: Any, now: float) -> tuple[bool, str]:
    """路尽级仙帝突破自带法身凝聚（原版 Level.js:1389）：已凝聚则不重复发，不另扣凝聚资源。"""
    st = state_of(doc)
    if st["owned"]:
        return False, ""
    st.update({"owned": True, "plane": INITIAL_PLANE, "state": "空闲",
               "hp_max": 1_000_000, "hp": 1_000_000, "action": None,
               "created_at": float(now)})
    return True, ("【法身凝聚】你盘坐永恒未知之地，万古不动，"
                  "一缕神念自天灵冲出，化作与真身无异的法身！")


def _ready(st: Mapping, doc: Any, gate: int) -> str | None:
    if not st["owned"]:
        return "尚未凝聚法身，请发送 #凝聚无上法身。"
    if st["state"] == "行动中":
        return "法身正在行动中，请先 #法身沉迷收获 结算。"
    from .extra_cultivation import realm_authority_level
    if realm_authority_level(doc) < int(gate):
        return f"需路线等效权柄 ≥{int(gate)}，当前 {realm_authority_level(doc)}。"
    if int(st["hp"]) <= 0:
        return "法身血量耗尽，先 #法身疗伤。"
    return None


def begin_river(doc: Any, now: float) -> tuple[bool, str]:
    """#法身遨游时间长河：锁定准仙帝法身，15 分钟后进入独立帝战结算。"""
    st = state_of(doc)
    err = _ready(st, doc, RIVER_GATE)
    if err:
        return False, err
    if st.get("plane") != plane.TIME_RIVER_PLANE:
        return False, "请先使用 #法身穿梭 时间长河，让法身抵达时间长河。"
    st["action"] = {"kind": "时间长河", "plane": plane.TIME_RIVER_PLANE,
                    "settlement_id": f"fashan-river:{getattr(doc, 'uid', '')}:{secrets.token_hex(8)}",
                    "count": 1, "rounds": 1, "start": float(now),
                    "end": float(now) + RIVER_MINUTES * 60,
                    "actor_snapshot": doc.model_dump(),
                    "actor_baseline": doc.model_dump()}
    st["state"] = "行动中"
    return True, (f"【法身遨游时间长河】法身已逆流而上，首段探索 {RIVER_MINUTES} 分钟后结算；"
                  "真身保持原有行动。胜出时可能进入后续帝战阶段。")


def begin_jiehai(doc: Any, site: str, now: float, *,
                 place_definition: Mapping[str, Any] | None = None) -> tuple[bool, str]:
    """#法身探索界海：原版仅单次，传入副本地点静态档案供奖励/敌手结算。"""
    st = state_of(doc)
    place_definition = place_definition if isinstance(place_definition, Mapping) else None
    info = JIEHAI_SITES.get((site or "").strip())
    if place_definition is not None:
        if str(place_definition.get("Grade") or "") != "界海":
            return False, "所选地点不属于当前界海探索范围。"
        info = {"price": max(0, int(place_definition.get("Price", 0) or 0)),
                "gate": 21 if (site or "").strip() == "终极古地" else 18,
                "best": str((place_definition.get("Best") or [""])[0]).strip("[]")}
    if not info:
        return False, f"界海地点仅：{'、'.join(JIEHAI_SITES)}（且只开放单次探索）"
    err = _ready(st, doc, int(info["gate"]))
    if err:
        return False, err
    if st["plane"] != "界海":
        return False, "法身需先 #法身穿梭 界海。"
    if place_definition is None:
        return False, "界海副本静态档案尚未接入，未扣除灵石；请稍后再试。"
    price = max(0, int(place_definition.get("Price", info["price"]) or 0))
    cost = int(price * JIEHAI_PRICE_SCALE)
    if int(doc.stones) < cost:
        return False, f"【{site}】需灵石 {_format_game_number(cost)}，当前 {_format_game_number(int(doc.stones))}。"
    doc.stones -= cost
    definition = dict(place_definition) if isinstance(place_definition, Mapping) else None
    st["action"] = {"kind": "界海", "plane": "界海", "place": site, "count": 1,
                    "settlement_id": f"fashan-jiehai:{getattr(doc, 'uid', '')}:{secrets.token_hex(8)}",
                    "rounds": 1, "cost": cost, "start": float(now),
                    "end": float(now) + JIEHAI_MINUTES * 60,
                    "place_definition": definition,
                    "actor_snapshot": doc.model_dump(),
                    "actor_baseline": doc.model_dump()}
    st["state"] = "行动中"
    return True, f"法身入界海【{site}】（{JIEHAI_MINUTES} 分钟，灵石 -{_format_game_number(cost)}）。到期 #法身沉迷收获。"


def begin_shengxu(doc: Any, dungeon_name: str, count: int, now: float, *,
                  addiction: bool | None = None) -> tuple[bool, str]:
    """Start an original-style Fashan Shengxu round using the named dungeon.

    `count` is the user's 1–12 batch count for the addiction command; each batch
    settles ten individual dungeon rounds. Single exploration is one round.
    The caller must pass `addiction=True` for the addiction command, including ×1.
    """
    st = state_of(doc)
    if not st["owned"]:
        return False, "尚未凝聚法身，请发送 #凝聚无上法身。"
    if st["state"] == "行动中":
        return False, "法身正在行动中，请先 #法身沉迷收获 结算。"
    dungeon = shengxu_mod.dungeon_of(dungeon_name)
    if not dungeon:
        return False, "未知圣墟副本。可用：" + "、".join(d["name"] for d in shengxu_mod.DUNGEONS)
    if addiction is None:
        addiction = int(count or 1) > 1
    batches = max(1, min(shengxu_mod.EXPLORE_MINUTES_MAX_COUNT, int(count or 1)))
    total_count = batches * 10 if addiction else 1

    from . import extra_cultivation
    if not extra_cultivation.is_overridden(doc, "huafen"):
        return False, "圣墟只向花粉进化路的修士显形（先发送 #踏上花粉路）。"
    flower_level = shengxu_mod.flower_level(doc)
    if flower_level < int(dungeon["req"]):
        return False, (f"【{dungeon['name']}】需花粉境 {dungeon['req']} 阶"
                       f"（当前 {flower_level} 阶）。")
    required_plane = shengxu_mod.plane_of(dungeon)
    if st.get("plane") != required_plane:
        return False, (f"【法身位面不符】{dungeon['name']}位于【{required_plane}】，"
                       f"当前法身位于【{st.get('plane') or '未知之地'}】。")

    daily = st.setdefault("shengxu_daily", {})
    day = day_key(float(now))
    if not addiction and daily.get(dungeon["name"]) == day:
        return False, f"你今日已经探索过{dungeon['name']}。"
    cost = shengxu_mod.explore_cost(dungeon, total_count, doc=doc)
    shortage = shengxu_mod.shortages(doc, cost)
    if shortage:
        return False, "【圣墟探索·资源不足】\n" + "\n".join(shortage)
    from . import lifespan
    paid_lifespan = lifespan.spend(doc, int(cost["shouyuan"]))
    if paid_lifespan < int(cost["shouyuan"]):
        lifespan.grant(doc, paid_lifespan)
        return False, f"寿元不足，需 {int(cost['shouyuan'])} 年。"

    doc.exp -= int(cost["xiuwei"])
    doc.ext["xueqi"] = int(doc.ext.get("xueqi", 0) or 0) - int(cost["xueqi"])
    doc.stones -= int(cost["lingshi"])
    if not addiction:
        daily[dungeon["name"]] = day
    minutes_each = shengxu_mod.minutes_of(doc, dungeon)
    total_minutes = minutes_each * total_count
    start = float(now)
    # The snapshot holds the actor's combat/proficiency state; rewards are merged
    # into the live player on settlement so unrelated real-body progress survives.
    snapshot = doc.model_dump() if hasattr(doc, "model_dump") else copy.deepcopy(doc)
    snapshot_ext = snapshot.get("ext") if isinstance(snapshot, dict) else None
    if isinstance(snapshot_ext, dict):
        fashan_snapshot = copy.deepcopy(st)
        fashan_snapshot["action"] = None
        fashan_snapshot["state"] = "空闲"
        fashan_snapshot["shengxu_actor_hp_ratio"] = (
            min(1.0, max(0.0, float(st.get("hp", 0) or 0)
                         / max(1, int(st.get("hp_max", 1) or 1))))
        )
        fashan_snapshot["shengxu_actor_hp_max"] = max(1, int(st.get("hp_max", 1) or 1))
        fashan_snapshot["shengxu_actor_hp"] = max(0, int(st.get("hp", 0) or 0))
        snapshot_ext["fashan"] = fashan_snapshot
    st["action"] = {
        "kind": "圣墟", "plane": required_plane, "dungeon": dungeon["name"],
        "count": total_count, "batches": batches, "addiction": bool(addiction),
        "rounds": total_count, "start": start, "end": start + total_minutes * 60,
        "minutes_each": minutes_each, "cost": dict(cost),
        "settlement_id": f"fashan-shengxu:{getattr(doc, 'uid', '')}:{secrets.token_hex(8)}",
        "actor_snapshot": snapshot,
    }
    st["state"] = "行动中"
    label = "沉迷" if addiction else "探索"
    return True, (f"【{dungeon['name']}·法身开始{label}】法身踏入{dungeon['name']}，"
                  f"{dungeon['monster']}的气息在深处隐现。"
                  + (f"将连续探索 {total_count} 轮（{batches} 组）。" if addiction else "")
                  + f"\n入场消耗：修为 -{_format_game_number(cost['xiuwei'])}｜血气 -{_format_game_number(cost['xueqi'])}｜"
                    f"灵石 -{_format_game_number(cost['lingshi'])}｜寿元 -{cost['shouyuan']} 年"
                  + f"\n探索耗时：每轮 {minutes_each} 分钟，共 {total_minutes} 分钟；"
                    "到期后发送 #法身沉迷收获。")


def _merge_fashan_shengxu_progress(live: Any, before: Any, after: Any) -> None:
    """Merge only activity progress/rewards; HP remains in the independent Fashan actor slot."""
    before_ext = getattr(before, "ext", {})
    after_ext = getattr(after, "ext", {})
    live_ext = getattr(live, "ext", {})

    before_xueqi = int(before_ext.get("xueqi", 0) or 0)
    after_xueqi = int(after_ext.get("xueqi", 0) or 0)
    live.exp = max(0, int(live.exp) + int(after.exp) - int(before.exp))
    live.stones += max(0, int(after.stones) - int(before.stones))
    live_ext["xueqi"] = int(live_ext.get("xueqi", 0) or 0) + max(0, after_xueqi - before_xueqi)

    before_gongfa = set(str(x) for x in (before_ext.get("gongfa") or []))
    learned = [str(x) for x in (after_ext.get("gongfa") or []) if str(x) not in before_gongfa]
    live_gongfa = live_ext.setdefault("gongfa", [])
    if not isinstance(live_gongfa, list):
        live_gongfa = live_ext["gongfa"] = []
    for name in learned:
        if name not in live_gongfa:
            live_gongfa.append(name)

    for store_key in ("river_teachings", "prof"):
        before_values = before_ext.get(store_key) if isinstance(before_ext.get(store_key), Mapping) else {}
        after_values = after_ext.get(store_key) if isinstance(after_ext.get(store_key), Mapping) else {}
        live_values = live_ext.get(store_key)
        if isinstance(live_values, dict):
            for name, value in after_values.items():
                try:
                    delta = max(0, int(value or 0) - int(before_values.get(name, 0) or 0))
                except (TypeError, ValueError, OverflowError):
                    continue
                if delta:
                    live_values[name] = min(30, int(live_values.get(name, 0) or 0) + delta) if store_key == "river_teachings" else int(live_values.get(name, 0) or 0) + delta
        elif store_key == "river_teachings" and after_values:
            live_ext[store_key] = dict(after_values)

    before_flower = before_ext.get("flower") if isinstance(before_ext.get("flower"), Mapping) else {}
    after_flower = after_ext.get("flower") if isinstance(after_ext.get("flower"), Mapping) else {}
    live_flower = live_ext.get("flower") if isinstance(live_ext.get("flower"), Mapping) else None
    if live_flower is not None:
        merged = dict(live_flower)
        delta = max(0, int(after_flower.get("accum", 0) or 0)
                    - int(before_flower.get("accum", 0) or 0))
        if delta:
            merged["accum"] = int(merged.get("accum", 0) or 0) + delta
            shengxu_mod.flower.set_state(live, merged)

    before_sx = before_ext.get("shengxu") if isinstance(before_ext.get("shengxu"), Mapping) else {}
    after_sx = after_ext.get("shengxu") if isinstance(after_ext.get("shengxu"), Mapping) else {}
    live_sx = shengxu_mod.state_of(live)
    for key in ("clue", "runs", "field_pages"):
        delta = max(0, int(after_sx.get(key, 0) or 0) - int(before_sx.get(key, 0) or 0))
        if delta:
            live_sx[key] = int(live_sx.get(key, 0) or 0) + delta
    for key in ("pages", "cleared"):
        before_map = before_sx.get(key) if isinstance(before_sx.get(key), Mapping) else {}
        after_map = after_sx.get(key) if isinstance(after_sx.get(key), Mapping) else {}
        live_map = live_sx.get(key)
        if not isinstance(live_map, dict):
            live_map = live_sx[key] = {}
        for name, value in after_map.items():
            delta = max(0, int(value or 0) - int(before_map.get(name, 0) or 0))
            if delta:
                live_map[name] = int(live_map.get(name, 0) or 0) + delta


def _settle_fashan_river(doc: Any, st: dict, act: dict, now: float,
                         rng: random.Random, battle_runner=None
                         ) -> tuple[bool, str, dict[str, int], list[str]]:
    """Settle one original solo Fashan time-river stage via host-built fighters.

    Callback: battle_runner(snapshot_doc, river_state, rng) -> mapping with winner
    (0/1/None), a_hp/a_hp_max, primary_name, enemy_names, enemy_multiplier,
    log, teaching_seen and optional suppression.
    """
    from .player import PlayerDoc
    from . import river as river_mod, river_team
    from .combat import time_river as river_combat

    if battle_runner is None:
        return False, "法身时间长河本次尚未完成战斗结算，行动状态已保留，请稍后查看。", {}, []
    snapshot = act.get("actor_snapshot")
    baseline_snapshot = act.get("actor_baseline") or snapshot
    if not isinstance(snapshot, Mapping) or not isinstance(baseline_snapshot, Mapping):
        return False, "法身时间长河缺少开场战斗快照，行动保留待修复。", {}, []
    actor = PlayerDoc(**copy.deepcopy(dict(snapshot)))
    before = PlayerDoc(**copy.deepcopy(dict(baseline_snapshot)))
    river_state = act.get("river_state")
    river_state = river_state if isinstance(river_state, dict) else {
        "status": "exploring", "members": [str(doc.uid)], "leader": str(doc.uid),
        "stage": str(act.get("stage") or "initial"), "enemy_names": [],
        "cumulative_reward": 0,
    }
    act["river_state"] = river_state
    stage_before = str(river_state.get("stage") or act.get("stage") or "initial")
    result = battle_runner(actor, river_state, rng)
    if not isinstance(result, Mapping) or result.get("winner") not in (0, 1, None):
        return False, "法身时间长河帝战未能判定胜负，行动保留以避免丢失进度。", {}, []
    try:
        winner = int(result["winner"]) if result.get("winner") is not None else None
        hp_after = max(0, int(result.get("a_hp", 0) or 0))
        hp_max = max(1, int(result.get("a_hp_max", 1) or 1))
    except (TypeError, ValueError, OverflowError):
        return False, "法身时间长河战斗结果异常，行动保留。", {}, []

    river_state["stage"] = stage_before
    primary_name = str(result.get("primary_name") or river_state.get("primary_name") or "")
    enemy_names = list(result.get("enemy_names") or river_state.get("enemy_names") or ())
    if not primary_name:
        return False, "法身时间长河战斗结果缺少敌手名号，行动保留。", {}, []
    event = river_team.complete_stage(
        river_state, winner, primary_name, enemy_names, rng, now)
    stage_reward = max(0, int(event.get("reward_delta", 0) or 0))
    # complete_stage already advances the action's cumulative reward receipt.
    era = add_era(doc, stage_reward)
    river_state["awarded_era"] = (
        max(0, int(river_state.get("awarded_era", 0) or 0)) + era)
    body_max = max(1, int(st.get("hp_max", 0) or 1))
    st["hp"] = min(body_max, int(body_max * min(1.0, hp_after / hp_max)))
    notes = [str(line) for line in (result.get("log") or [])][-16:]
    lines = [f"【法身时间长河·{stage_before}阶段】{primary_name}"
             f"（战力倍率 ×{float(result.get('enemy_multiplier', 1.0) or 1.0):.2f}）",
             f"战果：{'胜' if winner == 0 else '败'}｜法身气血 {_format_game_number(st['hp'])}/{_format_game_number(body_max)}",
             *notes]
    if result.get("suppression"):
        lines.append(str(result["suppression"]))
    lines.append(
        f"纪元积累 +{era}（本次法身长河累计实际到账 "
        f"+{int(river_state['awarded_era'])}）。")

    if winner == 0:
        # The original grants only the stage-specific era reward here; it does not
        # grant the local placeholder's additional per-realm cultivation reward.
        for teaching_name in result.get("teaching_seen", ()):
            gained, mastered = river_combat.teaching_progress(
                actor, str(teaching_name), river_combat.TIME_RIVER_TEACHING_GAIN)
            if gained:
                lines.append(f"【荒天帝真意】{teaching_name}进度 +{gained}。")
            if mastered:
                lines.append(f"【真意圆满】已领悟「{teaching_name}」。")
        if event.get("kind") == "next_stage":
            river_state["stage_started"] = float(now)
            # Keep the one-person action alive until each original 15-minute segment resolves.
            act["river_state"] = river_state
            act["stage"] = river_state["stage"]
            act["start"] = float(now)
            act["end"] = float(now) + RIVER_MINUTES * 60
            st["state"] = "行动中"
            _merge_fashan_shengxu_progress(doc, before, actor)
            act["actor_snapshot"] = actor.model_dump()
            act["actor_baseline"] = actor.model_dump()
            act["settlement_id"] = f"fashan-river:{getattr(doc, 'uid', '')}:{secrets.token_hex(8)}"
            lines.append(str(event.get("message") or "后续帝战已排期。"))
            return True, "\n".join(lines), {}, []
    elif winner == 1:
        loss = int(before.exp * 0.10)
        actor.exp = max(0, int(actor.exp) - loss)
        lines.append(
            f"败退岁月沉淀 +{stage_reward}（本次实际到账 +{era}）。")
        lines.append(f"法身败退，修为 -{_format_game_number(loss)}；不触发真身待援、炼化或过去身抹除。")
    else:
        lines.append("双方战势未分，按僵持规则结算岁月沉淀；本次不扣修为。")

    st["state"] = "空闲"
    st["action"] = None
    _merge_fashan_shengxu_progress(doc, before, actor)
    lines.append("法身长河行动已结束；战败只结算法身气血，不触发真身待援、炼化或过去身抹除。")
    return True, "\n".join(lines), {}, []


def _settle_fashan_jiehai(doc: Any, st: dict, act: dict, now: float,
                          rng: random.Random, *, battle_runner=None, tier_rates=None
                          ) -> tuple[bool, str, dict[str, int], list[str]]:
    """Resolve one original Fashan Jiehai round using the saved static location row.

    Callback: battle_runner(snapshot_doc, place_row, rng) -> winner/a_hp/a_hp_max/log.
    """
    place = act.get("place_definition")
    snapshot = act.get("actor_snapshot")
    if not isinstance(place, Mapping) or not isinstance(snapshot, Mapping):
        return False, "界海探索状态不完整，行动状态已保留，请稍后查看。", {}, []
    if battle_runner is None:
        return False, "法身界海本次尚未完成战斗结算，行动状态已保留，请稍后查看。", {}, []
    from .player import PlayerDoc
    from . import memory, suiyun
    actor = PlayerDoc(**copy.deepcopy(dict(snapshot)))
    before = PlayerDoc(**copy.deepcopy(dict(snapshot)))
    result = battle_runner(actor, dict(place), rng)
    if not isinstance(result, Mapping) or result.get("winner") not in (0, 1, None):
        return False, "法身界海战斗未能判定胜负，行动保留。", {}, []
    winner = int(result["winner"]) if result.get("winner") is not None else None
    if winner is None and not bool(result.get("timed_out")):
        return False, "法身界海战斗尚未完成判定，行动保留。", {}, []
    body_max = max(1, int(st.get("hp_max", 0) or 1))
    actor_hp_max = max(1, int(result.get("a_hp_max", 1) or 1))
    actor_hp = max(0, int(result.get("a_hp", 0) or 0))
    st["hp"] = min(body_max, int(body_max * min(1.0, actor_hp / actor_hp_max)))
    outcome = "胜利" if winner == 0 else "失败" if winner == 1 else "未决，保留气血"
    lines = [f"--- 法身界海【{str(place.get('name') or act.get('place'))}】结算 ---",
             f"法身战斗{outcome}｜血量 {_format_game_number(st['hp'])}/{_format_game_number(body_max)}"]
    lines.extend(str(line) for line in (result.get("log") or [])[-12:])
    items: dict[str, int] = {}
    if winner == 0:
        from . import secret as secret_mod
        rates_map = tier_rates if isinstance(tier_rates, Mapping) else {}
        rates = tuple(float(rates_map.get(key, default) or 0.0)
                      for key, default in (("one", 0.99), ("two", 0.5), ("three", 0.25)))
        loot = secret_mod.original_drop(place, rng, rates)
        reward = secret_mod.original_win_rewards(
            int(actor.realm_index) + 1, int(actor.physique_index) + 1, rng, loot)
        actor.exp += int(reward["exp"])
        actor.ext["xueqi"] = int(actor.ext.get("xueqi", 0) or 0) + int(reward["xueqi"])
        name = str(loot.get("name") or "").strip() if isinstance(loot, Mapping) else ""
        if name:
            multiplier = max(1, int(memory.effects(actor).get("item_mult", 1) or 1))
            multiplier *= max(1, int(suiyun.loot_mult(actor)))
            items[name] = multiplier * max(1, int(loot.get("quantity", 1) or 1))
        lines.append(f"修为 +{_format_game_number(reward['exp'])}｜血气 +{_format_game_number(reward['xueqi'])}" +
                     (f"｜获得【{name}】×{items[name]}（{loot.get('tier', 'none')}档）" if name
                      else "｜本次未获得额外道具"))
    elif winner == 1:
        # Original ordinary exploration losses set the actor health to zero; the real body is unaffected.
        st["hp"] = 0
        lines.append("法身被界海生灵击败，真身不受伤害；本次未获得战利品。")
    else:
        lines.append("法身与界海生灵战至行动上限，未分胜负；本次未获得战利品，当前气血已保留。")
    _merge_fashan_shengxu_progress(doc, before, actor)
    st["state"] = "空闲"
    st["action"] = None
    return True, "\n".join(lines), items, []


def _settle_special(doc: Any, st: dict, act: dict, now: float, rng: random.Random,
                    *, battle_runner=None, river_battle_runner=None,
                    jiehai_battle_runner=None, tier_rates=None, item_lookup=None,
                    innate_mult: int = 1
                    ) -> tuple[bool, str, dict[str, int], list[str]]:
    """Settle Fashan-specific routes; Shengxu requires the shared real battle engine."""
    kind = act["kind"]
    lines = [f"--- 法身{kind}结算 ---"]
    if kind == "上苍之上":
        # 原版 startFashanShangcang：逐轮胜率判定 → 四档池掉落 → 胜场/纪元进度写 ext["shangcang"]；
        # 法身败退只扣法身，真身不受伤害。
        from . import shangcang as sc_mod
        row = act.get("row") if isinstance(act.get("row"), Mapping) else {"name": act.get("place")}
        count = max(1, int(act.get("count") or 1))
        gains: dict[str, int] = {}
        sc_state = sc_mod.state_of(doc)
        wins = 0
        for i in range(count):
            if rng.random() > sc_mod.win_rate(doc):
                st["hp"] = 0
                lines.append(f"第 {i + 1} 轮：败。法身被上苍生灵击退，法身力竭（真身无伤）。")
                break
            wins += 1
            # 原版 ShangcangTask：getInnateDungeonRewardMultiplier 参与上苍战利倍率
            got = sc_mod.roll_rewards(row, rng, max(1, int(innate_mult or 1)))
            for name, qty in got.items():
                gains[name] = gains.get(name, 0) + qty
            sc_state["wins"] = int(sc_state.get("wins") or 0) + 1
            sc_state["progress"] = int(sc_state.get("progress") or 0) + 1
            era_note = ""
            if sc_state["progress"] >= sc_mod.ERA_PER_WINS:
                sc_state["progress"] -= sc_mod.ERA_PER_WINS
                gained = add_era(doc, sc_mod.ERA_REWARD)
                era_note = f"｜纪元积累 +{gained}"
            lines.append(f"第 {i + 1} 轮：胜。战利："
                         + ("、".join(f"{n}×{q}" for n, q in got.items()) or "无") + era_note)
        if wins:
            receipt = f"{act.get('place')}:{int(now)}:法身{wins}"
            receipts = [str(r) for r in (sc_state.get("receipts") or [])]
            if receipt not in receipts:
                receipts.append(receipt)
            sc_state["receipts"] = receipts[-sc_mod.RECEIPT_CAP:]
            lines.append(f"本次 {wins}/{count} 胜｜累计胜场 {sc_state['wins']}｜"
                         f"纪元进度 {sc_state['progress']}/{sc_mod.ERA_PER_WINS}")
        st["state"] = "空闲"
        st["action"] = None
        lines[0] = f"--- 法身上苍之上结算（{act.get('place')}）---"
        return True, "\n".join(lines), gains, []
    if kind == "圣墟":
        if battle_runner is None:
            return False, "法身圣墟本次尚未完成战斗结算，行动状态已保留，请稍后查看。", {}, []
        snapshot = act.get("actor_snapshot")
        if not isinstance(snapshot, Mapping):
            return False, "法身圣墟缺少开场战斗快照，行动保留待修复。", {}, []
        from .player import PlayerDoc
        from . import memory
        actor = PlayerDoc(**copy.deepcopy(dict(snapshot)))
        actor_before = PlayerDoc(**copy.deepcopy(dict(snapshot)))
        actor_st = state_of(actor)
        actor_st["action"] = None
        sx_state = shengxu_mod.state_of(actor)
        sx_state["action"] = {
            "settlement_id": str(act.get("settlement_id") or ""),
            "dungeon": str(act.get("dungeon") or ""),
            "count": max(1, int(act.get("count", 1) or 1)),
            "start": float(act.get("start", now) or now),
            "end": float(act.get("end", now) or now),
            "minutes": max(0, int(act.get("minutes_each", 0) or 0)
                            * int(act.get("count", 1) or 1)),
        }
        ok, message, items, learned = shengxu_mod.settle(
            actor, sx_state, float(now), rng, battle_runner=battle_runner,
            tier_rates=tier_rates, item_lookup=item_lookup)
        if not ok:
            return False, message or "法身圣墟尚未到期，行动保留。", {}, []
        actor_sx_before = actor_before.ext.get("shengxu")
        actor_sx_before = actor_sx_before if isinstance(actor_sx_before, Mapping) else {}
        actor_sx_after = actor.ext.get("shengxu")
        actor_sx_after = actor_sx_after if isinstance(actor_sx_after, Mapping) else {}
        won_rounds = max(0, int(actor_sx_after.get("runs", 0) or 0)
                         - int(actor_sx_before.get("runs", 0) or 0))
        completed_rounds = won_rounds + (1 if "【探索失败】" in message else 0)
        if completed_rounds:
            memory.add_sim(doc, completed_rounds * memory.SIM_PER_RUN)
        actor_sx = actor.ext.get("shengxu") if isinstance(actor.ext.get("shengxu"), Mapping) else {}
        actor_max_hp = max(0, int(actor_sx.get("actor_hp_max", 0) or 0))
        actor_hp = max(0, int(actor_sx.get("actor_hp", 0) or 0))
        if actor_max_hp:
            ratio = min(1.0, max(0.0, actor_hp / actor_max_hp))
            st["hp"] = int(max(0, int(st.get("hp_max", 0) or 0)) * ratio)
        _merge_fashan_shengxu_progress(doc, actor_before, actor)
        st["state"] = "空闲"
        st["action"] = None
        header = (f"--- 法身圣墟结算（{act.get('dungeon')} ×{act.get('count')}）---\n"
                  "探索副本使用独立法身快照战斗；结算进度合并回真身。")
        return True, header + "\n" + message, dict(items or {}), list(learned or [])

    if kind == "时间长河":
        return _settle_fashan_river(doc, st, act, now, rng, river_battle_runner)
    elif kind == "界海":
        return _settle_fashan_jiehai(doc, st, act, now, rng,
                                     battle_runner=jiehai_battle_runner,
                                     tier_rates=tier_rates)
    st["state"] = "空闲"
    st["action"] = None
    return True, "\n".join(lines), {}, []


def settle_detailed(doc: Any, now: float, rng: random.Random, *, battle_runner=None,
                    river_battle_runner=None, jiehai_battle_runner=None,
                    tier_rates=None, item_lookup=None, innate_mult: int = 1
                    ) -> tuple[bool, str, dict[str, int], list[str]]:
    """结算法身行动。

    Host callbacks are needed for the shared combat/loadout layer:
    * battle_runner(doc, dungeon, rng, round_no) for Shengxu;
    * river_battle_runner(doc, river_state, rng) for the original solo river stages;
    * jiehai_battle_runner(doc, place_row, rng) for Jiehai.
    Returned item counts are committed by the main entrypoint in the same DB
    transaction as player/action state.
    """
    st = state_of(doc)
    act = st.get("action")
    if not st["owned"] or st["state"] != "行动中" or not act:
        return False, "法身当前没有待结算的行动。", {}, []
    left = remaining(st, now)
    if left > 0:
        return False, f"尚需 {int(left // 60)} 分 {int(left % 60)} 秒，未到结算时辰。", {}, []
    if act.get("kind") in ("时间长河", "界海", "圣墟", "上苍之上"):
        return _settle_special(doc, st, act, now, rng, battle_runner=battle_runner,
                               river_battle_runner=river_battle_runner,
                               jiehai_battle_runner=jiehai_battle_runner,
                               tier_rates=tier_rates, item_lookup=item_lookup,
                               innate_mult=innate_mult)
    factor = 1.0 + float(plane.LEVELS.get(act["plane"], 0)) * 0.5
    realm = authority_of(doc) + 1
    rounds = int(act["rounds"])
    exp = int((2000 + 100 * realm * realm * factor / 50) * rounds)
    xueqi = int((2000 + 100 * realm * realm * factor / 10) * rounds)
    stones = int(2000 * factor * rounds)
    hp_cost = int(int(st["hp_max"]) * HP_COST_PER_ROUND * rounds)
    died = hp_cost >= int(st["hp"])
    if died:
        exp, xueqi, stones = exp // 2, xueqi // 2, stones // 2
        st["hp"] = 0
    else:
        st["hp"] = int(st["hp"]) - hp_cost
    doc.exp += exp
    doc.ext["xueqi"] = int(doc.ext.get("xueqi", 0) or 0) + xueqi
    doc.stones += stones
    st["state"] = "空闲"
    st["action"] = None
    lines = [f"--- 法身{act['kind']}收获（{act['plane']} ×{act['count']}）---",
             f"修为 +{_format_game_number(exp)}｜血气 +{_format_game_number(xueqi)}｜灵石 +{_format_game_number(stones)}",
             f"法身血量 {_format_game_number(int(st['hp']))}/{_format_game_number(int(st['hp_max']))}（-{_format_game_number(hp_cost)}）"]
    if died:
        lines.append("法身力竭溃散，收益减半（#法身疗伤 恢复）。")
    return True, "\n".join(lines), {}, []


def settle(doc: Any, now: float, rng: random.Random, *,
           innate_mult: int = 1) -> tuple[bool, str]:
    """向后兼容旧的双返回值调用；新圣墟入口应使用 settle_detailed。"""
    ok, message, _items, _learned = settle_detailed(doc, now, rng,
                                                    innate_mult=innate_mult)
    return ok, message


def _guard_state(doc: Any) -> dict:
    """Normalize per-body/per-Fashan guard state and migrate the old single slot."""
    raw = doc.ext.get("guard")
    state = dict(raw) if isinstance(raw, Mapping) else {}
    actors = state.get("actors")
    if not isinstance(actors, Mapping):
        actors = {}
        if state and not state.get("ended"):
            actor = str(state.get("actor") or "self")
            if actor == "self":
                actor = "body"
            actors[actor] = {
                "start": float(state.get("start", 0) or 0),
                "ended": False,
                "total": int(state.get("total", 0) or 0),
            }
            # Earlier plugin versions accepted a guard command without checking
            # location. Preserve that already-confirmed commitment by repairing
            # the location implied by the saved actor, matching its success reply.
            if actor == "fashan":
                fashan_state = doc.ext.get("fashan")
                if isinstance(fashan_state, dict) and fashan_state.get("owned"):
                    fashan_state["plane"] = ETERNAL_GUARD_PLANE
            else:
                plane_state = plane.state_of(doc)
                plane_state["current"] = ETERNAL_GUARD_PLANE
    state["actors"] = dict(actors)
    doc.ext["guard"] = state
    return state


def guard_tick(doc: Any, now: float) -> int:
    """Retained compatibility hook; source grants only on a defended calamity."""
    return 0


def start_guard(doc: Any, now: float, actor: str = "fashan") -> tuple[bool, str]:
    """Start one independent source-compatible body or Fashan guard action."""
    actor = "fashan" if actor == "fashan" else "body"
    g = _guard_state(doc)
    actor_state = g["actors"].get(actor)
    if isinstance(actor_state, Mapping) and not actor_state.get("ended"):
        return False, "此身已在镇守中（#永恒镇守状态 查看）。"
    from .extra_cultivation import realm_authority_level
    if realm_authority_level(doc) < 21:
        return False, f"镇守需仙帝路线权柄 ≥21，当前 {realm_authority_level(doc)}。"
    if actor == "fashan":
        st = state_of(doc)
        if not st["owned"]:
            return False, "尚未凝聚法身。"
        if st["state"] == "行动中":
            return False, "法身正在行动中，先结算再镇守。"
        if float(st.get("recover_until", 0) or 0) > float(now):
            return False, "法身正在恢复，请待恢复后镇守。"
        if str(st.get("plane") or "") != ETERNAL_GUARD_PLANE:
            return False, (f"请先发送 #法身穿梭 {ETERNAL_GUARD_PLANE}，"
                           "让法身抵达镇守位面后再开始镇守。")
    else:
        if doc.state != "空闲":
            return False, f"真身正在「{doc.state}」中，请先结束当前行动再开始镇守。"
        if plane.current(plane.state_of(doc)) != ETERNAL_GUARD_PLANE:
            return False, f"请先发送 #穿梭 {ETERNAL_GUARD_PLANE}，让真身抵达镇守位面后再开始镇守。"
    g["actors"][actor] = {"start": float(now), "ended": False, "total": 0}
    if actor == "fashan":
        st["state"] = "行动中"
    else:
        doc.state = "镇守永恒未知之地"
        doc.state_start = float(now)
    label = "法身" if actor == "fashan" else "真身"
    return True, (f"【永恒镇守】{label}已接管防线；每次成功抵御维度灾厄获得"
                  f"{GUARD_ERA_PER_HOUR} 点纪元积累（受当前上限约束，同一玩家每轮一次）。")


def is_guarding(doc: Any, actor: str | None = None) -> bool:
    """Whether an eligible body/Fashan is actively guarding its source location."""
    state = _guard_state(doc)
    actors = (actor,) if actor else ("body", "fashan")
    for current_actor in actors:
        record = state["actors"].get(current_actor)
        if not isinstance(record, Mapping) or record.get("ended"):
            continue
        if current_actor == "fashan":
            fashan_state = doc.ext.get("fashan")
            if (isinstance(fashan_state, Mapping) and fashan_state.get("owned")
                    and str(fashan_state.get("plane") or "") == ETERNAL_GUARD_PLANE):
                return True
        elif plane.current(plane.state_of(doc)) == ETERNAL_GUARD_PLANE:
            return True
    return False


def stop_guard(doc: Any, now: float, actor: str = "body") -> tuple[bool, str]:
    actor = "fashan" if actor == "fashan" else "body"
    state = _guard_state(doc)
    record = state["actors"].get(actor)
    if not isinstance(record, dict) or record.get("ended"):
        label = "法身" if actor == "fashan" else "真身"
        return False, f"当前{label}没有进行中的镇守。"
    record["ended"] = True
    if actor == "fashan":
        fashan_state = state_of(doc)
        if fashan_state.get("state") == "行动中":
            fashan_state["state"] = "空闲"
    elif doc.state == "镇守永恒未知之地":
        doc.state = "空闲"
        doc.state_start = 0.0
    label = "法身" if actor == "fashan" else "真身"
    return True, f"【结束镇守】{label}已退出永恒镇守，位置保持不变，巡查不会自动重新接管。"


def guard_text(doc: Any, now: float) -> str:
    state = _guard_state(doc)
    active = ["法身" if actor == "fashan" else "真身"
              for actor, record in state["actors"].items()
              if isinstance(record, Mapping) and not record.get("ended")]
    guarding = "、".join(active) if active else "无"
    return (f"--- 永恒镇守 ---\n当前镇守：{guarding}\n"
            f"纪元积累：{era_of(doc)}（击退维度灾厄时每轮 +{GUARD_ERA_PER_HOUR}，受当前上限约束）\n"
            "镇守仅在成功击退维度灾厄时发放奖励，厄土大恐怖轮次不发奖励。")
