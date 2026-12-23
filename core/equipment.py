"""装备系统：五槽位穿戴 + 属性聚合（纯函数，无 IO）。

规则对应原版数据的两种加成语义：
- 数值 ≤ 1：按比例加成（如 atk 0.92 = 基础攻击 +92%）
- 数值 > 1：固定值加成
- bao：暴击率加成（恒为小数，聚合后封顶 1.0）
- 全属性：同时作用于攻击/防御/血量，语义同上
槽位取自原版 normalizeEquipment：武器 / 护具 / 法宝 / 帝兵 / 至宝。
装备名存于玩家文档 ext["equipment"] = {槽位: 物品名}，属性按名称查物品索引现算。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .player import PlayerDoc, realm_entry
from . import battle as battle_mod

SLOTS = ("武器", "护具", "法宝", "帝兵", "至宝")


SET_BONUS = {2: 0.15, 3: 0.35}   # 同套装 2 件 +15%、3 件齐 +35%（三维）


@dataclass
class Stats:
    atk: int
    defense: int
    hp: int
    bao: float
    set_lines: tuple[str, ...] = ()
    speed: int = 100
    crit_damage: float = 1.5
    action_bar: int = 0
    final_flat: int = 0


def _split(value: Any) -> tuple[float, float]:
    """数值加成 → (固定值, 比例)。≤0 视为无加成。"""
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        return 0.0, 0.0
    if v <= 0:
        return 0.0, 0.0
    return (v, 0.0) if v > 1 else (0.0, v)


def slot_of(item: Mapping[str, Any] | None) -> str | None:
    """装备所属槽位；非装备或部位未知返回 None。"""
    if not isinstance(item, Mapping) or item.get("class") != "装备":
        return None
    t = item.get("type")
    return t if t in SLOTS else None


def wear(doc: PlayerDoc, item: Mapping[str, Any]) -> tuple[bool, str, str | None]:
    """穿戴普通装备。先天至宝须由独立执掌指令穿戴。"""
    from . import daotreasure, xtzb
    xtzb.state_of(doc)
    slot = slot_of(item)
    if not slot:
        return False, "该物品不是可穿戴的装备。", None
    if xtzb.is_innate_item(item):
        return False, f"先天至宝不使用普通装备指令，请发送 #执掌先天至宝 {item.get('name') or item.get('先天至宝本体')}。", None
    if daotreasure.is_item(item) and not daotreasure.is_bound_to(item, doc.uid):
        return False, "这件大道至宝尚未认你为主。", None
    name = str(item.get("name", ""))
    cur = doc.ext.setdefault("equipment", {})
    old = cur.get(slot)
    if isinstance(old, Mapping):
        old = str(old.get("name") or "")
    if slot == "至宝" and xtzb.is_innate_item_name(old):
        xtzb.clear_equipped_slot(doc, old)
        cur = doc.ext.setdefault("equipment", {})
    if old == name:
        return False, f"「{name}」已在{slot}位上。", None
    cur[slot] = name
    if daotreasure.is_item(item):
        cards = doc.ext.setdefault(daotreasure.ITEMS_KEY, {})
        cards[name] = dict(item)
    if slot == "至宝" and old != name:
        st = daotreasure._player(doc)
        st["authority"] = ""
        daotreasure._save(doc, st)
    msg = f"已将「{name}」装上{slot}位。"
    if old:
        msg += f"（原{slot}「{old}」已回到纳戒）"
    return True, msg, old


def unequip(doc: PlayerDoc, slot: str) -> tuple[bool, str, str | None]:
    """卸下指定槽位。返回 (ok, msg, 卸下的物品名)。"""
    if slot not in SLOTS:
        return False, f"部位只能是：{' / '.join(SLOTS)}。", None
    from . import daotreasure, xtzb
    xtzb.state_of(doc)
    cur = doc.ext.setdefault("equipment", {})
    equipped = cur.get(slot)
    name = str(equipped.get("name") or "") if isinstance(equipped, Mapping) else str(equipped or "")
    if slot == "至宝" and xtzb.is_innate_item_name(name):
        old = xtzb.clear_equipped_slot(doc, name)
    else:
        old = cur.pop(slot, None)
        if isinstance(old, Mapping):
            old = name
    if not old:
        return False, f"{slot}位本来就没有装备。", None
    if slot == "至宝":
        st = daotreasure._player(doc)
        st["authority"] = ""
        daotreasure._save(doc, st)
    return True, f"【装备·卸下】已卸下{slot}位的「{old}」，回到纳戒。", old


ENHANCE_MAX = 10
ENHANCE_BONUS_PER_LEVEL = 0.10   # 每级强化：该件装备的加成 +10%
ENHANCE_COST_BASE = 2000         # 强化费用 = 基数 × (当前等级 + 1)


def enhance_cost(current: int) -> int:
    return ENHANCE_COST_BASE * (current + 1)


def enhance_rate(current: int) -> float:
    """成功率：每级递减 7%，下限 35%。"""
    return max(0.35, 1.0 - 0.07 * current)


def aggregate(
    doc: PlayerDoc,
    level_table: list[dict],
    item_lookup: Callable[[str], Mapping[str, Any] | None],
    enhance: Mapping[str, int] | None = None,
    imperial: set[str] | None = None,
    physique_table: list[dict] | None = None,
    flower_table: list[dict] | None = None,
    shengxu_state: Mapping[str, Any] | None = None,
    mijing_table: list[dict] | None = None,
    xiangu_table: list[dict] | None = None,
) -> Stats:
    """基础属性：练气/炼体 + 人体秘境/仙古/花粉三路线，再加各路线固定极境与场域。
    + 已装备加成（× 强化乘数；认主帝兵再 ×2）→ 总属性。"""
    from . import extra_cultivation
    from . import xtzb
    xtzb.state_of(doc)
    entry = realm_entry(doc, level_table)
    base_atk = float(entry.get("基础攻击", 0) or 0)
    base_def = float(entry.get("基础防御", 0) or 0)
    base_hp = float(entry.get("基础血量", 0) or 0)
    trib_bonus = doc.ext.get("tribulation_bonus")
    if isinstance(trib_bonus, Mapping):
        base_atk += max(0.0, float(trib_bonus.get("atk", 0) or 0))
        base_def += max(0.0, float(trib_bonus.get("defense", 0) or 0))
        base_hp += max(0.0, float(trib_bonus.get("hp", 0) or 0))
    root = doc.ext.get("linggen")
    root_type = str(root.get("type") or "") if isinstance(root, Mapping) else ""
    # Reconcile route-qualified bloodline progress before using it. Some route
    # transitions update the root snapshot directly; the lazy cleanup here keeps
    # washed/ineligible roots from retaining the Saint-only ultimate bonus.
    from . import bloodline as bloodline_mod
    bloodline = bloodline_mod.state_of(doc)
    if root_type in {"圣体", "小成圣体", "大成圣体", "圣体道胎"}:
        secret_bonus = max(0.0, float(bloodline.get("attribute_bonus", 0) or 0))
        if root_type == "大成圣体":
            secret_bonus += max(0.0, float(
                bloodline.get("ultimate_attribute_bonus", 0) or 0))
        base_atk += secret_bonus
        base_def += secret_bonus
        base_hp += secret_bonus
    bao = float(entry.get("基础暴击", 0) or 0)   # 原版：暴击率 = 练气 + 炼体 + 命格
    if physique_table:
        # 原版：四体系基础 = 练气 + 炼体 + 秘境 + 仙古 + 花粉×倍率；本移植后三轨未开放
        prow = physique_table[max(0, min(int(getattr(doc, "physique_index", 0) or 0), len(physique_table) - 1))]
        base_atk += float(prow.get("基础攻击", 0) or 0)
        base_def += float(prow.get("基础防御", 0) or 0)
        base_hp += float(prow.get("基础血量", 0) or 0)
        bao += float(prow.get("基础暴击", 0) or 0)
    routes = extra_cultivation.levels_of(doc)

    def route_row(table: list[dict] | None, level_id: int) -> Mapping[str, Any]:
        if not table:
            return {}
        return next((row for row in table
                     if isinstance(row, Mapping)
                     and int(row.get("level_id", 0) or 0) == int(level_id)), {})

    # Original xianguXianqi.scaleXianguBaseStats: preserve the seventh-realm floor;
    # only the fixed delta above it receives the earned flame-quality multiplier.
    xiangu_row = route_row(xiangu_table, routes["xiangu"])
    if xiangu_table and routes["xiangu"] >= 8:
        row7 = route_row(xiangu_table, 7)
        flame = doc.ext.get("xiangu")
        flame = flame.get("shenhuo") if isinstance(flame, Mapping) else None
        if isinstance(flame, Mapping) and flame.get("已点燃"):
            quality = str(flame.get("神火品质") or "上品")
            flame_mult = float({"下品": .3, "中品": .5, "上品": 1.0,
                                "极品": 1.5, "唯一": 2.0}.get(quality, 1.0))
        else:
            flame_mult = 1.0
        flaw = .88 if routes["xiangu"] >= 15 and bool(doc.ext.get("xiangu_zhizun_external_dao_flaw")) else 1.0
        scaled: dict[str, float] = {}
        for source, target in (("基础攻击", "atk"), ("基础防御", "defense"), ("基础血量", "hp")):
            floor = float(row7.get(source, 0) or 0)
            current = float(xiangu_row.get(source, 0) or 0)
            scaled[target] = math.trunc((floor + max(0.0, current - floor) * flame_mult) * flaw)
        base_atk += scaled["atk"]
        base_def += scaled["defense"]
        base_hp += scaled["hp"]
    else:
        base_atk += float(xiangu_row.get("基础攻击", 0) or 0)
        base_def += float(xiangu_row.get("基础防御", 0) or 0)
        base_hp += float(xiangu_row.get("基础血量", 0) or 0)

    # Original Xiangu fixed extremes are configuration-driven and idempotent.
    xiangu_state = doc.ext.get("xiangu")
    shenhuo = xiangu_state.get("shenhuo") if isinstance(xiangu_state, Mapping) else None
    legacy = doc.ext.get("legacy_source")
    legacy = legacy if isinstance(legacy, Mapping) else {}
    completed = set()
    xiangu_extremes = xiangu_state.get("extremes") if isinstance(xiangu_state, Mapping) else None
    for source in (legacy.get("极境"), xiangu_extremes):
        if isinstance(source, (list, tuple, set)):
            for value in source:
                try:
                    stage = int(value)
                except (TypeError, ValueError, OverflowError):
                    continue
                if 2 <= stage <= 8:
                    completed.add(stage)
    if isinstance(shenhuo, Mapping) and shenhuo.get("极境达成"):
        completed.add(8)
    for level_id in completed:
        extreme_row = route_row(xiangu_table, level_id)
        bonus = extreme_row.get("极境加成") if isinstance(extreme_row, Mapping) else None
        if level_id == 8 and isinstance(extreme_row, Mapping):
            name = str(shenhuo.get("极境名称") or "") if isinstance(shenhuo, Mapping) else ""
            configured = extreme_row.get("极境")
            if name and isinstance(configured, Mapping):
                bonus = configured.get(name)
        if not isinstance(bonus, Mapping):
            continue
        academy = xiangu_state.get("academy") if isinstance(xiangu_state, Mapping) else None
        academy_mult = 1.2 if isinstance(academy, Mapping) and academy.get("分院") == "圣院" else 1.0
        base_atk += float(bonus.get("攻击加成", 0) or 0) * academy_mult
        base_def += float(bonus.get("防御加成", 0) or 0) * academy_mult
        base_hp += float(bonus.get("血量加成", 0) or 0) * academy_mult

    # 原版秘境基础三维直接计入总基础属性。
    mijing_row = route_row(mijing_table, routes["mijing"])
    base_atk += float(mijing_row.get("基础攻击", 0) or 0)
    base_def += float(mijing_row.get("基础防御", 0) or 0)
    base_hp += float(mijing_row.get("基础血量", 0) or 0)

    if flower_table:
        from . import flower as flower_mod, shengxu as shengxu_mod, zhengdao
        flower_state = flower_mod.state_of(doc) or {
            "level": routes["huafen"], "extremes": [], "pollution": 0,
        }
        level = max(1, min(len(flower_table), int(flower_state.get("level", 1) or 1)))
        flower_row = flower_table[level - 1]
        flower_multiplier = (0.9 if int(flower_state.get("pollution", 0) or 0)
                             >= flower_mod.POLLUTED_THRESHOLD else 1.0)
        flower_multiplier *= zhengdao.effects(doc).get("attr_multiplier", 1.0)
        branch = str(legacy.get("花粉路分支") or legacy.get("花粉路前身分支") or "")
        if level >= 18:
            branch = "宇究"
        elif level == 17 and branch not in ("大宇", "究极"):
            branch = "究极" if "究极根基" in (flower_state.get("extremes") or []) else "大宇"
        branch_profile = {
            "大宇": (.08, 0.0, .03), "究极": (.03, .08, .06),
            "宇究": (.06, .06, .06),
        }.get(branch, (0.0, 0.0, 0.0))
        extreme_rate = min(.3, len(flower_state.get("extremes") or []) * .03)
        field_stage = (shengxu_state or {}).get("field_stage")
        if field_stage is None:
            field_stage = shengxu_mod.state_of(doc).get("field_stage", 0)
        field_rate = max(0, min(9, int(field_stage or 0))) * .03
        base_atk += float(flower_row.get("基础攻击", 0) or 0) * flower_multiplier
        base_def += float(flower_row.get("基础防御", 0) or 0) * flower_multiplier
        base_hp += float(flower_row.get("基础血量", 0) or 0) * flower_multiplier
        base_atk += math.trunc(float(flower_row.get("基础攻击", 0) or 0) * (extreme_rate + branch_profile[0]) * flower_multiplier)
        base_def += math.trunc(float(flower_row.get("基础防御", 0) or 0) * (extreme_rate + branch_profile[1]) * flower_multiplier)
        base_hp += math.trunc(float(flower_row.get("基础血量", 0) or 0) * (extreme_rate + branch_profile[2]) * flower_multiplier)
        base_atk += math.trunc(float(flower_row.get("基础攻击", 0) or 0) * field_rate * flower_multiplier)
        base_def += math.trunc(float(flower_row.get("基础防御", 0) or 0) * field_rate * flower_multiplier)
        base_hp += math.trunc(float(flower_row.get("基础血量", 0) or 0) * field_rate * flower_multiplier)
    try:
        from .linggen import ORIGIN_SCALE
        stored_origin = doc.ext.get("mingge_origin")
        if stored_origin is None:
            from .mingge import signed_bonus
            stored_origin = max(0.0, signed_bonus(doc, "生命本源额外"))
        base_hp += max(0.0, float(stored_origin or 0)) * ORIGIN_SCALE
    except (TypeError, ValueError):
        pass

    enhance = enhance or {}
    tainted_slots = set((doc.ext.get("tainted") or {}).keys()) if isinstance(doc.ext.get("tainted"), dict) else set()
    flat = {"atk": 0.0, "def": 0.0, "hp": 0.0}
    ratio = {"atk": 0.0, "def": 0.0, "hp": 0.0}
    shenhuo_bonus = shenhuo.get("属性加成") if isinstance(shenhuo, Mapping) else None
    if isinstance(shenhuo_bonus, Mapping):
        for source, target in (("攻击加成", "atk"), ("防御加成", "def"),
                               ("血气加成", "hp"), ("生命加成", "hp")):
            try:
                value = float(shenhuo_bonus.get(source, 0) or 0)
                ratio[target] += value / 100 if abs(value) > 1 else value
            except (TypeError, ValueError, OverflowError):
                continue
        try:
            value = float(shenhuo_bonus.get("全属性加成", 0) or 0)
            value = value / 100 if abs(value) > 1 else value
            for target in ratio:
                ratio[target] += value
        except (TypeError, ValueError, OverflowError):
            pass
    for slot, name in (doc.ext.get("equipment") or {}).items():
        snapshot = name if isinstance(name, Mapping) else None
        name = str(snapshot.get("name") or "") if snapshot is not None else str(name or "")
        if xtzb.is_innate_item_name(name):
            try:
                innate_card = snapshot or item_lookup(name) or xtzb.CATALOG.get(name) or {}
                bao += float(innate_card.get("bao", xtzb.BAO_FLAT) or 0)
            except (TypeError, ValueError, OverflowError):
                pass
            continue
        if slot == "至宝" and snapshot is None:
            try:
                from . import daotreasure as _dao
                snapshot = _dao.item_card(doc, name) or xtzb.eternal_item_card(doc, name)
            except Exception:
                snapshot = None
        item = snapshot or item_lookup(name)
        if not item:
            continue
        # 天骄污损（W7-3）：比例属性 -20%，击杀来源天骄或 #修复污损 复原
        taint_mult = 0.8 if str(slot) in tainted_slots else 1.0
        mult = 1.0 + ENHANCE_BONUS_PER_LEVEL * min(
            max(int(enhance.get(slot, 0) or 0), 0), ENHANCE_MAX
        )
        if item.get("type") == "帝兵" and imperial and name in imperial:
            mult *= 2.0  # 认主帝兵：属性加成翻倍
        if name == "大罗剑胎":
            lg = doc.ext.get("linggen") or {}
            is_supreme = (isinstance(lg, Mapping)
                          and ("至尊" in str(lg.get("name") or "")
                               or "至尊" in str(lg.get("type") or "")))
            key, fallback = (("至尊体全属性倍率", 15.0) if is_supreme
                             else ("其他灵根全属性倍率", 7.5))
            try:
                mult *= max(0.0, float(item.get(key, fallback) or fallback))
            except (TypeError, ValueError):
                pass
        for key, acc in (("atk", "atk"), ("def", "def"), ("HP", "hp")):
            f, r = _split(item.get(key))
            flat[acc] += f * mult
            ratio[acc] += r * mult * taint_mult
        f, r = _split(item.get("全属性"))
        for acc in flat:
            flat[acc] += f * mult
            ratio[acc] += r * mult * taint_mult
        # 万象归一（endlessShop.js:20-55）：归一属性按百分比池乘基础三维，
        # 目标件自身的固定数值仍走 flat 池，两者互不覆盖。
        merged = item.get("归一属性")
        merged = merged.get("百分比") if isinstance(merged, Mapping) else None
        if isinstance(merged, Mapping):
            for key, acc in (("atk", "atk"), ("def", "def"), ("HP", "hp")):
                f, r = _split(merged.get(key))
                flat[acc] += f * mult
                ratio[acc] += r * mult * taint_mult
        try:
            bao += float(item.get("bao") or 0)
        except (TypeError, ValueError):
            pass
        # 宝石镶嵌：ext["gems"]={槽位:[宝石名]}，宝石四维加成直加
        for gem_name in ((doc.ext.get("gems") or {}).get(slot) or []):
            gem = item_lookup(gem_name)
            if not gem or gem.get("class") != "宝石":
                continue
            flat["atk"] += max(0, float(gem.get("攻击加成") or 0))
            flat["def"] += max(0, float(gem.get("防御加成") or 0))
            flat["hp"] += max(0, float(gem.get("生命加成") or 0))
            try:
                bao += max(0.0, float(gem.get("暴击加成") or 0))
            except (TypeError, ValueError):
                pass

    # 套装特效：统计已穿装备的套装名，2 件/3 件档位给三维乘区
    set_count: dict[str, int] = {}
    for name in (doc.ext.get("equipment") or {}).values():
        name = str(name.get("name") or "") if isinstance(name, Mapping) else str(name or "")
        if name == "永恒仙图":
            continue
        e = item_lookup(name)
        if e and e.get("class") == "装备" and e.get("套装"):
            set_count[str(e["套装"])] = set_count.get(str(e["套装"]), 0) + 1
    set_mult = 1.0
    set_lines = []
    for sname, cnt in set_count.items():
        if sname in ("霜月剑尊套", "岁云剑尊套"):
            continue   # W8-B4：岁云专属套走独立倍率（×10 / ×20），不吃通用 2/3 件档
        bonus = SET_BONUS.get(min(cnt, max(SET_BONUS)))
        if bonus:
            set_mult += bonus
            set_lines.append(f"{sname}×{cnt}（+{bonus:.0%} 三维）")

    # W8-B4 岁云：专属套装层倍率 + 云月之莲固定加成（后者不被套装倍率放大）
    sy_lotus = 0.0
    try:
        from . import suiyun as _sy
        sy_bonus, sy_lines = _sy.set_bonus(doc)
        set_mult += sy_bonus
        set_lines.extend(sy_lines)
        sy_lotus = float(_sy.lotus_flat(doc))
    except Exception:
        pass

    # 血气打熬：ext["xueqi"] 为丹药累计的永久血上限加成（吃套装/仙宠乘区之前直加）
    try:
        xueqi_flat = max(0.0, float(doc.ext.get("xueqi", 0) or 0))
    except (TypeError, ValueError):
        xueqi_flat = 0.0
    flat["hp"] += xueqi_flat

    # 灵根四维（W7-4 觉醒）：攻击/防御/生命按比例、生命本源折算扁平气血
    lg_atk = lg_def = lg_hp = lg_flat = 0.0
    try:
        from . import linggen as _lg
        lg_atk, lg_def, lg_hp, lg_flat = _lg.stats_of(doc.ext.get("linggen"))
    except Exception:
        pass

    # 大道至宝（W7-5a）：永久全属性/暴击加成
    dt_all, dt_bao = 0.0, 0.0
    try:
        from . import other_shore_forge as _osf
        dt_all, dt_bao = _osf.treasure_bonus(_osf.ensure(doc))
    except Exception:
        pass

    # 诸天遗珍（W8-A1）：暴击率/暴击伤害折算进 bao；其余乘区由 build_fighter 注入
    try:
        from . import relic as _relic
        dt_bao += _relic.bao_of(doc)
    except Exception:
        pass

    # 诸天化身：装载化身时的三维比例加成（ext["zhutian"]["current"] 对应化身的 root）
    av_atk = av_def = av_hp = 0.0
    zt = doc.ext.get("zhutian")
    if isinstance(zt, dict) and zt.get("current"):
        av = (zt.get("avatars") or {}).get(str(zt["current"])) or {}
        root = av.get("root") or {}
        try:
            av_atk = max(0.0, float(root.get("atk", 0) or 0))
            av_def = max(0.0, float(root.get("def", 0) or 0))
            av_hp = max(0.0, float(root.get("hp", 0) or 0))
        except (TypeError, ValueError):
            pass

    flat["hp"] += lg_flat

    # W8-C1 本命法宝：三器 flat 三维 + 暴击（原版数值 ÷1000 折算，含共鸣临时三维）
    try:
        from . import bengming as _bm
        bm_atk, bm_def, bm_hp, bm_bao = _bm.bonus(doc)
        flat["atk"] += bm_atk
        flat["def"] += bm_def
        flat["hp"] += bm_hp
        dt_bao += bm_bao
    except Exception:
        pass

    # W8-C2 ordinary innate bodies keep their established conversion; the DAO map is final-flat below.
    try:
        from . import xtzb as _xt
        xt_atk, xt_def, xt_hp, xt_bao = _xt.bonus(doc)
        if _xt.current(doc) != "永恒仙图":
            flat["atk"] += xt_atk
            flat["def"] += xt_def
            flat["hp"] += xt_hp
    except Exception:
        pass

    # Original DAO bodies add +300 alongside other set bonuses, then fixed stats at the end.
    c3_flat = 0.0
    equipped = doc.ext.get("equipment")
    equipped = equipped if isinstance(equipped, Mapping) else {}
    eternal_slot = equipped.get("至宝")
    eternal_name = (str(eternal_slot.get("name") or "")
                    if isinstance(eternal_slot, Mapping) else str(eternal_slot or ""))
    eternal_name = eternal_name or ""
    try:
        from . import daotreasure as _dt
        c3_flat, c3_ratio, c3_bao = _dt.bonus(doc, item_lookup)
        if eternal_name != "永恒仙图":
            set_mult += c3_ratio
        dt_bao += c3_bao
    except Exception:
        pass
    if eternal_name == "永恒仙图":
        try:
            from . import xtzb as _xt
            eternal = _xt.eternal_item_card(doc, eternal_name)
            if eternal:
                c3_flat = max(c3_flat, float(eternal["固定全属性"]))
                set_mult += float(eternal["全属性倍率加成"])
        except Exception:
            pass

    # W8-B6 道伤：三维 -5%/层（下限 0.7），作用于主体乘区、不削岁云云月之莲固定加成
    dz_mult = 1.0
    try:
        from . import zhengdao as _dz
        dz_mult = _dz.effects(doc)["attr_multiplier"]
    except Exception:
        pass
    try:
        from . import pet as _pet
        pet_crit_damage = _pet.ability_bonus(doc.ext.get("pet"), "暴伤")
    except (TypeError, ValueError):
        pet_crit_damage = 0.0
    final_flat = int(c3_flat)
    # 原版阶段1：暴击率 = 练气 + 炼体 + 命格效果.暴击加成（战斗侧统一生效）
    try:
        from . import mingge as _mg
        bao += _mg.bonus(doc, "暴击加成")
    except Exception:
        pass
    return Stats(
        atk=int((base_atk * (1 + ratio["atk"] + av_atk + lg_atk + dt_all) + flat["atk"]) * set_mult * dz_mult) + int(sy_lotus) + final_flat,
        defense=int((base_def * (1 + ratio["def"] + av_def + lg_def + dt_all) + flat["def"]) * set_mult * dz_mult) + int(sy_lotus) + final_flat,
        hp=int((base_hp * (1 + ratio["hp"] + av_hp + lg_hp + dt_all) + flat["hp"]) * set_mult * dz_mult) + int(sy_lotus) + final_flat,
        # Preserve the source player field (each equipped treasure adds its raw bao);
        # combat roll clamps probability at the attack boundary.
        bao=bao + dt_bao,
        set_lines=tuple(set_lines),
        speed=battle_mod.speed_of(doc),
        crit_damage=min(min(bao + dt_bao, 1.0) + 1.5, 2.5) + pet_crit_damage,
        action_bar=battle_mod.initial_action_bar(doc),
        final_flat=final_flat,
    )
