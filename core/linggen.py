"""灵根系统：原版分类概率抽取、洗髓与修炼效率（纯函数，无 IO）。

抽取先按原版灵根类别概率选类型，再在该类型的条目中等概率选取；内容表
没有抽中类别时的类型则按原版规则回退到伪灵根。灵根快照存入 ext["linggen"]。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import random
from collections.abc import Mapping, Sequence

from .player import PlayerDoc

TYPE_PROBABILITIES = {
    "大道体": 0.00001,
    "至尊体": 0.0001,
    "圣体": 0.0009,
    "霸体": 0.0010,
    "神王体": 0.0011,
    "道胎": 0.0012,
    "神体": 0.002,
    "妖体": 0.005,
    "天灵根": 0.08,
    "变异灵根": 0.05,
    "体质": 0.2,
    "真灵根": 0.29,
    "伪灵根": 0.36869,
}
TYPE_ORDER = tuple(TYPE_PROBABILITIES)
FALLBACK_TYPE = "伪灵根"


def snapshot(entry: Mapping) -> dict:
    """灵根条目 → 玩家档案快照（含稀有度，表后续改动不影响老玩家展示）。"""
    try:
        rarity = int(entry.get("稀有度", 1) or 1)
    except (TypeError, ValueError):
        rarity = 1
    try:
        orb = float(entry.get("法球倍率", 0) or 0)
    except (TypeError, ValueError):
        orb = 0.0
    def _num(key: str) -> float:
        try:
            return max(0.0, float(entry.get(key, 0) or 0))
        except (TypeError, ValueError):
            return 0.0

    return {
        "id": entry.get("id"),
        "name": str(entry.get("name", "?")),
        "type": str(entry.get("type", "?")),
        "eff": float(entry.get("eff", 1.0) or 1.0),
        "orb": orb,
        "rarity": rarity,
        # W7-4 灵根觉醒：四维按比例/本源按扁平（生命本源 ×1000 折算血量）
        "atk": _num("攻击"),
        "def": _num("防御"),
        "hp": _num("生命"),
        "origin": _num("生命本源"),
        "awaken": 0,
        "special_effects": list(entry.get("特殊效果", [])) if isinstance(entry.get("特殊效果"), list) else [],
    }


def orb_of(snap: Mapping | None) -> float:
    """法球倍率：老快照缺字段时按 0（洗炼一次即补齐）。"""
    if not isinstance(snap, Mapping):
        return 0.0
    try:
        return max(0.0, float(snap.get("orb", 0) or 0))
    except (TypeError, ValueError):
        return 0.0


def roll(entries: Sequence[Mapping], rng: random.Random) -> dict:
    """按原版的类别概率抽取，再在同类灵根中等概率选一条。"""
    pool = [e for e in entries if isinstance(e, Mapping) and e.get("name")]
    if not pool:
        return {}

    category_roll = rng.random()
    cumulative = 0.0
    selected_type = FALLBACK_TYPE
    for talent_type in TYPE_ORDER:
        cumulative += TYPE_PROBABILITIES[talent_type]
        if category_roll < cumulative:
            selected_type = talent_type
            break

    candidates = [e for e in pool if str(e.get("type") or "") == selected_type]
    if not candidates and selected_type != FALLBACK_TYPE:
        candidates = [e for e in pool if str(e.get("type") or "") == FALLBACK_TYPE]
    # 原版内容始终包含伪灵根；对不完整的本地表做安全兜底，避免空列表抽取。
    if not candidates:
        candidates = pool
    index = min(int(rng.random() * len(candidates)), len(candidates) - 1)
    return snapshot(candidates[index])


def eff_of(doc: PlayerDoc) -> float:
    """玩家灵根效率**加成项**（对齐原版 baseCultivationMultiplier = 1 + eff + ...）。

    原版灵根 eff 是效率等式的加法项：伪灵根 eff 0.1 → ×1.1，天灵根 2.0 → ×3.0。
    未洗炼（或异常）时加成为 0。
    """
    lg = doc.ext.get("linggen")
    if not isinstance(lg, Mapping):
        return 0.0
    try:
        return max(0.0, float(lg.get("eff", 0.0) or 0.0))
    except (TypeError, ValueError):
        return 0.0


def refine(
    doc: PlayerDoc, entries: Sequence[Mapping], rng: random.Random, quantity: int = 1
) -> tuple[dict | None, dict, PlayerDoc]:
    """洗髓重摇灵根；每瓶独立抽取，最终以最后一次结果替换旧灵根。

    返回 (旧快照或 None, 新快照, 新 doc)。洗炼不消耗状态，仅改 ext["linggen"]。
    """
    d = doc.model_copy(deep=True)  # ext 深拷贝，避免共享 dict 污染原档案
    old = d.ext.get("linggen") if isinstance(d.ext.get("linggen"), Mapping) else None
    new: dict = {}
    for _ in range(max(1, int(quantity))):
        new = roll(entries, rng)
    if new and old:
        # 灵根觉醒是玩家已投入的成长进度，洗髓更换灵根时继续保留。
        new["awaken"] = awaken_level(old)
    d.ext["linggen"] = new
    # Saint-body Secret progress and its learned technique are root-qualified.
    # Reconcile them on the same copied player that receives the washed root so
    # callers can persist the root and cleanup together in one transaction.
    from . import bloodline
    bloodline.state_of(d)
    return (dict(old) if old else None), new, d


# ---------------------------------------------------------------- 灵根觉醒（W7-4）

AWAKEN_MAX = 3
AWAKEN_REALM = 20          # 破虚境：需先有一定根基
AWAKEN_COST = 5_000_000    # 每档 500 万灵石（第 n 档按 n 倍递进）
AWAKEN_GAIN = 0.25         # 每档把四维比例提升 25%
ORIGIN_SCALE = 1000        # 生命本源 1 点 = 1000 气血


def awaken_level(snap: Mapping | None) -> int:
    if not isinstance(snap, Mapping):
        return 0
    try:
        return min(AWAKEN_MAX, max(0, int(snap.get("awaken", 0) or 0)))
    except (TypeError, ValueError):
        return 0


def awaken_cost(level: int) -> int:
    return AWAKEN_COST * (int(level) + 1)


def stats_of(snap: Mapping | None) -> tuple[float, float, float, float]:
    """灵根四维 → (攻比例, 防比例, 血比例, 气血扁平)。觉醒每档 +25%（加法缩放）。"""
    if not isinstance(snap, Mapping):
        return 0.0, 0.0, 0.0, 0.0
    level = awaken_level(snap)
    mult = 1.0 + AWAKEN_GAIN * level
    try:
        atk = max(0.0, float(snap.get("atk", 0) or 0)) * mult
        dfn = max(0.0, float(snap.get("def", 0) or 0)) * mult
        hp = max(0.0, float(snap.get("hp", 0) or 0)) * mult
        origin = max(0.0, float(snap.get("origin", 0) or 0)) * mult
    except (TypeError, ValueError):
        return 0.0, 0.0, 0.0, 0.0
    return atk, dfn, hp, origin * ORIGIN_SCALE


def sync_stats(doc: PlayerDoc, entries: Sequence[Mapping]) -> bool:
    """给老快照补齐四维（按 id/name 回表），返回是否有改动。"""
    snap = doc.ext.get("linggen")
    if not isinstance(snap, Mapping) or "atk" in snap:
        return False
    row = None
    for e in entries:
        if not isinstance(e, Mapping):
            continue
        if snap.get("id") and e.get("id") == snap.get("id") and str(e.get("name")) == str(snap.get("name")):
            row = e
            break
    if row is None:
        row = next((e for e in entries
                    if isinstance(e, Mapping) and str(e.get("name")) == str(snap.get("name"))), None)
    if row is None:
        return False
    fresh = snapshot(row)
    merged = dict(snap)
    for key in ("atk", "def", "hp", "origin"):
        merged[key] = fresh[key]
    merged.setdefault("awaken", 0)
    doc.ext["linggen"] = merged
    return True


def awaken(doc: PlayerDoc, now: float | None = None) -> tuple[bool, str, PlayerDoc]:
    """#灵根觉醒：消耗灵石抬一档觉醒，四维 +25%。"""
    snap = doc.ext.get("linggen")
    if not isinstance(snap, Mapping):
        return False, "当前尚无灵根，无法觉醒；可先使用 #使用 洗根水 洗髓。", doc
    if int(doc.realm_index) < AWAKEN_REALM:
        return False, f"觉醒需第 {AWAKEN_REALM + 1} 境以上（当前第 {int(doc.realm_index) + 1} 境）。", doc
    level = awaken_level(snap)
    if level >= AWAKEN_MAX:
        return False, f"灵根已至 {AWAKEN_MAX} 阶觉醒（圆满），再无可醒之处。", doc
    cost = awaken_cost(level)
    if int(doc.stones) < cost:
        return False, f"觉醒第 {level + 1} 阶需 {_format_game_number(cost)} 灵石（当前 {_format_game_number(int(doc.stones))}）。", doc
    d = doc.model_copy(deep=True)
    d.stones -= cost
    inner = dict(d.ext["linggen"])
    inner["awaken"] = level + 1
    d.ext["linggen"] = inner
    atk, dfn, hp, origin = stats_of(inner)
    return True, (
        f"【灵根觉醒·第 {level + 1} 阶】{inner.get('name')} 道韵内敛，四维再涨！\n"
        f"攻击 +{atk:.0%}｜防御 +{dfn:.0%}｜生命 +{hp:.0%}｜生命本源 +{_format_game_number(origin, precision=0)} 气血\n"
        f"消耗 {_format_game_number(cost)} 灵石，余 {_format_game_number(int(d.stones))}。"
    ), d


def awaken_text(doc: PlayerDoc) -> str:
    snap = doc.ext.get("linggen")
    if not isinstance(snap, Mapping):
        return "未洗炼灵根。"
    atk, dfn, hp, origin = stats_of(snap)
    level = awaken_level(snap)
    nxt = "已圆满" if level >= AWAKEN_MAX else f"下一阶 {_format_game_number(awaken_cost(level))} 灵石"
    return (f"--- 灵根 · {snap.get('name')} ---\n"
            f"类型：{snap.get('type')}｜稀有度 {snap.get('rarity')}｜效率加成 +{float(snap.get('eff', 0) or 0):g}\n"
            f"觉醒：{level}/{AWAKEN_MAX} 阶（{nxt}）\n"
            f"四维：攻击 +{atk:.0%}｜防御 +{dfn:.0%}｜生命 +{hp:.0%}｜生命本源 +{_format_game_number(origin, precision=0)} 气血")


def describe(snap: Mapping | None) -> str:
    """快照 → 展示文本（eff 为效率加成项）。"""
    if not snap:
        return "未洗炼（效率加成 +0）"
    try:
        eff = float(snap.get("eff", 0.0) or 0.0)
    except (TypeError, ValueError):
        eff = 0.0
    tail = f"，稀有度 {snap.get('rarity')}" if snap.get("rarity") else ""
    inner = str(snap.get("type") or "") + tail
    inner = inner.lstrip("，") if inner.startswith("，") else inner
    mid = f"（{inner}）" if inner else ""
    lv = awaken_level(snap)
    tail2 = f" · 觉醒 {lv} 阶" if lv else ""
    return f"{snap.get('name')}{mid} · 修炼效率加成 +{eff:g}{tail2}"
