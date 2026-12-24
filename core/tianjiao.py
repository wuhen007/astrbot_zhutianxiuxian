"""位面天骄（W7-3）：天机寻踪 / 仇恨 / 共享血条 / 贡献榜 / 污损 / 轮回。

原版依据：
- 踪迹与代价 `apps/User/TianjiLocation.js`（30 亿灵石 / 3000 万源石，24 小时有效）
- 个人冷却 90 分钟、陨落 18 小时轮回、被救走 6 小时、仇恨六档 `apps/Boss/BOSS4.js:172-200`
- 污损：败北 20% 污损一件百分比装备（对应属性 -20%），击杀来源或 5000 万灵石+1000 万源石修复
  `BOSS4.js:1632-1727`；贡献榜按对天骄造成的伤害累计 `BOSS4.js:1373-1400`

本移植：
- 天机寻踪费用按原版保留（灵石 30 亿 / 源石 3000 万）；其他历史资源缩放口径不影响本入口
- 天骄共享血条、贡献榜与轮回运行态存 db v17 `tianjiao_state` 单例；玩家侧（踪迹 / 仇恨 / CD / 污损）存 doc.ext
- 一处便利：天骄「在世」时任何玩家都能讨伐，但**必须先有有效踪迹**（#打听天机 或 #神识共享）

当前移植状态（仍有原版差异）：
- 普通讨伐已接入固定胜负进度、护体法宝每日三次、盘古奖励/碎宝、黑皇阵纹、护道人二战、仿制装备触发/掉落与斗字秘战后偷学。
- 轮回恢复初始模板、独立天骄起始装备并递增世数/踪迹代数；养伤、仿制品和护身状态随轮回清理。
- 世界年成长纯逻辑由本模块处理，主入口负责每年调用、持久化、轮回定时恢复与可重试群公告。
- 旅行伏击中的护道人接战、救援和轮回已接入。
- 当前实现与原版静态名单优先；报告提到的独立玩家天骄 JSON 名册在当前原版源码快照中未找到，不作为本轮移植项。
- 天骄求饶是移植版现有扩展；源版普通讨伐中未找到同一触发链。黑皇阵纹的独立原版触发与移植的自动阵纹选择仍有差异。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import copy
import math
import random
import time
from datetime import datetime
from collections.abc import Callable, Mapping
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping

from .player import PlayerDoc
from . import extra_cultivation, motou, wallet

PERSONAL_CD_SECONDS = 90 * 60
REVIVE_SECONDS = 18 * 3600
ESCAPE_SECONDS = 6 * 3600
TRACE_SECONDS = 24 * 3600
REALM_EVENT_TRACE_CHANCE = 0.15
REALM_EVENT_TRACE_SOURCE = "位面事件"
# The original trace generator excludes 仙域、时间长河 and 永恒未知之地.
# This port only has two-dimensional coordinate maps for the following
# original locations; keeping the candidate set reachable prevents a clue from
# pointing at a plane where ``#前往 x,y`` can never be completed.
_REALM_EVENT_TRACE_PLANES = (
    "凡间", "仙界", "下界八域", "遮天位面", "九天十地", "界海",
    "太初星墟", "小阴间", "大阴间", "阳间",
)
MIN_REALM = 32                      # 原版：练气 32（法身境）方可讨伐
TAINT_CHANCE = 0.2                  # 败北污损概率
PROTECTOR_HEAL = 0.15               # 护道人出场：天骄回复 15% 气血
CONTRIB_TOP_BONUS = (0.30, 0.20, 0.10)   # 贡献榜前三额外赏（占基础赏金比例）

COSTS: dict[str, int] = {"灵石": 3_000_000_000, "源石": 30_000_000}
# 原版 BOSS4 每次胜利固定发放 1500 万灵石；本移植的通用货币按
# 1/1000 缩放，因此没有显式赏金字段的原版天骄使用 1.5 万灵石作为
# 终结赏金保底。这样接入 `位面boss列表.json` 后不会把奖励归一化为 0。
DEFAULT_BOUNTY = 15_000
REPAIR_LINGSHI = 50_000
REPAIR_YUANSHI = 10_000

# 原版 HATRED_CONFIG.LEVELS：(档名, 下限, 上限, 逃脱概率, 护道人概率)
HATRED_LEVELS: tuple[tuple[str, int, float, float, float], ...] = (
    ("陌生", 0, 10, 0.10, 0.0),
    ("注意", 11, 30, 0.25, 0.15),
    ("敌视", 31, 60, 0.45, 0.35),
    ("仇恨", 61, 100, 0.65, 0.55),
    ("死敌", 101, 200, 0.80, 0.75),
    ("不死不休", 201, float("inf"), 0.95, 0.90),
)
HATRED_GAIN: dict[str, int] = {"挑战失败": 5, "挑战成功": 20, "击杀": 50, "嘲讽": 3, "护道失败": 30}
PROXY_AMBUSH_CHANCE = {"死敌": 0.20, "不死不休": 0.35}
DUNGEON_AMBUSH_CHANCE = {"仇恨": 0.18, "死敌": 0.28, "不死不休": 0.40}

PLANES = ("下界八域", "九天十地", "界海", "仙域", "太初星墟")
TREASURE_RECOVERY_CHANCE = 0.8


def held_treasures(world: Mapping[str, Any] | None, name: str,
                   valid_treasures: Mapping[str, Any] | None = None) -> list[str]:
    """只从全服唯一 owners 记录读取天骄实际持有的至宝。"""
    owners = world.get("owners", {}) if isinstance(world, Mapping) else {}
    if not isinstance(owners, Mapping) or not str(name or "").strip():
        return []
    owner_uid = f"tianjiao:{name}"
    return [str(treasure) for treasure, owner in owners.items()
            if (isinstance(owner, Mapping) and owner.get("uid") == owner_uid
                and owner.get("name") == name
                and (valid_treasures is None or treasure in valid_treasures))]


def recover_tianjiao_treasure(world: dict[str, Any], name: str, treasure: str,
                              uid: str, player_name: str, now: float) -> bool:
    """归还至宝给真人，仅当唯一归属仍是该天骄时成功。"""
    owners = world.get("owners")
    owner = owners.get(treasure) if isinstance(owners, dict) else None
    if not (isinstance(owner, Mapping) and owner.get("uid") == f"tianjiao:{name}"
            and owner.get("name") == name):
        return False
    owners[treasure] = {"uid": str(uid), "name": str(player_name or uid),
                        "at": float(now), "previous": f"tianjiao:{name}"}
    return True


def assign_tianjiao_treasure(world: dict[str, Any], name: str, treasure: str,
                             now: float) -> bool:
    """Give an NPC a unique treasure only when it is unowned or already theirs."""
    owner_uid = f"tianjiao:{name}"
    owners = world.setdefault("owners", {})
    owner = owners.get(treasure) if isinstance(owners, dict) else None
    if owner:
        if not (isinstance(owner, Mapping) and owner.get("uid") == owner_uid
                and owner.get("name") == name):
            return False
        return True
    owners[treasure] = {"uid": owner_uid, "name": name, "at": float(now)}
    return True


def release_tianjiao_treasure(world: dict[str, Any], name: str, treasure: str) -> bool:
    """轮回释放至宝，仅清除仍归该天骄的唯一归属。"""
    owners = world.get("owners")
    owner = owners.get(treasure) if isinstance(owners, dict) else None
    if not (isinstance(owner, Mapping) and owner.get("uid") == f"tianjiao:{name}"
            and owner.get("name") == name):
        return False
    del owners[treasure]
    return True


# ---------------------------------------------------------------- 仇恨

def hatred_of(doc: Any, name: str) -> int:
    table = doc.ext.get("tianjiao_hatred")
    if not isinstance(table, Mapping):
        return 0
    try:
        return max(0, int(table.get(name, 0) or 0))
    except (TypeError, ValueError):
        return 0


def roll_independent_escape(rng: Any) -> tuple[float, float, bool]:
    """Original travel rule: roll an independent escape chance, then a separate result."""
    chance = min(1.0, max(0.0, float(rng.random())))
    roll = min(1.0, max(0.0, float(rng.random())))
    return chance, roll, roll < chance


def level_of(value: int) -> tuple[str, float, float]:
    """仇恨值 → (档名, 逃脱概率, 护道人概率)。"""
    v = max(0, int(value))
    picked = (HATRED_LEVELS[0][0], HATRED_LEVELS[0][3], HATRED_LEVELS[0][4])
    for name, lo, _hi, escape, protector in HATRED_LEVELS:
        if v >= lo:
            picked = (name, escape, protector)
    return picked


def select_proxy_ambush(doc: Any, tianjiao_list: list[Mapping], world: Mapping | None,
                        now: float, rng: Any) -> dict | None:
    candidates = []
    bosses = world.get("bosses", {}) if isinstance(world, Mapping) else {}
    bosses = bosses if isinstance(bosses, Mapping) else {}
    for row in tianjiao_list:
        name = str(row.get("name") or row.get("名号") or "").strip()
        if not name:
            continue
        hatred = hatred_of(doc, name)
        level = level_of(hatred)[0]
        if level not in PROXY_AMBUSH_CHANCE:
            continue
        raw_boss = bosses.get(name)
        boss = raw_boss if isinstance(raw_boss, Mapping) else {}
        if blocked_until(boss) > float(now) or hp_pct_of(boss) <= 0:
            continue
        candidates.append({"name": name, "hatred": hatred, "level": level})
    if not candidates:
        return None

    total_weight = sum(candidate["hatred"] for candidate in candidates)
    roll = min(1.0, max(0.0, float(rng.random()))) * total_weight
    selected = candidates[-1]
    for candidate in candidates:
        roll -= candidate["hatred"]
        if roll <= 0:
            selected = candidate
            break
    chance = PROXY_AMBUSH_CHANCE[selected["level"]]
    if min(1.0, max(0.0, float(rng.random()))) >= chance:
        return None
    return {**selected, "chance": chance}


def select_dungeon_ambush(doc: Any, tianjiao_list: list[Mapping], world: Mapping | None,
                          now: float, world_year: float, rng: Any) -> dict | None:
    """Original hostile Tianjiao reward interruption after a successful dungeon clear."""
    bosses = world.get("bosses", {}) if isinstance(world, Mapping) else {}
    bosses = bosses if isinstance(bosses, Mapping) else {}
    candidates = []
    for row in tianjiao_list:
        name = str(row.get("name") or row.get("名号") or "").strip()
        if not name:
            continue
        hatred = hatred_of(doc, name)
        level = level_of(hatred)[0]
        if level not in DUNGEON_AMBUSH_CHANCE:
            continue
        boss = bosses.get(name) if isinstance(bosses.get(name), Mapping) else {}
        if boss.get("isAlive") is False or blocked_until(boss) > float(now):
            continue
        try:
            if "currentHP" in boss and float(boss.get("currentHP") or 0) <= 0:
                continue
        except (TypeError, ValueError, OverflowError):
            pass
        unavailable_until = boss.get("unavailableUntil", boss.get("unavailable_until", 0))
        try:
            if float(unavailable_until or 0) > float(now):
                continue
        except (TypeError, ValueError, OverflowError):
            pass
        if hp_pct_of(boss) <= 0:
            continue
        if boss.get("isHealing"):
            setback = boss.get("养伤") if isinstance(boss.get("养伤"), Mapping) else {}
            try:
                healing_until = float(setback.get("untilWorldYear"))
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(healing_until) or healing_until > float(world_year):
                continue
        candidates.append((row, name, hatred, level))
    if not candidates:
        return None
    total = sum(max(1, entry[2]) for entry in candidates)
    roll = min(1.0, max(0.0, float(rng.random()))) * total
    selected = candidates[-1]
    for candidate in candidates:
        roll -= max(1, candidate[2])
        if roll <= 0:
            selected = candidate
            break
    row, name, hatred, level = selected
    chance = DUNGEON_AMBUSH_CHANCE[level]
    if min(1.0, max(0.0, float(rng.random()))) >= chance:
        return None
    return {"row": row, "name": name, "hatred": hatred, "level": level,
            "chance": chance}


def apply_dungeon_sneak_attack(doc: Any, hp_max: int, rng: Any) -> dict[str, int | float]:
    """Original 25%-55% max-HP ambush damage; survival is clamped to one HP."""
    ext = doc.ext if isinstance(getattr(doc, "ext", None), dict) else {}
    doc.ext = ext
    cap = max(1, int(hp_max or ext.get("hp") or 1))
    current = max(1, int(ext.get("hp", 0) or cap))
    rate = 0.25 + min(1.0, max(0.0, float(rng.random()))) * 0.30
    damage = max(1, math.floor(cap * rate))
    remaining = max(1, current - damage)
    ext["hp"] = remaining
    return {"damage": damage, "rate": rate, "remaining_hp": remaining}


def proxy_plunder(items: Mapping[str, int], item_class_of: Callable[[str], str],
                  rng: Any) -> dict[str, int]:
    rate_basis_points = min(
        6_500, 3_500 + math.floor(min(1.0, max(0.0, float(rng.random()))) * 3_001))
    stolen = {}
    for raw_name, raw_qty in items.items():
        name = str(raw_name or "").strip()
        qty = max(0, int(raw_qty or 0))
        if not name or qty <= 0 or not item_class_of(name):
            continue
        stolen[name] = max(1, min(qty, qty * rate_basis_points // 10_000))
    return stolen


def add_hatred(doc: Any, name: str, reason: str) -> tuple[int, int, str]:
    table = doc.ext.get("tianjiao_hatred")
    table = dict(table) if isinstance(table, Mapping) else {}
    old = max(0, int(table.get(name, 0) or 0))
    gain = HATRED_GAIN.get(reason, 5)
    new = old + gain
    table[name] = new
    doc.ext["tianjiao_hatred"] = table
    return old, new, level_of(new)[0]


def clear_hatred(doc: Any, name: str) -> int:
    table = doc.ext.get("tianjiao_hatred")
    if not isinstance(table, Mapping) or name not in table:
        return 0
    table = dict(table)
    removed = int(table.pop(name, 0) or 0)
    doc.ext["tianjiao_hatred"] = table
    return removed


# ---------------------------------------------------------------- 踪迹

def _trace_expiry(trace: Mapping[str, Any]) -> float:
    """Read legacy personal and RealmEvents trace expiry fields as seconds."""
    key = "expires" if "expires" in trace else (
        "expiresAt" if "expiresAt" in trace else "expires_at")
    raw = trace.get(key, 0)
    try:
        value = float(raw or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    # JavaScript ``expiresAt`` snapshots are milliseconds.  Keep a lower
    # synthetic-test threshold as well: old fixtures may use an early Unix
    # date below the present-day 1e11 boundary.
    if key == "expiresAt" and value > 10_000_000_000:
        return value / 1000.0
    return value / 1000.0 if value > 100_000_000_000 else value


def _trace_matches_generation(trace: Mapping[str, Any], tianjiao: Mapping[str, Any] | None) -> bool:
    """Reject a trace from a previous Tianjiao reincarnation when versions exist."""
    if not isinstance(tianjiao, Mapping):
        return True
    trace_life = trace.get("reincarnation")
    trace_version = trace.get("traceVersion")
    current_life = tianjiao.get("reincarnation", tianjiao.get("轮回世数"))
    current_version = tianjiao.get("traceVersion", tianjiao.get("踪迹代数"))
    # Original JS treats omitted generation fields as zero.  Keeping that
    # rule matters after a Tianjiao has reincarnated: a legacy trace without
    # metadata must not survive into the new generation.  If both sides have
    # no generation data at all, retain compatibility with old saves.
    if trace_life is None and trace_version is None and current_life is None and current_version is None:
        return True
    # The canonical 13-row content table predates reincarnation metadata.  It
    # represents the initial generation (life/version 0); only a trace carrying
    # non-zero generation data can be rejected before the runtime profile is
    # initialized.  Once a boss profile exists, its fields are merged by the
    # main handler and the normal exact-match checks below apply.
    if current_life is None and current_version is None:
        try:
            return int(trace_life or 0) == 0 and int(trace_version or 0) == 0
        except (TypeError, ValueError, OverflowError):
            return False
    if current_life is not None:
        try:
            if int(trace_life or 0) != int(current_life or 0):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
    elif trace_life is not None:
        # A trace carries a life number but the current roster does not; the
        # current generation is unknown, so it cannot be treated as current.
        return False
    if current_version is not None:
        try:
            if int(trace_version or 0) != int(current_version or 0):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
    elif trace_version is not None:
        return False
    return True


def trace_of(doc: Any, name: str, now: float,
             tianjiao: Mapping[str, Any] | None = None) -> dict | None:
    table = doc.ext.get("tianjiao_trace")
    if not isinstance(table, Mapping):
        return None
    row = table.get(name)
    if not isinstance(row, Mapping):
        return None
    try:
        if _trace_expiry(row) <= now or not _trace_matches_generation(row, tianjiao):
            return None
    except (TypeError, ValueError):
        return None
    return dict(row)


def public_trace_of(world: Mapping[str, Any] | None, name: str, now: float,
                    tianjiao: Mapping[str, Any] | None = None) -> dict | None:
    """Find a current public trace attached to an active/history realm event.

    Original BOSS4 falls back to `event.tianjiaoTrace` when a player has no
    personal trace. This helper intentionally does not copy it to the player
    document, preserving the original distinction between public and paid clues.
    """
    if not isinstance(world, Mapping) or not str(name or "").strip():
        return None
    realm = world.get("realm_event") if isinstance(world.get("realm_event"), Mapping) else world
    if not isinstance(realm, Mapping):
        return None
    rows: list[Mapping[str, Any]] = []
    # BOSS4.getAvailableTianjiaoTrace only considers currently active events;
    # a history snapshot must not keep a public clue usable after the event is
    # closed, even if the 24-hour trace timestamp has not elapsed yet.
    values = realm.get("active") or realm.get("activeEvents") or ()
    if isinstance(values, (list, tuple)):
        rows.extend(row for row in reversed(values) if isinstance(row, Mapping))
    for event in rows:
        trace = event.get("tianjiaoTrace")
        if not isinstance(trace, Mapping):
            continue
        if str(trace.get("name") or trace.get("名号") or "") != str(name):
            continue
        try:
            event_expires = _trace_expiry(event)
        except (TypeError, ValueError, OverflowError):
            event_expires = 0.0
        if event_expires and event_expires <= float(now):
            continue
        if _trace_expiry(trace) <= float(now) or not _trace_matches_generation(trace, tianjiao):
            continue
        return dict(trace)
    return None


def available_trace(doc: Any, name: str, now: float,
                    *, world: Mapping[str, Any] | None = None,
                    tianjiao: Mapping[str, Any] | None = None) -> dict | None:
    """Return personal trace first, then a public RealmEvents trace."""
    return trace_of(doc, name, now, tianjiao) or public_trace_of(world, name, now, tianjiao)


def has_ideal_authority(doc: Any) -> bool:
    """Whether the Suiyun "理想" seal is unlocked for this player."""
    try:
        from . import suiyun
        state = suiyun.state_of(doc)
    except Exception:
        raw = (getattr(doc, "ext", {}) or {}).get("suiyun")
        state = raw if isinstance(raw, Mapping) else None
    seals = state.get("seals") if isinstance(state, Mapping) else None
    return isinstance(seals, Mapping) and "理想" in seals


def make_trace(name: str, rng: random.Random, now: float,
               tianjiao: Mapping[str, Any] | None = None,
               plane_data: Mapping[str, Any] | None = None) -> dict:
    """Create a personal 24-hour trace with original generation metadata.

    A maintained player roster may carry a preferred plane and the canonical
    roster uses either Chinese or normalized field names. When location data is
    available, choose a real site and coordinate; legacy callers without a
    content table retain the old coordinate fallback for save compatibility.
    """
    preferred = ""
    if isinstance(tianjiao, Mapping):
        raw_plane = tianjiao.get("plane") or tianjiao.get("位面") or ""
        preferred = str(raw_plane)
        if preferred not in _REALM_EVENT_TRACE_PLANES:
            # Canonical 位面boss列表 stores the original numeric location id;
            # map it through the maintained plane table before falling back to
            # a random reachable location (2→遮天位面, 2.5→九天十地, etc.).
            try:
                from . import plane as plane_mod
                mapped = plane_mod.original_name(raw_plane)
            except (AttributeError, TypeError, ValueError, OverflowError):
                mapped = ""
            preferred = mapped if mapped in _REALM_EVENT_TRACE_PLANES else ""
    allowed = list(_REALM_EVENT_TRACE_PLANES)
    candidates = [preferred] if preferred in allowed else []
    candidates.extend(value for value in allowed if value not in candidates)
    plane_name = candidates[rng.randrange(len(candidates))] if candidates else rng.choice(PLANES)
    location_name = ""
    if isinstance(plane_data, Mapping):
        sites = []
        for candidate in candidates:
            entry = plane_data.get(candidate)
            values = entry.get("locations") if isinstance(entry, Mapping) else None
            rows = [row for row in (values or ())
                    if isinstance(row, Mapping) and str(row.get("type") or "") == "site"]
            if rows:
                plane_name = candidate
                sites = rows
                break
        if sites:
            site = sites[rng.randrange(len(sites))]
            bounds = site.get("bounds") if isinstance(site.get("bounds"), Mapping) else {}
            try:
                x = int(bounds.get("x1", 0)) + rng.randrange(
                    int(bounds.get("x2", 0)) - int(bounds.get("x1", 0)) + 1)
                y = int(bounds.get("y1", 0)) + rng.randrange(
                    int(bounds.get("y2", 0)) - int(bounds.get("y1", 0)) + 1)
                location_name = str(site.get("name") or "无名之地")
            except (TypeError, ValueError, OverflowError):
                x, y = rng.randint(-40, 40), rng.randint(-40, 40)
        else:
            x, y = rng.randint(-40, 40), rng.randint(-40, 40)
    else:
        x, y = rng.randint(-40, 40), rng.randint(-40, 40)
    trace = {
        "plane": plane_name, "location": location_name,
        "x": x, "y": y,
        "expires": now + TRACE_SECONDS, "source": "天机寻踪",
    }
    if isinstance(tianjiao, Mapping):
        trace["reincarnation"] = int(
            tianjiao.get("reincarnation", tianjiao.get("轮回世数", 0)) or 0)
        trace["traceVersion"] = int(
            tianjiao.get("traceVersion", tianjiao.get("踪迹代数", 0)) or 0)
    return trace


def roll_realm_event_trace(
        tianjiao_rows: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...],
        event: Mapping[str, Any], *, now: float,
        rng: Any = random, chance: float = REALM_EVENT_TRACE_CHANCE,
        plane_data: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """Roll the original 15% public tianjiao trace attached to a realm event.

    The returned value mirrors ``model/tianjiaoGrowth.js::createTianjiaoTrace``:
    it names the NPC, points at a reachable realm location, records the source and
    life/version, and expires after 24 hours. This is a pure helper; callers own
    adding the trace to event payload/state and persistence.
    """
    try:
        probability = min(1.0, max(0.0, float(chance)))
    except (TypeError, ValueError, OverflowError):
        probability = REALM_EVENT_TRACE_CHANCE
    if not tianjiao_rows or rng.random() >= probability:
        return None

    candidates = [row for row in tianjiao_rows if isinstance(row, Mapping)
                  and str(row.get("name") or row.get("名号") or "").strip()]
    if not candidates:
        return None
    npc = candidates[min(len(candidates) - 1,
                         int(rng.random() * len(candidates)))]

    from . import plane as plane_mod

    requested_plane = str(event.get("plane") or event.get("sourcePlane") or "")
    plane_name = requested_plane if requested_plane in _REALM_EVENT_TRACE_PLANES else ""
    location_name = str(event.get("location") or "") if plane_name else ""
    try:
        x = int(event.get("x", (event.get("coordinate") or {}).get("x")))
        y = int(event.get("y", (event.get("coordinate") or {}).get("y")))
    except (TypeError, ValueError, OverflowError, AttributeError):
        x = y = None

    if not plane_name or x is None or y is None or not location_name:
        if not isinstance(plane_data, Mapping):
            return None
        allowed = [name for name in _REALM_EVENT_TRACE_PLANES
                   if name in plane_data
                   and plane_mod.sites_of(plane_data, name)]
        if not allowed:
            return None
        plane_name = allowed[min(len(allowed) - 1,
                                 int(rng.random() * len(allowed)))]
        sites = plane_mod.sites_of(plane_data, plane_name)
        site = sites[min(len(sites) - 1, int(rng.random() * len(sites)))]
        coordinate = plane_mod.random_coord(site, rng)
        location_name = str(site.get("name") or "无名之地")
        x, y = int(coordinate["x"]), int(coordinate["y"])

    return {
        "name": str(npc.get("name") or npc.get("名号")),
        "plane": plane_name,
        "location": location_name,
        "coordinate": {"x": int(x), "y": int(y)},
        "source": REALM_EVENT_TRACE_SOURCE,
        "reincarnation": int(npc.get("reincarnation", npc.get("轮回世数", 0)) or 0),
        "traceVersion": int(npc.get("traceVersion", npc.get("踪迹代数", 0)) or 0),
        "foundAt": float(now),
        "expiresAt": float(now) + TRACE_SECONDS,
    }


def set_trace(doc: Any, name: str, trace: Mapping) -> None:
    table = doc.ext.get("tianjiao_trace")
    table = dict(table) if isinstance(table, Mapping) else {}
    table[name] = dict(trace)
    doc.ext["tianjiao_trace"] = table


def format_trace(trace: Mapping) -> str:
    coordinate = trace.get("coordinate") if isinstance(trace.get("coordinate"), Mapping) else trace
    try:
        x = int(coordinate.get("x", 0))
    except (TypeError, ValueError, OverflowError):
        x = 0
    try:
        y = int(coordinate.get("y", 0))
    except (TypeError, ValueError, OverflowError):
        y = 0
    plane = str(trace.get("plane") or "?")
    location = str(trace.get("location") or "")
    suffix = f"·{location}" if location else ""
    return f"{plane}{suffix}（坐标 {x},{y}）"


def trace_expiry(trace: Mapping) -> float:
    """Return a trace expiry timestamp in seconds for legacy/new schemas."""
    return _trace_expiry(trace)


def trace_left(trace: Mapping, now: float) -> int:
    return max(0, int((trace_expiry(trace) - now) // 60))


# ---------------------------------------------------------------- 个人冷却

def cooldown_left(doc: Any, now: float, cd_mult: float = 1.0) -> int:
    """个人冷却剩余秒数；cd_mult < 1 为道法卡等减免（W7-4）。"""
    try:
        last = float(doc.ext.get("tianjiao_cd") or 0)
    except (TypeError, ValueError):
        last = 0.0
    span = PERSONAL_CD_SECONDS * min(1.0, max(0.1, float(cd_mult)))
    return max(0, int(last + span - now))


def mark_fight(doc: Any, now: float) -> None:
    doc.ext["tianjiao_cd"] = float(now)


# ---------------------------------------------------------------- 世界状态（天骄共享血条）

def world_default() -> dict[str, Any]:
    return {"enabled": True, "bosses": {}}


def world_ensure(value: Mapping | None) -> dict[str, Any]:
    state = dict(value or {})
    state.setdefault("enabled", True)
    bosses = state.get("bosses")
    state["bosses"] = dict(bosses) if isinstance(bosses, Mapping) else {}
    return state


def boss_of(state: dict, name: str) -> dict:
    row = state["bosses"].get(name)
    if not isinstance(row, Mapping):
        row = {}
    else:
        row = dict(row)
    row.setdefault("hp_pct", 1.0)
    row.setdefault("alive_until", 0.0)      # 轮回归来时间（>now 表示不在世）
    row.setdefault("escaped_until", 0.0)    # 被护道人救走
    row.setdefault("contrib", {})
    row.setdefault("kills", 0)
    row.setdefault("last_killer", "")
    if not isinstance(row.get("contrib"), Mapping):
        row["contrib"] = {}
    state["bosses"][name] = row
    return row


def blocked_until(boss: Mapping) -> float:
    try:
        return max(float(boss.get("alive_until") or 0), float(boss.get("escaped_until") or 0))
    except (TypeError, ValueError):
        return 0.0


def status_of(boss: Mapping, now: float) -> str:
    until = blocked_until(boss)
    if until <= now:
        return "在世"
    left = int(until - now)
    if float(boss.get("alive_until") or 0) >= float(boss.get("escaped_until") or 0):
        return f"轮回中（{left // 3600} 小时 {left % 3600 // 60} 分后归来）"
    return f"失踪（被护道人救走，{left // 3600} 小时 {left % 3600 // 60} 分后再现）"


def hp_pct_of(boss: Mapping) -> float:
    try:
        return min(1.0, max(0.0, float(boss.get("hp_pct", 1.0))))
    except (TypeError, ValueError):
        return 1.0


def add_contribution(boss: dict, uid: str, damage: int) -> int:
    contrib = dict(boss.get("contrib") or {})
    try:
        total = int(contrib.get(uid, 0) or 0) + max(0, int(damage))
    except (TypeError, ValueError):
        total = max(0, int(damage))
    contrib[uid] = total
    boss["contrib"] = contrib
    return total


def ranking(boss: Mapping, limit: int = 10) -> list[tuple[str, int]]:
    contrib = boss.get("contrib")
    if not isinstance(contrib, Mapping):
        return []
    rows = []
    for uid, value in contrib.items():
        try:
            rows.append((str(uid), int(value or 0)))
        except (TypeError, ValueError):
            continue
    rows.sort(key=lambda x: (-x[1], x[0]))
    return rows[:limit]


REINCARNATION_TEMPLATE_FIELDS = frozenset({
    "境界", "realm", "level_id", "Physique_id", "mijinglevel_id", "xiangulevel_id",
    "huafenlevel_id", "攻击", "atk", "防御", "defense", "当前血量", "血量上限", "hp",
    "暴击率", "暴击伤害", "速度", "闪避率", "首次闪避", "闪避增攻", "闪避增攻上限",
    "灵根", "学习的功法",
})
REINCARNATION_RESET_FIELDS = (
    "攻击加成", "防御加成", "生命加成", "吞噬本源次数", "吞噬本源记录", "公开踪迹",
    "isHealing", "养伤", "下次自强倍率", "下次证道阻断", "护身法宝已碎",
    "护体法宝触发日", "护体法宝当日次数", "本世败绩", "参悟仿制",
)
REINCARNATION_PREFIXES = ("紫微", "星墟", "北斗", "天外", "轮回", "太初", "九霄", "万古")
REINCARNATION_SUFFIXES = ("转世身", "归来者", "道胎", "新生", "轮回子", "再世身")
INDEPENDENT_TIANJIAO_PLANES = frozenset({2.0, 2.5, 7.0})

ESCAPE_TREASURES = {
    "猪咪岁岁": "替身猪偶·九命不灭",
    "金翅小鹏王": "鲲鹏翅·血影遁",
    "华云飞": "一念花开·替身笺",
    "王腾": "乱古帝符·虚空替命",
    "霸王浑战": "霸血焚天·紫血替身",
    "十冠王天子": "世界树枝·替劫叶",
    "鹤无双": "不朽王座·虚影遁",
    "逍遥子": "鲲鹏极速·扶摇遁",
    "武疯子": "七死身·光阴替命",
    "谪仙": "仙古玉笛·祭灵替劫",
    "六冠王宁川": "万灵天图·替命道纹",
    "伊轻舞": "八德宝轮·广寒月影",
    "元古": "元光转生轮·皇血替身",
}
PANGU_TALISMAN_SHATTER_CHANCE = 0.30
TALISMAN_DAILY_LIMIT = 3
TIANJIAO_HEALING_YEARS = 1_000
TIANJIAO_HEALING_RECOVERY = 20


def escape_treasure_name(name: str) -> str:
    return ESCAPE_TREASURES.get(str(name or ""), "神秘保命法宝")


def roll_protective_talisman(status: dict, tianjiao_name: str, now: float, rng: Any) -> dict[str, Any]:
    """Resolve the original once-per-day, three-charge talisman save. Mutates status."""
    if status.get("护身法宝已碎"):
        return {"triggered": False, "reason": "shattered", "chance": 0.0}

    day_key = datetime.fromtimestamp(float(now)).strftime("%Y-%m-%d")
    if status.get("护体法宝触发日") != day_key:
        status["护体法宝触发日"] = day_key
        status["护体法宝当日次数"] = 0
    try:
        used = max(0, int(status.get("护体法宝当日次数", 0) or 0))
    except (TypeError, ValueError, OverflowError):
        used = 0
    if used >= TALISMAN_DAILY_LIMIT:
        return {"triggered": False, "reason": "daily_limit", "chance": 0.0, "used": used}

    try:
        hp_pct = min(100.0, max(0.0, float(status.get("currentHP", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        hp_pct = 0.0
    chance = min(0.65, 0.10 + max(0.0, (50.0 - hp_pct) / 50.0) * 0.55)
    if float(rng.random()) > chance:
        return {"triggered": False, "reason": "roll_failed", "chance": chance, "used": used}

    # The original picks its dialogue before rolling the 10–20 point recovery.
    dialogue_index = min(3, int(float(rng.random()) * 4))
    recovered = 10 + min(10, int(float(rng.random()) * 11))
    new_hp = min(100.0, hp_pct + recovered)
    status["currentHP"] = int(new_hp) if new_hp.is_integer() else new_hp
    status["护体法宝当日次数"] = used + 1
    return {"triggered": True, "reason": "triggered", "chance": chance,
            "recovered": recovered, "current_hp": status["currentHP"],
            "used": used + 1, "dialogue_index": dialogue_index,
            "treasure": escape_treasure_name(tianjiao_name)}


def try_pangu_shatter_talisman(status: dict, active: bool, rng: Any) -> bool:
    """Original 30% Pangu chance to permanently break this life’s escape talisman."""
    if not active or status.get("护身法宝已碎"):
        return False
    if float(rng.random()) >= PANGU_TALISMAN_SHATTER_CHANCE:
        return False
    status["护身法宝已碎"] = True
    return True


def protector_profile(tianjiao_name: str, rng: Any) -> dict[str, Any]:
    """Generate the fixed-original protector combat profile (multiplier 50–100)."""
    multiplier = 50 + min(50, int(float(rng.random()) * 51))
    attack_base = 10_000_000_000 + 1_600_000_000 + 1_500_000_000
    defense_base = 10_000_000_000 + 16_500_000_000 + 150_000_000
    hp_base = 20_000_000_000 + 33_500_000_000 + 150_000_000
    name_map = {
        "猪咪岁岁": "猪家护道老祖·猪惊天",
        "王家老祖·猪百万": "王家太上护道·猪霸天",
        "金翅小鹏王": "鹏族大圣护道·鹏万里",
        "金翅大鹏长老·鹏九霄": "鹏族不朽护道·鹏啸天",
        "华云飞": "云飞护道仙·云中君",
        "星峰太上长老·墨云": "星峰护道尊者·墨无极",
        "王腾": "王家护道圣·王天帝",
        "北原王家长老·王靖海": "北原王家护道·王苍穹",
        "霸王浑战": "霸体护道人·浑天圣祖",
        "霸体祖星长老·苍战": "祖星护道尊者·苍天霸皇",
        "十冠王天子": "十冠王护道圣·世无双",
        "仙古遗地长老·十方": "仙古护道长老·十方禁忌",
        "鹤无双": "鹤族护道仙·鹤凌云",
        "异域不朽客·鹤青冥": "异域护道不朽·鹤破虚",
        "逍遥子": "故友·无涯散仙",
        "武疯子": "武皇一脉大能·黎九霄",
        "谪仙": "仙古遗脉护道者·曲无尘",
        "六冠王宁川": "宁族护道神·宁天图",
        "伊轻舞": "广寒宫太上长老·月寒衣",
        "元古": "元皇湖古圣·元玄",
    }
    hp = hp_base * multiplier
    return {
        "名号": name_map.get(tianjiao_name, f"{tianjiao_name}的护道人"),
        "境界": "护道者", "level_id": 64, "exp": 100_000_000_000 * multiplier,
        "攻击": attack_base * multiplier, "防御": defense_base * multiplier,
        "血量上限": hp, "当前血量": hp, "暴击率": 3.0, "暴击伤害": 3.5,
        "灵根": {"name": "护道灵根", "法球倍率": 1.8},
        "学习的功法": ["护道圣诀", "天罡战气", "不灭金身"],
    }


def register_tianjiao_defeat(tianjiao: dict, status: dict, world_year: float,
                             rng: Any) -> dict[str, Any]:
    """Record every defeat; every third nonlethal defeat can cause the original 1,000-year setback."""
    try:
        defeats = max(0, int(float(status.get("本世败绩", 0) or 0))) + 1
    except (TypeError, ValueError, OverflowError):
        defeats = 1
    status["本世败绩"] = defeats
    try:
        current_hp = float(status.get("currentHP", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        current_hp = 0.0
    if status.get("isHealing") or defeats % 3 != 0 or current_hp <= 0:
        return {"defeats": defeats, "setback": None}

    roll = float(rng.random())
    if defeats <= 3:
        kind = "轻伤" if roll < 0.7 else "道心受创" if roll < 0.95 else "道心破碎"
    elif defeats <= 6:
        kind = "轻伤" if roll < 0.4 else "道心受创" if roll < 0.85 else "道心破碎"
    else:
        kind = "轻伤" if roll < 0.2 else "道心受创" if roll < 0.7 else "道心破碎"
    try:
        year = float(world_year or 0)
    except (TypeError, ValueError, OverflowError):
        year = 0.0
    setback = {"type": kind, "startedAtWorldYear": year,
               "untilWorldYear": year + TIANJIAO_HEALING_YEARS}
    status["养伤"] = setback
    status["isHealing"] = True
    if kind == "道心受创":
        status["下次自强倍率"] = 0.7
    elif kind == "道心破碎":
        status["下次自强倍率"] = 0.5
        status["下次证道阻断"] = True

    lost_growth = None
    if kind == "道心破碎":
        candidates = [field for field in ("攻击加成", "防御加成", "生命加成")
                      if float(tianjiao.get(field, 0) or 0) > 0]
        if candidates:
            index = min(len(candidates) - 1, int(float(rng.random()) * len(candidates)))
            field = candidates[index]
            tianjiao[field] = max(0, math.trunc(float(tianjiao[field]) * 0.9))
            lost_growth = f"{field}因道心崩裂衰退10%"
    try:
        tianjiao["踪迹代数"] = max(0, int(float(tianjiao.get("踪迹代数", 0) or 0))) + 1
    except (TypeError, ValueError, OverflowError):
        tianjiao["踪迹代数"] = 1
    tianjiao.pop("公开踪迹", None)
    return {"defeats": defeats, "setback": {**setback, "lostGrowth": lost_growth}}


def recover_tianjiao_from_setback(status: dict, world_year: float) -> dict[str, Any] | None:
    """Resolve the original healing window and its 20-point recovery."""
    if not status.get("isHealing"):
        return None
    setback = status.get("养伤")
    if not isinstance(setback, Mapping):
        return None
    try:
        year = float(world_year)
        until = float(setback.get("untilWorldYear"))
    except (TypeError, ValueError, OverflowError):
        return None
    if until > year:
        return None
    kind = str(setback.get("type") or "")
    try:
        hp = float(status.get("currentHP", 1) or 1)
    except (TypeError, ValueError, OverflowError):
        hp = 1.0
    status["currentHP"] = min(100.0, max(1.0, hp) + TIANJIAO_HEALING_RECOVERY)
    status["isHealing"] = False
    status.pop("养伤", None)
    return {"type": kind, "currentHP": status["currentHP"]}
STARTER_TIANJIAO_EQUIPMENT = {
    "武器": "烂铁匕首", "护具": "破铜护具", "法宝": "廉价炮仗", "帝兵": "废铁",
}


def is_independent_tianjiao(row: Mapping) -> bool:
    try:
        return float(row.get("位面")) in INDEPENDENT_TIANJIAO_PLANES
    except (TypeError, ValueError, OverflowError):
        return False


def starter_equipment_fallback() -> dict[str, dict[str, Any]]:
    return {
        slot: {"name": name, "class": "装备", "type": slot,
               "atk": 0, "def": 0, "HP": 0, "bao": 0, "全属性": 0}
        for slot, name in STARTER_TIANJIAO_EQUIPMENT.items()
    }


def try_create_imitation(doc: PlayerDoc, boss: dict, tianjiao_name: str,
                         item_lookup: Callable[[str], Mapping | None], now: float,
                         rng: Any) -> dict | None:
    """Let a Tianjiao copy one equipped percentage item after defeating its wearer."""
    profile = boss.get("profile")
    if not isinstance(profile, dict) or profile.get("参悟仿制"):
        return None
    daily = doc.ext.get("tianjiao_imitation_daily")
    daily = dict(daily) if isinstance(daily, Mapping) else {}
    try:
        last = float(daily.get(tianjiao_name, 0) or 0)
    except (TypeError, ValueError, OverflowError):
        last = 0.0
    if last > 0 and float(now) - last < 24 * 3600:
        return None

    candidates: list[tuple[str, str, dict[str, float]]] = []
    equipped = doc.ext.get("equipment")
    equipped = equipped if isinstance(equipped, Mapping) else {}
    for slot in ("武器", "护具", "法宝"):
        raw_name = equipped.get(slot)
        item_name = str(raw_name.get("name") if isinstance(raw_name, Mapping) else raw_name or "").strip()
        item = item_lookup(item_name) if item_name else None
        attrs = item.get("归一属性") if isinstance(item, Mapping) else None
        percentages = attrs.get("百分比") if isinstance(attrs, Mapping) else None
        if not isinstance(percentages, Mapping):
            continue
        copied: dict[str, float] = {}
        for key, value in percentages.items():
            try:
                amount = round(float(value) * 0.6, 4)
            except (TypeError, ValueError, OverflowError):
                continue
            if amount > 0:
                copied[str(key)] = amount
        if copied:
            candidates.append((slot, item_name, copied))
    if not candidates or min(1.0, max(0.0, float(rng.random()))) >= 0.12:
        return None

    index = min(len(candidates) - 1,
                int(min(1.0 - math.ulp(1.0), max(0.0, float(rng.random()))) * len(candidates)))
    slot, source_name, copied = candidates[index]
    imitation = {
        "仿制名": f"仿·{source_name}", "来源装备名": source_name, "槽位": slot,
        "来源QQ": str(doc.uid), "来源名号": str(doc.name or doc.uid),
        "天骄": str(tianjiao_name), "时间": float(now), "词条": copied,
    }
    profile["参悟仿制"] = imitation
    daily[tianjiao_name] = float(now)
    doc.ext["tianjiao_imitation_daily"] = daily
    return copy.deepcopy(imitation)


def refeed_imitation(doc: PlayerDoc, source_name: str, inventory: Mapping[str, Any],
                     item_lookup: Callable[[str], Mapping | None]) -> tuple[bool, str, dict[str, Any]]:
    """Return half of one owned imitation's copied ratios to its equipped source item."""
    source_name = str(source_name or "").strip()
    if not source_name:
        return False, "格式：#反哺炼化 装备名。", {}

    private = doc.ext.get("tianjiao_private_equipment")
    private = private if isinstance(private, dict) else {}
    inventory = inventory if isinstance(inventory, Mapping) else {}
    equipped = doc.ext.get("equipment")
    equipped = equipped if isinstance(equipped, Mapping) else {}
    is_equipped = any(
        str(value.get("name") or "") == source_name if isinstance(value, Mapping)
        else str(value or "") == source_name
        for value in equipped.values()
    )
    if not is_equipped:
        return False, f"请先穿戴本体装备「{source_name}」，才能反哺炼化。", {}

    imitation_name = ""
    imitation: Mapping | None = None
    for name, card in private.items():
        if not isinstance(card, Mapping):
            continue
        data = card.get("参悟仿制")
        if not isinstance(data, Mapping) or str(data.get("来源装备名") or "") != source_name:
            continue
        try:
            count = int(inventory.get(str(name), 0) or 0)
        except (TypeError, ValueError, OverflowError):
            count = 0
        if count > 0:
            imitation_name = str(name)
            imitation = data
            break
    if not imitation:
        return False, f"纳戒中没有「{source_name}」的参悟仿制装备。", {}

    card = item_lookup(source_name)
    if not isinstance(card, Mapping):
        return False, f"找不到本体装备「{source_name}」的属性档案。", {}
    copied = imitation.get("词条")
    if not isinstance(copied, Mapping):
        return False, "仿制装备的词条记录不完整，未消耗物品。", {}
    existing_attr = card.get("归一属性")
    existing_attr = dict(existing_attr) if isinstance(existing_attr, Mapping) else {}
    ratios = existing_attr.get("百分比")
    ratios = dict(ratios) if isinstance(ratios, Mapping) else {}

    returned: dict[str, float] = {}
    for key, value in copied.items():
        try:
            amount = math.floor(float(value) * 0.5 * 10_000 + 0.5) / 10_000
        except (TypeError, ValueError, OverflowError):
            continue
        if amount > 0:
            ratios[str(key)] = float(ratios.get(str(key), 0) or 0) + amount
            returned[str(key)] = amount
    if not returned:
        return False, "仿制词条没有可返还的正向增益，物品未消耗。", {}

    updated = dict(card)
    existing_attr["百分比"] = ratios
    updated["归一属性"] = existing_attr
    private[source_name] = updated
    if int(inventory.get(imitation_name, 0) or 0) <= 1:
        private.pop(imitation_name, None)
    doc.ext["tianjiao_private_equipment"] = private
    rendered = "、".join(f"{key} +{amount:.4f}" for key, amount in returned.items())
    return True, f"【反哺炼化】「{imitation_name}」道韵归还「{source_name}」：{rendered}。", {
        "imitation_name": imitation_name, "returned": returned, "item": updated,
    }


def imitation_item_card(imitation: Mapping, owner_uid: str) -> dict[str, Any]:
    name = str(imitation.get("仿制名") or "仿·参悟装备")
    slot = str(imitation.get("槽位") or "武器")
    stats = imitation.get("词条") if isinstance(imitation.get("词条"), Mapping) else {}
    def value(*keys: str) -> float:
        for key in keys:
            try:
                return max(0.0, float(stats.get(key, 0) or 0))
            except (TypeError, ValueError, OverflowError):
                continue
        return 0.0
    copied = copy.deepcopy(dict(imitation))
    return {
        "name": name, "class": "装备", "type": slot, "品阶": "参悟仿制",
        "参悟仿制": copied, "author_name": str(owner_uid), "绑定者": str(owner_uid),
        "atk": value("atk", "攻击"), "def": value("def", "防御"),
        "HP": value("HP", "血量", "生命"), "bao": 0.0,
        "全属性": value("全属性"), "数量": 1, "islockd": 1,
        "归一属性": {"百分比": copy.deepcopy(dict(stats))},
    }


def _initial_profile(boss: dict, source_row: Mapping) -> dict:
    profile = copy.deepcopy(dict(source_row))
    stored_template = source_row.get("初始模板")
    if isinstance(stored_template, Mapping):
        template = copy.deepcopy(dict(stored_template))
    else:
        template = {key: copy.deepcopy(value) for key, value in source_row.items()
                    if key in REINCARNATION_TEMPLATE_FIELDS}
    boss.setdefault("initial_template", template)
    if "装备" in source_row:
        boss.setdefault("initial_equipment", copy.deepcopy(source_row["装备"]))
    boss["profile"] = profile
    return profile


def runtime_row(source_row: Mapping, boss: dict) -> dict:
    """Return the saved reincarnation profile, initializing legacy boss state once."""
    profile = boss.get("profile")
    if not isinstance(profile, dict):
        profile = _initial_profile(boss, source_row)
    if not isinstance(boss.get("initial_template"), Mapping):
        stored_template = source_row.get("初始模板")
        boss["initial_template"] = (
            copy.deepcopy(dict(stored_template)) if isinstance(stored_template, Mapping)
            else {key: copy.deepcopy(value) for key, value in source_row.items()
                 if key in REINCARNATION_TEMPLATE_FIELDS}
        )
    if "装备" in source_row and "initial_equipment" not in boss:
        boss["initial_equipment"] = copy.deepcopy(source_row["装备"])
    row = copy.deepcopy(profile)
    # The compact Python catalog adds these aliases after adapting legacy JSON rows.
    if "mijinglevel_id" in row:
        try:
            row["realm"] = int(row["mijinglevel_id"])
        except (TypeError, ValueError, OverflowError):
            pass
    if "攻击" in row:
        row["atk"] = row["攻击"]
    if "防御" in row:
        row["defense"] = row["防御"]
    if "血量上限" in row:
        row["hp"] = row["血量上限"]
    return row


def roll_contribution_rewards(boss: Mapping, tianjiao: Mapping, killer_uid: str,
                              rng: Any) -> dict[str, dict[str, int]]:
    """Roll original contribution drops and the killer's 50% bonus drop batch."""
    drops = [item for item in (tianjiao.get("掉落物") or []) if isinstance(item, Mapping)]
    base = [item for item in drops if _drop_probability(item.get("概率")) >= 0.5]
    rare = [item for item in drops if _drop_probability(item.get("概率")) < 0.5]
    ranked = ranking(boss, max(10, len(boss.get("contrib") or {})))
    rewards: dict[str, dict[str, int]] = {}

    def random_index(length: int) -> int:
        value = min(1.0 - math.ulp(1.0), max(0.0, float(rng.random())))
        return min(length - 1, int(value * length))

    def give(uid: str, count: int) -> None:
        if count <= 0:
            return
        got: dict[str, int] = {}
        has_dropped = False
        for _ in range(count):
            pool = rare if float(rng.random()) < 0.7 else base
            if not pool:
                pool = base if base else rare
            if not pool:
                continue
            item = pool[random_index(len(pool))]
            chance = 1.0 if _drop_probability(item.get("概率")) >= 0.5 else _drop_probability(item.get("概率"))
            if float(rng.random()) >= chance:
                continue
            amount = _roll_drop_amount(item, rng)
            name = str(item.get("name") or item.get("名称") or "").strip()
            if name and amount > 0:
                got[name] = got.get(name, 0) + amount
                has_dropped = True
        fallback_pool = base if base else rare
        if not has_dropped and fallback_pool:
            item = fallback_pool[random_index(len(fallback_pool))]
            name = str(item.get("name") or item.get("名称") or "").strip()
            amount = _roll_drop_amount(item, rng)
            if name and amount > 0:
                got[name] = got.get(name, 0) + amount
        if got:
            recipient = rewards.setdefault(str(uid), {})
            for name, amount in got.items():
                recipient[name] = recipient.get(name, 0) + amount

    for index, (uid, _damage) in enumerate(ranked):
        rewards.setdefault(str(uid), {})
        if index == 0:
            count = 3 + random_index(3)
        elif index <= 4:
            count = 2 + random_index(3)
        elif index <= 9:
            count = 1 + random_index(3)
        else:
            count = 1
        give(uid, count)

    if str(killer_uid) and float(rng.random()) < 0.5:
        give(str(killer_uid), 1 + random_index(3))
    return rewards


def _drop_probability(value: Any) -> float:
    try:
        return min(1.0, max(0.0, float(value or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _roll_drop_amount(item: Mapping, rng: Any) -> int:
    try:
        minimum = max(1, int(item.get("最小数量", item.get("数量", 1)) or 1))
        maximum = max(minimum, int(item.get("最大数量", item.get("数量", minimum)) or minimum))
    except (TypeError, ValueError, OverflowError):
        minimum = maximum = 1
    return minimum + min(
        maximum - minimum,
        int(min(1.0 - math.ulp(1.0), max(0.0, float(rng.random())))
            * (maximum - minimum + 1)),
    )


def on_kill(boss: dict, killer: str, now: float, *, source_row: Mapping | None = None,
            starter_equipment: Mapping | None = None, rng: Any = None) -> None:
    """Reset the Tianjiao to its saved original template and start an 18-hour rebirth."""
    if source_row is not None and not isinstance(boss.get("profile"), dict):
        _initial_profile(boss, source_row)
    profile = boss.get("profile")
    if isinstance(profile, dict):
        template = boss.get("initial_template")
        template = template if isinstance(template, Mapping) else {}
        for field in REINCARNATION_TEMPLATE_FIELDS:
            if field in template:
                profile[field] = copy.deepcopy(template[field])
            else:
                profile.pop(field, None)
        for field in REINCARNATION_RESET_FIELDS:
            profile.pop(field, None)
        if source_row is not None and is_independent_tianjiao(source_row):
            profile["装备"] = copy.deepcopy(dict(starter_equipment or starter_equipment_fallback()))
        elif "initial_equipment" in boss:
            profile["装备"] = copy.deepcopy(boss["initial_equipment"])
        else:
            profile.pop("装备", None)
        try:
            profile["轮回世数"] = max(0, int(float(profile.get("轮回世数", 0) or 0))) + 1
        except (TypeError, ValueError, OverflowError):
            profile["轮回世数"] = 1
        try:
            profile["踪迹代数"] = max(0, int(float(profile.get("踪迹代数", 0) or 0))) + 1
        except (TypeError, ValueError, OverflowError):
            profile["踪迹代数"] = 1
        roller = rng or random
        prefix = REINCARNATION_PREFIXES[min(
            len(REINCARNATION_PREFIXES) - 1,
            int(min(1.0, max(0.0, float(roller.random()))) * len(REINCARNATION_PREFIXES)),
        )]
        suffix = REINCARNATION_SUFFIXES[min(
            len(REINCARNATION_SUFFIXES) - 1,
            int(min(1.0, max(0.0, float(roller.random()))) * len(REINCARNATION_SUFFIXES)),
        )]
        profile["轮回称号"] = prefix + suffix

    boss["hp_pct"] = 1.0
    boss["alive_until"] = now + REVIVE_SECONDS
    boss["escaped_until"] = 0.0
    boss["kills"] = int(boss.get("kills", 0) or 0) + 1
    boss["last_killer"] = str(killer)
    boss["contrib"] = {}


def reset_reincarnation_status(status: dict[str, Any]) -> None:
    """Clear per-life setback, growth modifiers and escape talisman state."""
    for key in ("isHealing", "养伤", "下次自强倍率", "下次证道阻断", "护身法宝已碎",
                "护体法宝触发日", "护体法宝当日次数", "本世败绩"):
        status.pop(key, None)
    status["currentHP"] = 100.0
    status["isAlive"] = False


def try_learn_tianjiao_gongfa(doc: PlayerDoc, target_gongfa: Any,
                              rng: Any) -> dict[str, Any]:
    """Original post-win 斗字秘 imitation attempt against a Tianjiao's arts."""
    from . import trib
    ext = doc.ext if isinstance(getattr(doc, "ext", None), dict) else {}
    learned_raw = ext.get("gongfa")
    legacy = ext.get("legacy_source") if isinstance(ext.get("legacy_source"), Mapping) else {}
    if not isinstance(learned_raw, (list, tuple, set)):
        learned_raw = legacy.get("学习的功法") or legacy.get("功法") or ()
    learned = {str(name).strip() for name in learned_raw if str(name).strip()} \
        if isinstance(learned_raw, (list, tuple, set)) else set()
    if "斗字秘" not in learned:
        return {"ok": False, "reason": "unlearned", "chance": 0.0}
    proficiency = trib.prof_of(doc)
    chance = trib.douzi_mimic_chance(float(proficiency.get("斗字秘", 0) or 0))
    candidates = []
    for value in target_gongfa if isinstance(target_gongfa, (list, tuple, set)) else ():
        name = str(value or "").strip()
        if name and name not in learned and name not in candidates:
            candidates.append(name)
    if not candidates:
        return {"ok": False, "reason": "mastered", "chance": chance}
    if min(1.0, max(0.0, float(rng.random()))) >= chance:
        return {"ok": False, "reason": "missed", "chance": chance}
    index = min(len(candidates) - 1,
                int(min(1.0 - math.ulp(1.0), max(0.0, float(rng.random()))) * len(candidates)))
    name = candidates[index]
    if not isinstance(ext, dict):
        doc.ext = ext = {}
    learned_list = list(learned_raw) if isinstance(learned_raw, (list, tuple, set)) else []
    learned_list.append(name)
    ext["gongfa"] = learned_list
    proficiency = dict(proficiency)
    proficiency.setdefault(name, 0)
    ext["prof"] = proficiency
    return {"ok": True, "name": name, "chance": chance}


def damage_bonus(doc: Any, boss: Mapping, killer: str) -> float:
    """击杀时按贡献名次给额外赏金比例（第一 30% / 第二 20% / 第三 10%）。"""
    for i, (uid, _dmg) in enumerate(ranking(boss, 3)):
        if uid == str(killer):
            return CONTRIB_TOP_BONUS[i]
    return 0.0


def bounty_of(row: Mapping[str, Any] | None) -> int:
    """Return a non-zero scaled bounty for canonical and maintained rows.

    The maintained simplified table has an explicit ``reward`` field, while
    the original ``位面boss列表`` table does not: BOSS4's victory reward is a
    fixed 15 million 灵石 (scaled to 15,000 in this port).  Keeping the
    fallback in one helper prevents status, list and kill settlement from
    drifting apart when a canonical row omits the legacy field.
    """
    if not isinstance(row, Mapping):
        return DEFAULT_BOUNTY
    for key in ("reward", "灵石奖励", "bounty", "赏金"):
        try:
            value = int(row.get(key, 0) or 0)
        except (TypeError, ValueError, OverflowError):
            value = 0
        if value > 0:
            return value
    return DEFAULT_BOUNTY


# ---------------------------------------------------------------- 污损

def tainted(doc: Any) -> dict[str, dict]:
    raw = doc.ext.get("tainted")
    if not isinstance(raw, Mapping):
        return {}
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, Mapping)}


def is_tainted(doc: Any, slot: str) -> bool:
    return slot in tainted(doc)


def apply_taint(doc: Any, slot: str, source: str, now: float) -> None:
    table = tainted(doc)
    table[slot] = {"by": str(source), "at": float(now)}
    doc.ext["tainted"] = table


def repair(doc: Any, slot: str) -> bool:
    table = tainted(doc)
    if slot not in table:
        return False
    table.pop(slot, None)
    if table:
        doc.ext["tainted"] = table
    else:
        doc.ext.pop("tainted", None)
    return True


def repair_by_source(doc: Any, source: str) -> int:
    n = 0
    for slot, row in list(tainted(doc).items()):
        if str(row.get("by") or "") == str(source):
            if repair(doc, slot):
                n += 1
    return n


def pick_taint_slot(doc: Any, item_lookup, rng: random.Random) -> str | None:
    """随机挑一件「百分比装备」且未污损的槽位；没有可污损目标返回 None。

    与 equipment._split 同口径：0 < 数值 ≤ 1 视为比例加成（百分比装备）。
    """
    slots = []
    for slot, name in (doc.ext.get("equipment") or {}).items():
        if is_tainted(doc, slot):
            continue
        item = item_lookup(name)
        if not item:
            continue
        for key in ("atk", "def", "HP", "全属性"):
            try:
                v = float(item.get(key) or 0)
            except (TypeError, ValueError):
                continue
            if 0 < v <= 1:
                slots.append(str(slot))
                break
    return rng.choice(slots) if slots else None


def fight_text(name: str, hp_pct: float) -> str:
    return f"【{name}】气血 {hp_pct:.0%}"


# ---------------------------------------------------------------- 原版 BOSS4 战斗档位与结算（纯函数）

def realm_tier(player_level: int, tianjiao_level: int,
               *, near_gap: int = 5) -> str:
    """Return the original three-way realm relation used by BOSS4.

    ``full`` means the player has reached the Tianjiao's realm and the NPC
    fights at its full five-fold mirror strength.  ``near`` is the short
    suppression band immediately below it and uses the three-fold mirror.
    ``below`` is a hard realm gap and must be rejected by the caller (the
    original route applies one dao injury instead of starting a fight).

    The content table stores ``mijinglevel_id`` as the Tianjiao realm.  Keeping
    this relation in the core layer avoids each command handler inventing a
    different threshold.
    """
    try:
        player = int(player_level)
    except (TypeError, ValueError, OverflowError):
        player = 0
    try:
        target = int(tianjiao_level)
    except (TypeError, ValueError, OverflowError):
        target = 0
    if player >= target:
        return "full"
    return "near" if player >= target - max(1, int(near_gap)) else "below"


def original_realm_tier(authority_level: int, xiangu_level: int = 0) -> str:
    """Return the exact original ``getTianjiaoRealmTier`` result.

    BOSS4 does not compare against each static NPC row.  It uses the player's
    maximum effective authority: ``full`` at authority 12 (or仙古 10),
    ``matched`` at authority 9 (or仙古 7), otherwise ``below``.  The route
    level is kept as a separate argument because仙古 has a dedicated lower
    threshold in the original authority map.
    """
    try:
        authority = int(authority_level or 0)
    except (TypeError, ValueError, OverflowError):
        authority = 0
    try:
        xiangu = int(xiangu_level or 0)
    except (TypeError, ValueError, OverflowError):
        xiangu = 0
    if authority >= 12 or xiangu >= 10:
        return "full"
    if authority >= 9 or xiangu >= 7:
        return "matched"
    return "below"


def original_battle_multiplier(name: str, player_level: int,
                               tianjiao_level: int, *,
                               independent_stats: bool = False,
                               near_gap: int = 5,
                               ideal_challenge: bool = False,
                               authority_level: int | None = None,
                               xiangu_level: int = 0,
                               tier: str | None = None) -> tuple[bool, str, int]:
    """Validate a Tianjiao challenge and return ``(ok, reason, multiplier)``.

    This is the Python-side facade for the original ``getTianjiaoRealmTier``
    and ``buildTianjiaoBattleStats`` split.  Independent rows (位面 2/2.5/7)
    keep their own stats and therefore use multiplier 1; ordinary rows use
    five-fold full power or three-fold realm suppression.  ``ideal_challenge``
    is the Suiyun 理想 seal exception and bypasses the normal level rejection.
    """
    # Prefer the exact original authority-tier calculation when callers have
    # extra-track state.  The row-level fallback keeps compatibility with
    # older handlers that only have a player and target numeric level.
    tier = (str(tier) if tier in {"full", "matched", "near", "below"}
            else original_realm_tier(authority_level, xiangu_level)
            if authority_level is not None
            else realm_tier(player_level, tianjiao_level, near_gap=near_gap))
    try:
        level = int(player_level)
    except (TypeError, ValueError, OverflowError):
        level = 0
    if not ideal_challenge and level < MIN_REALM:
        return False, "练气境界至少达到第 32 境才能讨伐天骄。", 0
    if tier == "below" and not ideal_challenge:
        return False, "境界差距过大，天骄本源反噬自身（道伤 +1），本次拒绝交战。", 0
    if independent_stats:
        return True, "", 1
    if str(name) == "猪咪岁岁":
        if not ideal_challenge and level > 41:
            return False, "成仙者不得挑战低阶天骄。", 0
        return True, "", 5
    return True, "", 5 if tier == "full" else 3


def original_battle_profile(row: Mapping[str, Any], multiplier: int = 1) -> dict[str, int]:
    """Build the opponent stats consumed by ``battle.spar_full``.

    The canonical boss table uses Chinese field names while maintained rows
    use ``atk/defense/hp``.  Normalize both schemas here and apply the mirror
    multiplier in one place.  Values are clamped to at least one so malformed
    legacy rows cannot create a zero-HP opponent.
    """
    if not isinstance(row, Mapping):
        row = {}

    def integer(*keys: str) -> int:
        for key in keys:
            try:
                value = int(float(row.get(key, 0) or 0))
            except (TypeError, ValueError, OverflowError):
                continue
            if value:
                return value
        return 0

    factor = max(1, int(multiplier or 1))
    return {
        "atk": max(1, integer("atk", "攻击") * factor),
        "defense": max(1, integer("defense", "防御") * factor),
        "hp": max(1, integer("hp", "血量上限", "当前血量") * factor),
    }


def original_opponent_profile(player_stats: Mapping[str, Any],
                              tianjiao_row: Mapping[str, Any], *,
                              multiplier: int,
                              independent_stats: bool = False) -> dict[str, int]:
    """Construct the exact opponent snapshot used at battle entry.

    Ordinary Tianjiao do **not** use the static table's attack/defence/HP:
    BOSS4 mirrors the challenger and multiplies those three values by 5 (full)
    or 3 (matched).  Independent rows (位面 2/2.5/7) instead use their own
    dynamic profile, represented here by the canonical row fields.  The helper
    accepts either the Python stat names or the legacy Chinese names.
    """
    if independent_stats:
        return original_battle_profile(tianjiao_row, 1)
    stats = player_stats if isinstance(player_stats, Mapping) else {}

    def integer(*keys: str) -> int:
        for key in keys:
            try:
                value = int(float(stats.get(key, 0) or 0))
            except (TypeError, ValueError, OverflowError):
                continue
            if value:
                return value
        return 0

    factor = max(1, int(multiplier or 1))
    hp = integer("hp_max", "血量上限", "HP", "hp")
    if hp <= 0:
        hp = integer("hp", "当前血量")
    return {
        "atk": max(1, integer("atk", "攻击") * factor),
        "defense": max(1, integer("defense", "防御") * factor),
        "hp": max(1, hp * factor),
    }


# ── 天骄处置：求饶 / 处决（W22-F2，对齐原版 BOSS4 求饶-执行流） ────────────
#
# 原版语义：天骄战败时 50% 求饶（赔礼 1~20 万，24h 应答，接受→双方仇恨 -30）；
# 拒绝需邪修（魔道 ≥1000 或魔头/天魔）开 5 分钟执行窗口：
# #搜魂天骄（取 2~3 门功法，反噬自爆按境界差）/ #灭杀天骄 / #天魔炼化天骄。
#
# 本移植（shortcut）：
# - 求饶挂在击杀判定点：触发则天骄免死（气血 1%），24h 应答；
# - 搜魂从天骄实学功法中选取一门，已掌握全部功法时按原版改为炼得元神上限 5%；
# - 灭杀不给击杀结算（求饶流程外的处决），魔道 +20、灵宝残片 ×8；
# - 三种处置共用固定原版境界差自爆算法；搜魂奖励按天骄实学功法或元神补偿处理。

OFFER_CHANCE = 0.5
OFFER_HOURS = 24
OFFER_STONES = 5_000             # 赔礼 = 档数 × 5,000
TRAVEL_OFFER_SECONDS = 10 * 60  # 固定原版 TravelTask 的待答时间
TRAVEL_OFFER_CLASSES = frozenset({"材料", "丹药", "道具", "草药", "食材", "宝石"})
EXEC_SECONDS = 300
EXEC_MODAO_GATE = 1000


def maybe_offer(doc: Any, name: str, boss: dict[str, Any], now: float,
                rng: random.Random) -> tuple[bool, str]:
    """击杀判定点：50% 天骄求饶免死。返回 (是否求饶, 文案)。"""
    if rng.random() >= OFFER_CHANCE:
        return False, ""
    if now - float(boss.get("offered_at", 0) or 0) < OFFER_HOURS * 3600:
        return False, ""
    boss["offered_at"] = now
    bounty = 1 + int(rng.random() * 20)
    doc.ext["tianjiao_offer"] = {"name": name, "bounty": bounty,
                                 "until": now + OFFER_HOURS * 3600}
    return True, (f"「{name}」重伤跪地，道音哀鸣：愿以 {_format_game_number(bounty * OFFER_STONES)} 灵石赎命！\n"
                  f"{OFFER_HOURS} 小时内：#接受求饶 收下赔礼 / "
                  f"#拒绝求饶（邪修可开执行窗口）")


def reduce_hatred(doc: Any, name: str, amount: int) -> int:
    table = doc.ext.get("tianjiao_hatred")
    table = dict(table) if isinstance(table, Mapping) else {}
    old = max(0, int(table.get(name, 0) or 0))
    new = max(0, old - max(0, int(amount)))
    table[name] = new
    doc.ext["tianjiao_hatred"] = table
    return new


def _offer_get(doc: Any, name: str, now: float) -> dict[str, Any] | None:
    p = doc.ext.get("tianjiao_offer")
    if isinstance(p, Mapping) and p.get("name") == name and float(p.get("until", 0) or 0) >= now:
        return dict(p)
    return None


def grant_fight_currency(doc: PlayerDoc, stones: int, source: int) -> None:
    from . import yuanshi

    doc.stones += stones
    account = yuanshi.system_of(doc)
    account["amount"] += source
    doc.ext["yuanshi"] = account


def fight_reward_values(doc: PlayerDoc, won: bool,
                        reward_multiplier: int = 1, *,
                        currency_scale: int = 1_000,
                        pangu: bool = False,
                        exclude_base_route: bool = False) -> dict[str, int]:
    """Return original BOSS4 per-fight resources without mutating ``doc``.

    The upstream values are 15m/5m on victory and 3m/1m on defeat.  This
    plugin historically stores the two currencies at a 1/1000 scale, so the
    default result is 15,000/5,000 and 3,000/1,000 respectively.  Set
    ``currency_scale=1`` when a caller is operating on an unscaled legacy
    snapshot.  Experience and blood-qi follow the original
    ``sum(extra tracks) × level × physique × coefficient`` formula, with
    coefficients 10,000 (win) and 10 (loss); the Pangu talisman doubles the
    victory payout (the fixed failure consolation is unchanged).
    """
    # BOSS4 applies 盘古/other reward multipliers only to a victory payout;
    # the fixed failure consolation remains 300 万灵石 + 100 万源石.
    factor = max(1, int(reward_multiplier or 1)) if won else 1
    scale = max(1, int(currency_scale or 1))
    stones_base, source_base = ((15_000_000, 5_000_000)
                                if won else (3_000_000, 1_000_000))
    coefficient = 10_000 if won else 10
    levels = extra_cultivation.levels_of(doc)
    # Original getExtraCultivationLevelSum is mijing + xiangu + huafen - 1;
    # the ``-1`` preserves its initial 1+2+1 => 3 baseline.  Keep the keyword
    # for old callers that documented the compatibility mode, but both paths
    # intentionally use the canonical formula.
    track_sum = max(1, sum(max(0, int(value or 0)) for value in levels.values()) - 1)
    level = max(1, int(getattr(doc, "realm_index", 0) or 0) + 1)
    physique = max(1, int(getattr(doc, "physique_index", 0) or 0) + 1)
    experience = track_sum * level * physique * coefficient * factor
    if pangu and won:
        stones_base *= 2
        source_base *= 2
        experience *= 2
    return {
        "stones": stones_base // scale,
        "source": source_base // scale,
        "exp": experience,
        "xueqi": experience,
        "original_stones": stones_base,
        "original_source": source_base,
    }


def grant_fight_rewards(doc: PlayerDoc, won: bool, reward_multiplier: int = 1) -> dict[str, int]:
    """Apply original BOSS4 resources using the plugin's historical scale.

    New callers that need to inspect or use an unscaled value should call
    :func:`fight_reward_values`; this mutating helper remains the compatibility
    entry point used by older handlers.
    """
    values = fight_reward_values(doc, won, reward_multiplier,
                                 currency_scale=1_000,
                                 exclude_base_route=True)
    grant_fight_currency(doc, values["stones"], values["source"])
    doc.exp += values["exp"]
    wallet.set_xueqi(doc, wallet.xueqi(doc) + values["xueqi"])
    return {key: values[key] for key in ("stones", "source", "exp", "xueqi")}


def roll_tianjiao_drops(tianjiao: Mapping, rng: Any, *, drop_key: str = "掉落物",
                        multiplier: int = 1) -> dict[str, int]:
    """Roll each normal or special entry once, then multiply the resulting quantity."""
    result: dict[str, int] = {}
    drops = tianjiao.get(drop_key)
    if not isinstance(drops, (list, tuple)):
        return result
    multiplier = max(1, int(multiplier))
    for item in drops:
        if not isinstance(item, Mapping) or _drop_probability(rng.random()) >= _drop_probability(item.get("概率")):
            continue
        name = str(item.get("name") or item.get("名称") or "").strip()
        if name:
            result[name] = result.get(name, 0) + _roll_drop_amount(item, rng) * multiplier
    return result


def roll_travel_rejection_drops(tianjiao: Mapping, rng: Any) -> dict[str, int]:
    """A refused ambush mercy that ends in a kill pays both drop tables."""
    result = roll_tianjiao_drops(tianjiao, rng)
    for name, amount in roll_tianjiao_drops(tianjiao, rng, drop_key="特殊掉落").items():
        result[name] = result.get(name, 0) + amount
    return result


def roll_fight_drops(tianjiao: Mapping, rng: Any, *,
                     won: bool, killed: bool = False,
                     reward_multiplier: int = 1) -> dict[str, dict[str, int]]:
    """Roll the original normal/special drop tables for one fight.

    BOSS4 grants the normal table after every resolved fight (win or loss),
    while the special table is reserved for a final kill.  Returning separate
    maps lets the handler render the distinction and keeps a failed fight from
    accidentally granting a unique drop.  ``won`` is accepted explicitly to
    make call sites self-documenting; a battle that was not won never counts as
    a kill even if a stale caller passes ``killed=True``.
    """
    normal = roll_tianjiao_drops(
        tianjiao, rng, drop_key="掉落物",
        multiplier=max(1, int(reward_multiplier or 1)))
    special = {}
    if bool(won) and bool(killed):
        special = roll_tianjiao_drops(
            tianjiao, rng, drop_key="特殊掉落",
            multiplier=max(1, int(reward_multiplier or 1)))
    combined = dict(normal)
    for name, amount in special.items():
        combined[name] = combined.get(name, 0) + amount
    return {"normal": normal, "special": special, "all": combined}


def build_travel_ambush_offer(doc: PlayerDoc, name: str, tianjiao: Mapping,
                              reward_pool: list[Mapping], now: float,
                              rng: random.Random) -> tuple[bool, str]:
    """固定原版 TravelTask 胜利赔礼：天骄掉落 + 5 份不同的常规物品，10 分钟待答。"""
    current = doc.ext.get("tianjiao_offer")
    if isinstance(current, Mapping):
        try:
            if float(current.get("until") or 0) > float(now):
                return False, "已有一份天骄求饶待答，请先处理后再继续。"
        except (TypeError, ValueError):
            pass

    def probability(value: Any) -> float:
        try:
            return min(1.0, max(0.0, float(value or 0)))
        except (TypeError, ValueError, OverflowError):
            return 0.0

    def roll_amount(item: Mapping, cap: int | None = None) -> int:
        try:
            minimum = max(1, int(item.get("最小数量", item.get("数量", 1)) or 1))
            maximum = max(minimum, int(item.get("最大数量", item.get("数量", minimum)) or minimum))
        except (TypeError, ValueError, OverflowError):
            minimum = maximum = 1
        amount = minimum + min(maximum - minimum, int(probability(rng.random()) * (maximum - minimum + 1)))
        return max(1, min(int(cap), amount)) if cap is not None else max(1, amount)

    drops = [item for item in (tianjiao.get("掉落物") or []) if isinstance(item, Mapping)]
    normal = []
    for item in drops:
        if probability(rng.random()) < probability(item.get("概率")):
            normal.append({
                "name": str(item.get("name") or "").strip(),
                "class": str(item.get("class") or "").strip(),
                "amount": roll_amount(item, 20),
                "rarity": max(0, int(item.get("稀有度", 0) or 0)),
            })
    if not normal and drops:
        fallback = max(drops, key=lambda item: probability(item.get("概率")))
        normal.append({
            "name": str(fallback.get("name") or "").strip(),
            "class": str(fallback.get("class") or "").strip(),
            "amount": roll_amount(fallback, 20),
            "rarity": max(0, int(fallback.get("稀有度", 0) or 0)),
        })
    normal = [item for item in normal if item["name"]]
    used_names = {item["name"] for item in normal}
    pool = []
    for item in reward_pool:
        if not isinstance(item, Mapping):
            continue
        item_name = str(item.get("name") or "").strip()
        item_class = str(item.get("class") or "").strip()
        try:
            rarity = int(item.get("稀有度", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if item_name and item_class in TRAVEL_OFFER_CLASSES and 1 <= rarity <= 5:
            pool.append({"name": item_name, "class": item_class, "rarity": rarity})

    available = [item for item in pool if item["name"] not in used_names]
    extras = []
    while len(extras) < 5 and available:
        index = min(len(available) - 1, int(probability(rng.random()) * len(available)))
        item = available.pop(index)
        if item["name"] in used_names:
            continue
        used_names.add(item["name"])
        max_amount = 1 if item["class"] == "装备" else max(1, (6 - item["rarity"]) * 4)
        amount = 1 + min(max_amount - 1, int(probability(rng.random()) * max_amount))
        extras.append({**item, "amount": amount})

    item_counts: dict[str, int] = {}
    for item in (*normal, *extras):
        item_counts[item["name"]] = item_counts.get(item["name"], 0) + int(item["amount"])
    offer = {
        "name": str(name), "source": "travel_ambush", "bounty": 0,
        "items": item_counts, "normal": normal, "extras": extras,
        "until": float(now) + TRAVEL_OFFER_SECONDS,
    }
    doc.ext["tianjiao_offer"] = offer
    normal_text = "、".join(f"{item['name']}×{item['amount']}" for item in normal) or "无"
    extras_text = "、".join(f"{item['name']}×{item['amount']}（稀有度{item['rarity']}）"
                            for item in extras) or "无可用赔礼物品"
    return True, (f"【天骄败退·献宝求饶】{name}交出战利品与五份赔礼。\n"
                  f"本命战利品：{normal_text}\n赔礼：{extras_text}\n"
                  f"10 分钟内发送「#接受求饶 {name}」收下并放其离去，"
                  "或发送「#拒绝求饶 {name}」继续追杀。")


def accept_offer_with_rewards(doc: PlayerDoc, name: str, now: float
                              ) -> tuple[bool, str, dict[str, int]]:
    """#接受求饶：兼容旧灵石赔礼，并返回旅行伏击的物品赔礼供事务发放。"""
    p = _offer_get(doc, name, now)
    if not p:
        return False, f"「{name}」没有向你求饶（或应答已过期）。", {}
    stones = max(0, int(p.get("bounty") or 0)) * OFFER_STONES
    doc.stones = int(getattr(doc, "stones", 0) or 0) + stones
    raw_items = p.get("items")
    items = ({str(k): max(0, int(v or 0)) for k, v in raw_items.items()}
             if isinstance(raw_items, Mapping) else {})
    items = {k: v for k, v in items.items() if k and v > 0}
    reduce_hatred(doc, name, 30)
    doc.ext.pop("tianjiao_offer", None)
    reward_text = "、".join(f"{item}×{qty}" for item, qty in items.items())
    parts = []
    if stones:
        parts.append(f"灵石 {_format_game_number(stones)}")
    if reward_text:
        parts.append(reward_text)
    detail = "、".join(parts) or "赔礼"
    return True, f"【接受求饶】收下{detail}，放其残躯遁走——仇恨 -30（旧怨渐消）。", items


def accept_offer(doc: PlayerDoc, name: str, now: float) -> tuple[bool, str]:
    ok, message, _items = accept_offer_with_rewards(doc, name, now)
    return ok, message


def can_execute_surrender(doc: PlayerDoc) -> bool:
    ext = getattr(doc, "ext", {}) or {}
    try:
        modao = float(ext.get("modao", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        modao = 0.0
    lg = ext.get("linggen")
    lg_type = str(lg.get("type") or "") if isinstance(lg, Mapping) else ""
    return modao >= EXEC_MODAO_GATE or lg_type in ("魔头", "天魔")


def take_travel_ambush_offer(doc: PlayerDoc, name: str, now: float) -> dict[str, Any] | None:
    """Consume a live travel-ambush offer when a non-evil player refuses mercy."""
    offer = _offer_get(doc, name, now)
    if not offer or offer.get("source") != "travel_ambush":
        return None
    doc.ext.pop("tianjiao_offer", None)
    return offer


def reject_offer(doc: PlayerDoc, name: str, now: float) -> tuple[bool, str]:
    """#拒绝求饶：邪修开 5 分钟执行窗口（搜魂/灭杀）。"""
    p = _offer_get(doc, name, now)
    if not p:
        return False, f"「{name}」没有向你求饶（或应答已过期）。"
    if not can_execute_surrender(doc):
        return False, ("你心存善念（魔道不足 1000 且非魔道之身）——下不去手，"
                       "只能 #接受求饶。")
    doc.ext["tianjiao_exec"] = {"name": name, "until": now + EXEC_SECONDS}
    doc.ext.pop("tianjiao_offer", None)
    return True, (f"【拒绝求饶】杀意凛然——{EXEC_SECONDS // 60} 分钟执行窗口开启："
                  "#搜魂天骄 / #灭杀天骄 择一而行。")


def _exec_get(doc: Any, name: str, now: float) -> bool:
    e = doc.ext.get("tianjiao_exec")
    return (isinstance(e, Mapping) and e.get("name") == name
            and float(e.get("until", 0) or 0) >= now)


def _realm_score(entity: Any, player: bool = False) -> int:
    if player:
        tracks = extra_cultivation.levels_of(entity)
        return (max(0, int(getattr(entity, "realm_index", 0) or 0)) + 1
                + max(0, int(getattr(entity, "physique_index", 0) or 0)) + 1
                + 3 * sum(max(0, int(tracks.get(track, 0) or 0))
                          for track in ("mijing", "xiangu", "huafen")))
    row = entity if isinstance(entity, Mapping) else {}
    realm = max(0, int(row.get("mijinglevel_id", row.get("realm", 0)) or 0))
    return (max(0, int(row.get("level_id", 0) or 0))
            + max(0, int(row.get("Physique_id", 0) or 0))
            + 3 * (realm
                   + max(0, int(row.get("xiangulevel_id", 0) or 0))
                   + max(0, int(row.get("huafenlevel_id", 0) or 0))))


def _resolve_soul_backlash(doc: PlayerDoc, target: Mapping[str, Any], rng: Any) -> dict[str, Any]:
    gap = _realm_score(target) - _realm_score(doc, player=True)
    chance = min(0.8, max(0.08, 0.18 + gap * 0.012))
    if min(1.0, max(0.0, float(rng.random()))) >= chance:
        return {"gap": gap, "chance": chance, "self_destructed": False}

    ext = doc.ext if isinstance(doc.ext, dict) else {}
    severity = min(0.85, max(0.2, 0.35 + gap * 0.01))
    hp_max = max(1, int(float(ext.get("hp_max", 0) or ext.get("hp", 1) or 1)))
    spirit_max = max(1, int(float(ext.get("yuanshen_max", 0)
                                 or ext.get("yuanshen", 0) or hp_max * 0.2)))
    hp = max(1, int(float(ext.get("hp", 0) or hp_max)))
    spirit = max(0, int(float(ext.get("yuanshen", 0) or spirit_max)))
    body_damage = max(1, int(hp_max * severity))
    spirit_damage = max(1, int(spirit_max * severity))
    dao_injury = 3 if gap >= 20 else 2 if gap >= 5 else 1
    ext["hp"] = max(1, hp - body_damage)
    ext["yuanshen"] = max(0, spirit - spirit_damage)
    return {"gap": gap, "chance": chance, "self_destructed": True,
            "severity": severity, "body_damage": body_damage,
            "soul_damage": spirit_damage, "dao_injury": dao_injury}


def _execution_gate(doc: PlayerDoc, evil: Mapping[str, Any], name: str,
                    target: Mapping[str, Any], now: float) -> str:
    ext = doc.ext if isinstance(doc.ext, dict) else {}
    root = ext.get("linggen") if isinstance(ext.get("linggen"), Mapping) else {}
    modao = float(evil.get("modao", ext.get("modao", 0)) or 0)
    if modao < EXEC_MODAO_GATE and str(root.get("type") or "") not in ("魔头", "天魔"):
        return "你的魔道修为不足以施展这种处置。"
    if not _exec_get(doc, name, now):
        return "执行窗口未开或已过（先 #拒绝求饶）。"
    if not str(target.get("name") or target.get("名号") or "").strip():
        return "目标天骄资料不完整，无法处置。"
    return ""


def refine_tianjiao(doc: PlayerDoc, evil: dict[str, Any], name: str,
                    target: Mapping[str, Any], now: float, rng: Any,
                    ) -> tuple[bool, str, dict[str, Any]]:
    """炼化已镇压天骄；与搜魂/灭杀共用固定原版境界差反噬。"""
    gate = _execution_gate(doc, evil, name, target, now)
    if gate:
        return False, gate, {}

    details = _resolve_soul_backlash(doc, target, rng)
    doc.ext.pop("tianjiao_exec", None)
    if details["self_destructed"]:
        return True, (f"【神魂自爆·天魔炼化反噬】{name}宁愿自毁真灵，也不肯让你得到其道果。"
                      f"肉身受创 {_format_game_number(details['body_damage'])}，元神受创 {_format_game_number(details['soul_damage'])}，"
                      f"道伤 +{details['dao_injury']}。"), details

    modao = float(evil.get("modao", doc.ext.get("modao", 0)) or 0)
    cultivation = max(1, int(float(doc.exp or 0) * 0.05))
    vitality = max(1, int(float(wallet.xueqi(doc)) * 0.05))
    doc.exp = int(doc.exp or 0) + cultivation
    wallet.set_xueqi(doc, wallet.xueqi(doc) + vitality)
    evil["modao"] = modao + 80
    absorbed, absorb_msg, evolved = motou.absorb_tuntian_source(
        evil, doc, "天骄本源", name, now)
    details.update({"cultivation": cultivation, "vitality": vitality,
                    "modao": evil["modao"], "tuntian": absorb_msg if absorbed else "",
                    "evolved": evolved})
    message = (f"【天魔炼化】炼得修为 +{_format_game_number(cultivation)}、血气 +{_format_game_number(vitality)}、"
               f"魔道值 +80。")
    if absorbed:
        message += f"\n【吞天本源】{absorb_msg}{'，体质蜕变为【混沌体】！' if evolved else ''}"
    return True, message, details

def soul_search(doc: PlayerDoc, name: str, target: Mapping[str, Any], now: float,
                rng: random.Random,
                ) -> tuple[bool, str, dict[str, int], dict[str, Any]]:
    """#搜魂天骄：需搜魂大法；境界差自爆，成功学习目标功法或炼得元神。"""
    gate = _execution_gate(doc, {}, name, target, now)
    if gate:
        return False, gate, {}, {}
    learned = doc.ext.get("gongfa", ()) if isinstance(doc.ext, Mapping) else ()
    if "搜魂大法" not in learned:
        return False, "你尚未掌握【搜魂大法】。", {}, {}
    backlash = _resolve_soul_backlash(doc, target, rng)
    doc.ext.pop("tianjiao_exec", None)
    if backlash["self_destructed"]:
        return True, (f"【搜魂反噬·神魂自爆】{name}宁死也不肯吐露秘密。"
                      f"肉身受创 {_format_game_number(backlash['body_damage'])}，元神受创 {_format_game_number(backlash['soul_damage'])}，"
                      f"道伤 +{backlash['dao_injury']}。"), {}, backlash

    techniques = target.get("学习的功法") or target.get("gongfa") or target.get("skills") or ()
    known = set(learned or ())
    available = [str(item) for item in techniques if str(item) and str(item) not in known]
    if available:
        technique = available[min(len(available) - 1, int(rng.random() * len(available)))]
        doc.ext.setdefault("gongfa", []).append(technique)
        return True, f"【搜魂天骄】搜得功法记忆：【{technique}】。", {}, backlash

    spirit_max = max(1, int(float(doc.ext.get("yuanshen_max", 0)
                               or doc.ext.get("yuanshen", 0) or 100)))
    spirit_gain = max(1, int(spirit_max * 0.05))
    doc.ext["yuanshen"] = max(0, int(float(doc.ext.get("yuanshen", 0) or 0))) + spirit_gain
    return True, f"【搜魂天骄】其功法皆已掌握，转而炼得元神 +{_format_game_number(spirit_gain)}。", {}, backlash

def slay_tianjiao(doc: PlayerDoc, evil: dict[str, Any], name: str,
                  target: Mapping[str, Any], now: float, rng: random.Random,
                  ) -> tuple[bool, str, dict[str, int], dict[str, Any]]:
    """#灭杀天骄：共用原版境界差反噬；存活时魔道 +20、灵宝残片 ×8。"""
    gate = _execution_gate(doc, evil, name, target, now)
    if gate:
        return False, gate, {}, {}
    backlash = _resolve_soul_backlash(doc, target, rng)
    doc.ext.pop("tianjiao_exec", None)
    if backlash["self_destructed"]:
        return True, (f"【灭杀反噬·神魂自爆】{name}临死反扑，与你两败俱伤。"
                      f"肉身受创 {_format_game_number(backlash['body_damage'])}，元神受创 {_format_game_number(backlash['soul_damage'])}，"
                      f"道伤 +{backlash['dao_injury']}。"), {}, backlash
    modao = float(evil.get("modao", doc.ext.get("modao", 0)) or 0) + 20
    evil["modao"] = modao
    doc.ext["modao"] = modao
    return True, "【灭杀天骄】形神俱灭，魔威震世——魔道 +20！", {"灵宝残片": 8}, backlash


# ---------------------------------------------------------------- 世界年成长（原版 model/tianjiaoGrowth.js）

TIANJIAO_GROWTH_INTERVAL = 3_000
TIANJIAO_GROWTH_REALM_LIMITS: dict[str, int] = {
    "mijinglevel_id": 24,
    "xiangulevel_id": 25,
    "huafenlevel_id": 25,
}
TIANJIAO_GROWTH_ERA_FACTORS = (1.0, 0.75, 0.5, 0.08, 0.02)
TIANJIAO_GROWTH_IMPROVEMENT_CHANCES = (0.9, 0.85, 0.8, 0.7, 0.6)
TIANJIAO_STARTER_EQUIPMENT = {
    "武器": "烂铁匕首", "护具": "破铜护具", "法宝": "廉价炮仗", "帝兵": "废铁",
}
TIANJIAO_IMPERIAL_GAINS = (
    1, 2, 3, 5, 7, 10, 20, 30, 50, 100, 200,
    *(300 + index * 50 for index in range(27)),
)
TIANJIAO_IMPERIAL_RANKS = {
    "mijing": (
        "雏形", "通灵", "铭刻道与理", "斩道王兵", "圣兵", "准帝兵",
        "极道帝兵", "仙器", "仙王器", "准仙帝器", "仙帝器", "祭道器",
    ),
    "xiangu": (
        "雏形", "通灵", "铭刻道与理", "真神兵", "天神兵", "遁一兵",
        "至尊兵", "仙器", "仙王器", "准仙帝器", "仙帝器", "祭道器",
    ),
}
TIANJIAO_IMPERIAL_RANKS["mijing"] += tuple(
    f"{prefix}（{number}阶）"
    for prefix in ("道器", "鸿蒙器", "唯一器")
    for number in ("一", "二", "三", "四", "五", "六", "七", "八", "九")
)
TIANJIAO_IMPERIAL_RANKS["xiangu"] += tuple(
    f"{prefix}（{number}阶）"
    for prefix in ("道器", "鸿蒙器", "唯一器")
    for number in ("一", "二", "三", "四", "五", "六", "七", "八", "九")
)
TIANJIAO_ARTIFACT_PREFIXES = (
    "太初", "紫极", "吞天", "星河", "万劫", "天命", "不灭", "混元", "九霄", "虚空",
)
TIANJIAO_ARTIFACT_SUFFIXES = (
    "问道", "镇世", "破劫", "照夜", "归一", "无双", "葬星", "凌天",
)
TIANJIAO_ARTIFACT_CORES = {
    "武器": ("剑", "战戟", "天刀", "神枪", "羽刃", "道尺", "古矛", "仙锏"),
    "护具": ("战甲", "仙衣", "道袍", "神铠", "羽衣", "玄甲", "天衣", "圣铠"),
    "法宝": ("古镜", "神炉", "道塔", "宝印", "天钟", "仙图", "宝轮", "星盘"),
    "帝兵": ("帝剑", "皇戟", "天刀", "古钟", "神炉", "道塔", "王印", "仙轮"),
}


def _growth_level_rows(context: Mapping[str, Any], field: str) -> list[Mapping[str, Any]]:
    aliases = {
        "mijinglevel_id": ("secretLevels", "secret_levels", "Levelmijing_list"),
        "xiangulevel_id": ("ancientLevels", "ancient_levels", "xiangujinshi_list"),
        "huafenlevel_id": ("flowerLevels", "flower_levels", "huafen_list"),
    }
    for key in aliases.get(field, ()):
        value = context.get(key)
        if isinstance(value, (list, tuple)):
            return [row for row in value if isinstance(row, Mapping)]
    return []


def _growth_realm_row(context: Mapping[str, Any], field: str,
                      level_id: int) -> Mapping[str, Any] | None:
    for row in _growth_level_rows(context, field):
        raw_id = row.get("level_id", row.get("levelId", row.get("id")))
        try:
            if int(raw_id) == int(level_id):
                return row
        except (TypeError, ValueError, OverflowError):
            continue
    return None


def _growth_realm_name(context: Mapping[str, Any], field: str,
                       level_id: int) -> str:
    row = _growth_realm_row(context, field, level_id)
    if row is not None:
        for key in ("level", "name", "境界", "realm"):
            value = row.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    return f"第{int(level_id)}境"


def _growth_float(value: Any, fallback: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return float(fallback)
    return number if math.isfinite(number) else float(fallback)


def _growth_rand_index(rng: Any, length: int) -> int:
    if length <= 1:
        return 0
    value = min(1.0 - math.ulp(1.0), max(0.0, _growth_float(rng.random())))
    return min(length - 1, int(value * length))


def _growth_talent(context: Mapping[str, Any], name: str,
                   fallback: Mapping[str, Any]) -> dict[str, Any]:
    rows = context.get("talentList", context.get("talent_list", ()))
    if isinstance(rows, (list, tuple)):
        for row in rows:
            if isinstance(row, Mapping) and str(row.get("name") or "") == name:
                return copy.deepcopy(dict(row))
    return copy.deepcopy(dict(fallback))


def _growth_huayunfei(tianjiao: dict[str, Any],
                      context: Mapping[str, Any]) -> str | None:
    try:
        count = max(0, int(float(tianjiao.get("吞噬本源次数", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        count = 0
    root = tianjiao.get("灵根") if isinstance(tianjiao.get("灵根"), Mapping) else {}
    root_name = str(root.get("name") or "")
    if count >= 10 and root_name != "混沌体":
        tianjiao["灵根"] = _growth_talent(context, "混沌体", {
            "name": "混沌体", "type": "混沌体", "法球倍率": 1.45,
            "攻击": 5, "防御": 5, "生命": 5,
        })
        return "混沌体"
    if count >= 5 and root_name == "伪·魔胎仙体":
        tianjiao["灵根"] = _growth_talent(context, "魔胎仙体", {
            "name": "魔胎仙体", "type": "魔胎", "法球倍率": 8,
            "攻击": 5, "防御": 2, "生命": 3,
        })
        return "魔胎仙体"
    return None


def _growth_advance_special(tianjiao: dict[str, Any], context: Mapping[str, Any],
                            rng: Any) -> dict[str, Any] | None:
    name = str(tianjiao.get("name") or tianjiao.get("名号") or "")
    if name == "霸王浑战":
        try:
            level = int(float(tianjiao.get("mijinglevel_id", 1) or 1))
        except (TypeError, ValueError, OverflowError):
            level = 1
        root = tianjiao.get("灵根") if isinstance(tianjiao.get("灵根"), Mapping) else {}
        if level < 15 or str(root.get("name") or "") == "大成·苍天霸体":
            return None
        tianjiao["灵根"] = _growth_talent(context, "大成·苍天霸体", {
            "name": "大成·苍天霸体", "type": "大成霸体", "法球倍率": 2,
            "攻击": 5, "防御": 3, "生命": 3,
        })
        return {"name": name, "evolvedTo": "大成·苍天霸体",
                "message": "准帝霸血贯穿轮海，苍天霸体臻至大成"}
    if name != "华云飞":
        return None

    evolved = _growth_huayunfei(tianjiao, context)
    if evolved:
        try:
            count = max(0, int(float(tianjiao.get("吞噬本源次数", 0) or 0)))
        except (TypeError, ValueError, OverflowError):
            count = 0
        return {"name": name, "evolvedTo": evolved, "count": count,
                "message": f"吞噬本源积累圆满，体质进化为【{evolved}】"}
    try:
        count = max(0, int(float(tianjiao.get("吞噬本源次数", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        count = 0
    if count >= 10 or _growth_float(rng.random()) >= 0.4:
        return None

    try:
        current_level = max(1, int(float(tianjiao.get("mijinglevel_id", 1) or 1)))
    except (TypeError, ValueError, OverflowError):
        current_level = 1
    realm_row = _growth_realm_row(context, "mijinglevel_id", current_level)
    if realm_row is not None:
        realm = next((str(realm_row.get(key)).strip()
                      for key in ("level", "name", "境界", "realm")
                      if realm_row.get(key) is not None and str(realm_row.get(key)).strip()),
                     str(tianjiao.get("境界") or "同境界"))
    else:
        realm = str(tianjiao.get("境界") or "同境界")
    if _growth_float(rng.random()) < 0.5:
        kind = "圣人先贤尸骸"
        lands = ("摇光圣地", "姬家", "姜家", "瑶池圣地", "紫府圣地", "万初圣地")
        surnames = ("姬", "姜", "李", "周", "陆", "顾", "宁", "楚")
        names = ("玄", "尘", "道一", "凌霄", "无极", "长风", "天衡", "星河")
        target = f"{lands[_growth_rand_index(rng, len(lands))]}圣人先贤·{surnames[_growth_rand_index(rng, len(surnames))]}{names[_growth_rand_index(rng, len(names))]}"
        prefix = target.split("圣人先贤", 1)[0]
        message = f"潜入{prefix}祖地，吞噬【{target}】的遗蜕本源（{count + 1}/10）"
    else:
        kind = "同境天骄"
        surnames = ("姬", "姜", "李", "周", "陆", "顾", "宁", "楚")
        names = ("玄", "尘", "道一", "凌霄", "无极", "长风", "天衡", "星河")
        target = f"{realm}天骄·{surnames[_growth_rand_index(rng, len(surnames))]}{names[_growth_rand_index(rng, len(names))]}"
        message = f"猎杀同境界的【{target}】，吞噬其天骄本源（{count + 1}/10）"
    tianjiao["吞噬本源次数"] = count + 1
    records = tianjiao.get("吞噬本源记录")
    records = list(records) if isinstance(records, list) else []
    records.append({"目标": target, "类型": kind, "境界": realm})
    tianjiao["吞噬本源记录"] = records[-10:]
    evolved = _growth_huayunfei(tianjiao, context)
    if evolved:
        message += f"；体质蜕变为【{evolved}】"
    return {"name": name, "targetName": target, "targetType": kind,
            "realm": realm, "count": count + 1, "evolvedTo": evolved,
            "message": message}


def _growth_attempt_breakthrough(tianjiao: dict[str, Any], context: Mapping[str, Any],
                                 era_index: int, rng: Any) -> dict[str, Any] | None:
    candidates = []
    for field, limit in TIANJIAO_GROWTH_REALM_LIMITS.items():
        try:
            level = int(float(tianjiao.get(field, 1) or 1))
        except (TypeError, ValueError, OverflowError):
            level = 1
        if level > 1 and level < limit:
            candidates.append(field)
    if not candidates:
        return None
    field = candidates[_growth_rand_index(rng, len(candidates))]
    old_level = max(1, int(float(tianjiao.get(field, 1) or 1)))
    is_immortal_barrier = ((field == "mijinglevel_id" and old_level == 16)
                           or (field == "xiangulevel_id" and old_level == 15))
    if is_immortal_barrier and era_index == 4:
        return None
    barrier = 1.0
    if field == "mijinglevel_id" and old_level == 10:
        barrier = 0.65
    elif field == "mijinglevel_id" and old_level == 11:
        barrier = 0.35
    elif ((field == "mijinglevel_id" and old_level == 15)
          or (field == "xiangulevel_id" and old_level == 14)):
        barrier = 0.12
    elif is_immortal_barrier:
        barrier = 0.025
    era_factor = TIANJIAO_GROWTH_ERA_FACTORS[era_index]
    chance = min(1.0, 0.55 * (0.9 ** max(0, old_level - 1)) * barrier * era_factor)
    if _growth_float(rng.random()) >= chance:
        return None
    context_keys = {
        "mijinglevel_id": "secretLevels",
        "xiangulevel_id": "ancientLevels",
        "huafenlevel_id": "flowerLevels",
    }
    old_realm = _growth_realm_name(context, field, old_level)
    new_level = old_level + 1
    new_realm = _growth_realm_name(context, field, new_level)
    tianjiao[field] = new_level
    tianjiao["境界"] = new_realm
    return {"name": str(tianjiao.get("名号") or tianjiao.get("name") or "无名天骄"),
            "field": field, "oldLevel": old_level, "newLevel": new_level,
            "oldRealm": old_realm, "newRealm": new_realm, "chance": chance,
            "contextField": context_keys[field]}


def _growth_max_level_row(rows: Any) -> Mapping[str, Any]:
    if not isinstance(rows, (list, tuple)):
        return {}
    candidates = [row for row in rows if isinstance(row, Mapping)]
    return max(candidates, key=lambda row: _growth_float(row.get("level_id"), 0), default={})


def _growth_realm_base(tianjiao: Mapping[str, Any],
                       context: Mapping[str, Any]) -> dict[str, float]:
    rows = [
        _growth_max_level_row(context.get("cultivationLevels", context.get("cultivation_levels"))),
        _growth_max_level_row(context.get("physiqueLevels", context.get("physique_levels"))),
    ]
    for field in TIANJIAO_GROWTH_REALM_LIMITS:
        level = max(1, int(_growth_float(tianjiao.get(field), 1)))
        row = next((candidate for candidate in _growth_level_rows(context, field)
                    if int(_growth_float(candidate.get("level_id"), 0)) == level), {})
        rows.append(row)
    return {
        "攻击": sum(_growth_float(row.get("基础攻击"), 0) for row in rows),
        "防御": sum(_growth_float(row.get("基础防御"), 0) for row in rows),
        "血量上限": sum(_growth_float(row.get("基础血量"), 0) for row in rows),
    }


def _growth_item_score(item: Mapping[str, Any] | None,
                       base: Mapping[str, float]) -> int:
    if not isinstance(item, Mapping):
        return 0
    source_fields = (("atk", "攻击"), ("def", "防御"), ("HP", "血量上限"))
    raw: dict[str, float] = {}
    merged = item.get("归一属性")
    merged = merged.get("百分比") if isinstance(merged, Mapping) else {}
    merged = merged if isinstance(merged, Mapping) else {}
    for item_key, base_key in source_fields:
        raw[base_key] = _growth_float(item.get(item_key), 0)
    is_fixed = any(value > 499 for value in raw.values())
    score = 0
    for item_key, base_key in source_fields:
        stat = raw[base_key]
        extra = _growth_float(merged.get(item_key), 0)
        fixed = stat if is_fixed else 0.0
        percent = extra if is_fixed else stat + extra
        score += math.trunc(_growth_float(base.get(base_key), 0)
                            * (1 + min(499.0, percent)) + fixed)
    return score


def _growth_starter_equipment(context: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    normal = context.get("equipmentList", context.get("equipment_list", ()))
    imperial = context.get("imperialWeaponList", context.get("imperial_weapon_list", ()))
    normal = normal if isinstance(normal, (list, tuple)) else ()
    imperial = imperial if isinstance(imperial, (list, tuple)) else ()
    out: dict[str, dict[str, Any]] = {}
    for slot, name in TIANJIAO_STARTER_EQUIPMENT.items():
        pool = imperial if slot == "帝兵" else normal
        item = next((row for row in pool if isinstance(row, Mapping)
                     and str(row.get("name") or row.get("名称") or "") == name), None)
        out[slot] = (copy.deepcopy(dict(item)) if isinstance(item, Mapping) else
                     {"name": name, "type": slot, "class": "装备",
                      "atk": 0, "def": 0, "HP": 0, "bao": 0, "全属性": 0})
    return out


def _growth_equipment(tianjiao: dict[str, Any],
                      context: Mapping[str, Any]) -> dict[str, Any]:
    equipment = tianjiao.get("装备")
    equipment = dict(equipment) if isinstance(equipment, Mapping) else {}
    starter = _growth_starter_equipment(context)
    for slot, item in starter.items():
        if not isinstance(equipment.get(slot), Mapping):
            equipment[slot] = item
    tianjiao["装备"] = equipment
    return equipment


def _growth_has_percentage_stats(item: Mapping[str, Any] | None) -> bool:
    if not isinstance(item, Mapping):
        return False
    normalized = item.get("归一属性")
    percentages = normalized.get("百分比") if isinstance(normalized, Mapping) else {}
    return isinstance(percentages, Mapping) and any(
        _growth_float(value, 0) > 0 for value in percentages.values())


def _growth_random_artifact_name(slot: str, rng: Any) -> str:
    cores = TIANJIAO_ARTIFACT_CORES.get(slot, TIANJIAO_ARTIFACT_CORES["帝兵"])
    return (f"{TIANJIAO_ARTIFACT_PREFIXES[_growth_rand_index(rng, len(TIANJIAO_ARTIFACT_PREFIXES))]}"
            f"{cores[_growth_rand_index(rng, len(cores))]}·"
            f"{TIANJIAO_ARTIFACT_SUFFIXES[_growth_rand_index(rng, len(TIANJIAO_ARTIFACT_SUFFIXES))]}")


def _growth_wash_percentage_equipment(tianjiao: dict[str, Any],
                                      equipment: dict[str, Any], slot: str,
                                      rng: Any) -> str:
    current = equipment[slot]
    crafted = copy.deepcopy(dict(current))
    path_level = max(1, *(int(_growth_float(tianjiao.get(field), 1))
                          for field in TIANJIAO_GROWTH_REALM_LIMITS))
    name = str(tianjiao.get("名号") or tianjiao.get("name") or "天骄")
    if not crafted.get("天骄炼制") or crafted.get("name") == f"{name}祭炼的{slot}":
        crafted["name"] = _growth_random_artifact_name(slot, rng)
    crafted["天骄炼制"] = True
    crafted["百分比洗礼次数"] = max(0, int(_growth_float(crafted.get("百分比洗礼次数"), 0))) + 1
    normalized = crafted.get("归一属性")
    normalized = dict(normalized) if isinstance(normalized, Mapping) else {}
    percentages = normalized.get("百分比")
    percentages = dict(percentages) if isinstance(percentages, Mapping) else {}
    stat = ("atk", "def", "HP")[_growth_rand_index(rng, 3)]
    raw_rate = 0.01 + path_level * 0.002 + _growth_float(rng.random()) * 0.03
    rate = float(Decimal(str(raw_rate)).quantize(
        Decimal("0.001"), rounding=ROUND_HALF_UP))
    percentages[stat] = _growth_float(percentages.get(stat), 0) + rate
    normalized["百分比"] = percentages
    crafted["归一属性"] = normalized
    equipment[slot] = crafted
    action = f"第{crafted['百分比洗礼次数']}次洗礼" if _growth_has_percentage_stats(current) else "炼成"
    return f"{action}百分比{slot}【{crafted['name']}】（{stat}+{rate * 100:.1f}%）"


def _growth_improve_equipment(tianjiao: dict[str, Any], context: Mapping[str, Any],
                              rng: Any) -> str:
    equipment = _growth_equipment(tianjiao, context)
    slot = ("武器", "护具", "法宝")[_growth_rand_index(rng, 3)]
    current = equipment[slot]
    wash_chance = 0.7 if _growth_has_percentage_stats(current) else 0.3
    if _growth_float(rng.random()) < wash_chance:
        return _growth_wash_percentage_equipment(tianjiao, equipment, slot, rng)
    realm = _growth_realm_base(tianjiao, context)
    normal = context.get("equipmentList", context.get("equipment_list", ()))
    special = context.get("specialEquipmentList", context.get("special_equipment_list", ()))
    rows = [row for source in (normal, special) if isinstance(source, (list, tuple))
            for row in source if isinstance(row, Mapping)]
    candidates = [row for row in rows
                  if str(row.get("type") or "") == slot
                  and not row.get("岁云专属") and not row.get("不可随机获取")
                  and _growth_item_score(row, realm) > _growth_item_score(current, realm)]
    if not candidates:
        class _MinimumRandom:
            @staticmethod
            def random() -> float:
                return 0.0
        return _growth_wash_percentage_equipment(
            tianjiao, equipment, "武器", _MinimumRandom())
    found = candidates[_growth_rand_index(rng, len(candidates))]
    equipment[slot] = copy.deepcopy(dict(found))
    return f"搜刮并换上{slot}【{found.get('name') or found.get('名称') or '未知装备'}】"


def _growth_improve_extra(tianjiao: dict[str, Any], context: Mapping[str, Any],
                          rng: Any) -> str:
    base = _growth_realm_base(tianjiao, context)
    rate = 0.005 + _growth_float(rng.random()) * 0.015
    gains = {
        "攻击加成": max(1, math.trunc(base["攻击"] * rate)),
        "防御加成": max(1, math.trunc(base["防御"] * rate)),
        "生命加成": max(1, math.trunc(base["血量上限"] * rate)),
    }
    for field, gain in gains.items():
        tianjiao[field] = _growth_float(tianjiao.get(field), 0) + gain
    return f"夯实道基，额外全属性提升{rate * 100:.1f}%基础值"


def _growth_improve_technique(tianjiao: dict[str, Any], context: Mapping[str, Any],
                              rng: Any) -> str | None:
    learned = tianjiao.get("学习的功法")
    learned = list(learned) if isinstance(learned, (list, tuple)) else []
    pool = context.get("techniqueList", context.get("technique_list", ()))
    names = [str(row.get("name") or row.get("名称") or "").strip()
             for row in pool if isinstance(row, Mapping) and row.get("class") == "功法"] \
        if isinstance(pool, (list, tuple)) else []
    names = [name for name in names if name and name not in learned]
    if not names:
        return None
    name = names[_growth_rand_index(rng, len(names))]
    learned.append(name)
    tianjiao["学习的功法"] = learned
    return f"参悟功法【{name}】"


def _growth_authority(tianjiao: Mapping[str, Any]) -> tuple[int, str]:
    mijing = max(0, int(_growth_float(tianjiao.get("mijinglevel_id"), 0)))
    xiangu_raw = max(0, int(_growth_float(tianjiao.get("xiangulevel_id"), 0)))
    huafen_raw = max(0, int(_growth_float(tianjiao.get("huafenlevel_id"), 0)))
    xiangu_map = ((25, 24), (24, 23), (23, 22), (22, 21), (21, 20),
                  (19, 19), (17, 18), (16, 17), (15, 16), (14, 15),
                  (13, 14), (12, 13), (11, 12), (9, 11), (8, 10))
    huafen_map = ((25, 24), (24, 23), (23, 22), (22, 21), (21, 20),
                  (20, 19), (18, 18), (17, 17), (15, 16), (14, 15),
                  (13, 14), (12, 13), (11, 12), (10, 11), (8, 10),
                  (7, 9), (6, 8), (5, 7), (4, 6))
    xiangu = next((mapped for required, mapped in xiangu_map if xiangu_raw >= required), xiangu_raw)
    huafen = next((mapped for required, mapped in huafen_map if huafen_raw >= required), huafen_raw)
    authority = max(mijing, xiangu, huafen)
    selected = str(tianjiao.get("额外体系") or "")
    if selected in {"mijing", "xiangu", "huafen"}:
        path = selected
    elif huafen >= max(mijing, xiangu) and huafen_raw > 1:
        path = "huafen"
    else:
        path = "xiangu" if xiangu > mijing else "mijing"
    return authority, path


def _growth_imperial_wash_limit(tianjiao: Mapping[str, Any]) -> int:
    authority, _path = _growth_authority(tianjiao)
    for required, limit in ((24, 38), (23, 29), (22, 11), (21, 10), (20, 9),
                            (18, 8), (17, 7), (16, 6), (15, 5), (12, 4),
                            (11, 3)):
        if authority >= required:
            return limit
    return 2


def _growth_imperial_stat_caps(tianjiao: Mapping[str, Any], context: Mapping[str, Any],
                               wash_count: int) -> dict[str, int]:
    starter = _growth_starter_equipment(context)["帝兵"]
    values = {field: max(0, int(_growth_float(starter.get(field), 0)))
              for field in ("atk", "def", "HP")}
    for _ in range(max(0, min(_growth_imperial_wash_limit(tianjiao), int(wash_count)))):
        values = {field: max(1, math.floor(value * 2 + 0.5))
                  for field, value in values.items()}
    return values


def _growth_imperial_all_cap(tianjiao: Mapping[str, Any]) -> float:
    authority, _path = _growth_authority(tianjiao)
    wash_limit = _growth_imperial_wash_limit(tianjiao)
    rank_growth = sum(TIANJIAO_IMPERIAL_GAINS[:wash_limit])
    learned = tianjiao.get("学习的功法")
    nurture = 50 if isinstance(learned, (list, tuple, set)) and "兵字秘" in learned else 10
    engraving = 5 if authority >= 13 else 0
    tribulation = (55 if authority >= 15 else 35 if authority >= 14 else
                   20 if authority >= 13 else 10 if authority >= 12 else
                   5 if authority >= 11 else 0)
    return round(1.2 + nurture + rank_growth + engraving + tribulation, 1)


def _growth_reconcile_imperial(tianjiao: dict[str, Any],
                               context: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    equipment = _growth_equipment(tianjiao, context)
    weapon = equipment.get("帝兵")
    if not isinstance(weapon, Mapping) or not (
            weapon.get("author_name") == tianjiao.get("名号") or weapon.get("天骄本命")):
        return None, None
    weapon = dict(weapon)
    wash_limit = _growth_imperial_wash_limit(tianjiao)
    before_wash = max(0, int(_growth_float(weapon.get("洗礼次数"), 0)))
    after_wash = min(before_wash, wash_limit)
    _authority, path = _growth_authority(tianjiao)
    ranks = TIANJIAO_IMPERIAL_RANKS["mijing" if path == "mijing" else "xiangu"]
    rank = ranks[min(after_wash, len(ranks) - 1)]
    cap = _growth_imperial_all_cap(tianjiao)
    before_all = max(0.0, _growth_float(weapon.get("全属性"), 0))
    after_all = min(before_all, cap)
    stat_caps = _growth_imperial_stat_caps(tianjiao, context, after_wash)
    before_stats = {field: max(0, int(_growth_float(weapon.get(field), 0)))
                    for field in stat_caps}
    after_stats = {field: min(before_stats[field], stat_caps[field]) for field in stat_caps}
    if (before_wash == after_wash and weapon.get("品阶") == rank
            and before_all == after_all and before_stats == after_stats):
        return None, None
    weapon["洗礼次数"] = after_wash
    weapon["品阶"] = rank
    weapon["全属性"] = after_all
    weapon.update(after_stats)
    weapon["理论三维上限"] = stat_caps
    equipment["帝兵"] = weapon
    details = "、".join(f"{field}:{before_stats[field]}→{after_stats[field]}"
                        for field in stat_caps if before_stats[field] != after_stats[field])
    note = (f"帝兵自检纠正【{weapon.get('name') or '本命道兵'}】：洗礼{before_wash}→{after_wash}，"
            f"品阶校准为{rank}，全属性{before_all:g}→{after_all:g}（理论上限{cap:g}）"
            + (f"，三维{details}" if details else ""))
    return weapon, note


def _growth_improve_imperial(tianjiao: dict[str, Any], context: Mapping[str, Any],
                             rng: Any) -> str | None:
    equipment = _growth_equipment(tianjiao, context)
    weapon, correction = _growth_reconcile_imperial(tianjiao, context)
    if weapon is None:
        weapon = copy.deepcopy(dict(equipment["帝兵"]))
    name = str(tianjiao.get("名号") or tianjiao.get("name") or "天骄")
    was_forged = weapon.get("author_name") == name and weapon.get("name") != TIANJIAO_STARTER_EQUIPMENT["帝兵"]
    legacy_name = f"{name}·本命道兵"
    weapon_name = (_growth_random_artifact_name("帝兵", rng)
                   if not was_forged or weapon.get("name") == legacy_name else weapon.get("name"))
    wash_count = max(0, int(_growth_float(weapon.get("洗礼次数"), 0)))
    wash_limit = _growth_imperial_wash_limit(tianjiao)
    if wash_count >= wash_limit:
        return correction
    next_wash = wash_count + 1
    gain = TIANJIAO_IMPERIAL_GAINS[wash_count]
    cap = _growth_imperial_all_cap(tianjiao)
    stat_caps = _growth_imperial_stat_caps(tianjiao, context, next_wash)
    authority, path = _growth_authority(tianjiao)
    ranks = TIANJIAO_IMPERIAL_RANKS["mijing" if path == "mijing" else "xiangu"]
    def grow(value: Any) -> int:
        return max(1, math.floor(_growth_float(value, 0) * 2 + 0.5))
    weapon.update({
        "name": weapon_name, "type": "帝兵", "class": "装备",
        "品阶": ranks[min(next_wash, len(ranks) - 1)], "author_name": name,
        "天骄本命": True, "洗礼次数": next_wash, "洗礼上限": wash_limit,
        "理论全属性上限": cap, "理论三维上限": stat_caps,
        "atk": min(stat_caps["atk"], grow(equipment["帝兵"].get("atk"))),
        "def": min(stat_caps["def"], grow(equipment["帝兵"].get("def"))),
        "HP": min(stat_caps["HP"], grow(equipment["帝兵"].get("HP"))),
        "bao": min(1.0, max(_growth_float(weapon.get("bao"), 0), authority * 0.03) + 0.01),
        "全属性": min(cap, _growth_float(weapon.get("全属性"), 0) + gain),
    })
    equipment["帝兵"] = weapon
    action = f"第{next_wash}/{wash_limit}次洗礼" if was_forged else "炼成"
    note = f"{action}本命帝兵【{weapon_name}】，晋升{weapon['品阶']}（全属性+{gain}，上限{cap:g}）"
    return (f"{correction}；{note}") if correction else note


def _growth_improve(tianjiao: dict[str, Any], context: Mapping[str, Any],
                    rng: Any) -> list[str]:
    actions = ("equipment", "imperial", "extra", "technique")
    count = 1 + _growth_rand_index(rng, len(actions))
    shuffled = list(actions)
    rng.shuffle(shuffled) if callable(getattr(rng, "shuffle", None)) else None
    out: list[str] = []
    _weapon, correction = _growth_reconcile_imperial(tianjiao, context)
    if correction:
        out.append(correction)
    for action in shuffled[:count]:
        if action == "equipment":
            out.append(_growth_improve_equipment(tianjiao, context, rng))
        elif action == "imperial":
            imperial = _growth_improve_imperial(tianjiao, context, rng)
            if imperial:
                out.append(imperial)
        elif action == "extra":
            out.append(_growth_improve_extra(tianjiao, context, rng))
        else:
            technique = _growth_improve_technique(tianjiao, context, rng)
            if technique:
                out.append(technique)
    return out


def apply_world_year_growth(tianjiao: dict[str, Any], status: dict[str, Any],
                            world_year: int, context: Mapping[str, Any] | None = None,
                            *, rng: Any | None = None,
                            watermark_key: str = "天骄成长处理纪年",
                            force: bool = False) -> dict[str, Any]:
    """Apply source Tianjiao growth once for a world-year milestone.

    This pure API mutates the supplied profile/status and returns a report. It
    only grows independent Tianjiao (遮天位面/九天十地/阳间). The caller owns
    persistence and announcements; `watermark_key` makes retries idempotent.
    """
    context = context if isinstance(context, Mapping) else {}
    status = status if isinstance(status, dict) else {}
    profile = tianjiao if isinstance(tianjiao, dict) else {}
    name = str(profile.get("name") or profile.get("名号") or "无名天骄")
    try:
        year = int(world_year)
    except (TypeError, ValueError, OverflowError):
        return {"processed": False, "reason": "invalid-world-year", "name": name}
    try:
        last = int(float(status.get(watermark_key, -1) or -1))
    except (TypeError, ValueError, OverflowError):
        last = -1
    if not force and year <= last:
        return {"processed": False, "reason": "watermark", "name": name, "worldYear": year}
    status[watermark_key] = year
    plane = profile.get("位面", profile.get("plane"))
    try:
        independent = float(plane) in INDEPENDENT_TIANJIAO_PLANES
    except (TypeError, ValueError, OverflowError):
        independent = str(plane or "") in {"遮天位面", "九天十地", "阳间"}
    result: dict[str, Any] = {
        "processed": True, "name": name, "worldYear": year,
        "recovered": None, "breakthrough": None, "improvements": [],
        "bloodline": None, "blocked": False,
    }
    rng = rng or random.Random(f"tianjiao-growth:{name}:{year}")
    result["recovered"] = recover_tianjiao_from_setback(status, year)
    if not independent:
        return result
    try:
        raw_era_index = context.get("eraIndex", context.get("era_index", 2))
        era_index = max(0, min(4, int(2 if raw_era_index is None else raw_era_index)))
    except (TypeError, ValueError, OverflowError):
        era_index = 2
    if not status.get("isAlive", True) or bool(status.get("isHealing")):
        return result
    result["bloodline"] = _growth_advance_special(profile, context, rng)
    if year <= 0 or year % TIANJIAO_GROWTH_INTERVAL:
        return result
    if bool(status.pop("下次证道阻断", False)):
        result["blocked"] = True
    else:
        result["breakthrough"] = _growth_attempt_breakthrough(profile, context, era_index, rng)
    multiplier = _growth_float(status.pop("下次自强倍率", 1.0), 1.0)
    chance = TIANJIAO_GROWTH_IMPROVEMENT_CHANCES[era_index] * max(0.0, multiplier)
    if _growth_float(rng.random()) < chance:
        result["improvements"] = _growth_improve(profile, context, rng)
    return result


def apply_world_year_growth_batch(rows: list[tuple[dict[str, Any], dict[str, Any]]],
                                  world_year: int, context: Mapping[str, Any] | None = None,
                                  *, rng: Any | None = None,
                                  watermark_key: str = "天骄成长处理纪年") -> list[dict[str, Any]]:
    """Batch wrapper for callers holding a list of (profile, status) pairs."""
    reports = []
    for profile, status in rows or ():
        reports.append(apply_world_year_growth(profile, status, world_year, context,
                                               rng=rng, watermark_key=watermark_key))
    return reports
