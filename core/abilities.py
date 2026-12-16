"""境界特技与批量操作（深度核查补漏 W28）——收编原版散件：

- 一键服用 / 一键回血：原版 `apps/User/UserSellAll.js`（6392 行）的一键
  系列精选。端口以 `use_item` 批量结算：`#一键服用 <物品名>` 吃光纳戒内
  该消耗品（单次上限 99，防误操作）；`#一键回血` 依次吃光所有带 HP/HPp
  字段的回复类物品直到血满。shortcut：原版一键赠送/一键卖矿/一键回收等
  与端口「转账/商店/图鉴」体系重叠，不另设。
- 极尽升华：原版 `apps/User/Level.js`——秘境体系 16 级独占路线点燃元神
  之光：攻防血 +300% 持续 30 秒，代价当前人体秘境永久降 1 级。端口换算：
  主轨 realm_index ≥ 40（仙台六层天对应线）；30 秒 → 10 分钟（群聊节奏
  放大，登记 shortcut）；乘区挂插件 `_stats`（全部战斗自动生效）。
- 自封帝号：原版 Level.js——天帝专属自定义帝号（≤12 字、禁词、数字
  拒绝；重定不改道果加成）。端口换算：证道成帝（zhengdao reached）即可。
- 堕入魔界：原版 `apps/motou/motou.js`——魔头挂机冒险（魔道 ≥100，
  60 分钟后归来）。端口按「异步定时→一次性结算」约定收编：扣魔道 100 +
  修为 4,000，立即结算历练收益（原版归来走统一动作结算器，收益按端口
  魔头经济口径合成：修为 800-1500×(1+魔功加成)、灵石 500-1200、魔道 +5）。

rng 约定：只用 rng.random()。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import random
import math
import time
from collections.abc import Callable, Mapping
from typing import Any

from . import motou

SUBLIME_GATE = 40            # 主轨门槛（仙台六层天对应线，docstring 换算）
SUBLIME_MULT = 4.0           # 攻防血 ×4（原版 +300%）
SUBLIME_SECONDS = 600        # 原版 30 秒 → 10 分钟（群聊节奏，登记 shortcut）
BATCH_CAP = 99
MOJIE_MODEAO_COST = 100
MOJIE_EXP_COST = 4_000_000

MOJIE_DURATION = 60 * 60
MOJIE_RUNS = 10
MOJIE_TICK_SECONDS = 60

# ---------------------------------------------------------------- 一键服用 / 一键回血

def batch_use(doc: Any, inv: Mapping[str, int], item_def: dict | None,
              max_hp: int, rng: Callable[[], float] | None = None,
              now: float | None = None, cap: int = BATCH_CAP) -> tuple[bool, str, int]:
    """#一键服用 <物品名>：吃光纳戒内该消耗品。返回 (ok, text, 消耗数量)。"""
    if item_def is None:
        return False, "没有这件物品的图鉴记录（#图鉴楼 查看物品）。", 0
    name = str(item_def.get("name") or "?")
    if item_def.get("class") == "装备" or str(item_def.get("type")) == "装备":
        return False, f"「{name}」是装备，请用 #装备 {name} 穿戴。", 0
    have = int((inv or {}).get(name, 0) or 0)
    if have < 1:
        return False, f"纳戒里没有「{name}」。", 0
    used = 0
    last_msg = ""
    while used < min(have, cap):
        ok, msg, new_doc, consumed = _use_once(doc, item_def, 1, max_hp, rng, now)
        if not ok or not consumed:
            if used == 0:
                return False, msg, 0
            last_msg = msg
            break
        _adopt(doc, new_doc)
        used += 1
        last_msg = msg
    tail = f"（上限 {cap}，剩余 {have - used} 件可继续）" if used >= cap and have > cap else ""
    return True, (f"【一键服用】{name} × {used}。\n{last_msg}{tail}"), used


def batch_heal(doc: Any, inv: Mapping[str, int], item_lookup: Callable[[str], dict | None],
               max_hp: int, rng: Callable[[], float] | None = None,
               now: float | None = None) -> tuple[bool, str, dict[str, int]]:
    """#一键回血：依次吃光回复类物品直到血满。返回 (ok, text, 消耗表)。"""
    from . import wallet  # noqa: F401  (保持与其它模块一致的局部导入风格)
    heal_names = []
    for name in sorted((inv or {}).keys()):
        d = item_lookup(name) or {}
        if d.get("class") == "装备" or str(d.get("type")) == "装备":
            continue
        try:
            if (float(d.get("HP") or 0) > 0 or float(d.get("HPp") or 0) > 0):
                heal_names.append(name)
        except (TypeError, ValueError):
            continue
    if not heal_names:
        return False, "纳戒里没有可回复气血的丹药（#商店 购入血药）。", {}
    used: dict[str, int] = {}
    last_msg = ""
    for name in heal_names:
        item_def = item_lookup(name) or {}
        while int((inv or {}).get(name, 0) or 0) - used.get(name, 0) > 0:
            hp_now = int(float((getattr(doc, "ext", {}) or {}).get("hp", 0) or 0))
            if max_hp > 0 and hp_now >= max_hp:
                break
            ok, msg, new_doc, consumed = _use_once(doc, item_def, 1, max_hp, rng, now)
            if not ok or not consumed:
                last_msg = msg
                break
            _adopt(doc, new_doc)
            used[name] = used.get(name, 0) + 1
            last_msg = msg
    total = sum(used.values())
    if total == 0:
        return False, last_msg or "气血已满（或丹药均已失效），无需回血。", {}
    detail = "、".join(f"{n}×{q}" for n, q in used.items())
    hp_now = int(float((getattr(doc, "ext", {}) or {}).get("hp", 0) or 0))
    return True, (f"【一键回血】消耗 {detail}。\n{last_msg}\n当前气血 {_format_game_number(hp_now)}/{_format_game_number(max_hp)}"), used


def _use_once(doc: Any, item_def: dict, qty: int, max_hp: int,
              rng: Callable[[], float] | None, now: float | None):
    """延迟导入避免与 items 的包级环；转换 use_item 的四元组。"""
    from . import items
    return items.use_item(doc, item_def, qty, max_hp=max_hp, rng=rng, now=now)


def _adopt(doc: Any, new_doc: Any) -> None:
    """把 use_item 返回的深拷贝档回写到调用方 doc（字段级拷贝）。"""
    for f in ("exp", "stones", "realm_index", "physique_index", "state", "state_start"):
        try:
            setattr(doc, f, getattr(new_doc, f))
        except Exception:
            pass
    ext_new = getattr(new_doc, "ext", None)
    if isinstance(ext_new, dict) and isinstance(getattr(doc, "ext", None), dict):
        doc.ext.clear()
        doc.ext.update(ext_new)


# ---------------------------------------------------------------- 极尽升华

def sublime_gate(doc: Any, now: float | None = None) -> str | None:
    until = float((getattr(doc, "ext", {}) or {}).get("sublime_until", 0) or 0)
    if until > (now if now is not None else time.time()):
        return "你已处于极尽升华状态！"
    ri = int(getattr(doc, "realm_index", 0) or 0)
    if ri < SUBLIME_GATE:
        return (f"【极尽升华·境界不足】只有主轨第 {SUBLIME_GATE + 1} 境"
                f"（仙台六层天对应线）以上的强者才能点燃元神之光。"
                f"当前第 {ri + 1} 境。")
    return None


def sublime_apply(doc: Any, st: dict | None = None, now: float | None = None) -> str:
    """确认升华：攻防血 ×4 持续 10 分钟，主轨永久 -1 境。
    状态写 doc.ext["sublime_until"]（_stats 乘区读同键）。"""
    ext = getattr(doc, "ext", None)
    if isinstance(ext, dict):
        ext["sublime_until"] = (now if now is not None else time.time()) + SUBLIME_SECONDS
    doc.realm_index = max(0, int(doc.realm_index) - 1)
    return "\n".join([
        "【极尽升华·终极一跃】",
        "元神之光轰然点燃！攻、防、血量临时提升至巅峰（×4，10 分钟）。",
        f"代价：主轨境界永久下降 1 级（现第 {int(doc.realm_index) + 1} 境）。",
        "升华期间所有战斗自动享受乘区——去 #讨伐boss 一跃封神！"])


def sublime_mult(doc: Any, now: float | None = None) -> float:
    if float((getattr(doc, "ext", {}) or {}).get("sublime_until", 0) or 0) > \
            (now if now is not None else time.time()):
        return SUBLIME_MULT
    return 1.0


# ---------------------------------------------------------------- 自封帝号

TITLE_FORBID = ("玉皇", "始皇帝", "天道", "系统")


def emperor_title_set(doc: Any, st: Mapping, title: str) -> tuple[bool, str]:
    """#自封帝号 X：证道成帝者自定义帝号（≤12 字、禁词、拒数字符号）。"""
    from . import zhengdao
    zst = zhengdao.state_of(doc)
    if not zst.get("reached"):
        return False, "帝威震荡！天道警示：唯有登临帝位者方可自封帝号。"
    title = str(title or "").strip()[:12]
    if not title:
        return False, "请填写帝号！示例：#自封帝号 焚天武帝"
    if any(w in title for w in TITLE_FORBID) or any(c.isdigit() for c in title):
        return False, f"〖天道反噬〗帝号「{title}」触及禁忌（禁词/数字），请重拟！"
    old = str(zst.get("emperor_title") or "")
    zst["emperor_title"] = title
    from . import zhengdao as _zd
    _zd.save(doc, zst)   # state_of 返回合并临时档，必须显式写回
    note = "帝号重定（道果加持仅限初封）。" if old else ""
    return True, "\n".join([
        "🜂 天道敕令·自封帝号 🜂",
        f"{getattr(doc, 'name') or '帝者'} 帝号定为：◈{title}◈" + (f"\n（原帝号：{old}｜{note}）" if old else "")])


# ---------------------------------------------------------------- 堕入魔界

def mojie_gate(doc: Any, s: Mapping) -> str | None:
    if int(getattr(doc, "exp", 0) or 0) < MOJIE_EXP_COST:
        return f"【堕入魔界·修为不足】需修为 {_format_game_number(MOJIE_EXP_COST)}。"
    root = getattr(doc, "ext", {}).get("linggen") or {}
    is_motou = isinstance(root, Mapping) and str(root.get("type") or "") in {"魔头", "天魔"}
    if float(s.get("modao", 0) or 0) < MOJIE_MODEAO_COST and not is_motou:
        return ("【堕入魔界·非真魔】魔道值不足 100——供奉魔石或洗劫积攒魔道后再入。")
    return None


def start_mojie(doc: Any, s: dict, now: float, duration: float | None = None) -> tuple[bool, str]:
    """Start the original 60-minute action and reserve its ten loot attempts."""
    if restore_legacy_mojie_action(doc, now):
        return False, "已恢复旧档魔界历练进度；历练仍在进行，请稍后领取结算。"
    current = (getattr(doc, "ext", {}) or {}).get("mojie_action")
    if (str(getattr(doc, "state", "")) == "魔界中"
            and isinstance(current, Mapping)
            and int(current.get("runs_left", MOJIE_RUNS) or 0) <= 0):
        # A zero-run action has nothing left to settle; drop the stale shell so
        # the idle-state gate below does not strand the player in 魔界中.
        doc.ext.pop("mojie_action", None)
        doc.state = "空闲"
        doc.state_start = 0.0
        current = None
    if (str(getattr(doc, "state", "")) == "魔界中"
            and (not isinstance(current, Mapping)
                 or int(current.get("runs_left", MOJIE_RUNS) or 0) > 0)):
        remain = int(current.get("runs_left", MOJIE_RUNS) or 0) if isinstance(current, Mapping) else MOJIE_RUNS
        return False, f"仍在魔界中，历练剩余 {remain}/10 趟。"
    gate = mojie_gate(doc, s)
    if gate:
        return False, gate
    if str(getattr(doc, "state", "空闲")) != "空闲":
        return False, f"道友正在「{doc.state}」中，无法分心。"
    doc.exp = max(0, int(doc.exp) - MOJIE_EXP_COST)
    s["modao"] = float(s.get("modao", 0) or 0) - MOJIE_MODEAO_COST
    doc.ext["evil"] = dict(s)
    doc.ext["modao"] = float(s["modao"])
    doc.state = "魔界中"
    doc.state_start = float(now)
    from . import timed_action
    seconds = (MOJIE_DURATION * timed_action.multiplier(doc, now)
               if duration is None else max(60.0, float(duration)))
    first_tick = _next_mojie_tick(max(float(now), float(now) + seconds - MOJIE_DURATION))
    doc.ext["mojie_action"] = {
        "ends_at": float(now) + seconds,
        "runs_left": MOJIE_RUNS,
        "claimed": 0,
        "started_at": float(now),
        "ticks_completed": 0,
        "next_tick_at": first_tick,
    }
    return True, f"开始进入魔界，约 {int(seconds // 60)} 分钟后归来；每分钟结算一次机缘（最多十次）。"


def restore_legacy_mojie_action(doc: Any, now: float) -> bool:
    """Restore legacy 魔界中 state on demand without charging entry resources."""
    if str(getattr(doc, "state", "")) != "魔界中":
        return False
    ext = getattr(doc, "ext", {}) or {}
    if isinstance(ext.get("mojie_action"), Mapping):
        return False
    started_at = float(getattr(doc, "state_start", 0) or now)
    if not isinstance(ext.get("evil"), Mapping):
        doc.ext["evil"] = motou.state_of(doc)
    doc.ext["mojie_action"] = {
        "ends_at": started_at + MOJIE_DURATION,
        "runs_left": MOJIE_RUNS,
        "claimed": 0,
        "started_at": started_at,
        "ticks_completed": 0,
        "next_tick_at": _next_mojie_tick(started_at),
    }
    return True


def mojie_can_raid(doc: Any, now: float) -> tuple[bool, str]:
    action = (getattr(doc, "ext", {}) or {}).get("mojie_action")
    if not isinstance(action, Mapping):
        return False, "当前没有魔界行动。"
    if str(getattr(doc, "state", "")) != "魔界中":
        return False, "当前没有魔界行动。"
    return False, "正在魔界历练中，无法同时洗劫商店；十次机缘结算后自动归来。"


def record_mojie_raid(doc: Any) -> int:
    """Deprecated: the original forbids shop raids during a magic-realm action."""
    return max(0, int(((getattr(doc, "ext", {}) or {}).get("mojie_action") or {})
                      .get("runs_left", MOJIE_RUNS) or 0))


def finalize_mojie(doc: Any) -> tuple[bool, str]:
    """Clear a completed/legacy-claimed action without issuing any extra rewards."""
    action = (getattr(doc, "ext", {}) or {}).get("mojie_action")
    if not isinstance(action, Mapping) or str(getattr(doc, "state", "")) != "魔界中":
        return False, "当前没有待结算的魔界行动。"
    if int(action.get("runs_left", 0) or 0) > 0:
        return False, f"魔界还剩 {int(action.get('runs_left', MOJIE_RUNS) or 0)}/10 趟历练，不能提前归来。"
    doc.ext.pop("mojie_action", None)
    doc.state = "空闲"
    doc.state_start = 0.0
    return True, "【魔界归来】十趟历练已经结算，已离开魔界。"


def _next_mojie_tick(now: float) -> float:
    return float((int(now - 20) // MOJIE_TICK_SECONDS + 1) * MOJIE_TICK_SECONDS + 20)


def settle_mojie_tick(doc: Any, s: dict, now: float, rng: random.Random,
                      loot_rows: list[dict], inventory: Mapping[str, int]
                      ) -> tuple[bool, str, dict[str, int], dict[str, int], bool]:
    """Settle one due original-style exploration tick.

    Returns (settled, message, loot, inventory_delta, action_finished). A missed
    scheduler interval settles at most one tick, matching the original cron.
    Callers must lock and re-read the player, then commit the mutated document
    and inventory_delta atomically; discard both on failure. No I/O occurs here.
    """
    restore_legacy_mojie_action(doc, now)
    action = (getattr(doc, "ext", {}) or {}).get("mojie_action")
    if not isinstance(action, dict) or str(getattr(doc, "state", "")) != "魔界中":
        return False, "当前没有待结算的魔界行动。", {}, {}, False

    started_at = float(action.get("started_at", float(action.get("ends_at", now) or now) - MOJIE_DURATION))
    tick_at = float(action.get("next_tick_at", _next_mojie_tick(started_at)))
    if float(now) < tick_at:
        return False, "本轮魔界历练尚未到结算时间。", {}, {}, False

    remaining = min(MOJIE_RUNS, max(0, int(action.get("runs_left", MOJIE_RUNS) or 0)))
    if remaining <= 0:
        doc.state = "空闲"
        doc.state_start = 0.0
        doc.ext.pop("mojie_action", None)
        return True, "【魔界历练】十趟机缘已经结算，已离开魔界。", {}, {}, True

    drop_roll, tier_roll, rare_roll = rng.random(), rng.random(), rng.random()
    row = None
    tier = "空手"
    key = ""
    if drop_roll <= 0.98:
        key = "three" if tier_roll <= 0.4 and rare_roll <= 0.15 else "two" if tier_roll <= 0.4 else "one"
        pool = next((item.get(key) for item in loot_rows if isinstance(item, Mapping) and item.get(key)), None)
        if not pool:
            return False, f"魔界 {key} 机缘池缺失，本轮未结算。", {}, {}, False
        row = dict(rng.choice(pool))
        tier = key
    if key == "three" or not key:
        mult_exp, mult_blood = 2 + rng.random(), 2 + rng.random()
    elif key == "two":
        mult_exp, mult_blood = 1 + rng.random(), 1 + rng.random()
    else:
        mult_exp = 0.5 + rng.random() * 0.5
        mult_blood = 0.5 + rng.random() * 0.5

    base_exp_gain = int(2000 + (100 * (doc.realm_index + 1) ** 2 * mult_exp * 0.1) / 5)
    blood_gain = int(2000 + 100 * (doc.physique_index + 1) ** 2 * mult_blood * 0.1)
    loot: dict[str, int] = {}
    inventory_delta: dict[str, int] = {}
    if int(inventory.get("修魔丹", 0) or 0) > 0:
        base_exp_gain *= 100
        inventory_delta["修魔丹"] = -1
    if int(inventory.get("血魔丹", 0) or 0) > 0:
        blood_gain *= 18
        inventory_delta["血魔丹"] = -1

    from . import linggen, mingge, pet, suiyun
    legacy = doc.ext.get("legacy_source") or {}
    lucky_buff = (doc.ext.get("buffs") or {}).get("lucky") or {}
    buff_times = max(0, int(lucky_buff.get("times", 0) or 0))
    legacy_times = max(0, int(doc.ext.get("islucky", legacy.get("islucky", 0)) or 0))
    legacy_bonus = float(doc.ext.get("addluckyNo", legacy.get("addluckyNo", 0)) or 0) if legacy_times else 0.0
    luck = float(doc.ext.get("luck", 0) or 0)
    # Imported `幸运` is already the original aggregate (fortune pill + pet +
    # spirit-root bonus); current Python records keep pet and Suiyun sources
    # separately and add them here.
    if not isinstance(doc.ext.get("legacy_source"), Mapping):
        active_pet = doc.ext.get("pet") or {}
        pet_luck = (float(active_pet.get("加成", 0) or 0)
                    if active_pet.get("type") == "幸运" else 0.0)
        inherited = active_pet.get("炼妖继承能力") or {}
        if inherited.get("type") == "幸运":
            pet_luck += float(inherited.get("加成", 0) or 0)
        luck += pet_luck + float(suiyun.effects(doc).get("luck", 0) or 0)
    if buff_times:
        luck += float(lucky_buff.get("bonus", 0) or 0)
    elif "luck" not in doc.ext:
        luck += legacy_bonus
    quantity = 10 if str((doc.ext.get("linggen") or {}).get("type") or "") == "神慧者" and key == "three" else 1
    if rng.random() < max(0.0, min(1.0, luck)):
        quantity += 1
    if buff_times:
        lucky_buff["times"] = buff_times - 1
    elif legacy_times:
        doc.ext["islucky"] = legacy_times - 1
        if legacy_times == 1:
            luck_record = doc.ext.get("luck")
            if luck_record is not None:
                doc.ext["luck"] = float(luck_record or 0) - legacy_bonus
            doc.ext["addluckyNo"] = 0
    if row and str(row.get("name") or ""):
        loot[str(row["name"])] = quantity
    # Original mojietask calls Add_修为, whose gain multiplier is the Mingge
    # bonus only. Linggen/technique/sect efficiency affects closed cultivation,
    # not this periodic magic-realm reward.
    exp_gain = max(0, math.floor(
        base_exp_gain * max(0.0, 1 + mingge.signed_bonus(doc, "修炼加成"))))

    doc.exp += exp_gain
    doc.ext["xueqi"] = int(doc.ext.get("xueqi", 0) or 0) + blood_gain
    action["ticks_completed"] = max(0, int(action.get("ticks_completed", MOJIE_RUNS - remaining) or 0)) + 1
    action["runs_left"] = remaining - 1
    finished = remaining <= 1
    action["next_tick_at"] = _next_mojie_tick(float(now))
    if finished:
        doc.state = "空闲"
        doc.state_start = 0.0
        doc.ext.pop("mojie_action", None)
    doc.ext["evil"] = dict(s)
    doc.ext["modao"] = float(s.get("modao", 0) or 0)
    item = str(row.get("name")) if row else "未发现机缘"
    result = (f"【魔界历练·第 {action['ticks_completed']} 轮】{tier}｜{item}｜"
              f"修为 +{_format_game_number(exp_gain)}｜气血 +{_format_game_number(blood_gain)}；"
              + ("十轮历练已结束，已离开魔界。" if finished else f"剩余历练 {remaining - 1}/10。"))
    for name, quantity in loot.items():
        inventory_delta[name] = inventory_delta.get(name, 0) + quantity
    inventory_delta = {name: qty for name, qty in inventory_delta.items() if qty}
    return True, result, loot, inventory_delta, finished


def settle_mojie(doc: Any, s: dict, now: float,
                 rng: random.Random, loot_rows: list[dict],
                 inventory: Mapping[str, int] | None = None
                 ) -> tuple[bool, str, dict[str, int], dict[str, int]]:
    """Compatibility command entry: advance one due tick, never batch rewards."""
    settled, message, loot, delta, _finished = settle_mojie_tick(
        doc, s, now, rng, loot_rows, inventory or {})
    return settled, message, loot, delta


def mojie_run(doc: Any, s: dict, rng: Callable[[], float]) -> tuple[str, int]:
    """一次性结算魔界历练（shortcut 见模块 docstring）。返回 (text, 灵石)。"""
    s["modao"] = float(s.get("modao", 0) or 0) - MOJIE_MODEAO_COST
    doc.exp = max(0, int(doc.exp) - MOJIE_EXP_COST)
    magic_mult = 1.0 + motou.magic_bonus(s)
    exp_gain = int(rng.uniform(800, 1500) * magic_mult)
    stones_gain = int(rng.uniform(500, 1200))
    doc.exp += exp_gain
    doc.stones = int(getattr(doc, "stones", 0) or 0) + stones_gain
    s["modao"] = float(s.get("modao", 0) or 0) + 5
    return "\n".join([
        "【魔界·历练归来】",
        "血月之下厮杀一宿，魔气淬体，收获颇丰！", "",
        f"修为 +{_format_game_number(exp_gain)}｜灵石 +{_format_game_number(stones_gain)}｜魔道值 +5",
        f"当前魔道值：{float(s['modao']):.0f}"]), stones_gain
