"""W8-F9 位面大事件 / 异域叩击帝关（纯函数层，无 IO）。

原版依据：
- `apps/tasks/RealmEvents.js` 1912 行：**无 rule 的服务类**，由 `EraChangeTask` 推进纪元时
  以 0.35 概率触发；`getDefaultEventConfig()` 冷却 2000 世界年、持续 24h、最多 3 个活跃、
  历史 100 条；`getAvailableEvents(eraIndex)` 五时代加权类型池。
- `apps/SecretPlace/SecretPlace.js:415` `参与位面大事件|夺宝|探查遗迹`：必须抵达事件精确
  坐标，每人每事件一次，奖励 `max(10000, (level_id + Physique_id + mijinglevel_id*2 + 2)*5000)`
  修为 + 等额血气。
- `apps/tasks/EraChangeTask.js:132` `#(位面)?大事件(记录)?`：当前事件 / 最近记录 / 统计。
- `apps/tasks/ForeignImperialPass.js` 626 行 **4 rule + 5 分钟 cron**、
  `model/foreignImperialPass.js` 199 行：触发 0.25、击杀目标 100、每波 3000 诸天年、
  每 1000 年告急、休整 5000 年、3 波后帝血决战、城破把九天十地/遮天位面标为毁灭。
- `apps/tasks/TravelTask.js` 1238 行：`rule: []`，是**位面穿梭的延时结算 cron**
  (`xiuxian:travel_task:*`)，不是「游历任务」玩法；本移植「#穿梭」「#抵达」已覆盖，不重复实现。

本移植：
- 世界年直接用 `era_state["years_total"]`（本移植只有一条时间线，原版 epoch/era 推导作废）。
- 原版 `RealmEvents` 整档 JSON + redis 锁 → `calamity_state["realm_event"]` 单例；帝关整档
  JSON → `calamity_state["imperial_pass"]`。db 恒 v17。
- 自然事件由时代推进任务触发并播报；副本探索可独立随机触发，管理员可手动强制触发。
- 玩家指令只读取当前事件、结算过期竞赛或推进帝关状态，不负责惰性创建事件。
- 圣地大战与秦门兵字秘均接入本事件档；万化天魔传承使用专属入口。
  先天至宝择主之争挂在 `realm_event.active[*].contest`，参与时绕过通用修为奖励，过期后按试炼与道心结算。
- 原版奖励里的 `mijinglevel_id`（秘境阶）改由独立额外境界状态提供，旧档缺字段时按现行境界投影迁移。
- 帝关门槛使用独立秘境/仙古轨等级 (`mijinglevel_id>=13 || xiangulevel_id>=12`)
  （本移植「九天十地」位面门槛）。原版一次打 12~32 名天骄 → 折算 1 场聚合 `battle.spar`。
- 「帝血」道具在 data 里存在但**全库无产出点** → 第三波进入帝血决战时给威名第一的
  参战者发 1 枚，形成闭环；原版囚禁 999999 分钟 / 云崽广播群推送未搬。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import time
import random
from copy import deepcopy
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from . import plane
from . import xtzb_birth
from .xtzb import CONTESTABLE

# ---------------------------------------------------------------- 位面大事件常量

ERA_TRIGGER_CHANCE = 0.35          # 原版 DEFAULT_ERA_TRIGGER_CHANCE
DUNGEON_TRIGGER_CHANCE = 0.002     # 原版 DEFAULT_DUNGEON_TRIGGER_CHANCE
EVENT_COOLDOWN_YEARS = 2000        # 原版 getDefaultEventConfig().eventCooldown
EVENT_DURATION = 24 * 3600         # 原版 DEFAULT_EVENT_DURATION_MS
MAX_ACTIVE_EVENTS = 3              # 原版 DEFAULT_MAX_ACTIVE_EVENTS
HISTORY_LIMIT = 100                # 原版 eventHistory.slice(-100)
REWARD_PER_POINT = 5000
REWARD_MIN = 10000
WENXIAN_EVENT_AUTHORITY_GATE = 5  # 原版 getRealmAuthorityLevel(player) >= 5

EVENT_KEY = "realm_event"
PASS_KEY = "imperial_pass"

# 通用参与事件与需专属入口的位面事件；特殊事件不走通用参与奖励。
TIANMO_LEGACY_TYPE = "tianmoHuashengLegacy"
BINGZI_LEGACY_TYPE = "bingziLegacy"
EVENT_NAMES: dict[str, str] = {
    "treasureAppear": "先天灵宝出世",
    "merchantVisit": "云游商人降临",
    "sectWar": "圣地大战",
    "prodigyRise": "天骄崛起",
    "forbiddenZone": "禁区异动",
    "worldChange": "天地异变",
    "mysteriousRuins": "神秘遗迹",
    "coordinateClue": "位面坐标石壁",
    "wenxianClue": "问仙古碑",
    BINGZI_LEGACY_TYPE: "秦门兵字秘传承",
    # Keep the original event type label in notices/history.  The granted
    # technique itself is shown in the event body as 天魔化生功.
    TIANMO_LEGACY_TYPE: "万化天魔传承",
    "emperorLegacy": "古帝传承现世",
}

# 原版 getAvailableEvents(eraIndex) 五时代权重。
ERA_WEIGHTS: tuple[dict[str, int], ...] = (
    {"treasureAppear": 3, "merchantVisit": 2, "prodigyRise": 2,
     "worldChange": 3, "tianmoHuashengLegacy": 1,
     "coordinateClue": 2, "wenxianClue": 1},                                    # 神话时代
    {"sectWar": 3, "forbiddenZone": 2, "prodigyRise": 2, "treasureAppear": 2,
     "tianmoHuashengLegacy": 1, "coordinateClue": 2, "wenxianClue": 1},          # 太古时代
    {BINGZI_LEGACY_TYPE: 3, "prodigyRise": 2, "sectWar": 2, "merchantVisit": 2,
     "tianmoHuashengLegacy": 1, "coordinateClue": 2, "wenxianClue": 1},         # 天命时代
    {"mysteriousRuins": 3, "sectWar": 2, "forbiddenZone": 2, "worldChange": 2,
     "tianmoHuashengLegacy": 1, "coordinateClue": 2, "wenxianClue": 1},         # 末法时代
    {"forbiddenZone": 3, "worldChange": 3, "merchantVisit": 2,
     "mysteriousRuins": 2, "tianmoHuashengLegacy": 1,
     "coordinateClue": 2, "wenxianClue": 1},                                    # 绝灵时代
)

OUTCOMES: dict[str, str] = {
    "treasureAppear": "你穿过争夺此宝的修士洪流，截取到一缕先天道韵。",
    "merchantVisit": "你与云游商人交换见闻，从其口中悟得一段异域修行心得。",
    "prodigyRise": "你亲临天骄扬名之地，与各方俊杰论道争锋。",
    "forbiddenZone": "你在禁区边缘记录大道异变，赶在帝威复苏前全身而退。",
    "worldChange": "你抵达天地异变的源点，捕捉到一缕转瞬即逝的大道轨迹。",
    "mysteriousRuins": "你踏入遗迹外围完成初步探查，带回一份残缺的古史记录。",
    "coordinateClue": "你拓下石壁上的残缺星图，辨出一处未曾记录的位面坐标。",
    "wenxianClue": "古碑道纹入心，你隐约窥见问仙之路的一段残章。",
    "sectWar": "你亲赴圣地大战的战场，于攻守之间记下一笔战功。",
}

_PRODIGY_ACHIEVEMENTS = (
    "于万丈深渊中悟得绝世剑意",
    "斩杀一头为祸一方的远古凶兽",
    "在一处上古遗迹中获得逆天机缘",
    "以弱胜强，击败高出自己数个境界的强敌",
    "独自一人探索仙古秘境并全身而退",
    "在一场天骄论道中力压群雄",
    "获得某位陨落大帝的认可与传承",
)
_PRODIGY_AFTERWORDS = (
    "从此名动天下，被各方势力关注",
    "其名号开始在诸天万界流传",
    "诸多大能开始研究此人的来历",
    "被誉为当世最有潜力的天骄之一",
    "成为众多势力争相拉拢的对象",
)
_MIJING_REALM_NAMES = (
    "铭文境", "列阵境", "尊者境", "教主级", "大能级", "准帝",
)
_FORBIDDEN_ZONES = (
    {"name": "不死山", "locationId": "busishan", "desc": "位于北斗南域，传闻其中有石皇沉睡", "danger": "极高"},
    {"name": "神墟", "locationId": "shenxu", "desc": "太古年间的战场，埋葬无数神魔", "danger": "极高"},
    {"name": "仙陵", "locationId": "xianling", "desc": "据传为仙人流放之地", "danger": "极高"},
    {"name": "太初古矿", "locationId": "taichugukuang", "desc": "太古年间开采神源之地，传闻有至尊蛰伏", "danger": "极高"},
    {"name": "葬天岛", "locationId": "shangcang", "desc": "漂浮于九天之上，来历成谜", "danger": "高"},
    {"name": "上苍", "locationId": "shangcang", "desc": "传说中的神秘之地，无人知其具体位置", "danger": "未知"},
    {"name": "轮回海", "locationId": "lunhuihai", "desc": "传说可以让人进入轮回的诡异之地", "danger": "极高"},
)
_FORBIDDEN_PHENOMENA = (
    "传出惊天动地的怒吼声", "冲出一道贯穿星河的魔光", "散发出令人心悸的帝威",
    "有古老的祭祀声回荡", "异象笼罩方圆亿万里", "无数修士莫名失踪",
    "天地灵气骤然紊乱", "大道法则出现短暂扭曲",
)
_ERA_WORLD_CHANGES = (
    (
        {"title": "万灵朝拜", "desc": "诸多神兽灵禽齐聚某地，疑似有祥瑞降世"},
        {"title": "仙根觉醒", "desc": "天地灵根突然大规模开花结果，灵气暴涨"},
        {"title": "神迹频现", "desc": "天神下凡，诸多神迹降临凡尘"},
    ),
    (
        {"title": "万族争锋", "desc": "各大强族纷纷出世，血脉之力觉醒"},
        {"title": "神魔战场", "desc": "沉寂的神魔战场再度开启"},
        {"title": "血脉觉醒", "desc": "诸多隐世种族血脉觉醒，实力暴涨"},
    ),
    (
        {"title": "天命降临", "desc": "天降异象，诸多修士感应天命"},
        {"title": "宗门林立", "desc": "各大宗门招收弟子，竞争激烈"},
        {"title": "天骄辈出", "desc": "当世天才如雨后春笋般涌现"},
    ),
    (
        {"title": "灵气衰退", "desc": "天地灵气急剧减少，修士苦不堪言"},
        {"title": "道统断裂", "desc": "诸多上古传承断绝，后人难以为继"},
        {"title": "武道崛起", "desc": "在灵气匮乏之时，凡人武道开始崛起"},
    ),
    (
        {"title": "天道倾覆", "desc": "天道法则崩乱，大道隐没"},
        {"title": "万物凋零", "desc": "天地万物开始凋零，灵物枯竭"},
        {"title": "希望微光", "desc": "有传言称，绝灵之中仍有希望存在……"},
    ),
)
_MYSTERIOUS_RUINS = (
    {"name": "上古仙宫", "desc": "传闻为真仙所留，宫门紧闭"},
    {"name": "远古战场", "desc": "埋葬着上古神魔，怨气冲天"},
    {"name": "神魔祭坛", "desc": "古老而诡异的祭坛，作用未知"},
    {"name": "仙古学府", "desc": "曾经传授仙法的至高学府遗迹"},
    {"name": "大帝陵寝", "desc": "某位陨落大帝的长眠之地"},
    {"name": "外星遗迹", "desc": "据说是域外文明的遗留之物"},
    {"name": "时空裂隙", "desc": "时而出现时而消失的神秘空间入口"},
    {"name": "天道棋盘", "desc": "疑似上古大能博弈天地之所留"},
)
_TREASURE_EVENT_DATA = {
    "混沌珠": ("内含混沌，可开天辟地", 15),
    "太极图": ("阴阳轮转，道法自然", 15),
    "盘古幡": ("开天斧所化，威力无穷", 15),
    "诛仙四剑": ("诛仙利，戮仙亡，陷仙四处起红光", 15),
    "山河社稷图": ("内含一方小世界", 14),
    "天地玄黄玲珑塔": ("后天第一防御至宝", 14),
    "东皇钟": ("镇压鸿蒙宇宙", 15),
    "混沌钟": ("攻防一体，威震诸天", 14),
    "六道轮回盘": ("可掌轮回之力", 14),
    "炼妖壶": ("可炼化万物", 14),
    "崆峒印": ("人皇至宝", 14),
}

# ---------------------------------------------------------------- 帝关常量

PASS_TRIGGER_CHANCE = 0.25         # IMPERIAL_PASS_TRIGGER_CHANCE
KILL_TARGET = 100                 # IMPERIAL_PASS_KILL_TARGET
WAVE_YEARS = 3000                 # IMPERIAL_PASS_WAVE_YEARS
REMINDER_YEARS = 1000             # IMPERIAL_PASS_REMINDER_INTERVAL_YEARS
REST_YEARS = 5000                 # IMPERIAL_PASS_REST_YEARS
SORTIE_CD = 600                   # SORTIE_COOLDOWN_MS = 10 分钟
SURRENDER_CHANCE = 0.3            # SURRENDER_DEMAND_CHANCE
WAVE_ENEMY_RANGES = {1: (12, 16), 2: (18, 24), 3: (26, 32)}
WAVE_KILLS = {1: 20, 2: 25, 3: 30}   # 折算：一次聚合战斗的斩敌数
WAVE_RATIO = {1: 1.0, 2: 1.25, 3: 1.5}
TARGET_PLANES = ("遮天位面", "九天十地")
PASS_MIJING_GATE = 13
PASS_XIANGU_GATE = 12
PASS_REALM_GATE = 26  # Legacy display constant; checks use the extra tracks.
BLOOD_ITEM = "帝血"
CHAMPION_STONES = 50_000_000      # 帝血决战胜利奖励（折算自原版守城全服收益）


# ---------------------------------------------------------------- 状态

def _default_event(world_year: int = 0) -> dict[str, Any]:
    return {
        "enabled": True,
        "active": [],
        "history": [],
        "pending_broadcasts": [],
        "last_world_year": int(world_year) - EVENT_COOLDOWN_YEARS,
        "last_processed_world_year": int(world_year) - EVENT_COOLDOWN_YEARS,
        "stats": {},
        "spawned_year": int(world_year),
    }


def default_state(world_year: int = 0) -> dict[str, Any]:
    """Public canonical initializer for the shared realm-event record."""
    return _default_event(world_year)


def _default_pass() -> dict[str, Any]:
    return {
        "status": "dormant",       # dormant / active / resting / ended
        "campaign": 0,
        "wave": 0,
        "active": None,
        "prestige": {},
        "prisoners": [],
        "history": [],
        "last_checked_year": None,
        "next_wave_year": None,
        "outcome": None,
        "pending_broadcasts": [],
    }


def event_state(cal: dict, world_year: int) -> tuple[dict, bool]:
    """取（并按需初始化）全服事件档。返回 (档, 是否新建)。"""
    raw = cal.get(EVENT_KEY)
    fresh = (not isinstance(raw, dict)
             or ("spawned_year" not in raw
                 and not isinstance(raw.get("activeEvents"), list)
                 and not isinstance(raw.get("eventHistory"), list)
                 and not isinstance(raw.get("active"), list)
                 and not isinstance(raw.get("history"), list)))
    if fresh:
        raw = _default_event(world_year)
        cal[EVENT_KEY] = raw
    s = raw
    # Migrate legacy RealmEvents snapshots at the read boundary.  JavaScript
    # records use activeEvents/eventHistory, nested coordinate, millisecond
    # timestamps and participantQqs/claimedQqs; preserve source fields while
    # adding the canonical Python aliases used by gameplay handlers.
    if not isinstance(s.get("active"), list) and isinstance(s.get("activeEvents"), list):
        s["active"] = s["activeEvents"]
    if not isinstance(s.get("history"), list) and isinstance(s.get("eventHistory"), list):
        s["history"] = s["eventHistory"]
    s.setdefault("enabled", True)
    s.setdefault("active", [])
    s.setdefault("history", [])
    s.setdefault("pending_broadcasts", [])
    s.setdefault("stats", {})
    s.setdefault("last_world_year", int(world_year) - EVENT_COOLDOWN_YEARS)
    s.setdefault("last_processed_world_year", int(s.get("last_world_year", world_year) or 0))
    s.setdefault("spawned_year", int(world_year))
    for collection_name in ("active", "history"):
        collection = s.get(collection_name)
        if not isinstance(collection, list):
            s[collection_name] = []
            continue
        for row in collection:
            if isinstance(row, dict):
                _normalize_event_record(row)
    return s, fresh


def _normalize_event_record(event: dict[str, Any]) -> dict[str, Any]:
    """Normalize one legacy JavaScript RealmEvents row in place."""
    coordinate = event.get("coordinate")
    if isinstance(coordinate, Mapping):
        if event.get("x") is None:
            event["x"] = coordinate.get("x")
        if event.get("y") is None:
            event["y"] = coordinate.get("y")
    if not event.get("plane") and event.get("sourcePlane"):
        event["plane"] = event.get("sourcePlane")
    for source, target in (("timestamp", "started_at"), ("expiresAt", "expires_at")):
        value = event.get(target)
        if value is None:
            value = event.get(source)
        if value is not None:
            try:
                number = float(value or 0)
                event[target] = number / 1000.0 if number > 100_000_000_000 else number
            except (TypeError, ValueError, OverflowError):
                event[target] = 0.0
    participants: list[str] = []
    for key in ("participants", "participantQqs", "claimedQqs"):
        values = event.get(key)
        if isinstance(values, Mapping):
            values = values.keys()
        if isinstance(values, (list, tuple, set, frozenset)):
            for uid in values:
                uid = str(uid)
                if uid and uid not in participants:
                    participants.append(uid)
    if participants:
        event["participants"] = participants
    service_values = event.get("service_uids", event.get("serviceQqs"))
    if isinstance(service_values, Mapping):
        service_values = service_values.keys()
    if isinstance(service_values, (list, tuple, set, frozenset)):
        event["service_uids"] = list(dict.fromkeys(str(uid) for uid in service_values if str(uid)))
    claimed_values = event.get("claimed_uids", event.get("claimedQqs"))
    if isinstance(claimed_values, Mapping):
        claimed_values = claimed_values.keys()
    if isinstance(claimed_values, (list, tuple, set, frozenset)):
        event["claimed_uids"] = list(dict.fromkeys(str(uid) for uid in claimed_values if str(uid)))
    if not event.get("id"):
        event["id"] = (f"legacy:{event.get('type', 'unknown')}:"
                        f"{event.get('started_at', event.get('timestamp', 0))}:"
                        f"{event.get('plane', '')}:{event.get('x', '?')}:{event.get('y', '?')}")
    return event


def _normalize_event_state(ev: dict[str, Any]) -> dict[str, Any]:
    """Normalize a legacy event-state mapping even when bypassing ``event_state``.

    Migration tools and pure callers sometimes pass the original JavaScript
    shape directly.  Keep those callers on the same active/history aliases as
    the database read boundary.
    """
    if not isinstance(ev.get("active"), list) and isinstance(ev.get("activeEvents"), list):
        ev["active"] = ev["activeEvents"]
    if not isinstance(ev.get("history"), list) and isinstance(ev.get("eventHistory"), list):
        ev["history"] = ev["eventHistory"]
    ev.setdefault("active", [])
    ev.setdefault("history", [])
    for key in ("active", "history"):
        rows = ev.get(key)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    _normalize_event_record(row)
    return ev


def pass_state(cal: dict) -> tuple[dict, bool]:
    raw = cal.get(PASS_KEY)
    fresh = not isinstance(raw, dict) or "status" not in raw
    if fresh:
        raw = _default_pass()
        cal[PASS_KEY] = raw
    s = raw
    for k, v in _default_pass().items():
        s.setdefault(k, v if not isinstance(v, (dict, list)) else type(v)())
    return s, fresh


def commit(cal: dict, ev: dict, ps: dict) -> None:
    cal[EVENT_KEY] = ev
    cal[PASS_KEY] = ps


def world_year_of(era_state: Mapping) -> int:
    """本移植只有一条时间线：世界年 = years_total。"""
    try:
        return max(0, int(era_state.get("years_total", 0) or 0))
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- 事件：生成与惰性触发

def weighted_types(era_index: int) -> list[str]:
    weights = ERA_WEIGHTS[max(0, min(len(ERA_WEIGHTS) - 1, int(era_index or 0)))]
    return [t for t, w in weights.items() for _ in range(w)]


def _pick_location(plane_data: Mapping, rng: Any,
                   unavailable_planes: Sequence[str] = ()) -> tuple[str, str, dict] | None:
    """从未毁灭且有坐标的位面中挑选事件地点，避免生成不可抵达的事件。"""
    unavailable = {str(name) for name in unavailable_planes}
    candidates: list[tuple[str, list[dict]]] = []
    # RealmEvents.createRealmEventLocation uses mapped square-map planes by
    # default and explicitly excludes the Shengxu set unless allowShengxu=true.
    for name in plane.PLANES:
        if name not in plane.SQUARE_MAP_PLANES or name in plane.SHENGXU_PLANES:
            continue
        if name in unavailable:
            continue
        locs = plane.locations_of(plane_data, name)
        if locs:
            candidates.append((name, locs))
    if not candidates:
        return None
    pname, locs = candidates[rng.randrange(len(candidates))]
    loc = locs[rng.randrange(len(locs))]
    try:
        coord = plane.random_coord(loc, rng)
    except (KeyError, TypeError, ValueError):
        coord = {"x": 0, "y": 0}
    return pname, str(loc.get("name") or "无名之地"), coord


def _location_named(plane_data: Mapping, plane_name: str,
                    location_id: str, rng: Any) -> tuple[str, str, dict] | None:
    """Return an original-named location and a coordinate inside it."""
    loc = next((row for row in plane.locations_of(plane_data, plane_name)
                if str(row.get("id") or "") == location_id), None)
    if not loc:
        return None
    try:
        coord = plane.random_coord(loc, rng)
    except (KeyError, TypeError, ValueError):
        return None
    return plane_name, str(loc.get("name") or location_id), coord


def _pick_from(rows: Sequence, rng: Any):
    if not rows:
        return None
    return rows[rng.randrange(len(rows))]


def _prodigy_payload(candidates: Sequence, rng: Any) -> dict[str, Any] | None:
    eligible = []
    from . import extra_cultivation

    for candidate in candidates or ():
        if isinstance(candidate, Mapping):
            raw_level = candidate.get("mijinglevel_id", candidate.get("level", 0))
            uid = str(candidate.get("qq") or candidate.get("uid") or "")
            name = str(candidate.get("name") or candidate.get("名号") or uid or "一位散修")
        else:
            raw_level = extra_cultivation.level_of(candidate, "mijing")
            uid = str(getattr(candidate, "uid", ""))
            name = str(getattr(candidate, "name", "") or uid or "一位散修")
        try:
            level = int(raw_level or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if 10 <= level <= 15:
            eligible.append((uid, name, level))
    selected = _pick_from(eligible, rng)
    if not selected:
        return None
    uid, name, level = selected
    return {"player": {"qq": uid, "uid": uid, "name": name},
            "level": level, "levelName": _MIJING_REALM_NAMES[level - 10],
            "achievement": _pick_from(_PRODIGY_ACHIEVEMENTS, rng),
            "achievement2": _pick_from(_PRODIGY_AFTERWORDS, rng)}


def _coordinate_clue_target(plane_data: Mapping, source_plane: str,
                            rng: Any) -> dict[str, Any] | None:
    """Pick an unknown-coordinate route target, never a sealed/Saint-Ruin plane."""
    from .plane import SHENGXU_PLANES, SQUARE_MAP_PLANES

    candidates = [name for name in plane.PLANES
                  if name != source_plane and name in SQUARE_MAP_PLANES
                  and name != plane.DEFAULT_PLANE
                  and name not in SHENGXU_PLANES
                  and name not in {"彼岸世界", "复活地球", "试炼宇宙", "剑与魔法"}]
    target = _pick_from(candidates, rng)
    return {"targetPlane": target} if target else None


def _wenxian_clue_target(plane_data: Mapping, rng: Any,
                         doc: Any | None = None) -> dict[str, Any] | None:
    """Build the follow-up residual-map destination carried by a stele clue."""
    from .plane import SHENGXU_PLANES, SQUARE_MAP_PLANES

    candidates = [plane.DEFAULT_PLANE]
    if doc is not None:
        candidates.extend(name for name in plane.PLANES
                          if name != plane.DEFAULT_PLANE
                          and name in SQUARE_MAP_PLANES
                          and name not in SHENGXU_PLANES
                          and name not in {"彼岸世界", "复活地球", "试炼宇宙", "剑与魔法"}
                          and plane.has_coordinate(doc, name))
    else:
        candidates.extend(name for name in plane.PLANES
                          if name != plane.DEFAULT_PLANE
                          and name in SQUARE_MAP_PLANES
                          and name not in SHENGXU_PLANES
                          and name not in {"彼岸世界", "复活地球", "试炼宇宙", "剑与魔法"})
    target_plane = _pick_from(candidates, rng)
    if not target_plane:
        return None
    spot = _pick_location(plane_data, rng, tuple(name for name in plane.PLANES
                                                 if name != target_plane))
    if not spot:
        return None
    p_name, location, coord = spot
    return {"plane": p_name, "location": location,
            "coordinate": {"x": int(coord["x"]), "y": int(coord["y"])}}


def make_event(kind: str, spot: tuple[str, str, dict], now: float,
               world_year: int, rng: Any,
               merchant_gongfa: Sequence[Mapping[str, Any]] = (), *,
               plane_data: Mapping | None = None, era_index: int = 0,
               prodigy_candidates: Sequence = (),
               discoverer_name: str = "",
               merchant_stock_data: Mapping[str, Any] | None = None,
               tianmo_eligible_count: int = 0,
               player_candidates: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    pname, locname, coord = spot
    plane_data = plane_data or {}
    if kind == BINGZI_LEGACY_TYPE:
        qinling = _location_named(plane_data, "遮天位面", "qinlingqinmen", rng)
        if qinling:
            pname, locname, coord = qinling
    eid = f"{int(now * 1000)}:{kind}:{rng.randrange(1 << 30)}"
    event = {
        "id": eid,
        "type": kind,
        "plane": pname,
        "location": locname,
        "x": int(coord["x"]),
        "y": int(coord["y"]),
        "started_at": float(now),
        "expires_at": float(now) + EVENT_DURATION,
        "world_year": int(world_year),
        "source": "era",
        "participants": [],
    }
    if kind == "sectWar":
        from . import sect_war as sect_war_mod
        attacker_pool = (
            ("太初圣宗", "太古传承，底蕴深厚"), ("天璇圣地", "北斗星域第一势力"),
            ("摇光圣地", "以炼器闻名天下"), ("姬家皇朝", "帝族血脉，威压当世"),
            ("虚空殿", "行踪诡秘，刺杀无双"), ("万初圣地", "太古大教复苏"),
            ("道一圣宫", "道法传承最为悠久"), ("太虚圣地", "以阵法称雄诸天"),
            ("神蚕岭", "神蚕一族蛰伏万古"), ("紫微星主", "紫微帝星守护者"),
        )
        defender_pool = (
            ("瑶池圣地", "西皇传承，女修圣地"), ("姜家", "恒宇大帝后裔"),
            ("秦岭万龙巢", "真龙后裔巢穴"), ("荒古姬家", "虚空大帝血脉"),
            ("太玄门", "拙峰一脉传承"), ("阴阳圣教", "阴阳合一之道"),
            ("大衍圣地", "大衍天机术"), ("九霄圣地", "九天神霄道统"),
            ("五行宫", "五行本源法则"), ("天妖宫", "妖帝传承"),
        )
        attacker = _pick_from(attacker_pool, rng)
        defender = _pick_from(defender_pool, rng)
        frontier = rng.random() < 0.30
        if frontier:
            zones = ("太初古矿外缘", "不死山外缘", "神墟边界", "轮回海旧址")
            reason = f"{_pick_from(zones, rng)}出现吞噬神源的空间裂缝"
            coalition = list(dict.fromkeys((attacker[0], defender[0], "瑶池圣地")))
            war = sect_war_mod.create(
                "frontier", {"name": attacker[0]}, {"name": defender[0]}, coalition, float(now))
            war["cause"] = reason
            war["cause_desc"] = reason
        else:
            reasons = (
                "双方都持有残缺矿图，并宣称神源龙脉是祖上传下的疆界",
                "一批神源矿料在交割时失踪，护送者全部被灭口",
                "源术师发现龙脉改道，两家圣地同时封锁了矿眼",
                "一名天骄在矿区陨落，遗留证据却同时指向交战双方",
            )
            reason = _pick_from(reasons, rng)
            coalition = []
            war = sect_war_mod.create(
                "mine", {"name": attacker[0]}, {"name": defender[0]}, None, float(now))
            war["cause"] = reason
            war["cause_desc"] = reason
        event.update({"interaction": "sectWar", "attacker": {"name": attacker[0], "desc": attacker[1]},
                      "defender": {"name": defender[0], "desc": defender[1]},
                      "reason": reason, "war": war})
        if frontier:
            event["coalitionMembers"] = coalition
    elif kind == "merchantVisit":
        merchants = (
            ("矮胖道人", "圆滚滚的身材，却身手敏捷", "专卖功法秘籍"),
            ("白须仙翁", "白须垂胸，背负一座袖珍仙炉", "专卖游历诸天时炼成的百分比神兵、护具与法宝"),
            ("黑衣神秘人", "浑身笼罩在黑雾之中", "专卖禁忌之物"),
            ("绝美仙子", "倾国倾城，却无人知其来历", "可求红尘仙缘签，问道、历练、寻缘三选一"),
        )
        merchant_name, desc, special = merchants[rng.randrange(len(merchants))]
        event["merchant"] = {"name": merchant_name, "desc": desc, "special": special}
        if merchant_name in {"白须仙翁", "黑衣神秘人", "绝美仙子"}:
            event["interaction"] = "merchant"
        event["service_uids"] = []
        if merchant_name == "白须仙翁":
            stock_data = merchant_stock_data or {}
            try:
                from . import realm_merchant
                event["stock"] = realm_merchant.create_white_beard_stock(
                    weapon_templates=stock_data.get("weapons") or (),
                    armor_templates=stock_data.get("armors") or (),
                    treasure_templates=stock_data.get("treasures") or (),
                    materials=stock_data.get("materials") or (), rng=rng,
                    serial=eid, now=now)
            except (TypeError, ValueError):
                event["stock"] = []
        elif merchant_name == "黑衣神秘人":
            stock_data = merchant_stock_data or {}
            try:
                from . import realm_merchant
                event["stock"] = realm_merchant.create_black_market_stock(
                    pills=stock_data.get("pills") or (),
                    props=stock_data.get("props") or (), rng=rng)
            except (TypeError, ValueError):
                event["stock"] = []
        elif merchant_name == "矮胖道人":
            # The original route has no dedicated interaction for this merchant,
            # but older clients and saved event snapshots still read its preview
            # stock. Keep the compatibility payload without exposing a new buy
            # command or changing the original participation semantics.
            pool = [row for row in merchant_gongfa
                    if isinstance(row, Mapping) and row.get("name")
                    and str(row.get("class") or "") == "功法"
                    and int(row.get("稀有度", 0) or 0) >= 5
                    and int(row.get("出售价", 0) or 0) > 0]
            picked = []
            candidates = list(pool)
            for _ in range(min(3, len(candidates))):
                picked.append(candidates.pop(rng.randrange(len(candidates))))
            event["stock"] = [
                {"id": index, "name": str(row.get("name")),
                 "price": max(100_000, int(row.get("稀有度", 0) or 0) * 100_000),
                 "desc": str(row.get("desc") or
                             f"修炼加成 {row.get('修炼加成', 0)}"),
                 "quantity": 1, "soldTo": ""}
                for index, row in enumerate(picked, 1)
            ]
    elif kind == "prodigyRise":
        event.update(_prodigy_payload(prodigy_candidates, rng) or {
            "player": None, "level": 0, "levelName": "未知",
            "achievement": "在诸天历练中有所突破", "achievement2": "开始崭露头角",
        })
    elif kind == "forbiddenZone":
        zone = _pick_from(_FORBIDDEN_ZONES, rng)
        if plane_data:
            found = _location_named(plane_data, "遮天位面", str(zone["locationId"]), rng)
            if found:
                pname, locname, coord = found
        event.update({"plane": "遮天位面", "location": locname,
                      "x": int(coord["x"]), "y": int(coord["y"]),
                      "zone": dict(zone), "phenomenon": _pick_from(_FORBIDDEN_PHENOMENA, rng)})
    elif kind == "worldChange":
        era_idx = max(0, min(len(_ERA_WORLD_CHANGES) - 1, int(era_index or 0)))
        event.update({"eraIndex": era_idx, "event": dict(_pick_from(_ERA_WORLD_CHANGES[era_idx], rng))})
    elif kind == "mysteriousRuins":
        event["ruins"] = dict(_pick_from(_MYSTERIOUS_RUINS, rng))
    elif kind == "coordinateClue":
        target = _coordinate_clue_target(plane_data, pname, rng)
        discoverer = _pick_from(player_candidates, rng) if player_candidates else None
        event.update({"interaction": "coordinate", "sourcePlane": pname,
                      "targetPlane": str((target or {}).get("targetPlane") or ""),
                      "discovererName": str((discoverer or {}).get("name")
                                             or discoverer_name or "一名无名散修"),
                      "claimed_uids": []})
    elif kind == "wenxianClue":
        discoverer = _pick_from(player_candidates, rng) if player_candidates else None
        target = _wenxian_clue_target(plane_data, rng)
        if target is None:
            target = {"plane": pname, "location": locname,
                      "coordinate": {"x": int(coord["x"]), "y": int(coord["y"])}}
        event.update({"interaction": "wenxian",
                      "discovererName": str((discoverer or {}).get("name")
                                             or discoverer_name or "一名无名散修"),
                      "clueTarget": target, "claimed_uids": []})
    elif kind == TIANMO_LEGACY_TYPE:
        event.update({"interaction": "tianmo", "technique": "天魔化生功",
                      "eligibleCount": max(0, int(tianmo_eligible_count or 0))})
    elif kind == BINGZI_LEGACY_TYPE:
        from .bingzi_legacy import MOUNTAIN_COUNT
        # RealmEvents owns identity, location, expiry and participant IDs. The
        # adapter reads the original five-step progress from this nested payload.
        event.update({
            "interaction": "bingzi",
            "bingzi": {
                "status": "active", "opened_at": float(now),
                "expires_at": float(now) + EVENT_DURATION,
                "target_mountain": rng.randrange(1, MOUNTAIN_COUNT + 1),
                "participants": {}, "rankings": [], "winner": None,
                "rewarded": [], "settled_at": 0,
            },
        })
    return event


def prune(ev: dict, now: float) -> bool:
    """清理过期且无需补结算的事件；待结算活动保留作历史与奖励账本。"""
    _normalize_event_state(ev)
    before = len(ev["active"])
    ev["active"] = [e for e in ev["active"]
                    if isinstance(e, dict)
                    and (float(e.get("expires_at") or 0) > now
                         or _has_pending_event_settlement(e))]
    return len(ev["active"]) != before


def treasure_name_of(event: Mapping) -> str:
    value = event.get("treasureName")
    if not value:
        treasure = event.get("treasure")
        value = treasure.get("name") if isinstance(treasure, Mapping) else treasure
    return str(value or "")


def spawn_text(e: Mapping) -> str:
    e = dict(e)
    _normalize_event_record(e)
    plane_name = str(e.get("plane") or "未知位面")
    site_name = str(e.get("location") or "无名之地")
    coord_x, coord_y = e.get("x", "?"), e.get("y", "?")
    location = f"{plane_name}·{site_name}（坐标 {coord_x},{coord_y}）"
    travel = f"先穿梭至{plane_name}，再发送 #前往 {coord_x},{coord_y}"
    if str(e.get("type")) == "merchantVisit":
        merchant = e.get("merchant") if isinstance(e.get("merchant"), Mapping) else {}
        name = str(merchant.get("name") or "云游商人")
        next_step = {
            "白须仙翁": "抵达后发送 #白须仙翁 查看仙炉藏品。",
            "黑衣神秘人": "抵达后发送 #黑衣神秘人 查看黑市货单。",
            "绝美仙子": "抵达后发送 #绝美仙子 求取红尘仙缘签。",
            "矮胖道人": "抵达后发送 #矮胖道人 查看功法货单。",
        }.get(name, "「有缘者可得其青睐」")
        return ("【神秘来客·云游商人】\n\n"
                f"{location}传来消息：\n"
                f"一位自称{name}的商旅悄然现身！\n"
                f"{merchant.get('desc') or ''}\n"
                "据传其带来诸多奇珍，皆是世间罕见之物！\n"
                f"「{merchant.get('special') or '带来诸天奇珍'}」\n\n"
                "消息灵通者纷纷前往，欲购所需之物...\n"
                "「此人来历成谜，所售之物却皆为真品」\n\n"
                f"赶路方式：{travel}\n{next_step}")
    if str(e.get("type")) == BINGZI_LEGACY_TYPE:
        return ("【九秘传承·秦门兵图显化】\n"
                "中州秦岭传出异象：秦门后山的拙劣兵器刻痕正在吞吐月华。\n"
                "古老线索指向三万年前覆灭的蔡族，而秦门掌教一脉疑为其后人。\n"
                f"显化地点：{location}\n\n"
                "此传承不是战利品。须追查蔡族旧事、跟踪月灵公主、在九座石山中辨出真迹，最终以自身唯一之器承受兵道经文。\n"
                "完整兵字秘只择一名参悟最深者，其余参与者可获得兵字秘残卷。\n"
                f"赶路方式：{travel}\n"
                "抵达后发送 #秦门兵图 查看传承步骤。\n"
                "石壁只显化24小时。")
    if str(e.get("type")) == "sectWar":
        war = e.get("war") if isinstance(e.get("war"), Mapping) else {}
        if war.get("mode") == "frontier":
            coalition = "、".join(str(x) for x in (e.get("coalitionMembers") or []))
            return ("【圣地大战·禁区外缘联军】\n\n"
                    f"{e.get('reason') or '禁区外缘出现空间裂缝'}！\n"
                    f"{coalition or '多方圣地'}已经组成联军，封锁禁区外缘。\n"
                    f"集结地点：{location}\n"
                    "联军目标：稳住裂缝、救出被困修士，并摧毁血祭古坛。\n"
                    "此战只在禁区外缘展开，不会直接讨伐沉睡至尊。\n"
                    f"赶路方式：{travel}\n"
                    "抵达后发送 #圣战详情，并以 #圣战站队 联军 加入。\n"
                    "事件持续24小时，军势、辎重、真相与封印进度共同决定结局。")
        attacker = e.get("attacker") if isinstance(e.get("attacker"), Mapping) else {}
        defender = e.get("defender") if isinstance(e.get("defender"), Mapping) else {}
        return ("【圣地大战·神源龙脉争夺】\n\n"
                f"{attacker.get('name', '攻方圣地')}正式向{defender.get('name', '守方圣地')}宣战！\n"
                f"交战地点：{location}\n"
                f"公开导火索：{e.get('reason') or '双方因神源龙脉归属爆发争端'}。\n"
                f"{attacker.get('name', '攻方圣地')}：{attacker.get('desc', '')}\n"
                f"{defender.get('name', '守方圣地')}：{defender.get('desc', '')}\n\n"
                "两方争夺神源、矿权与帝阵控制权，但矿脉深处似乎另有隐情。\n"
                f"赶路方式：{travel}\n"
                "抵达后发送 #圣战详情，再以 #圣战站队 攻方/守方/中立 选择立场。\n"
                "事件持续24小时；调查真相后，玩家可以推动停战或联军转攻禁区外缘。")
    if str(e.get("type")) == "prodigyRise":
        player = e.get("player") if isinstance(e.get("player"), Mapping) else {}
        return ("【天骄崛起·震动诸天】\n\n一位横空出世的少年天才引发热议！\n\n"
                f"【{player.get('name') or '一位散修'}】\n境界：{e.get('levelName') or '未知'}\n"
                f"现身地点：{location}\n\n"
                f"此人{e.get('achievement') or '于历练中悟得机缘'}\n"
                f"{e.get('achievement2') or '其名号开始在诸天万界流传'}\n\n"
                "消息传遍诸天万界，无数势力为之侧目！\n"
                "「又一个时代的弄潮儿出现了...」\n"
                "「此子日后必成大器！」\n\n"
                f"赶路方式：{travel}\n"
                "抵达精确坐标后发送 #参与位面大事件，见证这位天骄崛起。")
    if str(e.get("type")) == "forbiddenZone":
        zone = e.get("zone") if isinstance(e.get("zone"), Mapping) else {}
        return ("【禁区异动·风云再起】\n\n"
                f"{zone.get('name') or '生命禁区'}发生惊天异变！\n{e.get('phenomenon') or '天地灵气骤然紊乱'}\n"
                f"异动坐标：{location}\n\n"
                f"禁区描述：{zone.get('desc') or ''}\n危险等级：{zone.get('danger') or '未知'}\n\n"
                "各方势力惶恐不安，派遣探子前往查探！\n传闻有至尊即将苏醒？\n"
                "「禁区一动，必有大事发生...」\n"
                "「不知又有多少无辜者将遭殃」\n\n"
                f"赶路方式：{travel}\n诸位修士请谨慎行事！")
    if str(e.get("type")) == "worldChange":
        change = e.get("event") if isinstance(e.get("event"), Mapping) else {}
        return (f"【天地异变·{change.get('title') or '异象降临'}】\n\n"
                f"{change.get('desc') or '天地法则随时代变化显现异象。'}\n"
                f"异变源点：{location}\n\n"
                "这是时代更迭的征兆，亦或是命运的安排...\n"
                "「天道无常，世事难料」\n"
                "「或许...这其中蕴含着某种深意」\n\n"
                f"赶路方式：{travel}\n"
                "抵达精确坐标后发送 #参与位面大事件，亲历这场天地异变。")
    if str(e.get("type")) == "mysteriousRuins":
        ruins = e.get("ruins") if isinstance(e.get("ruins"), Mapping) else {}
        return ("【惊天发现·神秘遗迹】\n\n"
                f"{location}传来惊人消息！\n"
                f"一座名为\"{ruins.get('name') or '上古遗迹'}\"的神秘遗迹被意外发现！\n"
                f"{ruins.get('desc') or ''}\n\n"
                "遗迹散发古老气息，疑似蕴含逆天机缘！\n"
                "各方势力闻讯赶来，场面一度混乱！\n"
                "「这遗迹...来头不小！」\n"
                "「不知其中有何危险与机遇」\n\n"
                f"赶路方式：{travel}\n"
                "消息来源：一位不愿透露姓名的散修")
    if str(e.get("type")) == "coordinateClue":
        return ("【诸天传闻·石壁星图】\n"
                f"惊闻{e.get('discovererName') or '一名无名散修'}在「{location}」发现一面古老石壁！\n"
                f"石壁上刻满残缺星纹，似乎藏着前往「{e.get('targetPlane') or '未知位面'}」的位面坐标。\n"
                f"赶路方式：{travel}\n"
                f"抵达后发送 #探索位面线索 {site_name} 亲自拓印。\n"
                "石壁道纹将在24小时后消散。")
    if str(e.get("type")) == "wenxianClue":
        return ("【诸天传闻·问仙古碑】\n"
                f"惊闻{e.get('discovererName') or '一名无名散修'}在「{location}」发现一座无名古碑！\n"
                "碑上仅余“问仙”二字，深处似乎封存着一份失落的传承线索。\n"
                f"赶路方式：{travel}\n"
                "抵达后发送 #参悟问仙古碑，每位合资格修士均可参悟一次。\n"
                "古碑将在24小时后隐入虚空。")
    if str(e.get("type")) == TIANMO_LEGACY_TYPE:
        return ("【天魔化生功传承·万相魔冢】\n\n"
                f"{location}裂开一道贯穿诸天的魔隙！\n"
                "亿万残破灵根与众生本源在其中沉浮，最终凝作一座万相魔冢。\n\n"
                "唯有极道天魔能够踏入其中，直面由自身魔念凝成的【万灵怨胎】。\n"
                "通过试炼者，可获得禁忌功法【天魔化生功】。\n\n"
                "「炼万灵之根，化诸天之生；众生资质，尽归吾身。」\n"
                f"赶路方式：{travel}\n"
                "魔冢将在24小时后闭合，使用 #进入万相魔冢 接受传承试炼。")
    if str(e.get("type")) == "treasureAppear":
        name = treasure_name_of(e) or "先天至宝"
        profile = xtzb_birth.get_profile(name)
        treasure = e.get("treasure") if isinstance(e.get("treasure"), Mapping) else {}
        lucky = e.get("luckyPlayer") if isinstance(e.get("luckyPlayer"), Mapping) else {}
        entrants = [str(value) for value in (e.get("tianjiaoEntrants") or ()) if str(value)]
        witness_msg = (f"传闻{lucky.get('name')}曾在附近出没..." if lucky.get("name")
                       else "各方势力蠢蠢欲动")
        entrant_line = (f"诸天震动！{'、'.join(entrants)}等天骄亦闻讯赶来，欲与天下英豪一争此宝！"
                        if entrants else "")
        return ("【逆天机缘·先天至宝出世】\n\n"
                f"天地异变！{location}上空突现万丈霞光！\n"
                f"一件{treasure.get('rarity') or '至宝'}——【{name}】横空出世！\n"
                f"{treasure.get('desc') or profile.get('omen') or ''}\n\n"
                "各方势力纷纷感应，大批修士正向此地赶来！\n"
                 f"{witness_msg}\n"
                 f"见证人数：{int(e.get('witnessCount', 0) or 0)} 人\n"
                + (f"{entrant_line}\n" if entrant_line else "")
                + f"天象：{profile.get('omen') or ''}\n"
                + "「这是成道的契机！」\n"
                + "「先天灵宝，有德者居之！」\n\n"
                + f"赶路方式：{travel}\n"
                + "抵达坐标后发送 #观摩灵宝，再发送 #夺宝参加择主之争。\n"
                + "事件持续24小时，需完成三次试炼并立下道心，结束后按公开评分择主。")
    return (f"【位面大事件 · {EVENT_NAMES.get(str(e['type']), '未知事件')}】\n"
            f"异象现于 {e['plane']} › {e['location']}（{e['x']}, {e['y']}）。\n"
            f"赶路方式：{travel}\n"
            f"抵达精确坐标后发送「#参与位面大事件」，可发「#位面大事件」查看全部。")


def maybe_spawn(ev: dict, world_year: int, era_index: int, now: float, rng: Any,
                plane_data: Mapping, *, force: bool = False,
                ignore_cooldown: bool = False,
                trigger_chance: float | None = None,
                preferred: str | None = None,
                preferred_plane: str | None = None,
                exclude_types: Sequence[str] = (),
                unavailable_planes: Sequence[str] = (),
                treasure_names: Sequence[str] | None = None,
                tianjiao_list: Sequence[Mapping[str, Any]] = (),
                merchant_gongfa: Sequence[Mapping[str, Any]] = (),
                prodigy_candidates: Sequence = (),
                tianmo_eligible: bool | None = None,
               discoverer_name: str = "", source: str | None = None,
                discovered_by: Mapping[str, Any] | None = None,
                merchant_stock_data: Mapping[str, Any] | None = None,
                tianmo_eligible_count: int = 0,
                player_candidates: Sequence[Mapping[str, Any]] = ()) -> tuple[str, bool]:
    """惰性触发（原版 triggerRandomEvent 的折算）。返回 (广播文案, 是否变化)。"""
    prune(ev, now)
    if not ev["enabled"]:
        return "", False
    if not force:
        if (not ignore_cooldown
                and int(world_year) - int(ev["last_world_year"]) < EVENT_COOLDOWN_YEARS):
            return "", False
        chance = ERA_TRIGGER_CHANCE if trigger_chance is None else min(1.0, max(0.0, float(trigger_chance)))
        if rng.random() >= chance:
            return "", False
    # The original triggerRandomEvent enforces the active-event cap even when
    # chance/cooldown are bypassed by a forced admin-style trigger.
    if sum(float(e.get("expires_at") or 0) > now for e in ev["active"]) >= MAX_ACTIVE_EVENTS:
        return "", False
    pool = weighted_types(era_index)
    used = {str(e.get("type")) for e in ev["active"]}
    excluded = {str(value) for value in exclude_types}
    if tianmo_eligible is False:
        excluded.add(TIANMO_LEGACY_TYPE)
    if preferred == TIANMO_LEGACY_TYPE and tianmo_eligible is False:
        return "", False
    treasures = list(treasure_names) if treasure_names is not None else sorted(CONTESTABLE)
    if not treasures:
        excluded.add("treasureAppear")
    avail = [t for t in pool if t not in used and t not in excluded]
    if not avail:
        return "", False
    kind = preferred if preferred in avail else avail[rng.randrange(len(avail))]
    if kind == "prodigyRise" and not prodigy_candidates:
        return "", False
    spot = _pick_location(plane_data, rng, unavailable_planes)
    if not spot:
        return "", False
    e = make_event(kind, spot, now, world_year, rng, merchant_gongfa,
                   plane_data=plane_data, era_index=era_index,
                   prodigy_candidates=prodigy_candidates,
                   discoverer_name=discoverer_name,
                   merchant_stock_data=merchant_stock_data,
                   tianmo_eligible_count=tianmo_eligible_count,
                   player_candidates=player_candidates)
    if kind == "prodigyRise" and not (e.get("player") or {}).get("uid"):
        return "", False
    relocatable_types = {
        "treasureAppear", "merchantVisit", "sectWar", "prodigyRise",
        "emperorLegacy", "worldChange", "mysteriousRuins",
    }
    if preferred_plane and kind in relocatable_types:
        preferred_locations = plane.sites_of(plane_data, preferred_plane)
        if preferred_locations:
            location = preferred_locations[rng.randrange(len(preferred_locations))]
            coord = plane.random_coord(location, rng)
            e.update({"plane": preferred_plane,
                      "location": str(location.get("name") or "无名之地"),
                      "x": int(coord["x"]), "y": int(coord["y"])})
    if "interaction" not in e:
        e["interaction"] = ("treasure" if kind == "treasureAppear" else "generic")
    if kind == "treasureAppear":
        name = str(rng.choice(treasures))
        desc, power = _TREASURE_EVENT_DATA.get(name, ("先天气机沉浮不定", 14))
        e["treasureName"] = name
        e["treasure"] = {"name": name, "rarity": "至宝", "desc": desc, "power": power}
        lucky = _pick_from(player_candidates, rng) if player_candidates else None
        e["luckyPlayer"] = (dict(lucky) if isinstance(lucky, Mapping) else
                            {"name": str(discoverer_name)} if discoverer_name else None)
        e["witnessCount"] = rng.randrange(3, 8)
        contest = ensure_treasure_contest(e, tianjiao_list=tianjiao_list, now=now, rng=rng)
        e["tianjiaoEntrants"] = [
            str((row or {}).get("name") or (row or {}).get("名号") or uid)
            for uid, row in (contest.get("participants") or {}).items()
            if str(uid).startswith("tianjiao:") and isinstance(row, Mapping)
        ]
    if tianjiao_list:
        from . import tianjiao as tianjiao_mod
        trace = tianjiao_mod.roll_realm_event_trace(
            tianjiao_list, e, now=now, rng=rng, plane_data=plane_data)
        if trace:
            e["tianjiaoTrace"] = trace
    e["source"] = str(source or ("admin" if force else "era"))
    if isinstance(discovered_by, Mapping):
        e["discovered_by"] = deepcopy(dict(discovered_by))
    ev["active"].append(e)
    ev["history"].append(dict(e))
    if len(ev["history"]) > HISTORY_LIMIT:
        ev["history"] = ev["history"][-HISTORY_LIMIT:]
    ev["last_world_year"] = int(world_year)
    ev["stats"][kind] = int(ev["stats"].get(kind, 0)) + 1
    message = spawn_text(e)
    trace = e.get("tianjiaoTrace")
    if isinstance(trace, Mapping):
        coord = trace.get("coordinate") if isinstance(trace.get("coordinate"), Mapping) else {}
        message += ("\n【天骄踪迹】"
                    f"{trace.get('name') or '一位天骄'}现身于"
                    f"{trace.get('plane') or '未知位面'}·{trace.get('location') or '无名之地'}"
                    f"（坐标 {coord.get('x', '?')},{coord.get('y', '?')}），踪迹 24 小时内有效。")
    interaction = str(e.get("interaction") or (
        "treasure" if kind == "treasureAppear" else "generic"))
    # These event types already carry their complete original-style narrative
    # and travel/participation instructions in ``spawn_text``.  Do not append
    # the generic location block a second time (which used to duplicate the
    # travel line for forbidden zones and ruins).
    if interaction == "generic" and kind not in {
            "prodigyRise", "forbiddenZone", "worldChange", "mysteriousRuins"}:
        discoverer = e.get("discovered_by")
        discovered_by = (f"\n此异象由{discoverer.get('name') or '一位道友'}在"
                         f"{discoverer.get('dungeon') or '历练'}时意外引动。"
                         if isinstance(discoverer, Mapping) else "")
        message += (discovered_by
                    + f"\n事件位置：{e.get('plane')}·{e.get('location')}"
                    f"（坐标 {e.get('x')},{e.get('y')}）"
                    + f"\n赶路方式：先穿梭至{e.get('plane')}，再发送 #前往{e.get('x')},{e.get('y')}"
                    + "\n抵达精确坐标后发送 #参与位面大事件。")
    return message, True


def spawn_treasure_from_tianji(
        ev: dict, *, treasure_names: Sequence[str], claimed_names: Sequence[str],
        tianjiao_held_names: Sequence[str], invoker: Mapping,
        plane_data: Mapping, now: float, world_year: int = 0,
        rng: Any = random, tianjiao_list: Sequence[Mapping[str, Any]] = (),
        merchant_gongfa: Sequence[Mapping[str, Any]] = ()) -> tuple[dict[str, Any] | None, str]:
    """Directly reveal an unclaimed treasure, bypassing era chance/cooldown/cap.

    This is the pure state half of the original triggerTreasureFromTianji hook.
    Persistence and broadcast remain the caller's responsibility.
    """
    if not ev.get("enabled", True):
        return None, "disabled"
    candidates = list(dict.fromkeys(str(name) for name in treasure_names if str(name)))
    claimed = {str(name) for name in claimed_names}
    unclaimed = [name for name in candidates if name not in claimed]
    if not unclaimed:
        return None, "all_claimed"
    held = {str(name) for name in tianjiao_held_names}
    available = [name for name in unclaimed if name not in held]
    if not available:
        return None, "all_held"
    active_names = {
        treasure_name_of(row)
        for row in (ev.get("active") or ())
        if isinstance(row, Mapping)
        and str(row.get("type") or "") == "treasureAppear"
        and (
            float(row.get("expires_at") or 0) > now
            or _has_pending_treasure_settlement(row)
        )
    }
    manifested = [name for name in available if name in active_names]
    unmanifested = [name for name in available if name not in active_names]
    if not unmanifested:
        return None, "all_manifested"
    spot = _pick_location(plane_data, rng)
    if not spot:
        return None, "no_location"
    name = str(_pick_from(unmanifested, rng))
    event = make_event("treasureAppear", spot, now, world_year, rng,
                       merchant_gongfa, plane_data=plane_data)
    desc, power = _TREASURE_EVENT_DATA.get(name, ("先天气机沉浮不定", 14))
    event["treasureName"] = name
    event["treasure"] = {"name": name, "rarity": "至宝",
                         "desc": desc, "power": power}
    event["interaction"] = "treasure"
    event["source"] = "tianji"
    event["luckyPlayer"] = None
    event["witnessCount"] = rng.randrange(3, 8)
    buyer = {"qq": str(invoker.get("qq") or invoker.get("uid") or ""),
             "name": str(invoker.get("name") or invoker.get("qq")
                         or invoker.get("uid") or "一位无名修士"),
             "source": str(invoker.get("source") or "先天灵宝天机")}
    event["awakenedBy"] = buyer
    contest = ensure_treasure_contest(
        event, tianjiao_list=tianjiao_list, now=now, rng=rng)
    event["tianjiaoEntrants"] = [
        str((row or {}).get("name") or (row or {}).get("名号") or uid)
        for uid, row in (contest.get("participants") or {}).items()
        if str(uid).startswith("tianjiao:") and isinstance(row, Mapping)
    ]
    contest["tianjiBuyer"] = {"qq": buyer["qq"], "name": buyer["name"]}
    ev.setdefault("active", []).append(event)
    ev.setdefault("history", []).append(deepcopy(event))
    if len(ev["history"]) > HISTORY_LIMIT:
        ev["history"] = ev["history"][-HISTORY_LIMIT:]
    stats = ev.setdefault("stats", {})
    stats["treasureAppear"] = int(stats.get("treasureAppear", 0) or 0) + 1
    return event, "ok"


def _active_event_by_id(ev: Mapping, event_id: Any, now: float) -> dict[str, Any] | None:
    key = str(event_id or "")
    for row in (ev.get("active") or ()):
        if not isinstance(row, dict):
            continue
        _normalize_event_record(row)
        if str(row.get("id") or "") != key:
            continue
        try:
            if float(row.get("expires_at") or 0) > now:
                return row
        except (TypeError, ValueError, OverflowError):
            continue
    return None


def _has_pending_treasure_settlement(event: Mapping) -> bool:
    """Keep expired treasure names reserved while their original rewards remain pending."""
    contest = event.get("contest") if isinstance(event.get("contest"), Mapping) else {}
    if str(contest.get("status") or "") != "settled":
        return True
    participants = contest.get("participants") if isinstance(contest.get("participants"), Mapping) else {}
    rewarded = {str(uid) for uid in (contest.get("rewardedQqs") or ())}
    return any(str(uid) not in rewarded for uid in participants)


def _has_pending_event_settlement(event: Mapping) -> bool:
    kind = str(event.get("type") or "")
    if kind == "treasureAppear":
        return _has_pending_treasure_settlement(event)
    if kind == "sectWar":
        war = event.get("war") if isinstance(event.get("war"), Mapping) else {}
        # Player payouts are separately held in sect_war_history, so the realm
        # event itself can leave active storage as soon as the battle settles.
        return str(war.get("status") or "") != "settled"
    if kind == BINGZI_LEGACY_TYPE:
        payload = event.get("bingzi") if isinstance(event.get("bingzi"), Mapping) else {}
        if str(payload.get("status") or "") != "settled":
            return True
        participants = payload.get("participants") if isinstance(payload.get("participants"), Mapping) else {}
        rewarded = {str(uid) for uid in (payload.get("rewarded") or ())}
        return len(rewarded) < len(participants)
    return False


def _sync_event_history(ev: dict, event: Mapping) -> None:
    event_id = str(event.get("id") or "")
    for row in ev.get("history") or ():
        if isinstance(row, dict) and str(row.get("id") or "") == event_id:
            row.clear()
            row.update(deepcopy(dict(event)))


def _mark_event_claim(ev: dict, event: dict, uid: Any) -> bool:
    key = str(uid)
    claimed = event.setdefault("claimed_uids", [])
    if key in claimed:
        return False
    claimed.append(key)
    participants = event.setdefault("participants", [])
    if key not in participants:
        participants.append(key)
    _sync_event_history(ev, event)
    return True


def claim_coordinate_clue(ev: dict, event_id: Any, uid: Any, doc: Any,
                          now: float) -> tuple[bool, str, int]:
    """原版 #探索位面线索：到达石壁，记住尚未知晓的目标位面。"""
    event = _active_event_by_id(ev, event_id, now)
    if not event or str(event.get("type") or "") != "coordinateClue":
        return False, "当前没有仍在显化的位面坐标石壁。", 0
    key = str(uid)
    if key in (event.get("claimed_uids") or event.get("participants") or ()):
        return False, "你已经拓印过这面石壁，道纹不再对你显化。", 0
    if not reach(doc, event):
        return False, (f"石壁位于「{event.get('plane')} › {event.get('location')}」"
                       f"（{event.get('x')},{event.get('y')}）；请先抵达该坐标。"), 0
    target = str(event.get("targetPlane") or "")
    if not target:
        return False, "石壁星纹残缺，暂时无法辨出目标位面。", 0
    state = plane.state_of(doc)
    if target in plane.known_of(state):
        return False, f"你早已记住「{target}」的坐标，这面石壁已无新意。", 0
    ok, _text = plane.remember(doc, target)
    if not ok:
        return False, f"无法从这面石壁记住「{target}」的位面坐标。", 0
    _mark_event_claim(ev, event, key)
    return True, (f"【石壁参悟·坐标已记】\n你赶到「{event.get('plane')} › {event.get('location')}」，"
                  f"拂去石壁尘埃，以神识补全残缺星纹。\n一道横渡诸天的星路在识海中成形，"
                  f"你记住了「{target}」的位面坐标。\n发送「#穿梭 {target}」前往新记下的位面。"), 0


def claim_wenxian_clue(ev: dict, event_id: Any, uid: Any, doc,
                       now: float, *, plane_data: Mapping | None = None,
                       rng: Any = random) -> tuple[bool, str, int]:
    """原版 #参悟问仙古碑：门槛、到达、去重后发放带目标坐标的残图。"""
    event = _active_event_by_id(ev, event_id, now)
    if not event or str(event.get("type") or "") != "wenxianClue":
        return False, "当前没有仍在显化的问仙古碑。", 0
    key = str(uid)
    if key in (event.get("claimed_uids") or event.get("participants") or ()):
        return False, "你已经参悟过这座问仙古碑。", 0
    if not reach(doc, event):
        return False, (f"问仙古碑位于「{event.get('plane')} › {event.get('location')}」"
                       f"（{event.get('x')},{event.get('y')}）；请先抵达该坐标。"), 0

    from . import extra_cultivation, wenxian

    authority = extra_cultivation.realm_authority_level(doc)
    if authority < WENXIAN_EVENT_AUTHORITY_GATE:
        return False, (f"秘境或仙古今世法权柄达到 {WENXIAN_EVENT_AUTHORITY_GATE} 重天，"
                       "才能承受问仙古碑的道韵。"), 0
    state = wenxian.system_of(doc)
    if state.get("active"):
        return False, "你已激活问仙令，古碑中已无新的传承。", 0
    if state.get("clue"):
        return False, "你已经持有一份问仙线索，无需重复参悟。", 0
    target = (_wenxian_clue_target(plane_data, rng, doc) if plane_data is not None else
              (event.get("clueTarget") if isinstance(event.get("clueTarget"), Mapping) else None))
    if not target or not target.get("plane") or not target.get("location"):
        return False, "古碑道纹残缺，暂时无法辨明残图指向。", 0
    inner = (doc.ext.get("inner_world") if isinstance(getattr(doc, "ext", None), Mapping)
             else None)
    granted, message, state = wenxian.grant_clue(
        state, "位面问仙古碑", target, now,
        inner_world_open=isinstance(inner, Mapping))
    if not granted:
        return False, message, 0
    clue = state.get("clue") if isinstance(state.get("clue"), Mapping) else {}
    if isinstance(getattr(doc, "ext", None), dict):
        doc.ext["wenxian"] = state
    _mark_event_claim(ev, event, key)
    return True, ("【问仙古碑·残图入识】\n古碑上的问仙二字化作道痕，在你识海中凝成一卷残图。\n"
                  f"{message}\n先发送「#穿梭 {clue.get('plane')}」抵达该位面，再用「#前往 {clue.get('coordinate', {}).get('x')},{clue.get('coordinate', {}).get('y')}」循迹；"
                  "「#问仙令」查看试炼。"), 0


def clear_events(ev: dict) -> str:
    ev["active"] = []
    ev["last_world_year"] = int(ev.get("spawned_year") or 0) - EVENT_COOLDOWN_YEARS
    return "已清空当前全部位面大事件（历史记录保留）。"


def type_by_name(text: str) -> str | None:
    for key, name in EVENT_NAMES.items():
        if text.strip() in (key, name):
            return key
    return None


# ---------------------------------------------------------------- 事件：参与与展示

def reach(doc: Any, e: Mapping) -> bool:
    """原版 getRealmEventReach：位面相同且坐标精确一致（只读，不回写玩家档）。"""
    # Handlers normally receive rows after event_state(), but direct callers
    # and old snapshots may still carry the JavaScript nested coordinate form.
    normalized = dict(e)
    _normalize_event_record(normalized)
    ext = doc.ext if isinstance(getattr(doc, "ext", None), dict) else {}
    st = ext.get("plane")
    if not isinstance(st, Mapping):
        return False
    cur = str(st.get("current") or plane.DEFAULT_PLANE)
    if cur != str(normalized.get("plane")):
        return False
    c = (st.get("coords") or {}).get(cur)
    if not isinstance(c, Mapping):
        return False
    try:
        return (int(c.get("x", -1)) == int(normalized["x"])
                and int(c.get("y", -1)) == int(normalized["y"]))
    except (TypeError, ValueError, KeyError):
        return False



def meets_pass_gate(doc: Any) -> bool:
    from . import extra_cultivation
    tracks = extra_cultivation.levels_of(doc)
    return (tracks["mijing"] >= PASS_MIJING_GATE
            or tracks["xiangu"] >= PASS_XIANGU_GATE)

def reward_of(doc: Any) -> int:
    """原版 (level_id + Physique_id + mijinglevel_id*2 + 2) * 5000，下限 10000。"""
    from . import extra_cultivation
    # PlayerDoc stores both base realms as zero-based indexes; the original uses 1-based IDs.
    realm = max(0, int(getattr(doc, "realm_index", 0) or 0)) + 1
    body = max(0, int(getattr(doc, "physique_index", 0) or 0)) + 1
    secret = extra_cultivation.level_of(doc, "mijing")
    return max(REWARD_MIN, (realm + body + secret * 2 + 2) * REWARD_PER_POINT)


def join(ev: dict, uid: str, name: str, doc: Any, now: float, *,
         event_types: Sequence[str] | None = None) -> tuple[bool, str, int]:
    """返回 (ok, 文案, 修为/血气奖励)。奖励落库由调用方负责。"""
    prune(ev, now)
    allowed_types = {str(value) for value in event_types} if event_types is not None else None
    live = [e for e in ev["active"] if float(e.get("expires_at") or 0) > now
            and (allowed_types is None or str(e.get("type") or "") in allowed_types)]
    if not live:
        if event_types is not None:
            return False, "当前没有可用的对应位面事件。发送「#位面大事件」查看正在发生的异象。", 0
        return False, "当前诸天平静，暂无可参与的位面大事件。可发「#位面大事件」查看记录。", 0
    reached = [e for e in live if reach(doc, e)]
    if not reached:
        spots = "；".join(f"{e['plane']} › {e['location']}（{e['x']}, {e['y']}）" for e in live[:3])
        return False, f"你尚未抵达任何大事件的精确坐标。可先发「#前往 x,y」赶路：{spots}。", 0
    treasure = next((e for e in reached if str(e.get("type")) == "treasureAppear"), None)
    if treasure is not None:
        result = join_treasure_event(ev, treasure, uid, name, now)
        if not result.get("ok"):
            if result.get("reason") == "duplicate":
                return False, "你已经参加本次择主之争，发送「#观摩灵宝」查看进度。", 0
            return False, "这场先天至宝择主之争已经结束。", 0
        contest = treasure.get("contest") or {}
        return True, (
            f"【{treasure_name_of(treasure) or '先天至宝'}·择主之争】\n"
            f"你已在 {treasure['plane']} › {treasure['location']}（{treasure['x']}, {treasure['y']}）留下神识烙印。\n"
            f"参与修士：{len(contest.get('participants') or {})} 人；可完成三种不同试炼并立下道心。\n"
            "发送「#观摩灵宝」查看试炼与进度；事件结束后按公开评分择主。"
        ), 0
    coordinate_event = next((e for e in reached
                             if str(e.get("type")) == "coordinateClue"), None)
    if coordinate_event:
        return claim_coordinate_clue(ev, coordinate_event.get("id"), uid, doc, now)
    wenxian_event = next((e for e in reached
                          if str(e.get("type")) == "wenxianClue"), None)
    if wenxian_event:
        return claim_wenxian_clue(ev, wenxian_event.get("id"), uid, doc, now)
    sect_war = next((e for e in reached if str(e.get("type")) == "sectWar"), None)
    if sect_war:
        return False, ("当前开放的是专属玩法【圣地大战】，不能用通用参与指令直接领奖。"
                       "发送「#圣战详情」查看战况并参加阵营行动。"), 0
    bingzi = next((e for e in reached
                   if str(e.get("type")) == BINGZI_LEGACY_TYPE), None)
    if bingzi:
        return False, ("当前开放的是专属玩法【秦门兵字秘传承】，不能用通用参与指令直接领奖。"
                       "发送「#秦门兵图」查看传承步骤。"), 0
    tianmo = next((e for e in reached
                   if str(e.get("type")) == TIANMO_LEGACY_TYPE), None)
    if tianmo:
        return False, "万相魔冢需通过专属试炼获取传承，请发送「#进入万相魔冢」，不可使用通用参与奖励。", 0
    merchant = next((e for e in reached
                     if str(e.get("type")) == "merchantVisit"
                     and str((e.get("merchant") or {}).get("name") or "")
                     in {"白须仙翁", "黑衣神秘人", "绝美仙子"}), None)
    if merchant is not None:
        name = str((merchant.get("merchant") or {}).get("name") or "云游商人")
        command = {"矮胖道人": "#矮胖道人", "白须仙翁": "#白须仙翁",
                   "黑衣神秘人": "#黑衣神秘人", "绝美仙子": "#求取 问道签"}.get(name, "#位面大事件")
        action = "求取问道签" if name == "绝美仙子" else "查看限时货单"
        return False, f"你已抵达{name}所在之地，请发送「{command}」{action}。", 0
    generic = [e for e in reached
               if str(e.get("type") or "") in {
                   "prodigyRise", "forbiddenZone", "worldChange", "mysteriousRuins",
                   "emperorLegacy",
                } or (str(e.get("type") or "") == "merchantVisit"
                      and isinstance(e.get("merchant"), Mapping)
                      and str(e["merchant"].get("name") or "") == "矮胖道人")]
    if not generic:
        return False, "抵达坐标处是专属事件，请按事件提示使用对应玩法指令。", 0
    e = next((x for x in generic if str(uid) not in (x.get("participants") or [])), None)
    if e is None:
        return False, "你已经参与过当前可抵达的位面大事件，每人每事件仅限一次。", 0
    e.setdefault("participants", []).append(str(uid))
    for h in ev["history"]:
        if h.get("id") == e.get("id"):
            h["participants"] = list(e["participants"])
    reward = reward_of(doc)
    kind = str(e["type"])
    msg = (f"【{EVENT_NAMES.get(kind, '未知事件')} · 参与成功】\n"
           f"{OUTCOMES.get(kind, '你亲历这场位面大事件，并从中有所收获。')}\n"
           f"事件地点：{e['plane']} › {e['location']}（{e['x']}, {e['y']}）\n"
           f"获得修为 {_format_game_number(reward)}｜血气 {_format_game_number(reward)}｜当前参与 {len(e['participants'])} 人")
    return True, msg, reward


def _left_text(e: Mapping, now: float) -> str:
    normalized = dict(e)
    _normalize_event_record(normalized)
    try:
        expires = float(normalized.get("expires_at") or 0)
    except (TypeError, ValueError, OverflowError):
        expires = 0.0
    mins = max(1, int((expires - now) // 60))
    return f"{mins // 60} 小时 {mins % 60} 分" if mins >= 60 else f"{mins} 分钟"


def _event_guide(e: Mapping) -> tuple[str, str]:
    """Return a player-facing event introduction and its implemented commands."""
    kind = str(e.get("type") or "")
    if kind == "treasureAppear":
        name = treasure_name_of(e) or "先天至宝"
        return (
            f"先天至宝【{name}】现世，限时开启公开择主；完成不同试炼并立下道心，事件结束后按评分决定归属。",
            "先发「#观摩灵宝」查看试炼，再发「#夺宝」参与择主。",
        )
    if kind == "merchantVisit":
        merchant = e.get("merchant") if isinstance(e.get("merchant"), Mapping) else {}
        name = str(merchant.get("name") or "云游商人")
        if name == "矮胖道人":
            return (
                f"矮胖道人现身于此：{merchant.get('desc') or '圆滚滚的身材，却身手敏捷'}；"
                "此处不设独立货单，抵达后参与云游机缘。",
                "抵达精确坐标后发送「#参与位面大事件」，每人每场一次。",
            )
        commands = {
            "白须仙翁": "#白须仙翁",
            "黑衣神秘人": "#黑衣神秘人",
            "绝美仙子": "#绝美仙子",
        }
        action = "求取红尘仙缘签" if name == "绝美仙子" else "查看限时货单"
        special = str(merchant.get("special") or "带来限时商品或专属服务")
        desc = str(merchant.get("desc") or "云游商人悄然现身")
        return (
            f"{name}限时现身：{desc}；{special}。这是商人交易或服务事件，不使用通用参与领奖指令。",
            f"抵达后发送「{commands.get(name, '#位面大事件')}」{action}。",
        )
    if kind == "sectWar":
        war = e.get("war") if isinstance(e.get("war"), Mapping) else {}
        sides = war.get("sides") if isinstance(war.get("sides"), Mapping) else {}
        attacker = sides.get("attacker") if isinstance(sides.get("attacker"), Mapping) else {}
        defender = sides.get("defender") if isinstance(sides.get("defender"), Mapping) else {}
        phase = str(war.get("phase") or "神源龙脉争夺")
        if war.get("mode") == "frontier":
            intro = "禁区外缘联军集结，目标是稳定裂缝、救出被困修士并摧毁血祭古坛。"
            join_command = "#圣战站队 联军/中立"
        else:
            names = "与".join(str(side.get("name") or "圣地") for side in (attacker, defender))
            intro = f"{names}围绕神源、矿权和帝阵控制权展开大战；战场行动会影响战局与最终决议。"
            join_command = "#圣战站队 攻方/守方/中立"
        return (
            f"{phase}：{intro}",
            f"用「#圣战详情」查看战况；发送「{join_command}」加入阵营，再用「#战场行动 行动名」参与。还可投入战资、调查战端并提交战场决议。",
        )
    if kind == TIANMO_LEGACY_TYPE:
        return (
            "万相魔冢开启天魔化生功传承试炼，只有极道天魔可进入；战胜由自身魔念凝成的万灵怨胎，方可获得传承。",
            "抵达后发送「#进入万相魔冢」接受试炼。",
        )
    if kind == "bingziLegacy":
        return (
            "秦门兵图显化，追查蔡族旧事、跟踪月灵公主、辨认石山并以自身之器承接兵道经文；完整传承择优授予，其余参与者可得残卷。",
            "抵达后发送「#秦门兵图」查看步骤并继续传承。",
        )
    if kind == "mysteriousRuins":
        ruins = e.get("ruins") if isinstance(e.get("ruins"), Mapping) else {}
        return (
            f"神秘遗迹【{ruins.get('name') or '上古遗迹'}】现世：{ruins.get('desc') or '遗迹中有古老机缘。'}",
            "抵达精确坐标后发送「#探查遗迹」或「#参与位面大事件」，每人每场一次。",
        )

    introductions = {
        "prodigyRise": "天骄在此地崛起，诸天修士可前来见证并从论道争锋中获得机缘。",
        "forbiddenZone": "禁区异动引发大道征兆；前往异象源点记录变化，切勿把本事件当作禁区副本入口。",
        "worldChange": "天地法则随时代变化显现异象；抵达源点可亲历本次天地变化并领取机缘。",
        "mysteriousRuins": "神秘遗迹现世，前往遗迹坐标进行初步探查并领取机缘。",
        "coordinateClue": "古老石壁显露残缺星纹；抵达后拓印，可记住一个尚未掌握的目标位面坐标。",
        "wenxianClue": "问仙古碑显化；符合资格并抵达后参悟，可获得问仙残图线索。",
        "emperorLegacy": "大帝传承在此地现世；抵达坐标后参与本次事件，领取相应机缘。",
    }
    if kind == "coordinateClue":
        return (introductions[kind],
                f"抵达后发送「#探索位面线索 {e.get('location') or '地点名'}」拓印；每人每场一次。")
    if kind == "wenxianClue":
        return (introductions[kind],
                "人体秘境、仙古今世法或花粉进化路的等效权柄达到 5 重天且尚未持有问仙线索，抵达后发送「#参悟问仙古碑」。")
    return (
        introductions.get(kind, "抵达异象源点，参与本次位面大事件并领取机缘。"),
        "抵达精确坐标后发送「#参与位面大事件」；普通事件每人每场限参与一次。",
    )


def _event_participant_count(e: Mapping) -> int:
    """Count participants across Python and legacy RealmEvents snapshots.

    The JavaScript implementation stores generic participants as
    ``participantQqs``/``claimedQqs`` while the Python port uses
    ``participants``.  Historical rows can contain either shape (and some
    merchant rows only have ``serviceQqs``), so the overview must not silently
    report zero after a migration.
    """
    participants: set[str] = set()
    for key in ("participants", "participantQqs", "claimedQqs", "serviceQqs",
                "service_uids"):
        value = e.get(key)
        if isinstance(value, Mapping):
            participants.update(str(uid) for uid in value)
        elif isinstance(value, (list, tuple, set, frozenset)):
            participants.update(str(uid) for uid in value)
    if str(e.get("type") or "") == "sectWar":
        war = e.get("war") if isinstance(e.get("war"), Mapping) else {}
        war_participants = war.get("participants") or {}
        if isinstance(war_participants, Mapping):
            participants.update(str(uid) for uid in war_participants)
    if str(e.get("type") or "") == "merchantVisit":
        participants.update(str(uid) for uid in (e.get("service_uids") or []))
        for item in (e.get("stock") or []):
            if isinstance(item, Mapping) and item.get("soldTo"):
                participants.add(str(item["soldTo"]))
    return len(participants)


def _event_timestamp_seconds(event: Mapping) -> float:
    """Normalize Python seconds and legacy JavaScript millisecond timestamps."""
    raw = event.get("started_at", event.get("timestamp", event.get("created_at", 0)))
    try:
        value = float(raw or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    # Date.now() values are currently around 1.7e12; Unix seconds remain
    # around 1.7e9.  Keep the same compatibility rule used by trace expiry.
    return value / 1000.0 if value > 100_000_000_000 else value


def board_lines(ev: dict, now: float, world_year: int, era_name: str = "") -> list[str]:
    _normalize_event_state(ev)
    prune(ev, now)
    for event in ev.get("history") or ():
        if isinstance(event, dict):
            _normalize_event_record(event)
    lines = [
        "【位面大事件】",
        f"诸天纪年 {world_year} 年" + (f"｜{era_name}" if era_name else ""),
        "【玩法介绍】",
        "时代演化会引发限时异象；事件一般持续 24 小时，同时最多出现 3 个。",
        "跨位面时先发「#穿梭 位面名」，抵达后发「#抵达」；进入目标位面后用「#前往 x,y」赶到事件坐标。",
        "到达坐标后，按每条事件下方的参与方式操作。普通事件与矮胖道人事件用「#参与位面大事件」领取修为与等额血气；先天至宝、其他商人、圣战、秦门兵图、万相魔冢、坐标石壁和问仙古碑按专属指令进行。",
        "--- 当前事件 ---",
    ]
    if not ev["active"]:
        lines.append("当前诸天平静，暂无正在发生的大事件。")
    for e in ev["active"]:
        intro, method = _event_guide(e)
        lines.append(f"· {EVENT_NAMES.get(str(e.get('type')), '未知事件')}｜"
                     f"{e.get('plane', '未知位面')} › {e.get('location', '未知地点')}"
                     f"（{e.get('x', '?')}, {e.get('y', '?')}）")
        lines.append(f"  事件内容：{intro}")
        lines.append(f"  剩余 {_left_text(e, now)}｜已参与{_event_participant_count(e)}人")
        lines.append(f"  参与命令：{method}")
    lines.append("--- 最近记录 ---")
    if not ev["history"]:
        lines.append("暂无大事件记录。")
    for e in list(reversed(ev["history"]))[:10]:
        lines.append(f"· {EVENT_NAMES.get(str(e['type']), '未知事件')}｜{e['plane']} › {e['location']}"
                     f"｜纪年 {e.get('world_year', 0)} 年｜{_event_participant_count(e)} 人")
    lines.append("--- 统计 ---")
    # RealmEvents derives statistics from eventHistory.  Rebuild from history
    # instead of trusting the optional stats cache so migrated rows and manual
    # snapshots cannot report zero or stale totals.
    history = [row for row in (ev.get("history") or ()) if isinstance(row, Mapping)]
    stats: dict[str, int] = {}
    for row in history:
        key = str(row.get("type") or "未知事件")
        stats[key] = stats.get(key, 0) + 1
    total = len(history)
    lines.append(f"总事件数：{total}")
    lines.extend(f"- {EVENT_NAMES.get(k, k)}：{int(v)}次" for k, v in stats.items())
    return lines


def record_participant(ev: dict, event_id: str, uid: str) -> bool:
    """为专属事件记录尝试者，并同步历史快照；重复调用不重复计数。"""
    uid, event_id = str(uid), str(event_id)
    event = next((row for row in ev.get("active", [])
                  if str(row.get("id") or "") == event_id), None)
    if event is None:
        event = next((row for row in reversed(ev.get("history", []))
                      if str(row.get("id") or "") == event_id), None)
    if event is None:
        return False
    participants = event.setdefault("participants", [])
    if uid in participants:
        return False
    participants.append(uid)
    for row in ev.get("history", []):
        if str(row.get("id") or "") == event_id:
            row["participants"] = list(participants)
    return True


# ---------------------------------------------------------------- 先天灵宝出世：择主赛事薄接线

def _sync_treasure_event(ev: dict, event: dict) -> None:
    """同步专属参与者到通用事件记录及历史快照。"""
    event_id = str(event.get("id") or "")
    contest = event.get("contest") or {}
    participants = event.setdefault("participants", [])
    for uid in (contest.get("participants") or {}):
        if not str(uid).startswith("tianjiao:") and str(uid) not in participants:
            participants.append(str(uid))
    for row in ev.get("active", []) + ev.get("history", []):
        if str(row.get("id") or "") == event_id and row is not event:
            row["contest"] = deepcopy(contest)
            row["participants"] = list(participants)


def sync_treasure_event(ev: dict, event: dict) -> None:
    """Synchronize a lazily initialized contest to the event-history snapshot."""
    _sync_treasure_event(ev, event)


def ensure_treasure_contest(event: dict, tianjiao_list=None, now=None, rng=None) -> dict:
    """惰性初始化 treasureAppear 赛事；返回 contest。"""
    if str(event.get("type")) != "treasureAppear":
        return {}
    contest = event.get("contest")
    if not isinstance(contest, dict):
        rng = rng or random
        treasure = treasure_name_of(event) or str(rng.choice(sorted(CONTESTABLE)))
        event["treasureName"] = treasure
        seed = str(event.get("id") or "")
        contest = xtzb_birth.contest_create(treasure, seed, now)
        contest["expires_at"] = float(event.get("expires_at") or
                                       (float(now if now is not None else time.time()) + xtzb_birth.TREASURE_CONTEST_DURATION))
        event["contest"] = contest
    if not contest.get("tianjiaoInjected") and tianjiao_list is not None:
        xtzb_birth.inject_tianjiao_contestants(
            contest, treasure_name_of(event) or "先天至宝",
            tianjiao_list, {"now": now}, rng or random)
        contest["tianjiaoInjected"] = True
    return contest


def _treasure_call(ev, event, func, *args, **kwargs):
    contest = ensure_treasure_contest(event)
    before = deepcopy(contest)
    result = func(contest, *args, **kwargs)
    if not result.get("ok"):
        event["contest"] = before
        return result
    _sync_treasure_event(ev, event)
    return result


def join_treasure_event(ev, event, uid, name, now):
    treasure = treasure_name_of(event) or "先天至宝"
    return _treasure_call(ev, event, xtzb_birth.contest_join, uid, name, now,
                          event.get("expires_at"))


def record_treasure_trial(ev, event, uid, trial, options, rng):
    options = dict(options or {})
    options.setdefault("expires_at", event.get("expires_at"))
    treasure = treasure_name_of(event) or "先天至宝"
    return _treasure_call(ev, event, xtzb_birth.contest_trial, treasure, uid,
                          trial, options, rng)


def set_treasure_dao_heart(ev, event, uid, choice, now):
    return _treasure_call(ev, event, xtzb_birth.contest_vow, uid, choice, now,
                          event.get("expires_at"))


def rank_treasure_event(event, event_seed=""):
    contest = event.get("contest") or {}
    return xtzb_birth.contest_rank(
        contest, treasure_name_of(event) or "先天至宝",
        event_seed or event.get("id") or contest.get("eventSeed") or "")


def settle_treasure_event(ev, event, now):
    contest = ensure_treasure_contest(event)
    result = xtzb_birth.contest_settle(
        contest, treasure_name_of(event) or "先天至宝",
        event.get("id") or contest.get("eventSeed") or "", now,
        event.get("expires_at"))
    if result.get("ok"):
        _sync_treasure_event(ev, event)
    return result


def mark_treasure_rewarded(ev, event, uid):
    contest = ensure_treasure_contest(event)
    rewarded = contest.setdefault("rewardedQqs", [])
    uid = str(uid)
    if uid in rewarded:
        return False
    rewarded.append(uid)
    _sync_treasure_event(ev, event)
    return True


def history_lines(ev: dict, limit: int = 20) -> list[str]:
    _normalize_event_state(ev)
    for event in ev.get("history") or ():
        if isinstance(event, dict):
            _normalize_event_record(event)
    rows = list(reversed(ev.get("history") or []))[:max(1, int(limit))]
    if not rows:
        return ["【大事件记录】暂无记录。"]
    def summary(event: Mapping) -> str:
        kind = str(event.get("type") or "")
        location = (f"{event.get('plane')}·{event.get('location')}"
                    f"（坐标 {event.get('x')},{event.get('y')}）")
        if kind == "treasureAppear":
            return f"{treasure_name_of(event) or '先天至宝'}出世于{location}"
        if kind == "merchantVisit":
            merchant = event.get("merchant") if isinstance(event.get("merchant"), Mapping) else {}
            return f"{merchant.get('name') or '云游商人'}降临{location}"
        if kind == "sectWar":
            attacker = event.get("attacker") if isinstance(event.get("attacker"), Mapping) else {}
            defender = event.get("defender") if isinstance(event.get("defender"), Mapping) else {}
            return f"{attacker.get('name') or '攻方圣地'}与{defender.get('name') or '守方圣地'}于{location}爆发战争"
        if kind == "prodigyRise":
            player = event.get("player") if isinstance(event.get("player"), Mapping) else {}
            return f"{player.get('name') or '一位散修'}崛起于{location}"
        if kind == "forbiddenZone":
            zone = event.get("zone") if isinstance(event.get("zone"), Mapping) else {}
            return f"{zone.get('name') or '生命禁区'}于{location}发生异动"
        if kind == BINGZI_LEGACY_TYPE:
            payload = event.get("bingzi") if isinstance(event.get("bingzi"), Mapping) else {}
            winner = payload.get("winner") if isinstance(payload.get("winner"), Mapping) else {}
            return (f"{winner.get('name')}于{location}承下完整兵字秘"
                    if winner.get("name") else f"秦门兵图显化于{location}")
        if kind == "worldChange":
            change = event.get("event") if isinstance(event.get("event"), Mapping) else {}
            return f"{change.get('title') or '天地异变'}，源点位于{location}"
        if kind == "mysteriousRuins":
            ruins = event.get("ruins") if isinstance(event.get("ruins"), Mapping) else {}
            return f"{ruins.get('name') or '神秘遗迹'}被发现于{location}"
        if kind == TIANMO_LEGACY_TYPE:
            return f"万相魔冢现世于{location}"
        if kind == "coordinateClue":
            return f"{location}显露通往{event.get('targetPlane') or '未知位面'}的坐标线索"
        if kind == "wenxianClue":
            return f"问仙古碑显化于{location}"
        if kind == "emperorLegacy":
            emperor = event.get("emperor") if isinstance(event.get("emperor"), Mapping) else {}
            return f"{emperor.get('name') or '古帝'}传承现世于{location}"
        return "未知事件"

    result = ["【大事件记录】"]
    for index, event in enumerate(rows, 1):
        stamp = _event_timestamp_seconds(event)
        try:
            date = datetime.fromtimestamp(stamp).strftime("%Y-%m-%d") if stamp else "未知日期"
        except (OverflowError, OSError, ValueError):
            date = "未知日期"
        kind_name = EVENT_NAMES.get(str(event.get("type") or ""), "未知事件")
        result.append(f"{index}. [{date}] {kind_name}")
        result.append(f"   {summary(event)}（参与{_event_participant_count(event)}人）")
    return result


def rules_text() -> str:
    return ("位面大事件随时代推进而出现：每 2000 诸天年进行一次触发判定，触发概率为 35%；"
            "同一时间最多有 3 个事件，每个持续 24 小时，记录保留最近 100 条。"
            "先用「#穿梭 位面名」前往目标位面并「#抵达」，再用「#前往 x,y」到达事件坐标。"
            "普通事件发「#参与位面大事件」，每人每场一次；奖励为修为与等额气血，数额随境界、炼体境界和秘境等阶提升。"
            "先天灵宝、白须仙翁、黑衣神秘人、绝美仙子、圣地大战、秦门兵图、万相魔冢、坐标石壁和问仙古碑均须按事件页提示使用专属流程；矮胖道人走普通参与奖励。")


def help_text() -> str:
    return ("「#位面大事件」或「#诸天大事件」查看事件介绍、前往方式、参与方法、最近记录与统计；"
            "「#大事件记录」查看最近 20 条历史；普通事件与矮胖道人事件抵达坐标后用「#参与位面大事件」领取机缘。")


# ---------------------------------------------------------------- 帝关：状态机

def _new_wave(wave: int, world_year: int, eligible: Sequence[str], now: float) -> dict:
    return {
        "id": f"{world_year}:{wave}:{int(now)}",
        "wave": int(wave),
        "phase": "army",                 # army / kingBattle
        "started_at": float(now),
        "started_world_year": int(world_year),
        "deadline_world_year": int(world_year) + WAVE_YEARS,
        "king_deadline_world_year": None,
        "reminded_years": [],
        "eligible": [str(x) for x in dict.fromkeys(eligible)],
        "participants": {},
        "total_kills": 0,
        "morale": KILL_TARGET,
        "kill_target": KILL_TARGET,
        "blood_champion": None,
    }


def start_wave(ps: dict, wave: int, world_year: int,
               eligible: Sequence[str], now: float) -> str:
    if wave == 1:
        ps["campaign"] = int(ps.get("campaign") or 0) + 1
    ps["status"] = "active"
    ps["wave"] = int(wave)
    ps["next_wave_year"] = None
    ps["outcome"] = None
    ps["active"] = _new_wave(wave, world_year, eligible, now)
    a = ps["active"]
    lead = {1: "异域不朽者与至尊亲临阵前，百万异域大军压向原始帝城。",
            2: "五千年休养已毕，更多帝族天骄携不朽法器卷土重来。",
            3: "第三次天渊震荡，安澜、俞陀的法相在异域尽头升起。"}.get(wave, "异域大军再度叩关。")
    return (f"【异域叩击帝关 · 第 {wave} 波】\n{lead}\n"
            f"本波需斩敌 {KILL_TARGET} 名，并让 {len(a['eligible'])} 名守城修士全部驰援。\n"
            f"防守期 {WAVE_YEARS} 诸天年，每 {REMINDER_YEARS} 年燃起一次告急烽火。\n"
            f"发「#驰援帝关」参战，「#帝关战况」查看士气与威名榜。")


def support_of(active: Mapping | None) -> tuple[int, int]:
    if not isinstance(active, Mapping):
        return 0, 0
    need = {str(x) for x in (active.get("eligible") or [])}
    parts = active.get("participants") or {}
    got = sum(1 for uid in need if isinstance(parts.get(uid), Mapping)
              and parts[uid].get("supported"))
    return got, len(need)


def is_wave_complete(active: Mapping | None) -> bool:
    if not isinstance(active, Mapping) or active.get("phase") != "army":
        return False
    got, need = support_of(active)
    return (int(active.get("total_kills") or 0) >= int(active.get("kill_target") or KILL_TARGET)
            and got >= need)


def rank_prestige(ps: Mapping, limit: int = 5) -> list[dict]:
    rows = [dict(v, uid=k) for k, v in (ps.get("prestige") or {}).items()
            if isinstance(v, Mapping)]
    rows.sort(key=lambda r: (-int(r.get("prestige") or 0), -int(r.get("kills") or 0)))
    return rows[:max(1, int(limit))]


def due_reminders(active: Mapping, world_year: int) -> list[int]:
    if active.get("phase") != "army":
        return []
    start = int(active.get("started_world_year") or 0)
    deadline = int(active.get("deadline_world_year") or start)
    sent = {int(x) for x in (active.get("reminded_years") or [])}
    return [n for n in range(REMINDER_YEARS, WAVE_YEARS, REMINDER_YEARS)
            if world_year >= start + n and start + n < deadline and n not in sent]


def complete_wave(ps: dict, world_year: int, rng: Any) -> tuple[str, list[dict]]:
    """波次完成。返回 (广播文案, ops)；ops 里 grant=(uid, {物品: 数量})。"""
    a = ps.get("active") or {}
    wave = int(a.get("wave") or ps.get("wave") or 1)
    ranking = rank_prestige(ps, 100)
    ops: list[dict] = []
    if wave >= 3:
        a["phase"] = "kingBattle"
        a["king_deadline_world_year"] = int(world_year) + REMINDER_YEARS
        parts = a.get("participants") if isinstance(a.get("participants"), dict) else {}
        champ = next((r for r in ranking
                      if (parts.get(str(r["uid"])) or {}).get("supported")), None)
        if champ:
            ops.append({"grant": (str(champ["uid"]), {BLOOD_ITEM: 1})})
            tail = (f"帝关需要那一滴跨越万古的帝血，已落入威名第一的{champ.get('name') or champ['uid']}手中。\n"
                    f"请发「#融合帝血」独战不朽之王。")
        else:
            tail = "【帝血未现】暂无可承接帝血的参战者，帝关危矣。"
        return (f"【第三波 · 不朽之王叩关】\n孟天正强行融合未圆满的神胎，以身战不朽；"
                f"两尊不朽之王仍在逼近。\n{tail}"), ops
    captive = None
    if rng.random() < SURRENDER_CHANCE:
        jailed = {str(x.get("qq") or x.get("uid")) for x in (ps.get("prisoners") or [])}
        captive = next((r for r in ranking if str(r["uid"]) not in jailed), None)
        if captive:
            ps.setdefault("prisoners", []).append(
                {"uid": str(captive["uid"]), "name": captive.get("name") or "", "wave": wave})
    ps.setdefault("history", []).append(
        {"wave": wave, "outcome": "routed", "year": int(world_year),
         "kills": int(a.get("total_kills") or 0), "captive": captive["uid"] if captive else None})
    ps["history"] = ps["history"][-20:]
    ps["status"] = "resting"
    ps["active"] = None
    ps["next_wave_year"] = int(world_year) + REST_YEARS
    tail = (f"异域随后索要威名最盛的{captive['name']}，帝关内部有人屈从，其沦为阶下囚。"
            if captive else "帝关拒绝了异域的一切条件，无人被交出。")
    return (f"【帝关大捷 · 第 {wave} 波退军】\n百名异域天骄伏尸城下，大军士气崩溃。\n"
            f"{tail}\n异域将休养 {REST_YEARS} 年，预计纪年 {ps['next_wave_year']} 年再犯。"), ops


def breach(ps: dict, reason: str, world_year: int) -> tuple[str, list[str]]:
    if ps.get("status") == "ended":
        return "", []
    ps["status"] = "ended"
    ps["outcome"] = "breached"
    ps["active"] = None
    ps.setdefault("history", []).append(
        {"wave": int(ps.get("wave") or 0), "outcome": "breached",
         "year": int(world_year), "reason": reason})
    ps["history"] = ps["history"][-20:]
    return (f"【帝关城破 · 位面残破】\n{reason}\n"
            f"原始帝城防线崩塌，{'与'.join(TARGET_PLANES)}被异域法则撕裂，界门永闭。"), list(TARGET_PLANES)


def maybe_tick(ps: dict, world_year: int, now: float, rng: Any,
               eligible: Sequence[str], threshold_met: bool) -> tuple[str, list[dict], bool]:
    """惰性 5 分钟检查的折算。返回 (广播文案, ops, 是否变化)。"""
    wy = int(world_year)
    status = ps.get("status")
    if status == "dormant":
        if ps.get("last_checked_year") == wy:
            return "", [], False
        ps["last_checked_year"] = wy
        if threshold_met and rng.random() < PASS_TRIGGER_CHANCE:
            return start_wave(ps, 1, wy, eligible, now), [], True
        return "", [], True                    # 首次检查年必须落库，否则每年都会重掷
    if status == "resting":
        if wy >= int(ps.get("next_wave_year") or 0):
            return start_wave(ps, int(ps.get("wave") or 0) + 1, wy, eligible, now), [], True
        return "", [], False
    if status != "active":
        return "", [], False
    a = ps.get("active")
    if not isinstance(a, Mapping):
        ps["status"] = "dormant"
        return "", [], True
    if a.get("phase") == "army" and is_wave_complete(a):
        msg, ops = complete_wave(ps, wy, rng)
        return msg, ops, True
    deadline = int(a.get("king_deadline_world_year") if a.get("phase") == "kingBattle"
                   else a.get("deadline_world_year") or 0)
    if wy >= deadline:
        msg, planes = breach(ps, "帝关援军未能在期限内完成防守", wy)
        return msg, [{"destroy_planes": planes}] if planes else [], True
    due = due_reminders(a, wy)
    if due:
        a["reminded_years"] = sorted(set(int(x) for x in (a.get("reminded_years") or [])) | set(due))
        reminders = []
        for elapsed in due:
            left = max(0, deadline - wy)
            final_warning = left <= REMINDER_YEARS
            title = ("【帝关泣血·最后千年】" if final_warning
                     else f"【帝关烽火·叩关第{elapsed}年】")
            danger = ("不朽法旨横压天渊，安澜、俞陀的法相已在异域尽头显化。帝城阵纹成片熄灭，城关将破！"
                      if final_warning else
                      "天渊震荡不止，异域战车与铁骑遮蔽大地。原始帝城墙体开裂，守城者的血染红了城砖。")
            stakes = ("再无人登城驰援，异域不朽之王便会越过天渊，九天十地与遮天位面都将被战火撕裂。"
                      if final_warning else
                      "异域大军仍在叩关，诸族援军却迟迟未至。若烽火继续无人回应，帝关终将被攻破。")
            reminders.append(
                f"{title}\n{danger}\n{stakes}\n"
                f"距离防守期限尚余 {left} 诸天年。发「#驰援帝关」迎战，"
                "发「#帝关战况」查看战局。")
        return "\n\n".join(reminders), [], True
    return "", [], False


# ---------------------------------------------------------------- 帝关：出战 / 决战

def sortie_cd_left(ps: Mapping, uid: str, now: float) -> int:
    a = ps.get("active")
    if not isinstance(a, Mapping):
        return 0
    p = (a.get("participants") or {}).get(str(uid))
    if not isinstance(p, Mapping):
        return 0
    return max(0, int(SORTIE_CD - (float(now) - float(p.get("last_sortie_at") or 0))))


def apply_sortie(ps: dict, uid: str, name: str, kills: int,
                 defeated: bool, now: float) -> None:
    """原版 applyImperialPassSortie 直译。"""
    a = ps["active"]
    parts = a.setdefault("participants", {})
    p = parts.get(str(uid)) or {"uid": str(uid), "name": name, "sorties": 0,
                                "kills": 0, "prestige": 0, "deaths": 0, "supported": False}
    k = max(0, int(kills))
    p["name"] = name or p.get("name") or str(uid)
    p["sorties"] = int(p.get("sorties") or 0) + 1
    p["kills"] = int(p.get("kills") or 0) + k
    p["prestige"] = int(p.get("prestige") or 0) + k
    p["deaths"] = int(p.get("deaths") or 0) + (1 if defeated else 0)
    p["supported"] = True
    p["last_sortie_at"] = float(now)
    parts[str(uid)] = p
    a["total_kills"] = int(a.get("total_kills") or 0) + k
    a["morale"] = max(0, int(a.get("kill_target") or KILL_TARGET) - a["total_kills"])
    total = ps.setdefault("prestige", {}).get(str(uid)) or {"name": name, "prestige": 0, "kills": 0}
    total["name"] = name or total.get("name") or str(uid)
    total["prestige"] = int(total.get("prestige") or 0) + k
    total["kills"] = int(total.get("kills") or 0) + k
    ps["prestige"][str(uid)] = total


def fuse(ps: dict, uid: str, name: str, victory: bool,
         world_year: int) -> tuple[bool, str, list[dict]]:
    """帝血决战。返回 (ok, 文案, ops)。"""
    a = ps.get("active")
    if ps.get("status") != "active" or not isinstance(a, Mapping) or a.get("phase") != "kingBattle":
        return False, "孟天正事件尚未触发，帝血此刻没有回应。", []
    if a.get("blood_champion"):
        return False, "帝血已经照耀天渊，仙王之战已有结果。", []
    p = (a.get("participants") or {}).get(str(uid))
    if not isinstance(p, Mapping) or not p.get("supported"):
        return False, "你未曾驰援本次帝关之战，帝血不与城关因果共鸣。", []
    a["blood_champion"] = {"uid": str(uid), "name": name, "at": time.time()}
    if victory:
        ps["status"] = "ended"
        ps["outcome"] = "defended"
        ps["active"] = None
        ps.setdefault("history", []).append(
            {"wave": 3, "outcome": "defended", "year": int(world_year), "champion": str(uid)})
        ps["history"] = ps["history"][-20:]
        return True, ("【帝血融合 · 仙王一战】\n"
                      f"{name}承接那滴跨越万古的帝血，短暂踏入仙王领域，独战安澜、俞陀！\n"
                      "帝血一击横断天渊，两尊不朽之王退回异域，第三波攻势彻底瓦解。\n"
                      "原始帝城守住了。"), [{"stones": (str(uid), CHAMPION_STONES)}]
    msg, planes = breach(ps, "帝血仙王战败，安澜以黄金古矛贯穿帝血法相", int(world_year))
    return True, ("【帝血融合 · 仙王一战】\n"
                  "安澜以黄金古矛贯穿帝血法相，俯视帝关：“纵借他人道果，亦不过败者。”\n"
                  + msg), [{"destroy_planes": planes}] if planes else []


def force(ps: dict, world_year: int, now: float, eligible: Sequence[str]) -> str:
    if ps.get("status") == "active":
        return "异域已经在叩关。"
    if ps.get("status") == "resting":
        wave = int(ps.get("wave") or 0) + 1
    else:
        wave = 1
        if ps.get("status") == "ended":
            ps["history"] = ps["history"][-20:]     # 保留战史，重置战役计数
            ps["campaign"] = 0
    msg = start_wave(ps, wave, int(world_year), eligible, now)
    return "已强制点燃原始帝城烽火。\n" + msg


# ---------------------------------------------------------------- 帝关：面板

def panel_lines(ps: dict, world_year: int) -> list[str]:
    st = ps.get("status")
    if st == "dormant":
        return ["【帝关战况】", "原始帝城烽燧未燃，异域暂未叩关。",
                f"需有修士达到人体秘境第 {PASS_MIJING_GATE} 级或仙古第 {PASS_XIANGU_GATE} 级，且每次纪元推进有 0.25 概率叩关。"]
    if st == "resting":
        return ["【帝关战后】", "异域大军暂退，正在休养生息。",
                f"当前已过第 {ps.get('wave')} 波，下一波将在纪年 {ps.get('next_wave_year')} 年到来。",
                f"距离再犯尚余 {max(0, int(ps.get('next_wave_year') or 0) - int(world_year))} 年。"]
    if st == "ended":
        return ["【帝关战史】",
                "帝血照耀天渊，不朽之王退去，原始帝城守住了。" if ps.get("outcome") == "defended"
                else "城防已破，遮天位面与九天十地皆沦为残破位面。",
                f"超管可发「#强制异域叩关」重开战役。"]
    a = ps.get("active") or {}
    got, need = support_of(a)
    phase = "孟天正融合神胎，帝血决战不朽之王" if a.get("phase") == "kingBattle" else "异域天骄与大军攻城"
    lines = [f"【异域叩击帝关 · 第 {a.get('wave')} 波】", f"阶段：{phase}",
             f"异域士气：{a.get('morale')}/{KILL_TARGET}｜天骄斩敌：{a.get('total_kills')}/{KILL_TARGET}",
             f"帝关应援：{got}/{need}",
             f"防守期限：纪年 {a.get('king_deadline_world_year') if a.get('phase') == 'kingBattle' else a.get('deadline_world_year')} 年",
             "", "--- 帝关威名榜 ---"]
    ranking = rank_prestige(ps, 5)
    if ranking:
        lines += [f"{i + 1}. {r.get('name') or r['uid']}｜威名 {r.get('prestige')}｜斩敌 {r.get('kills')}"
                  for i, r in enumerate(ranking)]
    else:
        lines.append("尚无人出战。")
    if a.get("phase") == "kingBattle" and not a.get("blood_champion"):
        lines += ["", "孟天正以身阻敌，携带「帝血」的参战者请发「#融合帝血」。"]
    return lines


def prestige_lines(ps: dict, limit: int = 20) -> list[str]:
    rows = rank_prestige(ps, limit)
    if not rows:
        return ["【帝关威名榜】尚无人出战。"]
    return ["【帝关威名榜】"] + [
        f"{i + 1}. {r.get('name') or r['uid']}｜威名 {r.get('prestige')}｜斩敌 {r.get('kills')}"
        for i, r in enumerate(rows)]


def pass_rules_text() -> str:
    return ("有人体秘境第 13 级或仙古第 12 级修士后，纪元推进时有 0.25 概率点燃帝关烽火；共 3 波，"
            "每波需发「#驰援帝关」斩敌 100 且全部守城修士驰援，期限 3000 诸天年（每 1000 年告急）。"
            "两波之间休整 5000 年；第三波进入帝血决战，持「帝血」的参战者可发「#融合帝血」。"
            "出战冷却 10 分钟，须身处遮天位面或九天十地，战况看「#帝关战况」。"
            "城破会把这两方位面标为毁灭。"
            "超管可发「#强制异域叩关」直接开战。")


def pass_help_text() -> str:
    return ("「#帝关战况」看士气与威名榜，「#驰援帝关」出战，「#融合帝血」决战，"
            "「#帝关威名榜」看全榜，超管「#强制异域叩关」开战。")
