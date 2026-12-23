"""灵根觉醒·体质线（W8-B1a）：圣体 / 霸体 / 妖体 两阶觉醒。

原版：`apps/User/linggenjuexing.js`（圣体、霸体、妖体分别使用不同进阶条件）。

本批保留：
- **圣体两阶**：小成（第 7 境起、四大秘境中两处 ≥50%）→ 大成（第 15 境起、四处全满）
- **霸体/妖体**：小成分别消费不灭霸血/天妖真血；大成分别要求霸拳真解+霸体祖星洗礼/妖帝古经
- **秘境完成度**（轮海 / 道宫 / 四极 / 化龙）：原版由 `#修炼圣体秘术` 提升，本移植改为
  **每次秘境寻宝 +3**（`#秘境寻宝` 结算后自动打磨），沿用同一四秘境口径
- **觉醒即替换灵根快照**：直接取 `data/item/灵根列表.json` 里的
  「小成·荒古圣体 / 大成·荒古圣体 / 小成·苍天霸体 / 大成·苍天霸体 / 天妖王体 / 天妖皇体」
  六行，走既有 `linggen.stats_of` 进装备聚合——与原版 `player.灵根 = {...}` 同语义，
  W7-4 的通用觉醒档位（0-3）保留不清零

至尊骨 / 仙骨 / 重瞳 / 往世乐土（真我觉醒、流萤觉醒）属 B1b，
本批未做；境界门槛读取独立的人体秘境等级。
"""

from __future__ import annotations

import math

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
from collections.abc import Mapping, Sequence
from typing import Any

SECRETS: tuple[str, ...] = ("轮海", "道宫", "四极", "化龙")
GRIND_PER_RUN = 3
GRIND_CAP = 100
ULTIMATE_LAYERS: tuple[str, ...] = tuple(f"仙台{n}层天" for n in "一二三四五六")
ULTIMATE_LAYER_MULTIPLIERS: tuple[float, ...] = (1.0, 1.2, 1.5, 2.0, 2.5, 3.0)
ULTIMATE_PROGRESS_PER_TRAIN = 4
ULTIMATE_TRAIN_COST = 50_000_000
ULTIMATE_ATTRIBUTE_PER_TRAIN = 90_000_000
ULTIMATE_BATCH_LIMIT = 5

# 体质线 → 两阶配置：(灵根表行名, 境界门槛 realm_index, 需达标秘境数, 达标线)
LINES: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "圣体": (
        {"row": "小成·荒古圣体", "realm": 6, "need": 2, "line": 50},
        {"row": "大成·荒古圣体", "realm": 14, "need": 4, "line": 100},
    ),
    "霸体": (
        {"row": "小成·苍天霸体", "realm": 6, "need": 2, "line": 50},
        {"row": "大成·苍天霸体", "realm": 14, "need": 4, "line": 100},
    ),
    "妖体": (
        {"row": "天妖王体", "realm": 6, "need": 2, "line": 50},
        {"row": "天妖皇体", "realm": 14, "need": 4, "line": 100},
    ),
}

LINE_LABEL = {"圣体": "荒古圣体", "霸体": "苍天霸体", "妖体": "天妖体"}
TYPE_MAP = {
    "圣体": "圣体", "小成圣体": "圣体", "大成圣体": "圣体", "圣体道胎": "圣体",
    "霸体": "霸体", "小成霸体": "霸体", "大成霸体": "霸体",
    "妖体": "妖体", "小成妖体": "妖体", "大成妖体": "妖体",
}
TYPE_STAGE = {
    "圣体": 0, "小成圣体": 1, "大成圣体": 2, "圣体道胎": 0,
    "霸体": 0, "小成霸体": 1, "大成霸体": 2,
    "妖体": 0, "小成妖体": 1, "大成妖体": 2,
}

SAINT_TRAINING_TYPES = frozenset({"圣体", "小成圣体", "大成圣体", "圣体道胎"})


def _learned_gongfa(ext: Mapping[str, Any]) -> list[str]:
    raw = ext.get("gongfa")
    if isinstance(raw, (list, tuple, set)):
        return [str(name) for name in raw]
    return []


def _bounded_progress(value: Any) -> int:
    try:
        return max(0, min(GRIND_CAP, int(float(value or 0))))
    except (TypeError, ValueError, OverflowError):
        return 0


def _has_training_state(st: Mapping[str, Any], learned: Sequence[str]) -> bool:
    secret = st.get("secret") if isinstance(st.get("secret"), Mapping) else {}
    ultimate = st.get("ultimate_secret") if isinstance(st.get("ultimate_secret"), Mapping) else {}
    try:
        has_progress = (any(float(secret.get(name, 0) or 0) > 0 for name in SECRETS)
                        or any(float(ultimate.get(name, 0) or 0) > 0
                               for name in ULTIMATE_LAYERS))
        has_bonus = float(st.get("attribute_bonus", 0) or 0) > 0
        has_bonus = has_bonus or float(st.get("ultimate_attribute_bonus", 0) or 0) > 0
    except (TypeError, ValueError, OverflowError):
        has_progress = has_bonus = False
    try:
        has_stage = int(st.get("stage", 0) or 0) > 0
    except (TypeError, ValueError, OverflowError):
        has_stage = False
    return (str(st.get("line") or "") == "圣体" or has_stage or has_progress or has_bonus
            or "圣体秘术" in learned)


def state_of(doc: Any) -> dict[str, Any]:
    ext = getattr(doc, "ext", None)
    raw = ext.get("bloodline") if isinstance(ext, Mapping) else None
    st = dict(raw) if isinstance(raw, Mapping) else {}
    dirty = False
    current_root = ext.get("linggen") if isinstance(ext, Mapping) else None
    current_type = str(current_root.get("type") or "") if isinstance(current_root, Mapping) else ""
    learned = _learned_gongfa(ext) if isinstance(ext, Mapping) else []
    legacy_source = (ext.get("legacy_source") if isinstance(ext, Mapping)
                     and isinstance(ext.get("legacy_source"), Mapping) else {})
    if isinstance(ext, dict) and not bool(st.get("legacy_completion_migrated")):
        legacy = ext.get("legacy_source")
        legacy = legacy if isinstance(legacy, Mapping) else {}
        completion = legacy.get("圣体秘境完成度")
        bonuses = legacy.get("圣体秘境加成")
        if isinstance(completion, Mapping) or isinstance(bonuses, Mapping):
            if current_type in SAINT_TRAINING_TYPES:
                st["line"] = "圣体"
            prior_secret = st.get("secret") if isinstance(st.get("secret"), Mapping) else {}
            st["secret"] = {
                name: (max(int(prior_secret.get(name, 0) or 0),
                           int(completion.get(name, 0) or 0) if isinstance(completion, Mapping) else 0)
                       if current_type in SAINT_TRAINING_TYPES else 0)
                for name in SECRETS
            }
            if isinstance(bonuses, Mapping) and current_type in SAINT_TRAINING_TYPES:
                try:
                    old_bonus = sum(int(float(bonuses.get(name, 0) or 0)) for name in SECRETS)
                    st["attribute_bonus"] = max(int(st.get("attribute_bonus", 0) or 0), old_bonus)
                except (TypeError, ValueError, OverflowError):
                    pass
        st["legacy_completion_migrated"] = True
        dirty = True
    if isinstance(ext, dict) and not bool(st.get("ultimate_legacy_migrated")):
        old_progress = legacy_source.get("仙台秘境完成度")
        if not isinstance(old_progress, Mapping):
            old_progress = ext.get("仙台秘境完成度")
        old_bonus = legacy_source.get("仙台秘境加成")
        if old_bonus is None:
            old_bonus = ext.get("仙台秘境加成", 0)
        if current_type == "大成圣体" and "终极圣体秘术" in learned:
            prior = st.get("ultimate_secret")
            prior = prior if isinstance(prior, Mapping) else {}
            st["ultimate_secret"] = {
                name: max(_bounded_progress(prior.get(name)),
                          _bounded_progress(old_progress.get(name))
                          if isinstance(old_progress, Mapping) else 0)
                for name in ULTIMATE_LAYERS
            }
            try:
                previous_bonus = max(0, int(float(st.get("ultimate_attribute_bonus", 0) or 0)))
                source_bonus = max(0, int(float(old_bonus or 0)))
                st["ultimate_attribute_bonus"] = max(previous_bonus, source_bonus)
            except (TypeError, ValueError, OverflowError):
                st["ultimate_attribute_bonus"] = 0
        st["ultimate_legacy_migrated"] = True
        dirty = True
    if isinstance(ext, dict):
        if current_type in SAINT_TRAINING_TYPES:
            # Bind the track even when empty. Otherwise progress from a fresh
            # Saint root could survive a wash and be restored by a later roll.
            if str(st.get("line") or "") != "圣体":
                st["line"] = "圣体"
                dirty = True
        elif _has_training_state(st, learned):
            # Match the source resetIneligibleShengtiCultivation behavior for
            # legacy saves as well as current saves whose route marker was absent.
            st["line"] = ""
            st["stage"] = 0
            st["secret"] = {name: 0 for name in SECRETS}
            st["attribute_bonus"] = 0
            st["ultimate_secret"] = {name: 0 for name in ULTIMATE_LAYERS}
            st["ultimate_attribute_bonus"] = 0
            if "圣体秘术" in learned:
                ext["gongfa"] = [name for name in learned if name != "圣体秘术"]
            dirty = True
        if current_type != "大成圣体":
            # The source ultimate technique is only retained by a completed
            # Great Saint root; it is a separate skill from the base technique.
            ultimate = st.get("ultimate_secret")
            has_ultimate_progress = (isinstance(ultimate, Mapping)
                                     and any(_bounded_progress(ultimate.get(name)) > 0
                                             for name in ULTIMATE_LAYERS))
            try:
                has_ultimate_bonus = int(float(st.get("ultimate_attribute_bonus", 0) or 0)) > 0
            except (TypeError, ValueError, OverflowError):
                has_ultimate_bonus = False
            has_legacy_ultimate = ("仙台秘境完成度" in ext or "仙台秘境加成" in ext
                                   or "仙台秘境完成度" in legacy_source
                                   or "仙台秘境加成" in legacy_source)
            if has_ultimate_progress or has_ultimate_bonus or has_legacy_ultimate \
                    or "终极圣体秘术" in learned:
                st["ultimate_secret"] = {name: 0 for name in ULTIMATE_LAYERS}
                st["ultimate_attribute_bonus"] = 0
                current_gongfa = _learned_gongfa(ext)
                ext["gongfa"] = [name for name in current_gongfa if name != "终极圣体秘术"]
                for key in ("仙台秘境完成度", "仙台秘境加成"):
                    ext.pop(key, None)
                    if isinstance(legacy_source, dict):
                        legacy_source.pop(key, None)
                dirty = True
    st.setdefault("line", "")
    st.setdefault("stage", 0)
    st.setdefault("attribute_bonus", 0)
    st["attribute_bonus"] = max(0, int(st.get("attribute_bonus", 0) or 0))
    st.setdefault("ultimate_secret", {name: 0 for name in ULTIMATE_LAYERS})
    ultimate = st.get("ultimate_secret")
    st["ultimate_secret"] = {
        name: _bounded_progress(ultimate.get(name)) for name in ULTIMATE_LAYERS
    } if isinstance(ultimate, Mapping) else {name: 0 for name in ULTIMATE_LAYERS}
    try:
        st["ultimate_attribute_bonus"] = max(
            0, int(float(st.get("ultimate_attribute_bonus", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        st["ultimate_attribute_bonus"] = 0
    sec = st.get("secret")
    st["secret"] = {k: max(0, min(GRIND_CAP, int(dict(sec).get(k, 0) or 0)))
                    for k in SECRETS} if isinstance(sec, Mapping) else {k: 0 for k in SECRETS}
    if dirty and isinstance(ext, dict):
        ext["bloodline"] = dict(st)
    return st


def set_state(doc: Any, st: Mapping[str, Any]) -> None:
    doc.ext["bloodline"] = dict(st)


def line_of(doc: Any) -> str:
    """从灵根快照的 type 反推体质线；不是三体质返回空串。"""
    snap = doc.ext.get("linggen")
    if not isinstance(snap, Mapping):
        return ""
    return TYPE_MAP.get(str(snap.get("type") or ""), "")


def _stage_of(doc: Any, line: str, st: Mapping[str, Any]) -> int:
    snap = doc.ext.get("linggen") if isinstance(getattr(doc, "ext", None), Mapping) else None
    root_type = str(snap.get("type") or "") if isinstance(snap, Mapping) else ""
    # The current root snapshot is authoritative. Old stage counters can outlive
    # a wash/re-roll, so they cannot promote a newly rolled base root.
    return max(0, min(2, TYPE_STAGE.get(root_type, 0)))


def _level_name(levels: Sequence[Any] | None, level_id: int, fallback: str) -> str:
    if isinstance(levels, Sequence) and not isinstance(levels, (str, bytes)) and levels:
        index = max(0, min(len(levels) - 1, int(level_id) - 1))
        row = levels[index]
        name = row.get("level") if isinstance(row, Mapping) else row
        if str(name or "").strip():
            return str(name).strip()
    return fallback


def progress(doc: Any) -> dict[str, int]:
    return dict(state_of(doc)["secret"])


def grind(doc: Any, amount: int = GRIND_PER_RUN) -> str:
    """秘境寻宝后打磨：补最低的一处秘境，返回提升的秘境名（满了返回空串）。"""
    if line_of(doc) != "圣体":
        return ""
    st = state_of(doc)
    row = st["secret"]
    if all(row[k] >= GRIND_CAP for k in SECRETS):
        return ""
    low = min(SECRETS, key=lambda k: (row[k], -SECRETS.index(k)))
    row[low] = min(GRIND_CAP, row[low] + max(1, int(amount)))
    set_state(doc, st)
    return low


def train_secret(doc: Any, argument: str = "", rng: Any = None
                 ) -> tuple[bool, str]:
    """Source-style active Holy Body Secret training, max ten attempts per call."""
    import random

    rng = rng or random.Random()
    root = doc.ext.get("linggen") if isinstance(doc.ext.get("linggen"), Mapping) else {}
    root_type = str(root.get("type") or "")
    if root_type not in {"圣体", "小成圣体", "圣体道胎", "大成圣体"}:
        return False, "非荒古圣体一脉，无法修炼《圣体秘术》。"
    learned = {str(name) for name in (doc.ext.get("gongfa") or [])}
    if "圣体秘术" not in learned:
        return False, "你尚未参悟《圣体秘术》，需先取得圣体传承。"
    from . import extra_cultivation, wallet
    level = extra_cultivation.level_of(doc, "mijing")
    if level < 9:
        return False, f"圣体秘术需人体秘境达到第 9 境仙台（当前第 {level} 境）。"

    st = state_of(doc)
    names = list(SECRETS)
    parts = str(argument or "").strip().split()
    target = ""
    requested = 1
    if parts and parts[0] in SECRETS:
        target = parts[0]
        if len(parts) > 2:
            return False, "用法：#修炼圣体秘术 [轮海|道宫|四极|化龙] [次数]。"
        if len(parts) == 2:
            try:
                requested = int(parts[1])
            except (TypeError, ValueError, OverflowError):
                return False, "修炼次数须为正整数。"
    elif parts:
        if len(parts) != 1:
            return False, "用法：#修炼圣体秘术 [轮海|道宫|四极|化龙] [次数]。"
        try:
            requested = int(parts[0])
        except (TypeError, ValueError, OverflowError):
            return False, "秘境指定错误；可选：轮海、道宫、四极、化龙。"
    if requested < 1:
        return False, "修炼次数须为正整数。"
    if not target:
        unfinished = [name for name in names if st["secret"][name] < GRIND_CAP]
        if not unfinished:
            return False, "轮海、道宫、四极、化龙四大秘境皆已圆满。"
        target = rng.choice(unfinished)
    progress_now = int(st["secret"][target])
    if progress_now >= GRIND_CAP:
        return False, f"{target}秘境已达极境，可尝试修炼其他未圆满秘境。"

    requested = max(1, min(10, requested))
    runs = min(requested, (GRIND_CAP - progress_now + 4) // 5)
    costs = [round(10_000_000 * (1 + (progress_now + i * 5) / 100)) for i in range(runs)]
    total_cost = sum(costs)
    if int(doc.exp or 0) < total_cost or wallet.xueqi(doc) < total_cost:
        return False, (f"批量修炼需修为、血气各 {total_cost}；当前 {int(doc.exp or 0)} / "
                       f"{wallet.xueqi(doc)}，本次未消耗。")

    doc.exp = int(doc.exp) - total_cost
    wallet.set_xueqi(doc, wallet.xueqi(doc) - total_cost)
    new_progress = min(GRIND_CAP, progress_now + runs * 5)
    st["secret"][target] = new_progress
    st["attribute_bonus"] = int(st.get("attribute_bonus", 0) or 0) + runs * 2_250_000
    set_state(doc, st)
    hp = int(float(doc.ext.get("hp", 0) or 0))
    gain = runs * 2_250_000
    doc.ext["hp"] = hp + gain
    doc.ext["hp_max"] = max(hp, int(float(doc.ext.get("hp_max", hp) or hp))) + gain
    return True, (f"【圣体秘术·{target}篇】×{runs}｜{target}完成度 {progress_now}%→{new_progress}%\n"
                  f"修为、血气各消耗 {total_cost}｜攻防与生命上限各 +{runs * 2_250_000}。"
                  + ("\n该秘境已圆满。" if new_progress >= GRIND_CAP else ""))


def train_ultimate_secret(doc: Any, argument: str = "") -> tuple[bool, str]:
    """练《终极圣体秘术》：按原版推进仙台六层天，并批量结算资源和属性。"""
    st = state_of(doc)
    root = doc.ext.get("linggen") if isinstance(doc.ext.get("linggen"), Mapping) else {}
    root_type = str(root.get("type") or "")
    if root_type != "大成圣体":
        return False, ("血脉未达极致！《终极圣体秘术》需成就大成圣体方可参悟，"
                       f"当前血脉：{root_type or '未知'}。")
    learned = {str(name) for name in (doc.ext.get("gongfa") or [])}
    if "终极圣体秘术" not in learned:
        return False, ("圣体道痕未显，仙台秘境未开！你尚未参悟《终极圣体秘术》，"
                       "需先在圣崖取得传承。")

    unfinished_base = [name for name in SECRETS if int(st["secret"][name]) < GRIND_CAP]
    if unfinished_base:
        details = "、".join(f"{name}（{int(st['secret'][name])}%）" for name in unfinished_base)
        return False, ("根基不足！欲修仙台，先固根基。《终极圣体秘术》需四大秘境圆满；"
                       f"当前未圆满：{details}。请先使用 #修炼圣体秘术 将基础秘境打磨至圆满。")

    from . import life_source, wallet
    current_life = life_source.current(doc)
    expected_life = life_source.root_base(doc)
    if abs(current_life - expected_life) > 1e-6:
        return False, (f"你的生命本源亏空（{current_life:g}/{expected_life:g}），"
                       "无法修炼终极秘术。")

    raw = str(argument or "").strip()
    requested = 1
    if raw:
        if not raw.isdecimal():
            return False, "用法：#修炼终极圣体秘术 [次数]（每次最多修炼 5 次）。"
        try:
            requested = int(raw)
        except (TypeError, ValueError, OverflowError):
            return False, "修炼次数必须为有效正整数。"
        if requested <= 0:
            return False, "修炼次数必须大于 0。"
    batch = min(ULTIMATE_BATCH_LIMIT, requested)

    progress = dict(st["ultimate_secret"])
    if all(int(progress[name]) >= GRIND_CAP for name in ULTIMATE_LAYERS):
        return False, ("仙台极境，道果圆满！你已将仙台六层天全部修炼至大圆满境界，"
                       "神识覆盖诸天，一念可动星辰，已达此术极致。")

    # Preflight the exact dynamic cost before changing either resource. Each
    # attempt uses the average completion of all six layers at that moment.
    targets: list[tuple[str, int, int, int]] = []
    simulated = dict(progress)
    total_cost = 0
    for _ in range(batch):
        target = next((name for name in ULTIMATE_LAYERS
                       if simulated[name] < GRIND_CAP), None)
        if target is None:
            break
        overall_progress = sum(simulated.values()) / len(ULTIMATE_LAYERS)
        cost = math.floor(ULTIMATE_TRAIN_COST * (1 + overall_progress / 100) + 0.5)
        before = int(simulated[target])
        after = min(GRIND_CAP, before + ULTIMATE_PROGRESS_PER_TRAIN)
        targets.append((target, before, after, cost))
        total_cost += cost
        simulated[target] = after
    if not targets:
        return False, "仙台极境，道果圆满！仙台六层天皆已大圆满。"
    if int(getattr(doc, "exp", 0) or 0) < total_cost or wallet.xueqi(doc) < total_cost:
        return False, (f"道源或圣血不足！本次批量修炼需修为、血气各 {total_cost}；"
                       f"当前 {int(getattr(doc, 'exp', 0) or 0)} / {wallet.xueqi(doc)}，未扣除资源。")

    total_attribute_gain = 0
    details: list[str] = []
    achievements: list[str] = []
    for target, before, after, cost in targets:
        index = ULTIMATE_LAYERS.index(target)
        multiplier = ULTIMATE_LAYER_MULTIPLIERS[index]
        attribute_gain = math.floor(ULTIMATE_ATTRIBUTE_PER_TRAIN * multiplier + 0.5)
        completion_gain = 0
        if before < GRIND_CAP <= after:
            completion_gain = math.floor(
                ULTIMATE_ATTRIBUTE_PER_TRAIN * multiplier * 0.5 + 0.5)
            achievements.append(f"✨ {target}圆满！获得圆满奖励 +{completion_gain}。")
        progress[target] = after
        total_attribute_gain += attribute_gain + completion_gain
        details.append(f"{target} {before}%→{after}%（耗费 {cost}）")

    doc.exp = int(doc.exp) - total_cost
    wallet.set_xueqi(doc, wallet.xueqi(doc) - total_cost)
    st["ultimate_secret"] = progress
    st["ultimate_attribute_bonus"] = (
        int(st.get("ultimate_attribute_bonus", 0) or 0) + total_attribute_gain)
    set_state(doc, st)

    old_hp = int(float(doc.ext.get("hp", 0) or 0))
    old_hp_max = int(float(doc.ext.get("hp_max", old_hp) or old_hp))
    doc.ext["hp"] = old_hp + total_attribute_gain
    doc.ext["hp_max"] = max(old_hp, old_hp_max) + total_attribute_gain
    clamp_note = (f"\n单次最多修炼 {ULTIMATE_BATCH_LIMIT} 次，已按上限结算。"
                  if requested > ULTIMATE_BATCH_LIMIT else "")
    reward_note = "\n" + "\n".join(achievements) if achievements else ""
    return True, (
        f"【终极圣体秘术·仙台修炼】×{len(targets)}\n"
        + "\n".join(details)
        + f"\n修为、血气各消耗 {total_cost}。\n"
        + f"攻防与生命上限各 +{total_attribute_gain}；六层完成度合计 "
          f"{sum(progress.values())}/{len(ULTIMATE_LAYERS) * GRIND_CAP}"
          f"（整体 {sum(progress.values()) / len(ULTIMATE_LAYERS):.1f}%）。"
        + reward_note + clamp_note
    )


def _check(st: Mapping, row: Mapping, realm: int,
           realm_names: Sequence[Any] | None = None) -> tuple[bool, str]:
    if realm < int(row["realm"]):
        required = int(row["realm"]) + 1
        required_name = _level_name(realm_names, required, f"第 {required} 境")
        current_id = max(1, int(realm) + 1)
        current_name = _level_name(realm_names, current_id, f"第 {current_id} 境")
        return False, f"需【{required_name}】以上（当前【{current_name}】）"
    hit = sum(1 for k in SECRETS if int(st["secret"][k]) >= int(row["line"]))
    if hit < int(row["need"]):
        detail = "、".join(f"{k}{int(st['secret'][k])}%" for k in SECRETS)
        return False, (f"需 {int(row['need'])} 处秘境达到 {int(row['line'])}%"
                       f"（现 {hit} 处；{detail}）")
    return True, ""


def status_text(doc: Any, realm_names: Sequence[Any] | None = None) -> str:
    st = state_of(doc)
    line = line_of(doc)
    root = doc.ext.get("linggen") if isinstance(getattr(doc, "ext", None), Mapping) else None
    root_type = str(root.get("type") or "") if isinstance(root, Mapping) else ""
    stage = _stage_of(doc, line, st) if line else 0
    lines = ["【血脉·体质】"]
    if root_type == "圣体道胎":
        lines.append("当前体质：先天圣体道胎。融合体质不再沿荒古圣体两阶觉醒线晋阶。")
        learned = _learned_gongfa(doc.ext)
        lines.append("可用《圣体秘术》打磨四大秘境。" if "圣体秘术" in learned
                     else "尚未掌握《圣体秘术》，暂不能打磨四大秘境。")
        lines.append("秘境完成度：")
        for name in SECRETS:
            value = int(st["secret"][name])
            lines.append(f"　{name}：{value}%")
        if int(st.get("attribute_bonus", 0) or 0) > 0:
            lines.append(f"圣体秘术属性：攻防与生命上限各 +{int(st['attribute_bonus'])}")
        lines.append("修炼指令：#修炼圣体秘术 [轮海|道宫|四极|化龙] [次数]")
        return "\n".join(lines)
    if not line:
        lines.append("当前灵根不是圣体 / 霸体 / 妖体，无法走体质觉醒线。")
        lines.append("（可使用洗根水重新洗炼灵根）")
        return "\n".join(lines)
    lines.append(f"体质：{LINE_LABEL.get(line, line)}｜觉醒：{stage}/2 阶"
                 + ("（大成）" if stage >= 2 else ""))
    if line in {"霸体", "妖体"}:
        level = extra_cultivation.level_of(doc, "mijing")
        if stage == 0:
            material = "不灭霸血" if line == "霸体" else "天妖真血"
            lines.append(f"下一阶【{LINES[line][0]['row']}】：人体秘境第 7 境起，消耗【{material}】×1")
        elif stage == 1:
            requirement = ("霸拳真解、霸体祖星洗礼" if line == "霸体" else "妖帝古经")
            lines.append(f"下一阶【{LINES[line][1]['row']}】：人体秘境第 15 境起，{requirement}")
        else:
            lines.append("已至大成，体质线圆满。")
        lines.append(f"当前人体秘境：第 {level} 境")
        return "\n".join(lines)
    lines.append("秘境完成度：")
    for k in SECRETS:
        v = int(st["secret"][k])
        bar = "█" * (v // 10) + "░" * (10 - v // 10)
        lines.append(f"　{k}：{bar} {v}%")
    nxt = stage
    if nxt < 2:
        row = LINES[line][nxt]
        realm_id = int(row["realm"]) + 1
        realm_name = _level_name(realm_names, realm_id, f"第 {realm_id} 境")
        lines.append(f"下一阶【{row['row']}】：{realm_name}起，"
                     f"{int(row['need'])} 处秘境达 {int(row['line'])}%")
        lines.append(f"提升：可用「#修炼圣体秘术 {SECRETS[0]} [次数]」主动修炼；秘境寻宝也会自动打磨 +{GRIND_PER_RUN}%")
    else:
        lines.append("已至大成，体质线圆满。")
    if int(st.get("attribute_bonus", 0) or 0) > 0:
        lines.append(f"圣体秘术属性：攻防与生命上限各 +{int(st['attribute_bonus'])}")
    if root_type == "大成圣体":
        ultimate = st["ultimate_secret"]
        lines.append("仙台六层天完成度：" + "｜".join(
            f"{name} {int(ultimate[name])}%" for name in ULTIMATE_LAYERS))
        if "终极圣体秘术" in _learned_gongfa(doc.ext):
            lines.append("修炼指令：#修炼终极圣体秘术 [次数]（每次最多 5 次）")
            if int(st.get("ultimate_attribute_bonus", 0) or 0) > 0:
                lines.append("终极秘术属性：攻防与生命上限各 "
                             f"+{int(st['ultimate_attribute_bonus'])}")
        else:
            lines.append("终极秘术传承：尚未参悟《终极圣体秘术》，可前往圣崖探寻机缘。")
    return "\n".join(lines)


def awaken(doc: Any, table: Sequence[Mapping], expect: str = "",
           realm_names: Sequence[Any] | None = None,
           inventory: Mapping[str, Any] | None = None) -> tuple[bool, str, dict[str, int]]:
    """按原版体质线条件推一阶并整体替换灵根快照。

    expect：指令指定的体质线（#圣体觉醒 等），与当前灵根不符时直接拒绝。
    """
    st = state_of(doc)
    line = line_of(doc)
    root = doc.ext.get("linggen") if isinstance(getattr(doc, "ext", None), Mapping) else None
    root_type = str(root.get("type") or "") if isinstance(root, Mapping) else ""
    if root_type == "圣体道胎":
        return False, "【先天圣体道胎】已融合两种体质本源，不再沿荒古圣体单线觉醒。", {}
    if not line:
        return False, "当前灵根不是圣体 / 霸体 / 妖体，无法觉醒。", {}
    if expect and line != expect:
        return False, (f"你的体质是【{LINE_LABEL.get(line, line)}】，"
                       f"不能走【{LINE_LABEL.get(expect, expect)}】觉醒线。"), {}
    stage = _stage_of(doc, line, st)
    if stage >= 2:
        return False, f"{LINE_LABEL.get(line, line)}已至大成，无需再觉醒。", {}
    row = LINES[line][stage]
    from . import extra_cultivation
    level = extra_cultivation.level_of(doc, "mijing")
    delta: dict[str, int] = {}
    if level < int(row["realm"]) + 1:
        required_level = int(row["realm"]) + 1
        required_name = _level_name(realm_names, required_level, f"第 {required_level} 境")
        return False, f"【{row['row']}·条件不足】需人体秘境达到【{required_name}】。", {}
    if line == "圣体":
        ok, why = _check(st, row, level - 1, realm_names)
        if not ok:
            return False, f"【{row['row']}·条件不足】{why}", {}
    else:
        if stage == 0:
            material = "不灭霸血" if line == "霸体" else "天妖真血"
            if int((inventory or {}).get(material, 0) or 0) < 1:
                return False, f"【{row['row']}·材料不足】需【{material}】×1（#哪里有 {material}）。", {}
            delta[material] = -1
        elif line == "霸体":
            legacy = doc.ext.get("legacy_source")
            baptized = bool(doc.ext.get("霸体祖星洗礼")
                            or (legacy.get("霸体祖星洗礼") if isinstance(legacy, Mapping) else False))
            if "霸拳真解" not in {str(x) for x in (doc.ext.get("gongfa") or [])} or not baptized:
                missing = []
                if "霸拳真解" not in {str(x) for x in (doc.ext.get("gongfa") or [])}:
                    missing.append("霸拳真解")
                if not baptized:
                    missing.append("霸体祖星洗礼")
                return False, "【大成·苍天霸体·条件不足】尚缺：" + "、".join(missing) + "。", {}
        elif "妖帝古经" not in {str(x) for x in (doc.ext.get("gongfa") or [])}:
            return False, "【天妖皇体·条件不足】需先掌握《妖帝古经》。", {}

    from . import life_source, linggen
    current_life = life_source.current(doc)
    expected_life = life_source.root_base(doc)
    if abs(current_life - expected_life) > 1e-6:
        return False, (f"生命本源亏空（{current_life:g}/{expected_life:g}），"
                       "无法承受体质蜕变。"), {}
    target = next((r for r in table
                   if isinstance(r, Mapping) and str(r.get("name")) == str(row["row"])), None)
    if target is None:
        return False, f"灵根表缺少【{row['row']}】，请检查 data/item/灵根列表.json。", {}
    old = doc.ext.get("linggen") if isinstance(doc.ext.get("linggen"), Mapping) else {}
    snap = linggen.snapshot(target)
    snap["awaken"] = int(dict(old).get("awaken", 0) or 0)
    doc.ext["linggen"] = snap
    st["line"] = line
    st["stage"] = stage + 1
    set_state(doc, st)
    life_source.reset_to_root_base(doc)
    atk, dfn, hp, origin = linggen.stats_of(snap)
    return True, (
        f"【{row['row']}·觉醒】\n"
        f"血气冲霄，{LINE_LABEL.get(line, line)}由凡入圣！\n"
        f"灵根已换为【{snap.get('name')}】：修炼效率 ×{float(snap.get('eff', 1)):g}\n"
        f"四维：攻 +{atk:.0%}｜防 +{dfn:.0%}｜血 +{hp:.0%}｜生命本源 +{_format_game_number(origin, precision=0)} 气血\n"
        f"觉醒 {st['stage']}/2 阶。"
    ), delta
