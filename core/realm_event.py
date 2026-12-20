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

本移植折算：
- 世界年直接用 `era_state["years_total"]`（本移植只有一条时间线，原版 epoch/era 推导作废）。
- 原版 `RealmEvents` 整档 JSON + redis 锁 → `calamity_state["realm_event"]` 单例；帝关整档
  JSON → `calamity_state["imperial_pass"]`。db 恒 v17。
- 自然事件由时代推进任务触发并播报；副本探索可独立随机触发，管理员可手动强制触发。
- 玩家指令只读取当前事件、结算过期竞赛或推进帝关状态，不负责惰性创建事件。
- 圣地大战、秦门兵字秘仍未接入本事件档；万化天魔传承使用专属入口。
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
BLACK_MARKET_SLOT_CHANCE = 0.08    # 原版黑衣神秘人命宫拓碑上架率
BLACK_MARKET_SLOT_PRICE = 3_000_000  # 原版 30 亿源石按移植版币值折算 ÷1000

EVENT_KEY = "realm_event"
PASS_KEY = "imperial_pass"

# 通用参与事件与需专属入口的位面事件；特殊事件不走通用参与奖励。
TIANMO_LEGACY_TYPE = "tianmoHuashengLegacy"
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
    TIANMO_LEGACY_TYPE: "万化天魔传承·万相魔冢",
}

# 原版 getAvailableEvents(eraIndex) 五时代权重；其他未移植专属事件仍剔除。
ERA_WEIGHTS: tuple[dict[str, int], ...] = (
    {"treasureAppear": 3, "merchantVisit": 2, "prodigyRise": 2,
     "worldChange": 3, "tianmoHuashengLegacy": 1,
     "coordinateClue": 2, "wenxianClue": 1, "sectWar": 1},                     # 神话时代
    {"forbiddenZone": 2, "prodigyRise": 2, "treasureAppear": 2,
     "tianmoHuashengLegacy": 1, "coordinateClue": 2, "wenxianClue": 1,
     "sectWar": 1},                                                    # 太古时代
    {"prodigyRise": 2, "merchantVisit": 2, "tianmoHuashengLegacy": 1,
     "coordinateClue": 2, "wenxianClue": 1, "sectWar": 1},                     # 天命时代
    {"mysteriousRuins": 3, "forbiddenZone": 2, "worldChange": 2,
     "tianmoHuashengLegacy": 1,
     "coordinateClue": 2, "wenxianClue": 1, "sectWar": 1},                     # 末法时代
    {"forbiddenZone": 3, "worldChange": 3, "merchantVisit": 2,
     "mysteriousRuins": 2, "tianmoHuashengLegacy": 1,
     "coordinateClue": 2, "wenxianClue": 1, "sectWar": 1},                     # 绝灵时代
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
    }


def event_state(cal: dict, world_year: int) -> tuple[dict, bool]:
    """取（并按需初始化）全服事件档。返回 (档, 是否新建)。"""
    raw = cal.get(EVENT_KEY)
    fresh = not isinstance(raw, dict) or "spawned_year" not in raw
    if fresh:
        raw = _default_event(world_year)
        cal[EVENT_KEY] = raw
    s = raw
    s.setdefault("enabled", True)
    s.setdefault("active", [])
    s.setdefault("history", [])
    s.setdefault("pending_broadcasts", [])
    s.setdefault("stats", {})
    s.setdefault("last_world_year", int(world_year) - EVENT_COOLDOWN_YEARS)
    s.setdefault("spawned_year", int(world_year))
    return s, fresh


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
    for name in plane.PLANES:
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


def make_event(kind: str, spot: tuple[str, str, dict], now: float,
               world_year: int, rng: Any,
               merchant_gongfa: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    pname, locname, coord = spot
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
        sects = random.Random(eid).sample(["摇光圣地", "瑶池圣地", "剑云海"], 2)
        event["war"] = sect_war_mod.create(
            "mine", {"name": sects[0]}, {"name": sects[1]}, None, float(now))
    elif kind == "merchantVisit":
        from . import plane_events

        merchants = (
            ("矮胖道人", "圆滚滚的身材，却身手敏捷", "专卖功法秘籍"),
            ("白须仙翁", "白须垂胸，背负一座袖珍仙炉", "专卖游历诸天时炼成的百分比神兵、护具与法宝"),
            ("黑衣神秘人", "浑身笼罩在黑雾之中", "专卖禁忌之物"),
            ("绝美仙子", "倾国倾城，却无人知其来历", "可求红尘仙缘签，问道、历练、寻缘三选一"),
        )
        merchant_name, desc, special = merchants[rng.randrange(len(merchants))]
        event["merchant"] = {"name": merchant_name, "desc": desc, "special": special}
        event["interaction"] = "merchant"
        event["service_uids"] = []
        if merchant_name == "白须仙翁":
            goods = plane_events.IMPERIAL_GOODS
            event["stock"] = [
                {"id": index, "name": name, "price": int(price), "desc": desc,
                 "quantity": 1, "soldTo": ""}
                for index, (name, price, desc) in enumerate(goods, 1)
            ]
        elif merchant_name == "黑衣神秘人":
            goods = plane_events.BLACK_GOODS
            event["stock"] = [
                {"id": index, "name": name, "price": int(price), "desc": desc,
                 "quantity": 1, "soldTo": ""}
                for index, (name, price, desc) in enumerate(goods, 1)
            ]
            if rng.random() < BLACK_MARKET_SLOT_CHANCE:
                event["stock"].append({
                    "id": len(event["stock"]) + 1,
                    "name": "命宫拓碑",
                    "price": BLACK_MARKET_SLOT_PRICE,
                    "desc": "拓展一格命格槽位，最多三格",
                    "quantity": 1,
                    "soldTo": "",
                })
        elif merchant_name == "矮胖道人":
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
                             f"修炼加成 {int(row.get('修炼加成', 0) or 0)}"),
                 "quantity": 1, "soldTo": ""}
                for index, row in enumerate(picked, 1)
            ]
    return event


def prune(ev: dict, now: float) -> bool:
    """清掉过期事件；返回是否发生变化。"""
    before = len(ev["active"])
    ev["active"] = [e for e in ev["active"]
                    if isinstance(e, dict) and float(e.get("expires_at") or 0) > now]
    return len(ev["active"]) != before


def treasure_name_of(event: Mapping) -> str:
    value = event.get("treasureName")
    if not value:
        treasure = event.get("treasure")
        value = treasure.get("name") if isinstance(treasure, Mapping) else treasure
    return str(value or "")


def spawn_text(e: Mapping) -> str:
    if str(e.get("type")) == "merchantVisit":
        merchant = e.get("merchant") if isinstance(e.get("merchant"), Mapping) else {}
        name = str(merchant.get("name") or "云游商人")
        shop_command = {
            "矮胖道人": "#矮胖道人",
            "白须仙翁": "#白须仙翁",
            "黑衣神秘人": "#黑衣神秘人",
            "绝美仙子": "#求取 问道签",
        }.get(name, "#位面大事件")
        merchant_action = "求取红尘仙缘签" if name == "绝美仙子" else "查看限时货单"
        return ("【神秘来客·云游商人】\n"
                f"{e['plane']} › {e['location']}（{e['x']}, {e['y']}）传来消息：\n"
                f"{name}悄然现身。{merchant.get('desc') or ''}\n"
                f"「{merchant.get('special') or '带来诸天奇珍'}」\n"
                f"赶路方式：#前往 {e['x']},{e['y']}\n"
                f"抵达后发送「{shop_command}」{merchant_action}；事件持续 24 小时。")
    if str(e.get("type")) == TIANMO_LEGACY_TYPE:
        return ("【万化天魔传承·万相魔冢】\n"
                f"{e['plane']} › {e['location']}（{e['x']}, {e['y']}）裂开一道贯穿诸天的魔隙。\n"
                "亿万残破灵根与众生本源在其中沉浮，唯有极道天魔可踏入，直面万灵怨胎。\n"
                "抵达后发送「#进入万相魔冢」接受试炼；魔冢将在 24 小时后闭合。")
    if str(e.get("type")) == "treasureAppear":
        name = treasure_name_of(e) or "先天至宝"
        profile = xtzb_birth.get_profile(name)
        return ("【逆天机缘·先天至宝出世】\n"
                f"异象现于 {e['plane']} › {e['location']}（{e['x']}, {e['y']}）。\n"
                f"先天至宝【{name}】横空出世，{profile['omen']}\n"
                "抵达精确坐标后发送「#观摩灵宝」，再发送「#夺宝」参加择主。\n"
                "事件持续 24 小时；完成三种不同试炼并立下道心，结束后按公开评分择主。")
    return (f"【位面大事件 · {EVENT_NAMES.get(str(e['type']), '未知事件')}】\n"
            f"异象现于 {e['plane']} › {e['location']}（{e['x']}, {e['y']}）。\n"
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
                merchant_gongfa: Sequence[Mapping[str, Any]] = ()) -> tuple[str, bool]:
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
        if len(ev["active"]) >= MAX_ACTIVE_EVENTS:
            return "", False
    elif len(ev["active"]) >= MAX_ACTIVE_EVENTS:
        ev["active"].pop(0)          # 超管强制：挤掉最老的一条
    pool = weighted_types(era_index)
    used = {str(e.get("type")) for e in ev["active"]}
    excluded = {str(value) for value in exclude_types}
    treasures = list(treasure_names) if treasure_names is not None else sorted(CONTESTABLE)
    if not treasures:
        excluded.add("treasureAppear")
    avail = [t for t in pool if t not in used and t not in excluded]
    if not avail:
        return "", False
    kind = preferred if preferred in avail else avail[rng.randrange(len(avail))]
    spot = _pick_location(plane_data, rng, unavailable_planes)
    if not spot:
        return "", False
    e = make_event(kind, spot, now, world_year, rng, merchant_gongfa)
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
    if kind == "treasureAppear":
        name = str(rng.choice(treasures))
        e["treasureName"] = name
        e["treasure"] = {"name": name, "rarity": "至宝", "desc": "先天至宝择主之争开启。", "power": 15}
        ensure_treasure_contest(e, tianjiao_list=tianjiao_list, now=now, rng=rng)
    if force:
        e["source"] = "admin"
    ev["active"].append(e)
    ev["history"].append(dict(e))
    if len(ev["history"]) > HISTORY_LIMIT:
        ev["history"] = ev["history"][-HISTORY_LIMIT:]
    ev["last_world_year"] = int(world_year)
    ev["stats"][kind] = int(ev["stats"].get(kind, 0)) + 1
    return spawn_text(e), True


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
    ext = doc.ext if isinstance(getattr(doc, "ext", None), dict) else {}
    st = ext.get("plane")
    if not isinstance(st, Mapping):
        return False
    cur = str(st.get("current") or plane.DEFAULT_PLANE)
    if cur != str(e.get("plane")):
        return False
    c = (st.get("coords") or {}).get(cur)
    if not isinstance(c, Mapping):
        return False
    try:
        return int(c.get("x", -1)) == int(e["x"]) and int(c.get("y", -1)) == int(e["y"])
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


def join(ev: dict, uid: str, name: str, doc: Any, now: float) -> tuple[bool, str, int]:
    """返回 (ok, 文案, 修为/血气奖励)。奖励落库由调用方负责。"""
    prune(ev, now)
    live = [e for e in ev["active"] if float(e.get("expires_at") or 0) > now]
    if not live:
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
    merchant = next((e for e in reached if str(e.get("type")) == "merchantVisit"), None)
    if merchant is not None:
        name = str((merchant.get("merchant") or {}).get("name") or "云游商人")
        command = {"矮胖道人": "#矮胖道人", "白须仙翁": "#白须仙翁",
                   "黑衣神秘人": "#黑衣神秘人", "绝美仙子": "#求取 问道签"}.get(name, "#位面大事件")
        action = "求取问道签" if name == "绝美仙子" else "查看限时货单"
        return False, f"你已抵达{name}所在之地，请发送「{command}」{action}。", 0
    generic = [e for e in reached if str(e.get("type")) != TIANMO_LEGACY_TYPE]
    if not generic:
        return False, "万相魔冢需通过专属试炼获取传承，请发送「#进入万相魔冢」，不可使用通用参与奖励。", 0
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
    mins = max(1, int((float(e.get("expires_at") or 0) - now) // 60))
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
        commands = {
            "矮胖道人": "#矮胖道人",
            "白须仙翁": "#白须仙翁",
            "黑衣神秘人": "#黑衣神秘人",
            "绝美仙子": "#求取 问道签",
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
            f"用「#圣战详情」查看战况；发送「{join_command}」加入阵营，再用「#战场行动 行动名」参与。还可投入战资、调查战端并提交战场决议；普通机缘可另用「#参与位面大事件」领取。",
        )
    if kind == TIANMO_LEGACY_TYPE:
        return (
            "万相魔冢开启天魔传承试炼，只有极道天魔可进入；战胜由自身魔念凝成的万灵怨胎，方可获得传承。",
            "抵达后发送「#进入万相魔冢」接受试炼。",
        )
    if kind == "bingziLegacy":
        return (
            "秦门兵图显化，追查蔡族旧事、跟踪月灵公主、辨认石山并以自身之器承接兵道经文；完整传承择优授予，其余参与者可得残卷。",
            "抵达后发送「#秦门兵图」查看步骤并继续传承。",
        )

    introductions = {
        "prodigyRise": "天骄在此地崛起，诸天修士可前来见证并从论道争锋中获得机缘。",
        "forbiddenZone": "禁区异动引发大道征兆；前往异象源点记录变化，切勿把本事件当作禁区副本入口。",
        "worldChange": "天地法则随时代变化显现异象；抵达源点可亲历本次天地变化并领取机缘。",
        "mysteriousRuins": "神秘遗迹现世，前往遗迹坐标进行初步探查并领取机缘。",
        "coordinateClue": "古老石壁显露残缺星纹；抵达后参与本次事件，可获得修为与血气机缘。",
        "wenxianClue": "问仙古碑显化，碑上道纹蕴含问仙线索；抵达后参与本次事件，可获得修为与血气机缘。",
        "emperorLegacy": "大帝传承在此地现世；抵达坐标后参与本次事件，领取相应机缘。",
    }
    return (
        introductions.get(kind, "抵达异象源点，参与本次位面大事件并领取机缘。"),
        "抵达精确坐标后发送「#参与位面大事件」；普通事件每人每场限参与一次。",
    )


def _event_participant_count(e: Mapping) -> int:
    participants = {str(uid) for uid in (e.get("participants") or [])}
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


def board_lines(ev: dict, now: float, world_year: int, era_name: str = "") -> list[str]:
    prune(ev, now)
    lines = [
        "【位面大事件】",
        f"诸天纪年 {world_year} 年" + (f"｜{era_name}" if era_name else ""),
        "【玩法介绍】",
        "时代演化会引发限时异象；事件一般持续 24 小时，同时最多出现 3 个。",
        "跨位面时先发「#穿梭 位面名」，抵达后发「#抵达」；进入目标位面后用「#前往 x,y」赶到事件坐标。",
        "到达坐标后，按每条事件下方的参与方式操作。普通事件用「#参与位面大事件」领取修为与等额血气，每人每场一次；灵宝、商人、圣地大战、秦门兵图和万相魔冢使用专属玩法。",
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
        lines.append(f"  剩余 {_left_text(e, now)}｜已参与 {_event_participant_count(e)} 人")
        lines.append(f"  参与方式：{method}")
    lines.append("--- 最近记录 ---")
    if not ev["history"]:
        lines.append("暂无大事件记录。")
    for e in list(reversed(ev["history"]))[:10]:
        lines.append(f"· {EVENT_NAMES.get(str(e['type']), '未知事件')}｜{e['plane']} › {e['location']}"
                     f"｜纪年 {e.get('world_year', 0)} 年｜{_event_participant_count(e)} 人")
    lines.append("--- 统计 ---")
    stats = ev.get("stats") or {}
    lines.append("累计触发 " + str(sum(int(v) for v in stats.values())) + " 次｜"
                 + ("、".join(f"{EVENT_NAMES.get(k, k)}×{v}" for k, v in stats.items()) or "无"))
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
    rows = list(reversed(ev.get("history") or []))[:max(1, int(limit))]
    if not rows:
        return ["【大事件记录】暂无记录。"]
    return ["【大事件记录】"] + [
        f"· 纪年 {e.get('world_year', 0)} 年｜{EVENT_NAMES.get(str(e['type']), '未知事件')}"
        f"｜{e.get('plane')} › {e.get('location')}（{e.get('x')}, {e.get('y')}）"
        f"｜参与 {_event_participant_count(e)} 人" for e in rows]


def rules_text() -> str:
    return ("位面大事件随时代推进而出现：每 2000 诸天年进行一次触发判定，触发概率为 35%；"
            "同一时间最多有 3 个事件，每个持续 24 小时，记录保留最近 100 条。"
            "先用「#穿梭 位面名」前往目标位面并「#抵达」，再用「#前往 x,y」到达事件坐标。"
            "普通事件发「#参与位面大事件」，每人每场一次；奖励为修为与等额气血，数额随境界、炼体境界和秘境等阶提升。"
            "先天灵宝、云游商人、圣地大战、秦门兵图和万相魔冢须使用事件页列出的专属指令。")


def help_text() -> str:
    return ("「#位面大事件」或「#诸天大事件」查看事件介绍、前往方式、参与方法、最近记录与统计；"
            "「#大事件记录」查看最近 20 条历史；普通事件抵达坐标后用「#参与位面大事件」领取机缘。")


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
        left = max(0, deadline - wy)
        return (f"【帝关烽火 · 叩关第 {due[-1]} 年】\n"
                f"异域战车遮蔽大地，城砖已被鲜血染红，距防守期限尚余 {left} 诸天年。\n"
                f"发「#驰援帝关」迎战，「#帝关战况」查看战局。"), [], True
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
