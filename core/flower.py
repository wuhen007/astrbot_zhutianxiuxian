"""花粉进化路（W8-B3）：25 境进化链 / 异变污染 / 道则悟道 / 祖种孕育 / 花粉渡劫 / 极尽蜕变。

原版依据：`apps/User/FlowerPollenPath.js`（16 条 reg）+ `model/flowerPollenPath.js`（1121 行）
+ `resources/data/Level/花粉进化路体系.json`（25 境）+ `model/shengxuContent.js`。

当前花粉路提供入口、进化、悟道、圣墟机缘、渡劫与极境指令：
- 指令 15 条：踏上 / 面板 / 境界表 / 花粉位面 / 感应异变 / 进化 / 服用异果 /
  净化隐患 / 重塑进化根基 / 花粉悟道 / 祖种悟道 / 孕育超级异果 / 服用超级异果 /
  花粉渡劫 / 极尽蜕变（面板含别名，渡劫状态并入面板）。
- 花粉战斗神术、六种呼吸法、七妙宝术与圣墟九重场域由 `core/shengxu.py` 管理。

当前已对齐：踏上花粉路要求原版练气/炼体各第 42 境；`PlayerDoc` 为 0-based，
因此入口检查双轨下标各 ≥41。路线启动会持久化选择并执行三条额外体系互斥检查。

shortcut（仍与原版有差异，需在路线全景计划中逐项复核）：
1. 原版进化 cost = `1 亿 × 2^level × 时代系数`；本移植修为量级小三档，
   `EVOLUTION_BASE_COST` 取 10 万（÷1000）；主入口已把全服时代系数和成功率偏移传入。
2. 原版祖种/石罐为圣墟副本机缘并全服唯一；「感应异变」不再直接发放祖种或石罐，
   防止绕过圣墟探索与石罐线索认主流程。
3. 花粉极境按原版每项增加 3% 花粉路基础三维；成功率、悟道收益和等效权柄
   是移植额外加成，继续保留。
4. 花粉位面由原版坐标记忆与位面穿梭系统决定；`#花粉位面` 只展示坐标与穿梭指引，
   不能直接切换位面或绕过境界、资源和旅途条件。
5. 花粉悟道已接入原版收益因子、道心/悟道功法/岁云成本修正、先天道痕、普通悟道熟练度增长
   与祖种独立折扣；普通悟道应用问道签，祖种悟道不应用。玩家行动中不能悟道，惰性成熟的祖种
   状态在失败返回时也会落盘。超级异果仍按本移植规则清空根基损伤与始祖污染、补满已开启但未圆满的道则。
6. 原版超级异果收益 `2,000,000 × 三体系等级乘积`；本移植按 ÷10 折算为
   `2_000_000 × 花粉境 × (炼体境+1) // 10`。
"""

from __future__ import annotations
try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
from .clock import day_key

import random
import time
import math
from collections.abc import Mapping
from typing import Any

# ---------------------------------------------------------------- 25 境

LEVELS: tuple[str, ...] = (
    "普通人", "觉醒境", "枷锁境", "逍遥境", "观想境", "餐霞境", "塑形境", "金身境",
    "亚圣境", "圣者境", "映照诸天", "神祇境", "神将境", "神王境", "天尊境",
    "混元境——大能", "大宇境/究极境", "宇究境", "仙王", "仙王巨头",
    "道祖——准仙帝", "路尽级仙帝", "祭道", "祭道之上", "唯一道之上",
)

# ---------------------------------------------------------------- 媒介 / 异果 / 净化

MEDIA: dict[str, dict[str, int | float]] = {
    "普通进化花粉": {"quality": 1, "chance": 0.05, "risk": 12, "accum": 10},
    "灵性进化花粉": {"quality": 2, "chance": 0.12, "risk": 8, "accum": 14},
    "神性进化花粉": {"quality": 3, "chance": 0.20, "risk": 4, "accum": 20},
    "无暇进化花粉": {"quality": 4, "chance": 0.30, "risk": 1, "accum": 28},
}
MEDIA_GATES: tuple[tuple[int, int], ...] = ((2, 1), (6, 2), (11, 3), (18, 4))
BREATHING_BONUSES: dict[str, float] = {
    "基础呼吸法": 0.03, "形意呼吸法": 0.06, "太极呼吸法": 0.08,
    "大雷音呼吸法": 0.12, "道引呼吸法": 0.16, "盗引呼吸法": 0.20,
}
PHYSIQUE_WUDAO_BONUSES: dict[str, float] = {
    "小成·荒古圣体": 0.05, "大成·荒古圣体": 0.10,
    "小成·苍天霸体": 0.05, "大成·苍天霸体": 0.10,
    "先天道胎": 0.25, "先天圣体道胎": 0.30,
    "混沌体": 0.35, "先天混沌圣体道胎": 0.45,
}
WUDAO_GONGFA_COST_RATES = (0.0, 0.03, 0.06, 0.09, 0.12, 0.15)
BRANCH_CHANCE_SHIFTS = {"大宇": -0.02, "究极": 0.04, "宇究": 0.02}
FLOWER_BRANCHES = frozenset({"大宇", "究极"})

FRUITS: dict[str, dict[str, int]] = {
    "进化异果": {"accum": 20, "risk": 6, "pollution": 2, "root": 2},
    "本源异果": {"accum": 45, "risk": 12, "pollution": 5, "root": 5},
    "祖种异果": {"accum": 90, "risk": 20, "pollution": 9, "root": 9},
}
PURIFY: dict[str, dict[str, int]] = {
    "净化花露": {"risk": 30, "pollution": 20, "root": 12},
    "本源圣药": {"risk": 60, "pollution": 60, "root": 45},
}
SEED = "花粉路祖种"
JAR = "神秘石罐"
SUPER = "超级异果"

PLANES: dict[str, int] = {"小阴间": 11, "大阴间": 13, "阳间": 17}

EVOLUTION_BASE_COST = 100_000       # 原版 1 亿 ÷1000，见模块头 shortcut 2
ACTIVATE_GATE = 41                  # 原版 level_id / Physique_id ≥42（PlayerDoc 为 0-based）
ERA_COST_RATES = (0.75, 0.8, 1.0, 2.0, 3.0)
ERA_CHANCE_SHIFTS = (0.08, 0.04, 0.0, -0.08, -0.15)
RISK_MAX = 200
POLLUTION_MAX = 100
POLLUTED_THRESHOLD = 60
ROOT_MAX = 100
MARK_SECONDS = 24 * 3600
BREED_SECONDS = 8 * 3600
DORMANT_SECONDS = 24 * 3600
WUDAO_DAILY_LIMIT = 3
SEED_WUDAO_LIMIT = 3
SENSE_ACCUM = 8
PURIFY_CLEAR_BONUS = 50

# 道则：花粉境 → (名称, 圆满所需道韵, 单次基础收益)
DAO_RULES: dict[int, tuple[str, int, int]] = {
    9: ("圣者花粉道则", 600, 24),
    11: ("映照法则", 1200, 40),
    14: ("神王道则", 2400, 80),
    16: ("混元本源法则", 4800, 160),
    19: ("仙王道则", 9600, 320),
    21: ("道祖法则", 19200, 640),
    22: ("路尽法则", 38400, 1280),
    23: ("祭道法则", 76800, 2560),
    24: ("超脱法则", 153600, 5120),
}

# 渡劫：花粉境 → (劫名, 阶段数, 单阶段成功率, cost 比率, 失败隐患, 失败污染,
#                 成功积淀, 成功隐患减, 成功污染减)
TRIB_RULES: dict[int, tuple[str, int, float, float, int, int, int, int, int]] = {
    5: ("观想花劫", 3, 0.82, 0.04, 6, 4, 24, 8, 4),
    7: ("王境花劫", 3, 0.78, 0.05, 8, 5, 32, 10, 5),
    9: ("圣者花劫", 3, 0.72, 0.06, 10, 7, 45, 14, 7),
    11: ("映照诸天劫", 4, 0.68, 0.07, 12, 8, 60, 16, 8),
    14: ("神王生命劫", 4, 0.64, 0.08, 14, 9, 80, 18, 9),
    16: ("混元本源劫", 4, 0.60, 0.09, 16, 10, 100, 20, 10),
    17: ("大宇究极分岔劫", 3, 0.58, 0.10, 18, 12, 120, 22, 12),
    19: ("仙王不朽劫", 4, 0.54, 0.11, 20, 14, 150, 24, 14),
    21: ("道祖开路劫", 4, 0.50, 0.12, 22, 16, 190, 26, 16),
    22: ("路尽终极劫", 4, 0.46, 0.13, 24, 18, 240, 28, 18),
    23: ("祭道焚因果劫", 4, 0.42, 0.14, 26, 20, 300, 30, 20),
    24: ("超脱离尘劫", 4, 0.38, 0.15, 28, 22, 360, 32, 22),
}
TRIBULATION_WAVES_PER_STAGE = 10
TRIBULATION_WAVE_INTERVAL_SECONDS = 3.0
TRIBULATION_DAMAGE_MULTIPLIERS = {
    5: 2, 7: 3, 9: 3, 11: 4, 14: 5, 16: 6,
    17: 5, 19: 7, 21: 8, 22: 9, 23: 11, 24: 13,
}
TRIBULATION_STAGE_RATIOS = {
    3: (0.25, 0.6, 1.0),
    4: (0.2, 0.45, 0.75, 1.0),
}
TRIBULATION_STAGE_NAMES: dict[int, tuple[str, ...]] = {
    5: ("花粉入梦", "观想真形", "神魂定锚"),
    7: ("王域初鸣", "血肉重塑", "王道落印"),
    9: ("圣域显化", "花粉潮汐", "圣道定锚"),
    11: ("映照自身", "诸天回响", "真灵分光", "法则归一"),
    14: ("神王真形", "万道共振", "生命跃迁", "神王道果"),
    16: ("混元归一", "本源反噬", "大宇门槛", "究极定型"),
    17: ("分支显影", "道果分岔", "自身路定型"),
    19: ("不朽真形", "界海回响", "王域成环", "仙王道果"),
    21: ("文明道火", "诸天映照", "道祖立誓", "祖源反扑"),
    22: ("路尽回望", "万道寂灭", "自身路尽", "终极定锚"),
    23: ("焚尽旧道", "祭掉因果", "新道重燃", "祭道定形"),
    24: ("诸世剥离", "唯一真形", "超脱定锚", "彼岸回望"),
}
TRIBULATION_ERA_DIFFICULTY = (0.8, 0.85, 1.0, 1.3, 1.6)
TRIBULATION_FAILURE_PROTECTION = 0.03
TRIBULATION_FAILURE_PROTECTION_CAP = 0.15

# 极境：(所需花粉境, 名称, 消耗积淀, 隐患上限)
EXTREMES: tuple[tuple[int, str, int, int], ...] = (
    (2, "本源觉醒", 40, 200),
    (3, "十二枷锁尽断", 60, 200),
    (4, "无敌画卷", 100, 200),
    (5, "观想真形", 120, 200),
    (10, "大圣道果", 160, 100),
    (14, "恒王道果", 200, 80),
    (16, "究极根基", 240, 35),
    (17, "大宇净化", 260, 35),
    (21, "道祖道果", 320, 70),
    (22, "路尽道果", 380, 60),
    (23, "祭道蜕变", 450, 50),
)

# 原版 model/realmAuthority.js：花粉境 → 等效权柄（本移植同量级下标）
AUTHORITY_MAP: dict[int, int] = {
    4: 6, 7: 9, 8: 10, 10: 11, 11: 12, 12: 13, 13: 14, 14: 15, 15: 16,
    17: 17, 18: 18, 20: 19, 21: 20, 22: 21, 23: 22, 24: 23, 25: 24,
}


# ---------------------------------------------------------------- 状态

def _defaults() -> dict[str, Any]:
    return {
        "level": 1, "accum": 0, "risk": 0, "pollution": 0, "mark_until": 0.0,
        "root": 0, "extremes": [], "dao": {}, "dao_date": "", "dao_count": 0,
        "branch": "", "former_branch": "",
        "completed": [], "trib_fail": {}, "trib_history": [], "seed_wudao": 0,
        "breed_at": 0.0, "dormant_until": 0.0, "ready": 0, "super_used": 0,
        "sense_date": "", "plane": "小阴间",
    }


def state_of(doc: Any) -> dict[str, Any] | None:
    raw = doc.ext.get("flower") if isinstance(getattr(doc, "ext", None), Mapping) else None
    if not isinstance(raw, Mapping):
        return None
    st = dict(_defaults())
    st.update({k: v for k, v in raw.items() if k in st})
    st["extremes"] = list(st["extremes"] or [])
    st["completed"] = list(st["completed"] or [])
    st["dao"] = dict(st["dao"] or {})
    st["trib_fail"] = dict(st["trib_fail"] or {})
    st["trib_history"] = list(st.get("trib_history") or [])
    legacy = doc.ext.get("legacy_source") if isinstance(doc.ext, Mapping) else None
    if isinstance(legacy, Mapping):
        if not st["branch"]:
            st["branch"] = str(legacy.get("花粉路分支") or "")
        if not st["former_branch"]:
            st["former_branch"] = str(legacy.get("花粉路前身分支") or "")
    if int(st.get("level", 1) or 1) >= 18:
        st["branch"] = "宇究"
        if st["former_branch"] not in FLOWER_BRANCHES:
            st["former_branch"] = ""
    elif int(st.get("level", 1) or 1) >= 17:
        if st["branch"] not in FLOWER_BRANCHES:
            st["branch"] = st["former_branch"] if st["former_branch"] in FLOWER_BRANCHES else ""
        if st["former_branch"] not in FLOWER_BRANCHES:
            st["former_branch"] = st["branch"]
    return st


def path_attribute_multiplier(doc: Any) -> float:
    """Original flower-route base-stat multiplier: pollution and flower wounds."""
    st = state_of(doc)
    pollution_multiplier = (0.9 if st is not None
                            and int(st.get("pollution", 0) or 0) >= POLLUTED_THRESHOLD
                            else 1.0)
    try:
        from . import zhengdao
        wound_multiplier = float(zhengdao.effects(doc).get("attr_multiplier", 1.0) or 1.0)
    except (AttributeError, TypeError, ValueError, OverflowError):
        wound_multiplier = 1.0
    return max(0.0, pollution_multiplier * wound_multiplier)


def set_state(doc: Any, st: Mapping[str, Any]) -> None:
    persisted = dict(st)
    level = int(persisted.get("level", 1) or 1)
    if level >= 17:
        branch, former = branch_state(doc, persisted)
        persisted["branch"] = branch
        persisted["former_branch"] = former
        legacy = doc.ext.get("legacy_source")
        if not isinstance(legacy, dict):
            legacy = doc.ext["legacy_source"] = {}
        if branch:
            legacy["花粉路分支"] = branch
        else:
            legacy.pop("花粉路分支", None)
        if former:
            legacy["花粉路前身分支"] = former
        else:
            legacy.pop("花粉路前身分支", None)
    doc.ext["flower"] = persisted
    from . import extra_cultivation
    extra_cultivation.set_level(doc, "huafen", level)


def branch_state(doc: Any, st: Mapping[str, Any] | None = None) -> tuple[str, str]:
    """Return source-compatible branch/current former branch from modern or legacy state."""
    st = st if isinstance(st, Mapping) else state_of(doc)
    if not isinstance(st, Mapping):
        return "", ""
    level = int(st.get("level", 1) or 1)
    if level < 17:
        return "", ""
    legacy = doc.ext.get("legacy_source") if isinstance(getattr(doc, "ext", None), Mapping) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    current = str(st.get("branch") or legacy.get("花粉路分支") or "")
    former = str(st.get("former_branch") or legacy.get("花粉路前身分支") or "")
    if level == 17:
        branch = current if current in FLOWER_BRANCHES else former if former in FLOWER_BRANCHES else ""
        return branch, branch
    former_branch = former if former in FLOWER_BRANCHES else current if current in FLOWER_BRANCHES else ""
    return "宇究", former_branch


def _date_key(now: float) -> str:
    return day_key(now)


def _have(inv: Mapping[str, int], name: str, qty: int = 1) -> bool:
    return int(inv.get(name, 0) or 0) >= qty


def _xueqi(doc: Any) -> int:
    return int(doc.ext.get("xueqi", 0) or 0)


def _set_xueqi(doc: Any, value: int) -> None:
    doc.ext["xueqi"] = max(0, int(value))


def tribulation_lock_active(doc: Any, now: float | None = None) -> bool:
    """Read the portable equivalent of the source tribulation lease.

    AstrBot normally stores the lease in the action-reservation table; this
    pure-core check also accepts imported/diagnostic document markers so a
    direct route call cannot bypass an active external tribulation.
    """
    now = time.time() if now is None else float(now)
    ext = getattr(doc, "ext", {}) or {}
    if not isinstance(ext, Mapping):
        return False
    for key in ("tribulation_lock", "flower_tribulation_lock", "渡劫锁",
                "tribulation_active", "渡劫中"):
        raw = ext.get(key)
        if isinstance(raw, Mapping):
            if raw.get("locked") is False or raw.get("active") is False:
                continue
            expires = raw.get("expires_at", raw.get("expires", raw.get("until", 0)))
            try:
                if expires and float(expires) <= now:
                    continue
            except (TypeError, ValueError, OverflowError):
                pass
            return True
        if isinstance(raw, bool) and raw:
            return True
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and float(raw) > now:
            return True
    for key in ("tribulation_lock_until", "渡劫锁至"):
        try:
            if float(ext.get(key, 0) or 0) > now:
                return True
        except (TypeError, ValueError, OverflowError):
            continue
    return False


def _clamp(st: dict[str, Any]) -> None:
    st["level"] = max(1, min(25, int(st["level"])))
    st["accum"] = max(0, int(st["accum"]))
    st["risk"] = max(0, min(RISK_MAX, int(st["risk"])))
    st["pollution"] = max(0, min(POLLUTION_MAX, int(st["pollution"])))
    st["root"] = max(0, min(ROOT_MAX, int(st["root"])))


def _settle_breed(st: dict[str, Any], now: float) -> str:
    """祖种孕育惰性结算：8h 产出 → 24h 沉寂。"""
    if st["breed_at"] > 0 and now >= float(st["breed_at"]) + BREED_SECONDS:
        st["ready"] = int(st["ready"] or 0) + 1
        st["breed_at"] = 0.0
        st["dormant_until"] = now + DORMANT_SECONDS
        st["seed_wudao"] = 0
        return "祖种孕育完成，可领取超级异果×1（#服用超级异果）；祖种进入 24 小时沉寂。"
    return ""


def required_quality(target: int) -> int:
    q = 1
    for low, quality in MEDIA_GATES:
        if target >= low:
            q = quality
    return q


def media_of_quality(quality: int) -> str:
    for name, row in MEDIA.items():
        if int(row["quality"]) == quality:
            return name
    return "无暇进化花粉"


def _era_index(value: Any) -> int:
    try:
        return max(0, min(4, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 2


def evo_cost(level: int, era_index: int = 2) -> int:
    return int(EVOLUTION_BASE_COST * (2 ** max(1, int(level)))
               * ERA_COST_RATES[_era_index(era_index)])


def dao_progress(st: Mapping[str, Any], level: int) -> tuple[int, int]:
    rule = DAO_RULES.get(level)
    if not rule:
        return 0, 0
    return int(st["dao"].get(str(level), 0) or 0), int(rule[1])


def equivalent_level(doc: Any) -> int:
    """第三轨：花粉境换算的等效境界（B0 注册制），极境每项 +1。"""
    st = state_of(doc)
    if st is None:
        return 0
    lv = int(st["level"])
    out = 0
    for key, val in AUTHORITY_MAP.items():
        if key <= lv:
            out = max(out, val)
    return min(63, out + len(st["extremes"]))


def level_name(level: int) -> str:
    return LEVELS[max(1, min(25, int(level))) - 1]


# ---------------------------------------------------------------- 指令逻辑

def activate(doc: Any, inv: Mapping[str, int]) -> tuple[bool, str, dict[str, int]]:
    if state_of(doc) is not None:
        return False, "【花粉进化路·已开启】已踏上花粉进化路，无需重复开启。", {}
    if doc.realm_index < ACTIVATE_GATE or doc.physique_index < ACTIVATE_GATE:
        return False, (f"踏上花粉路需练气与炼体各达原版第 42 境"
                       f"（当前 {doc.realm_index + 1} / {doc.physique_index + 1}）。"), {}
    from . import extra_cultivation
    selected, reason, level = extra_cultivation.begin_track(doc, "huafen")
    if not selected:
        return False, reason, {}
    initial = _defaults()
    initial["level"] = level
    set_state(doc, initial)
    return True, ("【花粉路开启】自今日起以花粉为舟、以异果为薪，另证一条进化之路。\n"
                  "赠【普通进化花粉】×3。\n"
                  "下一步：#感应异变 取媒介 → #进化 提升花粉境。"), {"普通进化花粉": 3}


def set_plane(doc: Any, name: str) -> tuple[bool, str, dict[str, int]]:
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    if name not in PLANES:
        return False, f"未知位面。可选：{' / '.join(PLANES)}。", {}
    # Compatibility pure helper retained for old imports/self-checks. The
    # production command does not call this shortcut; it uses core.plane.
    st["plane"] = name
    set_state(doc, st)
    return True, f"已置身「{name}」，该位面法则允许的花粉进化上限为第 {PLANES[name]} 境。", {}


def sense(doc: Any, inv: Mapping[str, int], now: float,
          rng: random.Random) -> tuple[bool, str, dict[str, int]]:
    """#感应异变：每日一次，产媒介 / 净化物 / 异果；稀有唯一机缘来自圣墟。"""
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    today = _date_key(now)
    if st["sense_date"] == today:
        return False, "今日已感应过异变，明日再来。", {}
    target = min(25, int(st["level"]) + 1)
    medium = media_of_quality(required_quality(target))
    delta: dict[str, int] = {medium: 3 + rng.randrange(3)}
    lines = [f"【感应异变】冥冥中捕捉到一缕进化道韵｜进化积淀 +{SENSE_ACCUM}",
             f"获得「{medium}」×{delta[medium]}（下一境第 {target} 境所需品阶）"]
    if rng.random() < 0.35:
        delta["净化花露"] = 1
        lines.append("额外获得「净化花露」×1")
    if rng.random() < 0.18:
        fruit = "祖种异果" if int(st["level"]) >= 14 else (
            "本源异果" if int(st["level"]) >= 7 else "进化异果")
        delta[fruit] = 1
        lines.append(f"异变凝出「{fruit}」×1")
    st["sense_date"] = today
    st["accum"] = int(st["accum"]) + SENSE_ACCUM
    _clamp(st)
    set_state(doc, st)
    return True, "\n".join(lines), delta


def _high_progression_gate(doc: Any, current_level: int) -> str | None:
    """Keep the four source-specialized high flower ascensions behind their own state."""
    if current_level < 21 or current_level > 24:
        return None
    from . import ownway, sacrifice, selfdao
    ow = ownway.state_of(doc)
    if current_level == 21:
        sd = selfdao.state_of(doc)
        ready = (int(ow.get("seg", 0) or 0) >= 300
                 and int(sd.get("layers", 0) or 0) >= selfdao.LAYERS
                 and bool(sd.get("system_name"))
                 and len(sd.get("realms") or []) == 6)
        if not ready:
            return ("【道祖绝巅·专用晋升】此境必须完成自身之道与己道推演前置，"
                    "普通进化不能替代；请按 #推演己道 / #合道 的门槛继续。")
    elif current_level == 22 and not ow.get("jidao"):
        return "【路尽仙帝·专用晋升】须先完成自身之道祭道（#祭道），普通进化不能替代。"
    elif current_level == 23:
        bubble = sacrifice.state_of(doc).get("bubble")
        if not isinstance(bubble, Mapping) or bubble.get("status") != "transcended":
            return ("【祭道绝巅·专用晋升】须经历始祖永祭并挣脱空间泡影"
                    "（#空间泡影状态 / #挣脱空间泡影），普通进化不能替代。")
    elif current_level == 24 and not ow.get("unique"):
        return "【祭道之上·专用晋升】须先完成唯一道之上证道（#唯一道之上），普通进化不能替代。"
    return None


def _chance(st: Mapping[str, Any], medium: Mapping, now: float,
            wound_penalty: float = 0.0, era_index: int = 2,
            breathing_bonus: float = 0.0, branch_chance_shift: float = 0.0) -> float:
    level = int(st["level"])
    base = 0.75 - min(0.35, (level - 1) * 0.018)
    chance = (base + float(medium["chance"]) + float(breathing_bonus)
              + ERA_CHANCE_SHIFTS[_era_index(era_index)] + float(branch_chance_shift)
              + min(0.2, int(st["accum"]) / 1000)
              - min(0.35, int(st["risk"]) * 0.0035)
              - min(0.25, int(st["root"]) * 0.0025)
              + 0.01 * len(st["extremes"]))
    if int(st["pollution"]) >= POLLUTED_THRESHOLD:
        chance -= 0.15
    if now < float(st["mark_until"] or 0):
        chance -= 0.20
    chance -= max(0.0, float(wound_penalty))   # W8-B6 道伤：成功率 -8pp/层
    return max(0.1, min(0.95, chance))


def _best_breathing_bonus(doc: Any, st: Mapping[str, Any]) -> float:
    """Original highest learned breathing method bonus with capped proficiency growth."""
    ext = getattr(doc, "ext", {}) or {}
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    learned = ext.get("gongfa") if isinstance(ext, Mapping) else None
    if isinstance(learned, str):
        learned = [learned]
    if not isinstance(learned, (list, tuple, set)):
        learned = legacy.get("学习的功法") or legacy.get("功法") or []
    if isinstance(learned, str):
        learned = [learned]
    names = {str(name) for name in learned} if isinstance(learned, (list, tuple, set)) else set()
    best_name = max(BREATHING_BONUSES, key=lambda name: BREATHING_BONUSES[name]
                    if name in names else -1.0)
    base = BREATHING_BONUSES[best_name] if best_name in names else 0.0
    if not base:
        return 0.0
    proficiency = ext.get("prof") if isinstance(ext, Mapping) else None
    if not isinstance(proficiency, Mapping):
        proficiency = legacy.get("功法熟练度")
    proficiency = proficiency if isinstance(proficiency, Mapping) else {}
    try:
        mastery = max(0.0, float(proficiency.get(best_name, 0) or 0))
    except (TypeError, ValueError, OverflowError):
        mastery = 0.0
    pollution_multiplier = 0.5 if int(st.get("pollution", 0) or 0) >= POLLUTED_THRESHOLD else 1.0
    return base * (1 + min(0.5, mastery / 2000)) * pollution_multiplier


def wudao_cultivation_cost(level: int, era_index: int = 2,
                           cost_multiplier: float = 1.0) -> int:
    """Original order: apply the base floor, then jar/route discounts to that total."""
    base_cost = max(100_000, int(evo_cost(level, era_index) * 0.08))
    return max(1, int(math.ceil(base_cost * max(0.0, float(cost_multiplier)))))


def _rate(value: Any, default: float = 0.0, *, low: float = -0.5,
          high: float = 0.5) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        number = float(default)
    if abs(number) > 1:
        number /= 100.0
    return max(low, min(high, number))


def _learned_gongfa(doc: Any) -> set[str]:
    ext = getattr(doc, "ext", {}) or {}
    learned = ext.get("gongfa") if isinstance(ext, Mapping) else None
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    if not isinstance(learned, (list, tuple, set)):
        learned = legacy.get("学习的功法") or legacy.get("功法") or ()
    if isinstance(learned, str):
        learned = (learned,)
    return {str(name) for name in learned} if isinstance(learned, (list, tuple, set)) else set()


def technique_wudao_bonus(doc: Any, rows: Any = (), *, custom_names: Any = ()) -> float:
    """Highest source-table technique bonus: explicit field, otherwise type tier."""
    learned = _learned_gongfa(doc)
    if not learned:
        return 0.0
    custom = {str(name) for name in custom_names} if isinstance(custom_names, (list, tuple, set)) else set()
    best = 0.0
    for row in rows if isinstance(rows, (list, tuple)) else ():
        if not isinstance(row, Mapping) or str(row.get("name") or "") not in learned:
            continue
        explicit = row.get("悟道加成", row.get("悟道收益"))
        if explicit is not None:
            best = max(best, _rate(explicit, low=-0.5, high=0.5))
            continue
        kind = str(row.get("type") or "")
        if str(row.get("name") or "") in custom or "仙帝法" in kind:
            inferred = 0.25
        elif "帝经" in kind:
            inferred = 0.20
        elif "道与法" in kind:
            inferred = 0.15
        elif any(token in kind for token in ("九秘", "十凶", "宝术", "仙王法")):
            inferred = 0.10
        else:
            inferred = 0.05
        best = max(best, inferred)
    return best


def equipment_wudao_bonuses(cards: Mapping[str, Any] | None) -> tuple[float, float]:
    """Sum only explicit item 悟道 fields, partitioning ordinary gear and treasures."""
    cards = cards if isinstance(cards, Mapping) else {}

    def sum_slots(slots: tuple[str, ...], cap: float) -> float:
        total = 0.0
        for slot in slots:
            card = cards.get(slot)
            if not isinstance(card, Mapping):
                continue
            total += _rate(card.get("悟道加成", card.get("悟道收益", 0)), low=-0.5, high=0.5)
        return max(-0.5, min(cap, total))

    return sum_slots(("武器", "护具", "法宝", "遗珍"), 0.5), sum_slots(("帝兵", "至宝"), 1.0)


def _physique_wudao_bonus(doc: Any) -> float:
    from . import memory, suiyun

    ext = getattr(doc, "ext", {}) or {}
    root = ext.get("linggen") if isinstance(ext, Mapping) else None
    root = root if isinstance(root, Mapping) else {}
    bonus = 0.0
    if memory.stage_of(doc) > 0:
        bonus = float(memory.effects(doc).get("wudao", 0) or 0)
    if not bonus and suiyun.stage_of(doc) > 0:
        bonus = suiyun.wudao_bonus(doc)
    if not bonus:
        root_name = str(root.get("name") or "")
        root_type = str(root.get("type") or "")
        bonus = float(PHYSIQUE_WUDAO_BONUSES.get(root_name)
                      or PHYSIQUE_WUDAO_BONUSES.get(root_type) or 0)
    if not bonus:
        bonus = _rate(root.get("悟道加成", root.get("eff", 0)), low=-0.5, high=0.5)
    return _rate(bonus, low=-0.5, high=0.5)


def _dao_heart_present(doc: Any) -> bool:
    ext = getattr(doc, "ext", {}) or {}
    if not isinstance(ext, Mapping):
        return False
    if any(key in ext for key in ("daoxin", "道心", "道心值")):
        return True
    legacy = ext.get("legacy_source")
    return isinstance(legacy, Mapping) and any(key in legacy for key in ("道心", "道心值"))


def _dao_trace_state(doc: Any) -> tuple[int, str]:
    ext = getattr(doc, "ext", {}) or {}
    if not isinstance(ext, Mapping):
        return 0, ""
    for key in ("先天道痕", "dao_traces", "dao_trace"):
        if key in ext:
            try:
                return max(0, int(float(ext.get(key, 0) or 0))), key
            except (TypeError, ValueError, OverflowError):
                return 0, key
    legacy = ext.get("legacy_source")
    if isinstance(legacy, Mapping) and "先天道痕" in legacy:
        try:
            return max(0, int(float(legacy.get("先天道痕", 0) or 0))), "legacy_source"
        except (TypeError, ValueError, OverflowError):
            return 0, "legacy_source"
    return 0, ""


def _consume_dao_traces(doc: Any, amount: int, key: str) -> None:
    if amount <= 0 or not key:
        return
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return
    if key == "legacy_source":
        legacy = ext.get("legacy_source")
        if isinstance(legacy, dict):
            legacy["先天道痕"] = max(0, int(float(legacy.get("先天道痕", 0) or 0)) - amount)
        return
    ext[key] = max(0, int(float(ext.get(key, 0) or 0)) - amount)


def _add_gongfa_proficiency(doc: Any, name: str, amount: int, now: float) -> int:
    """Award source-style daily-capped proficiency to one learned technique."""
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict) or name not in _learned_gongfa(doc):
        return 0
    legacy = ext.get("legacy_source")
    legacy = legacy if isinstance(legacy, Mapping) else {}
    raw_prof = ext.get("prof")
    if not isinstance(raw_prof, Mapping):
        raw_prof = legacy.get("功法熟练度")
    prof = dict(raw_prof) if isinstance(raw_prof, Mapping) else {}
    daily = ext.get("prof_daily")
    if not isinstance(daily, Mapping):
        source_daily = legacy.get("功法熟练度每日")
        source_daily = source_daily if isinstance(source_daily, Mapping) else {}
        daily = {"date": source_daily.get("日期", ""),
                 "gains": dict(source_daily.get("收益") or {})}
    daily = dict(daily)
    gains = dict(daily.get("gains") or {}) if isinstance(daily.get("gains"), Mapping) else {}
    today = _date_key(now)
    if str(daily.get("date") or "") != today:
        gains = {}
    try:
        current = max(0, min(1000, int(float(prof.get(name, 0) or 0))))
        used = max(0, int(float(gains.get(name, 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        current, used = 0, 0
    actual = min(max(0, int(amount)), max(0, 20 - used), max(0, 1000 - current))
    if actual:
        prof[name] = current + actual
        gains[name] = used + actual
        ext["prof"] = prof
        ext["prof_daily"] = {"date": today, "gains": gains}
    return actual


def _wudao_gongfa_cost_reduction(doc: Any) -> float:
    if "浑源法门·悟道" not in _learned_gongfa(doc):
        return 0.0
    ext = getattr(doc, "ext", {}) or {}
    prof = ext.get("prof") if isinstance(ext, Mapping) else None
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    if not isinstance(prof, Mapping):
        prof = legacy.get("功法熟练度")
    try:
        mastery = max(0, min(1000, int(float((prof or {}).get("浑源法门·悟道", 0) or 0))))
    except (TypeError, ValueError, OverflowError):
        mastery = 0
    index = 0
    for idx, minimum in enumerate((0, 100, 250, 500, 750, 1000)):
        if mastery >= minimum:
            index = idx
    return WUDAO_GONGFA_COST_RATES[index]


def _mingge_potential_cost(amount: int, effects: Mapping[str, Any]) -> int:
    try:
        reduction = max(0.0, float(effects.get("仙道潜力消耗减少", 0) or 0))
        increase = max(0.0, float(effects.get("仙道潜力消耗增加", 0) or 0))
    except (TypeError, ValueError, OverflowError):
        reduction, increase = 0.0, 0.0
    multiplier = min(3.0, max(0.0, 1.0 - reduction + increase))
    adjusted = max(0, int(amount)) * multiplier
    return max(0, math.floor(adjusted) if multiplier <= 1 else math.ceil(adjusted))


def wudao_costs(doc: Any, level: int, era_index: int, now: float, *,
                stone_jar: bool, ancestor: bool = False) -> dict[str, int]:
    """Flower route costs with the normal / ancestor source paths kept distinct."""
    from . import dao_heart, lifespan, mingge, suiyun

    level = max(1, int(level))
    era_index = _era_index(era_index)
    era_rate = ERA_COST_RATES[era_index]
    base = {
        "potential": max(1, int(level * 100 * era_rate)),
        "cultivation": wudao_cultivation_cost(level, era_index),
        "blood": wudao_cultivation_cost(level, era_index),
        "lifespan": max(1, int(level * 200_000 * era_rate)),
        "spirit": max(1, int(level * 10_000_000 * era_rate)),
    }
    jar_multiplier = 0.9 if stone_jar else 1.0
    if ancestor:
        return {
            "potential": max(1, math.ceil(base["potential"] * jar_multiplier)),
            "cultivation": max(1, math.ceil(base["cultivation"] * jar_multiplier)),
            "blood": max(1, math.ceil(base["blood"] * jar_multiplier)),
            "lifespan": max(1, math.floor(base["lifespan"] * jar_multiplier)),
            "spirit": max(1, math.ceil(base["spirit"] * jar_multiplier)),
        }

    try:
        mingge_effects = mingge.effects_of(doc)
    except (AttributeError, TypeError, ValueError):
        mingge_effects = {}
    try:
        heart = dao_heart.ensure(doc, now) if _dao_heart_present(doc) else dao_heart.MAXIMUM
        heart_cost_multiplier = 1.0 + (1.0 - float(heart) / float(dao_heart.MAXIMUM)) * 0.5
    except (AttributeError, TypeError, ValueError, OverflowError):
        heart_cost_multiplier = 1.0
    ideal = suiyun.has_authority(doc, "理想")
    cost_multiplier = ((1.0 - _wudao_gongfa_cost_reduction(doc))
                       * heart_cost_multiplier * (0.8 if ideal else 1.0)
                       * jar_multiplier)
    costs = {
        "potential": _mingge_potential_cost(
            math.ceil(base["potential"] * cost_multiplier), mingge_effects),
        "cultivation": max(1, math.ceil(base["cultivation"] * cost_multiplier)),
        "blood": max(1, math.ceil(base["blood"] * cost_multiplier)),
        "lifespan": 0,
        "spirit": max(1, math.ceil(base["spirit"] * cost_multiplier)),
    }
    if not suiyun.has_cultivation_lifespan_immunity(doc):
        try:
            reduction = min(0.5, max(0.0, float(mingge_effects.get("悟道寿元消耗减少", 0) or 0)))
            increase = min(1.0, max(0.0, float(mingge_effects.get("悟道寿元消耗增加", 0) or 0)))
        except (TypeError, ValueError, OverflowError):
            reduction, increase = 0.0, 0.0
        lifespan_multiplier = min(2.0, max(0.5, 1.0 - reduction + increase))
        before_route_discount = max(1, math.floor(base["lifespan"] * lifespan_multiplier))
        costs["lifespan"] = max(0, math.floor(before_route_discount * cost_multiplier))

    try:
        from . import mijing_route
        costs = {key: mijing_route.question_cost(doc, value, now)
                 for key, value in costs.items()}
    except (ImportError, AttributeError, TypeError, ValueError):
        pass
    return costs


def flower_wudao_gain_profile(doc: Any, st: Mapping[str, Any], *, now: float,
                              era_index: int, ancestor_seed: bool, stone_jar: bool,
                              options: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Source Flower Dao gain formula: additive factors, then world/wound/heart/trace multipliers."""
    from . import activity, dao_heart, mingge, plane, plane_events, suiyun, zhengdao, xtzb

    options = options if isinstance(options, Mapping) else {}
    era_index = _era_index(era_index)
    ext = getattr(doc, "ext", {}) or {}
    root = ext.get("linggen") if isinstance(ext, Mapping) else None
    root = root if isinstance(root, Mapping) else {}
    technique_bonus = options.get("technique_bonus")
    if technique_bonus is None:
        technique_bonus = technique_wudao_bonus(
            doc, options.get("technique_rows", ()),
            custom_names=options.get("custom_names", ()))
    equipment_bonus = options.get("equipment_bonus")
    treasure_bonus = options.get("treasure_bonus")
    if equipment_bonus is None or treasure_bonus is None:
        default_equipment, default_treasure = equipment_wudao_bonuses(
            options.get("equipment_cards"))
        if equipment_bonus is None:
            equipment_bonus = default_equipment
        if treasure_bonus is None:
            treasure_bonus = default_treasure

    world = options.get("world")
    innate_bonus = 0.0
    decree_bonus = 0.0
    try:
        innate_bonus = xtzb.yield_mult(doc, "wudao", now) - 1.0
        decree = world.get("decree") if isinstance(world, Mapping) else None
        if (isinstance(decree, Mapping) and decree.get("type") == "修炼"
                and str(decree.get("plane") or "") == plane.current(plane.state_of(doc))
                and xtzb.decree_active(world, now)):
            decree_bonus = 0.5
    except (AttributeError, TypeError, ValueError, OverflowError):
        innate_bonus, decree_bonus = 0.0, 0.0
    treasure_bonus = (_rate(treasure_bonus, low=-0.5, high=1.0)
                      + innate_bonus + decree_bonus)
    world_bonus = _rate(options.get("world_bonus", ext.get("超维星界悟道加成", 0)),
                        low=0.0, high=0.5)

    branch, _former_branch = branch_state(doc, st)
    pollution = int(st.get("pollution", 0) or 0)
    breathing_bonus = _best_breathing_bonus(doc, st) * 2.0
    if pollution >= POLLUTED_THRESHOLD:
        breathing_bonus *= 0.5
    try:
        mingge_bonus = mingge.signed_bonus(doc, "悟道收益")
    except (AttributeError, TypeError, ValueError):
        mingge_bonus = 0.0
    try:
        sign_bonus = plane_events.sign_bonus(doc, "悟道收益", now)
    except (AttributeError, TypeError, ValueError):
        sign_bonus = 0.0
    try:
        wound_multiplier = float(zhengdao.effects(doc, now).get("dao_multiplier", 1.0) or 1.0)
    except (AttributeError, TypeError, ValueError, OverflowError):
        wound_multiplier = 1.0
    try:
        heart = dao_heart.ensure(doc, now) if _dao_heart_present(doc) else dao_heart.MAXIMUM
        heart_multiplier = 0.5 + float(heart) / float(dao_heart.MAXIMUM) * 0.5
    except (AttributeError, TypeError, ValueError, OverflowError):
        heart_multiplier = 1.0
    ideal_authority = suiyun.has_authority(doc, "理想")
    trace_count, trace_key = _dao_trace_state(doc)
    traces_used = min(50, trace_count)
    factors = {
        "breathing": breathing_bonus,
        "branch": {"大宇": 0.12, "究极": 0.08, "宇究": 0.15}.get(branch, 0.0),
        "era": ERA_CHANCE_SHIFTS[era_index],
        "accumulation": min(0.2, int(st.get("accum", 0) or 0) / 1000.0),
        "ancestor_seed": 0.08 if ancestor_seed else 0.0,
        "stone_jar": 0.1 if stone_jar else 0.0,
        "physique": _physique_wudao_bonus(doc),
        "aptitude": _rate(activity.aptitude_wudao_bonus(doc)),
        "technique": _rate(technique_bonus),
        "mingge": _rate(mingge_bonus, low=-0.5, high=1.0),
        "title": _rate(options.get("title_bonus", ext.get("title_wudao_bonus", 0))),
        "equipment": _rate(equipment_bonus),
        "treasure": _rate(treasure_bonus, low=-0.5, high=1.0),
        "risk": -min(0.35, int(st.get("risk", 0) or 0) * 0.0035),
        "root": -min(0.25, int(st.get("root", 0) or 0) * 0.0025),
        "pollution": -0.15 * int(pollution >= POLLUTED_THRESHOLD)
        - 0.20 * int(float(st.get("mark_until", 0) or 0) > now),
        "sign": _rate(sign_bonus, low=0.0, high=0.5),
        "world": world_bonus,
        "wound": wound_multiplier - 1.0,
        "dao_heart": heart_multiplier - 1.0,
        "ideal": 0.2 if ideal_authority else 0.0,
    }
    additive = sum(value for key, value in factors.items()
                   if key not in ("world", "wound", "dao_heart"))
    additive_multiplier = max(0.25, min(4.0, 1.0 + additive))
    trace_multiplier = 1.0 + traces_used * 0.006
    base_multiplier = (additive_multiplier * (1.0 + factors["world"])
                       * wound_multiplier * heart_multiplier)
    return {"factors": factors, "additive": additive_multiplier,
            "wound_multiplier": wound_multiplier, "dao_heart_multiplier": heart_multiplier,
            "trace_count": traces_used, "trace_key": trace_key,
            "trace_multiplier": trace_multiplier, "base_multiplier": base_multiplier,
            "multiplier": max(0.1, min(5.0, base_multiplier * trace_multiplier))}


def _mutation(st: Mapping[str, Any]) -> float:
    level = int(st["level"])
    return max(0.03, min(0.25, 0.03 + int(st["risk"]) / 200 * 0.15 + (level - 1) * 0.004))


def _pick_medium(inv: Mapping[str, int], quality: int, asked: str) -> str | None:
    if asked:
        return asked if asked in MEDIA else None
    usable = [n for n, r in MEDIA.items()
              if int(r["quality"]) >= quality and _have(inv, n)]
    if not usable:
        return None
    return min(usable, key=lambda n: int(MEDIA[n]["quality"]))


def evolve(doc: Any, inv: Mapping[str, int], asked: str, now: float,
           rng: random.Random, *, era_index: int = 2,
           current_plane: str | None = None,
           grand_universe_exception: bool = False
           ) -> tuple[bool, str, dict[str, int]]:
    """#进化：扣修为/血气 + 媒介；成功跃迁，失败扣 30%，异变累积始祖污染。"""
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    level = int(st["level"])
    if level >= 25:
        return False, "已至「唯一道之上」，花粉路再无进阶。", {}
    if int(st["root"]) >= ROOT_MAX:
        return False, f"进化根基损伤已满 {ROOT_MAX}，先用 #重塑进化根基 修复。", {}
    high_gate = _high_progression_gate(doc, level)
    if high_gate:
        return False, high_gate, {}
    target = level + 1
    # The route is governed by the player's actual source plane. Older saves
    # retain a selected ``flower.plane`` value, but it cannot substitute for
    # travelling through the shared coordinate/consumption/cooldown system.
    legacy_plane_mode = current_plane is None and not grand_universe_exception
    active_plane = str(current_plane or st.get("plane") or "小阴间")
    plane_exception = bool(grand_universe_exception or active_plane == "仙域")
    cap = PLANES.get(active_plane, 25)
    need_yangjian = target >= 14 and active_plane != "阳间" and not plane_exception
    if legacy_plane_mode:
        restricted = target <= 17 and target > cap
    else:
        restricted = not plane_exception and (target > cap or need_yangjian)
    if restricted:
        target_plane = ("阳间" if need_yangjian else "大阴间" if cap <= 11 else "阳间")
        return False, (f"【位面法则未全】你当前位于「{active_plane}」，法则承载上限第 {cap} 境；"
                       + (f"第 {target} 境及以上需先抵达阳间（#记坐标 阳间 → #穿梭阳间）。"
                          if need_yangjian else
                          f"第 {target} 境超出此界承载，需前往「{target_plane}」（先 #记坐标 位面名，再 #穿梭位面名）。")), {}
    if target >= 18 and doc.realm_index < 30:
        return False, f"第 {target} 境需主修权柄达第 31 境（当前 {doc.realm_index + 1}）。", {}
    cur, need = dao_progress(st, level)
    if need and cur < need:
        return False, f"「{DAO_RULES[level][0]}」未圆满（{cur}/{need}），先 #花粉悟道。", {}
    if level in TRIB_RULES and level not in st["completed"]:
        return False, f"「{TRIB_RULES[level][0]}」未渡尽，先 #花粉渡劫。", {}
    quality = required_quality(target)
    medium = _pick_medium(inv, quality, asked)
    if medium is None:
        return False, f"缺少「{media_of_quality(quality)}」（或更高品阶）进化媒介，#感应异变 可得。", {}
    if int(MEDIA[medium]["quality"]) < quality:
        return False, f"「{medium}」品阶不足，第 {target} 境需 {media_of_quality(quality)}。", {}
    if not _have(inv, medium):
        return False, f"纳戒里没有「{medium}」。", {}
    cost = evo_cost(level, era_index)
    if doc.exp < cost or _xueqi(doc) < cost:
        return False, f"进化需修为与血气各 {_format_game_number(cost)}（当前 {_format_game_number(int(doc.exp))} / {_format_game_number(_xueqi(doc))}）。", {}

    doc.exp = int(doc.exp) - cost
    _set_xueqi(doc, _xueqi(doc) - cost)
    delta = {medium: -1}
    try:
        from . import zhengdao as _dz
        dz_pen = _dz.effects(doc)["chance_penalty"]
    except Exception:
        dz_pen = 0.0
    branch, _former_branch = branch_state(doc, st)
    breathing = _best_breathing_bonus(doc, st)
    chance = _chance(st, MEDIA[medium], now, dz_pen, era_index,
                     breathing,
                     BRANCH_CHANCE_SHIFTS.get(branch, 0.0))
    st["accum"] = int(st["accum"]) + int(MEDIA[medium]["accum"])
    st["risk"] = int(st["risk"]) + int(MEDIA[medium]["risk"])

    if rng.random() < chance:
        st["level"] = target
        if target == 17:
            branch = "究极" if "究极根基" in st["extremes"] else "大宇"
            st["branch"] = branch
            st["former_branch"] = branch
        elif target == 18:
            _current_branch, previous_branch = branch_state(doc, st)
            st["branch"] = "宇究"
            st["former_branch"] = previous_branch if previous_branch in FLOWER_BRANCHES else ""
        _clamp(st)
        set_state(doc, st)
        return True, (f"【生命跃迁】花粉进化路 第 {target} 境 · {level_name(target)}！\n"
                      f"成功率 {chance:.0%}｜进化积淀 +{MEDIA[medium]['accum']}｜"
                      f"隐患 +{MEDIA[medium]['risk']}"
                      + (f"｜{st['branch']}分支" if target in (17, 18) else "")), delta

    doc.exp = int(int(doc.exp) * 0.7)
    _set_xueqi(doc, int(_xueqi(doc) * 0.7))
    st["accum"] = int(st["accum"]) + 12
    st["risk"] = int(st["risk"]) + 6
    lines = [f"【进化受阻·道基受损】成功率 {chance:.0%}，修为与血气再损三成。",
             "进化积淀 +12｜花粉隐患 +6"]
    if rng.random() < _mutation(st):
        gain = 10 + level // 2
        st["pollution"] = int(st["pollution"]) + gain
        lines.append(f"【始祖异变】始祖污染 +{gain}（异变率 {_mutation(st):.1%}）")
        if int(st["pollution"]) >= POLLUTION_MAX:
            doc.exp = int(int(doc.exp) * 0.5)
            _set_xueqi(doc, int(_xueqi(doc) * 0.5))
            st["pollution"] = 60
            st["mark_until"] = now + MARK_SECONDS
            lines.append("【始祖接引】修为与血气被夺五成，烙下 24 小时始祖印记（成功率 -20%），污染回落 60。")
    _clamp(st)
    set_state(doc, st)
    return True, "\n".join(lines), delta


def eat_fruit(doc: Any, inv: Mapping[str, int], asked: str) -> tuple[bool, str, dict[str, int]]:
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    if int(st["root"]) >= ROOT_MAX:
        return False, f"进化根基损伤已满 {ROOT_MAX}，先 #重塑进化根基。", {}
    name = asked or next((f for f in FRUITS if _have(inv, f)), "")
    if name not in FRUITS:
        return False, "纳戒里没有可服用的花粉路异果。", {}
    if not _have(inv, name):
        return False, f"纳戒里没有「{name}」。", {}
    row = FRUITS[name]
    st["accum"] = int(st["accum"]) + row["accum"]
    st["risk"] = int(st["risk"]) + row["risk"]
    st["pollution"] = int(st["pollution"]) + row["pollution"]
    st["root"] = int(st["root"]) + row["root"]
    _clamp(st)
    set_state(doc, st)
    return True, (f"服下「{name}」｜进化积淀 +{row['accum']}｜隐患 +{row['risk']}｜"
                  f"始祖污染 +{row['pollution']}｜根基损伤 +{row['root']}"), {name: -1}


def purify(doc: Any, inv: Mapping[str, int], asked: str) -> tuple[bool, str, dict[str, int]]:
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    if int(st["risk"]) <= 0 and int(st["pollution"]) <= 0:
        return False, "隐患与始祖污染皆为空，无需净化。", {}
    name = asked or next((p for p in ("净化花露", "本源圣药") if _have(inv, p)), "")
    if name not in PURIFY:
        return False, "缺少「净化花露」或「本源圣药」。", {}
    if not _have(inv, name):
        return False, f"纳戒里没有「{name}」。", {}
    row = PURIFY[name]
    before = int(st["pollution"])
    st["risk"] = max(0, int(st["risk"]) - row["risk"])
    st["pollution"] = max(0, before - row["pollution"])
    lines = [f"【本源净化】以「{name}」洗去花粉隐患 -{row['risk']}、始祖污染 -{row['pollution']}"]
    if before > 0 and int(st["pollution"]) == 0:
        st["accum"] = int(st["accum"]) + PURIFY_CLEAR_BONUS
        lines.append(f"破而后立！污染清零，进化积淀 +{PURIFY_CLEAR_BONUS}")
    _clamp(st)
    set_state(doc, st)
    return True, "\n".join(lines), {name: -1}


def reshape(doc: Any, inv: Mapping[str, int], asked: str) -> tuple[bool, str, dict[str, int]]:
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    if int(st["root"]) <= 0:
        return False, "进化根基完好，无需重塑。", {}
    name = asked or next((p for p in ("净化花露", "本源圣药") if _have(inv, p)), "")
    if name not in PURIFY:
        return False, "缺少「净化花露」或「本源圣药」。", {}
    if not _have(inv, name):
        return False, f"纳戒里没有「{name}」。", {}
    cut = int(PURIFY[name]["root"])
    st["root"] = max(0, int(st["root"]) - cut)
    _clamp(st)
    set_state(doc, st)
    return True, f"【重塑进化根基】以「{name}」修复损伤 -{cut}，当前根基损伤 {st['root']}/{ROOT_MAX}。", {name: -1}


def wudao(doc: Any, inv: Mapping[str, int], now: float, rng: random.Random,
          ancestor: bool = False, *, era_index: int = 2,
          ancestor_seed_owned: bool | None = None,
          stone_jar_owned: bool | None = None,
          gain_options: Mapping[str, Any] | None = None,
          ) -> tuple[bool, str, dict[str, int]]:
    """#花粉悟道（每日 3 次）/ #祖种悟道（每轮 3 次，收益三倍）。"""
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    if str(getattr(doc, "state", "空闲") or "空闲") != "空闲":
        return False, f"道友正在「{doc.state}」中，无法分心参悟花粉道则。", {}
    if tribulation_lock_active(doc, now):
        return False, "当前渡劫正在进行，结束后再参悟花粉道则；已有道则进度保留。", {}
    breed_note = _settle_breed(st, now)
    if breed_note:
        # Persist the lazy completion even when a later gate/resource check rejects悟道.
        set_state(doc, st)
    state_only_delta: dict[str, int] = {"__flower_state_only__": 0} if breed_note else {}
    level = int(st["level"])
    if level not in DAO_RULES:
        return False, f"当前花粉境「{level_name(level)}」无道则可悟（道则自第 9 境起）。", state_only_delta
    cur, need = dao_progress(st, level)
    if cur >= need:
        return False, f"「{DAO_RULES[level][0]}」已圆满，可尝试 #进化。", state_only_delta
    era_index = _era_index(era_index)
    has_seed = (_have(inv, SEED) if ancestor_seed_owned is None
                else bool(ancestor_seed_owned))
    has_jar = (_have(inv, JAR) if stone_jar_owned is None
               else bool(stone_jar_owned))
    daily_extend_delta: dict[str, int] = {}
    use_daily_extend = False
    if ancestor:
        if not (has_seed and has_jar):
            return False, f"祖种悟道需持有「{SEED}」与「{JAR}」。", state_only_delta
        if float(st.get("breed_at", 0) or 0) > 0:
            return False, "祖种仍在孕育异果，完成后并度过沉寂期再来悟道。", state_only_delta
        if float(st.get("dormant_until", 0) or 0) > now:
            left = max(1, int(float(st["dormant_until"]) - now))
            return False, f"祖种正处于沉寂期，还需 {left // 3600} 小时。", state_only_delta
        if int(st["seed_wudao"]) >= SEED_WUDAO_LIMIT:
            return False, f"本轮祖种悟道已用尽 {SEED_WUDAO_LIMIT} 次，待祖种沉寂结束后刷新。", state_only_delta
        mult, label = 3, "祖种共鸣三倍道韵"
    else:
        today = _date_key(now)
        if st["dao_date"] != today:
            st["dao_date"], st["dao_count"] = today, 0
        base_limit = WUDAO_DAILY_LIMIT + int(has_seed)
        if int(st["dao_count"]) >= base_limit:
            if not _have(inv, "大衍悟道丹"):
                return False, (f"今日悟道已用尽 {base_limit} 次；"
                               "可服「大衍悟道丹」再参一次大道。"), state_only_delta
            use_daily_extend = True
            daily_extend_delta["大衍悟道丹"] = -1
        mult, label = 1, "参悟花粉道则"

    costs = wudao_costs(doc, level, era_index, now,
                        stone_jar=has_jar, ancestor=ancestor)

    from . import lifespan as lifespan_mod, yuanshen as yuanshen_mod
    available_lifespan = lifespan_mod.shouyuan_of(doc)
    spirit_state = yuanshen_mod.ensure(doc)
    current_spirit = int(spirit_state.get("cur", 0) or 0)
    current_potential = int(float(doc.ext.get("potential", 0) or 0))
    missing = []
    if current_potential < costs["potential"]:
        missing.append(f"仙道潜力 {costs['potential']}（现有 {current_potential}）")
    if int(doc.exp or 0) < costs["cultivation"]:
        missing.append(f"修为 {_format_game_number(costs['cultivation'])}")
    if _xueqi(doc) < costs["blood"]:
        missing.append(f"血气 {_format_game_number(costs['blood'])}")
    if available_lifespan <= costs["lifespan"]:
        missing.append(f"寿元 {costs['lifespan']}年（需保留最后一年）")
    if current_spirit < costs["spirit"]:
        missing.append(f"元神值 {_format_game_number(costs['spirit'])}（现有 {_format_game_number(current_spirit)}）")
    if missing:
        return False, "【花粉悟道·资源不足】需：" + "、".join(missing) + "；本次未扣资源。", state_only_delta

    doc.ext["potential"] = current_potential - costs["potential"]
    doc.exp = int(doc.exp or 0) - costs["cultivation"]
    _set_xueqi(doc, _xueqi(doc) - costs["blood"])
    lifespan_mod.spend(doc, costs["lifespan"])
    spirit_state["cur"] = current_spirit - costs["spirit"]
    yuanshen_mod.save(doc, spirit_state)
    if ancestor:
        st["seed_wudao"] = int(st["seed_wudao"]) + 1
    else:
        st["dao_count"] = int(st["dao_count"]) + 1

    profile = flower_wudao_gain_profile(
        doc, st, now=now, era_index=era_index, ancestor_seed=has_seed,
        stone_jar=has_jar, options=gain_options)
    gain = int(DAO_RULES[level][2] * rng.uniform(0.9, 1.1)
               * mult * float(profile["multiplier"]))
    after = min(need, cur + gain)
    gain = after - cur
    st["dao"][str(level)] = after
    _consume_dao_traces(doc, int(profile["trace_count"]), str(profile["trace_key"] or ""))
    practice_lines: list[str] = []
    if not ancestor:
        learned = _learned_gongfa(doc)
        breathing_name = max(
            BREATHING_BONUSES,
            key=lambda name: BREATHING_BONUSES[name] if name in learned else -1.0)
        if breathing_name in learned:
            gained = _add_gongfa_proficiency(doc, breathing_name, 3, now)
            if gained:
                practice_lines.append(f"{breathing_name}熟练度 +{gained}")
        gained = _add_gongfa_proficiency(doc, "浑源法门·悟道", 5, now)
        if gained:
            practice_lines.append(f"浑源法门·悟道熟练度 +{gained}")
    _clamp(st)
    set_state(doc, st)
    tail = "道则圆满！可 #花粉渡劫 / #进化。" if after >= need else f"道韵 {after}/{need}"
    factor_labels = {
        "breathing": "呼吸法", "branch": "分支", "era": "时代", "accumulation": "积淀",
        "ancestor_seed": "祖种", "stone_jar": "石罐", "physique": "灵根/体质",
        "aptitude": "天资", "technique": "功法", "mingge": "命格", "title": "称号",
        "equipment": "装备", "treasure": "至宝", "risk": "隐患", "root": "根基损伤",
        "pollution": "始祖污染", "sign": "问道签", "world": "世界", "wound": "道伤",
        "dao_heart": "道心", "ideal": "理想权柄",
    }
    factor_text = [f"{factor_labels[key]} {value:+.0%}"
                   for key, value in profile["factors"].items()
                   if key in factor_labels and abs(float(value)) >= 0.0001]
    if int(profile["trace_count"]):
        factor_text.append(f"先天道痕 {profile['trace_count']} 枚 +{int(profile['trace_count']) * 0.6}%")
    multiplier = float(profile["multiplier"]) * mult
    return True, (f"「{label}」悟得道韵 +{gain}（{tail}）｜"
                  f"收益倍率 ×{multiplier:.2f}"
                  + (f"〔{'，'.join(factor_text)}〕" if factor_text else "") + "｜"
                  f"潜力 -{costs['potential']}｜修为/血气各 "
                  f"-{_format_game_number(costs['cultivation'])}｜寿元 -{costs['lifespan']} 年｜"
                  f"元神 -{_format_game_number(costs['spirit'])}"
                  + (f"｜{breed_note}" if breed_note else "")
                  + (f"｜功法精进：{'、'.join(practice_lines)}" if practice_lines else "")
                  + (f"｜本轮祖种 {st['seed_wudao']}/{SEED_WUDAO_LIMIT}" if ancestor
                     else f"｜今日 {st['dao_count']}/{WUDAO_DAILY_LIMIT + int(has_seed)}"
                     + ("｜使用大衍悟道丹续道" if use_daily_extend else ""))), daily_extend_delta


def breed(doc: Any, inv: Mapping[str, int], now: float) -> tuple[bool, str, dict[str, int]]:
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    if not (_have(inv, SEED) and _have(inv, JAR)):
        return False, f"孕育需持有「{SEED}」与「{JAR}」。", {}
    settled = _settle_breed(st, now)
    if settled:
        set_state(doc, st)
        return True, settled, {}
    if st["breed_at"] > 0:
        left = int(float(st["breed_at"]) + BREED_SECONDS - now)
        return False, f"祖种孕育中，尚需 {max(1, left // 3600)} 小时。", {}
    if now < float(st["dormant_until"] or 0):
        left = int(float(st["dormant_until"]) - now)
        return False, f"祖种沉寂中，尚需 {max(1, left // 3600)} 小时方可再次孕育。", {}
    st["breed_at"] = now
    set_state(doc, st)
    return True, "【祖种孕育】祖种入罐，孕育 8 小时；完成后可得超级异果×1，祖种沉寂 24 小时。", {}


def super_fruit(doc: Any, now: float) -> tuple[bool, str, dict[str, int]]:
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    _settle_breed(st, now)
    if int(st["ready"]) <= 0:
        set_state(doc, st)
        return False, "暂无可领取的超级异果（先 #孕育超级异果 并等待 8 小时）。", {}
    level = int(st["level"])
    gain = 2_000_000 * level * max(1, int(doc.physique_index) + 1) // 10
    doc.exp = int(doc.exp) + gain
    _set_xueqi(doc, _xueqi(doc) + gain)
    for lv, rule in DAO_RULES.items():
        if lv <= level:
            st["dao"][str(lv)] = max(int(st["dao"].get(str(lv), 0) or 0), rule[1])
    st["ready"] = int(st["ready"]) - 1
    st["root"] = 0
    st["pollution"] = 0
    st["super_used"] = int(st["super_used"] or 0) + 1
    _clamp(st)
    set_state(doc, st)
    return True, (f"【服用超级异果】修为与血气各 +{_format_game_number(gain)}｜未圆满道则尽数补齐｜"
                  f"根基损伤与始祖污染清零｜已服 {st['super_used']} 枚"), {}


def _level_row(rows: Any, level_id: int) -> Mapping[str, Any]:
    if not isinstance(rows, (list, tuple)):
        return {}
    return next((row for row in rows if isinstance(row, Mapping)
                 and int(row.get("level_id", 0) or 0) == int(level_id)), {})


def tribulation_plan(doc: Any, *, era_index: int = 2,
                     levels: Mapping[str, Any] | None = None,
                     stone_jar: bool = False, use_dew: bool = False,
                     use_herb: bool = False, now: float | None = None,
                     defense: int = 0) -> tuple[bool, str, dict[str, Any]]:
    """Validate and quote the original per-wave flower tribulation."""
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    level = int(st["level"])
    rule = TRIB_RULES.get(level)
    if not rule:
        return False, f"第 {level} 境无专属花劫，无需渡劫。", {}
    if level in st["completed"]:
        return False, f"「{rule[0]}」已渡尽，可尝试 #进化。", {}
    cur, need = dao_progress(st, level)
    if need and cur < need:
        return False, f"「{DAO_RULES[level][0]}」未圆满（{cur}/{need}），先 #花粉悟道。", {}
    era_index = _era_index(era_index)
    cost = max(100_000, int(evo_cost(level, era_index) * rule[3]))
    if int(getattr(doc, "exp", 0) or 0) < cost or _xueqi(doc) < cost:
        return False, f"渡劫需修为与血气各 {_format_game_number(cost)}。", {}

    tables = levels if isinstance(levels, Mapping) else {}
    from . import extra_cultivation, zhengdao
    tracks = extra_cultivation.levels_of(doc)
    cultivation_id = int(getattr(doc, "realm_index", 0) or 0) + 1
    physique_id = int(getattr(doc, "physique_index", 0) or 0) + 1
    def stat(row: Mapping[str, Any], key: str) -> float:
        try:
            return max(0.0, float(row.get(key, 0) or 0))
        except (TypeError, ValueError, OverflowError):
            return 0.0
    base_attack = sum(stat(_level_row(tables.get(key), level_id), "基础攻击")
                      for key, level_id in (
                          ("cultivation", cultivation_id), ("physique", physique_id),
                          ("secret", int(tracks["mijing"])),
                          ("ancient", int(tracks["xiangu"])),
                      ))
    flower_row = _level_row(tables.get("flower"), level)
    base_attack += stat(flower_row, "基础攻击") * path_attribute_multiplier(doc)
    failures = max(0, int(st["trib_fail"].get(str(level), 0) or 0))
    branch, _former = branch_state(doc, st)
    # _best_breathing_bonus already applies the polluted-state half multiplier;
    # the source's tribulation mitigation then contributes the extra ×0.5 term.
    breathing = _best_breathing_bonus(doc, st) * 0.5
    mitigation = (
        breathing
        + {"究极": 0.08, "宇究": 0.06, "大宇": -0.03}.get(branch, 0.0)
        + (0.05 if int(st["pollution"]) >= POLLUTED_THRESHOLD else 0.0)
        + (0.10 if float(st.get("mark_until", 0) or 0) > (time.time() if now is None else float(now)) else 0.0)
        + (0.08 if stone_jar else 0.0)
        + (0.25 if use_herb else 0.15 if use_dew else 0.0)
        + min(TRIBULATION_FAILURE_PROTECTION_CAP,
              failures * TRIBULATION_FAILURE_PROTECTION)
    )
    mitigation = max(0.0, min(0.70, mitigation))
    damage_multiplier = 1.0
    xuanhuang_ready = False
    try:
        from . import xtzb, suiyun
        treasure_state = xtzb.state_of(doc, now)
        if xtzb.has(doc, "万劫天碑", now):
            damage_multiplier *= 0.85
        shield_until = float((treasure_state.get("flags") or {}).get(
            "玄黄护道待用", 0) or 0)
        if (shield_until > (time.time() if now is None else float(now))
                and xtzb.has(doc, "天地玄黄玲珑塔", now)):
            xuanhuang_ready = True
            damage_multiplier *= 0.70
        suiyun_state = suiyun.state_of(doc)
        if suiyun_state and suiyun_state.get("trib_shield"):
            damage_multiplier *= 0.5
    except (AttributeError, TypeError, ValueError, OverflowError):
        pass
    return True, "", {
        "level": level, "rule": rule, "cost": cost, "era_index": era_index,
        "base_attack": max(1, int(base_attack)),
        "defense": max(0, int(defense)),
        "mitigation": mitigation, "damage_multiplier": max(0.01, damage_multiplier),
        "failures": failures, "stone_jar": bool(stone_jar),
        "use_dew": bool(use_dew), "use_herb": bool(use_herb),
        "xuanhuang_ready": xuanhuang_ready,
    }


def begin_tribulation(doc: Any, plan: Mapping[str, Any]) -> None:
    """Charge the original cultivation/blood cost once at flower tribulation start."""
    cost = max(0, int(plan.get("cost", 0) or 0))
    doc.exp = max(0, int(getattr(doc, "exp", 0) or 0) - cost)
    _set_xueqi(doc, max(0, _xueqi(doc) - cost))
    st = state_of(doc)
    if st is not None:
        set_state(doc, st)
    if bool(plan.get("xuanhuang_ready")):
        from . import xtzb
        treasure_state = xtzb.state_of(doc)
        flags = treasure_state.get("flags")
        if isinstance(flags, dict):
            flags.pop("玄黄护道待用", None)
            xtzb.save(doc, treasure_state)


def tribulation_wave_damage(plan: Mapping[str, Any], stage_index: int,
                            wave: int) -> dict[str, int | float]:
    rule = plan.get("rule")
    stages = rule[1] if isinstance(rule, tuple) and len(rule) > 1 else 3
    ratios = TRIBULATION_STAGE_RATIOS.get(int(stages), TRIBULATION_STAGE_RATIOS[3])
    stage_ratio = ratios[min(max(0, int(stage_index)), len(ratios) - 1)]
    level = max(1, int(plan.get("level", 1) or 1))
    raw = max(1, math.trunc(
        int(plan.get("base_attack", 1) or 1)
        * stage_ratio
        * TRIBULATION_DAMAGE_MULTIPLIERS.get(level, 10)
        * TRIBULATION_ERA_DIFFICULTY[_era_index(plan.get("era_index", 2))]
        * (1 + 0.02 * (max(1, int(wave)) - 1))))
    reduction = min(max(0.0, raw - 1.0),
                    max(0, int(plan.get("defense", 0) or 0)) * 0.3)
    after_defense = max(1.0, raw - reduction)
    damage = max(1, math.trunc(
        after_defense * (1 - max(0.0, min(0.7, float(plan.get("mitigation", 0) or 0))))
        * max(0.01, float(plan.get("damage_multiplier", 1) or 1))))
    return {"raw": raw, "reduction": int(reduction), "damage": damage}


def apply_revival_wave_effects(doc: Any, damage: int) -> tuple[int, list[str]]:
    """Consume the 柳神 / 如月长存 shield explicitly handled by the source flower loop."""
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return max(1, int(damage)), []
    hp_max = max(1, int(ext.get("hp_max", 1) or 1))
    hp = max(0, min(hp_max, int(ext.get("hp", hp_max) or 0)))
    state = ext.get("柳神效果")
    if not isinstance(state, dict):
        return max(1, int(damage)), []
    incoming = max(1, int(damage))
    notes: list[str] = []
    layers = max(0, int(state.get("庇护层数", 0) or 0))
    if layers:
        rate = max(0.0, min(0.95, float(state.get("减伤比例", 0.45) or 0.45)))
        saved = math.floor(incoming * rate)
        incoming = max(0, incoming - saved)
        state["庇护层数"] = layers - 1
        notes.append(f"【柳神庇护】减伤 {_format_game_number(saved)}，剩余 {layers - 1} 层。")
    healing = state.get("持续恢复")
    if isinstance(healing, dict) and int(healing.get("回合数", 0) or 0) > 0:
        rounds = int(healing.get("回合数", 0) or 0)
        amount = max(0, int(healing.get("治疗量", 0) or math.floor(hp_max * 0.15)))
        healed = min(hp_max - hp, amount)
        hp += max(0, healed)
        healing["回合数"] = rounds - 1
        state["持续恢复"] = healing
        notes.append(f"【柳神生机】恢复 {_format_game_number(max(0, healed))}。")
    ext["柳神效果"] = state
    ext["hp"] = min(hp_max, hp)
    return max(0, incoming), notes


def settle_tribulation(doc: Any, plan: Mapping[str, Any], *, success: bool,
                       failed_stage: str | None, now: float,
                       rng: random.Random) -> dict[str, Any]:
    st = state_of(doc)
    if st is None:
        return {"ok": False, "reason": "inactive"}
    level = int(plan.get("level", st["level"]) or st["level"])
    rule = TRIB_RULES.get(level)
    if not rule:
        return {"ok": False, "reason": "no-rule"}
    if success:
        if level not in st["completed"]:
            st["completed"].append(level)
        st["accum"] += rule[6]
        st["risk"] = max(0, st["risk"] - rule[7])
        st["pollution"] = max(0, st["pollution"] - rule[8])
        st["trib_history"].append({
            "realmId": level, "name": rule[0], "ok": True,
            "at": float(now),
        })
        st["trib_history"] = st["trib_history"][-20:]
        _clamp(st)
        set_state(doc, st)
        try:
            from . import zhengdao
            zhengdao.clear(doc, "花劫淬炼")
        except Exception:
            pass
        return {"ok": True, "rule": rule, "reward": rule[6],
                "risk_relief": rule[7], "pollution_relief": rule[8]}

    fails = max(0, int(st["trib_fail"].get(str(level), 0) or 0)) + 1
    st["trib_fail"][str(level)] = fails
    st["risk"] += rule[4]
    mutation_chance = _mutation(st)
    mutated = float(rng.random()) < mutation_chance
    pollution_gain = max(1, math.trunc(rule[5] * (0.5 if plan.get("stone_jar") else 1.0)))
    if mutated:
        pollution_gain += 6
    st["pollution"] += pollution_gain
    st["accum"] += max(6, math.trunc(rule[6] * 0.2))
    st["trib_history"].append({
        "realmId": level, "name": rule[0], "ok": False,
        "failedStage": str(failed_stage or ""), "at": float(now),
    })
    st["trib_history"] = st["trib_history"][-20:]
    _clamp(st)
    try:
        from . import suiyun
        loss_multiplier = 0.5 if suiyun.has_authority(doc, "霜华") else 1.0
    except (AttributeError, TypeError, ValueError):
        loss_multiplier = 1.0
    cultivation_loss = math.floor(max(0, int(doc.exp)) * 0.15 * loss_multiplier)
    blood_loss = math.floor(_xueqi(doc) * 0.15 * loss_multiplier)
    doc.exp = max(0, int(doc.exp) - cultivation_loss)
    _set_xueqi(doc, max(0, _xueqi(doc) - blood_loss))
    try:
        from . import zhengdao
        wound = zhengdao.add_wounds(doc, loss_multiplier, "花粉渡劫失败")
    except Exception:
        wound = 0.0
    set_state(doc, st)
    return {"ok": False, "rule": rule, "failed_stage": failed_stage,
            "failures": fails, "mutation_chance": mutation_chance,
            "mutated": mutated, "pollution_gain": pollution_gain,
            "cultivation_loss": cultivation_loss, "blood_loss": blood_loss,
            "wound": wound, "loss_multiplier": loss_multiplier}


def tribulation(doc: Any, now: float, rng: random.Random, *, era_index: int = 2,
                levels: Mapping[str, Any] | None = None,
                max_hp: int | None = None, defense: int | None = None,
                stone_jar: bool = False, use_dew: bool = False,
                use_herb: bool = False) -> tuple[bool, str, dict[str, int]]:
    """Pure fallback runner using the original 10-wave-per-stage damage model."""
    ok, msg, plan = tribulation_plan(
        doc, era_index=era_index, levels=levels, stone_jar=stone_jar,
        use_dew=use_dew, use_herb=use_herb, now=now,
        defense=max(0, int(defense or 0)))
    if not ok:
        return False, msg, {}
    doc.exp = max(0, int(doc.exp) - int(plan["cost"]))
    _set_xueqi(doc, max(0, _xueqi(doc) - int(plan["cost"])))
    hp_max = max(1, int(max_hp or (doc.ext.get("hp_max") if isinstance(doc.ext, Mapping) else 1) or 1))
    hp = hp_max
    failed_stage = None
    for stage_index in range(int(plan["rule"][1])):
        for wave in range(1, TRIBULATION_WAVES_PER_STAGE + 1):
            hp -= int(tribulation_wave_damage(plan, stage_index, wave)["damage"])
            if hp <= 0:
                failed_stage = str(plan["rule"][0])
                break
        if failed_stage:
            break
    outcome = settle_tribulation(
        doc, plan, success=failed_stage is None, failed_stage=failed_stage,
        now=now, rng=rng)
    if outcome.get("ok"):
        return True, (f"【{plan['rule'][0]}·渡尽】{plan['rule'][1]} 阶段 "
                      f"{plan['rule'][1] * TRIBULATION_WAVES_PER_STAGE} 道雷劫尽数扛过！\n"
                      f"进化积淀 +{outcome['reward']}｜隐患 -{outcome['risk_relief']}｜"
                      f"始祖污染 -{outcome['pollution_relief']}｜消耗修为与血气各 "
                      f"{_format_game_number(plan['cost'])}"), {}
    return True, (f"【{plan['rule'][0]}·未渡尽】雷劫在「{failed_stage}」阶段击碎生命真形。\n"
                  f"修为 -{_format_game_number(outcome['cultivation_loss'])}、血气 "
                  f"-{_format_game_number(outcome['blood_loss'])}｜道伤 +{outcome['loss_multiplier']:g}｜"
                  f"隐患 +{plan['rule'][4]}｜污染 +{outcome['pollution_gain']}\n"
                  f"失败保护：下次渡劫伤害 -{min(15, outcome['failures'] * 3)}%。"), {}


def extreme(doc: Any) -> tuple[bool, str, dict[str, int]]:
    st = state_of(doc)
    if st is None:
        return False, "尚未踏上花粉路（#踏上花粉路）。", {}
    level, accum, risk = int(st["level"]), int(st["accum"]), int(st["risk"])
    for need_level, name, cost, max_risk in EXTREMES:
        if name in st["extremes"] or level < need_level:
            continue
        if accum < cost:
            return False, f"下一极境「{name}」需进化积淀 {cost}（当前 {accum}）。", {}
        if risk > max_risk:
            return False, f"「{name}」要求花粉隐患 ≤{max_risk}（当前 {risk}），先 #净化隐患。", {}
        st["accum"] = accum - cost
        st["risk"] = max(0, risk - 12)
        st["extremes"].append(name)
        _clamp(st)
        set_state(doc, st)
        n = len(st["extremes"])
        return True, (f"【极尽蜕变·{name}】进化积淀 -{cost}｜隐患 -12\n"
                      f"极境 {n} 项：进化成功率 +{n}%｜悟道收益 +{3 * n}%｜等效权柄 +{n}"), {}
    return False, "【花粉极境·已达上限】已达当前可挑战的极境尽头，继续提升花粉境。", {}


def levels_text() -> str:
    lines = ["【花粉进化路·二十五境】"]
    for i, name in enumerate(LEVELS, 1):
        q = required_quality(i)
        tail = f"｜媒介 {media_of_quality(q)}" if i >= 2 else "｜起点"
        lines.append(f"{i:>2}. {name}{tail}")
    return "\n".join(lines)


def panel(doc: Any, now: float, *, current_plane: str | None = None) -> str:
    st = state_of(doc)
    if st is None:
        return "尚未踏上花粉路。双轨各达第 16 境后可发送 #踏上花粉路 开启第三轨。"
    settled = _settle_breed(st, now)
    set_state(doc, st)
    level = int(st["level"])
    target = min(25, level + 1)
    cur, need = dao_progress(st, level)
    trib = TRIB_RULES.get(level)
    active_plane = str(current_plane or st["plane"] or "小阴间")
    plane_cap = 25 if active_plane == "仙域" else PLANES.get(active_plane, 25)
    if st["breed_at"] > 0:
        seed_txt = f"孕育中（还需 {max(1, int(float(st['breed_at']) + BREED_SECONDS - now) // 3600)}h）"
    elif now < float(st["dormant_until"] or 0):
        seed_txt = f"沉寂中（还需 {max(1, int(float(st['dormant_until']) - now) // 3600)}h）"
    elif int(st["ready"]) > 0:
        seed_txt = f"可领超级异果 {st['ready']} 枚"
    else:
        seed_txt = f"祖种悟道 {st['seed_wudao']}/{SEED_WUDAO_LIMIT}"
    lines = [
        "--- 花粉进化路 ---" + (f"（{settled}）" if settled else ""),
        f"境界：第 {level} 境 · {level_name(level)}｜等效权柄 {equivalent_level(doc)} 重天",
        f"进化积淀 {st['accum']}｜花粉隐患 {st['risk']}/{RISK_MAX}｜"
        f"始祖污染 {st['pollution']}/{POLLUTION_MAX}｜根基损伤 {st['root']}/{ROOT_MAX}",
        f"极境 {len(st['extremes'])}/{len(EXTREMES)} 项｜所在位面 {active_plane}"
        f"（进化上限第 {plane_cap} 境）",
        ("道则：" + (f"{DAO_RULES[level][0]} {cur}/{need}" if need else "当前境界无道则")),
        ("渡劫：" + (f"「{trib[0]}」" + ("已渡尽" if level in st["completed"] else "未渡尽")
                    if trib else "当前境界无花劫")),
        f"祖种：{seed_txt}",
        f"今日感应：{'已感应' if st['sense_date'] == _date_key(now) else '可感应'}｜"
        f"今日悟道 {st['dao_count'] if st['dao_date'] == _date_key(now) else 0}/{WUDAO_DAILY_LIMIT}",
    ]
    if int(st["mark_until"] or 0) > now:
        lines.append(f"始祖印记：剩余 {int((float(st['mark_until']) - now) // 3600)} 小时（进化成功率 -20%）")
    if level < 25:
        lines.append(f"下一境：第 {target} 境 · {level_name(target)}｜"
                     f"媒介 {media_of_quality(required_quality(target))}｜"
                     f"修为与血气各 {_format_game_number(evo_cost(level))}")
    lines.append("指令：#感应异变 / #进化 / #服用异果 / #净化隐患 / #花粉悟道 / #花粉渡劫 / #极尽蜕变")
    return "\n".join(lines)
