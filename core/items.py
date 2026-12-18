"""物品/坊市/使用逻辑（纯函数；物品索引由 main 从内容表构建后传入）。"""

from __future__ import annotations

import copy
import math
import time
from collections.abc import Mapping
from typing import Any

# W7-1：原版「道心果按品阶加道心、上限 500、按需服用不浪费」；数据表已有 6 种道心果。
DAOXIN_CAP = 500
RARITY_LABELS = {1: "凡", 2: "凡", 3: "玄", 4: "玄", 5: "灵",
                 6: "灵", 7: "仙", 8: "圣", 9: "圣", 10: "帝"}
_HIGH_REALM_CONSUMABLE_TYPES = frozenset(("修为", "血气", "神药"))
_HIGH_REALM_CONSUMABLE_MESSAGE = "「自荒古岁月至今...」\n「本座早已不需要这等外物了」"

def consumable_use_restriction(doc, item: dict[str, Any]) -> str | None:
    """Return the original high-realm refusal for restricted pill types, else None.

    Only cultivation, blood-qi, and divine medicines are restricted. Evaluate
    extra-track state on a copy because its migration helper initializes state.
    """
    if (item.get("class") != "丹药"
            or str(item.get("type") or "") not in _HIGH_REALM_CONSUMABLE_TYPES):
        return None

    try:
        from . import extra_cultivation

        snapshot = copy.deepcopy(doc)
        levels = extra_cultivation.legacy_fields(snapshot)
        flower_authority = extra_cultivation.authority_level(snapshot, "huafen") + 1
        restricted = (int(levels.get("mijinglevel_id") or 0) > 19
                      or int(levels.get("xiangulevel_id") or 0) > 19
                      or flower_authority > 19)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
    return _HIGH_REALM_CONSUMABLE_MESSAGE if restricted else None


def rarity_of(item: dict[str, Any]) -> int:
    """稀有度 1-10，钳制后返回（数据表已有字段，此前零消费）。"""
    try:
        return min(10, max(1, int(float(item.get("稀有度") or 1))))
    except (TypeError, ValueError):
        return 1


def daoxin_qty(doc, item: dict[str, Any], qty: int) -> tuple[int, str]:
    """按上限避免浪费道心果与心神恢复丹；返回 (实际服用颗数, 提示)。

    道心或心神近满时只取需要的几颗，剩余留在纳戒；已满则返回 0。
    """
    try:
        per = int(float(item.get("道心") or 0))
    except (TypeError, ValueError):
        per = 0
    if per <= 0 or str(item.get("type") or "") != "道心":
        if str(item.get("type") or "") == "心神恢复":
            try:
                heart = max(0, int(float(item.get("heart") or 0)))
            except (TypeError, ValueError, OverflowError):
                heart = 0
            if heart > 0:
                from . import yuanshen
                snapshot = doc.model_copy(deep=True)
                current, cap = yuanshen.heart_of(snapshot)
                if current >= cap:
                    return 0, f"心神已满（{current}/{cap}），不必服用「{item.get('name', '心神丹')}」。"
                actual = min(max(1, int(qty)), max(1, math.ceil((cap - current) / heart)))
                note = (f"心神将满，只取 {actual} 颗（余 {int(qty) - actual} 颗留在纳戒）。"
                        if actual < int(qty) else "")
                return actual, note
        return max(1, int(qty)), ""
    cur = int(doc.ext.get("daoxin", 0) or 0)
    if cur >= DAOXIN_CAP:
        return 0, f"道心已圆满（{cur}/{DAOXIN_CAP}），不必再服「{item.get('name', '道心果')}」。"
    need = min(max(1, int(qty)), max(1, math.ceil((DAOXIN_CAP - cur) / per)))
    note = (f"道心将满，只取 {need} 颗（余 {int(qty) - need} 颗留在纳戒）。"
            if need < int(qty) else "")
    return need, note


def bound_imperial_of(doc) -> set[str]:
    ext = getattr(doc, "ext", {}) or {}
    values = ext.get("imperial", ())
    return {str(value) for value in values} if isinstance(values, (list, tuple, set)) else set()


def locked_of(doc) -> set[str]:
    v = doc.ext.get("locked_items")
    return {str(x) for x in v} if isinstance(v, (list, tuple, set)) else set()


def set_lock(doc, name: str, on: bool) -> tuple[bool, str]:
    """#锁定 / #解锁：纳戒物品防误卖（锁定不阻止正常使用）。"""
    name = (name or "").strip()
    if not name:
        return False, "格式：#锁定 物品名 / #解锁 物品名"
    cur = locked_of(doc)
    if on:
        if name in cur:
            return False, f"「{name}」已在锁定名单。"
        cur.add(name)
        verb = "锁定"
    else:
        if name not in cur:
            return False, f"「{name}」不在锁定名单。"
        cur.discard(name)
        verb = "解锁"
    doc.ext["locked_items"] = sorted(cur)
    return True, (f"【纳戒·{verb}】已{verb}「{name}」——{'出售时会被拦下，正常使用不受影响' if on else '可正常出售'}。"
                  f"当前锁定 {len(cur)} 件。")


# New flower-path tables intentionally use the port's scaled economy. Their legacy
# duplicates keep upstream sale values, so resolve salvage by item identity rather
# than selecting the largest duplicate price from the source tables.
SELL_PRICE_OVERRIDES = {
    "普通进化花粉": 50_000,
    "灵性进化花粉": 200_000,
    "神性进化花粉": 800_000,
    "无暇进化花粉": 3_000_000,
    "进化异果": 60_000,
    "本源异果": 240_000,
    "祖种异果": 900_000,
    "净化花露": 120_000,
    "本源圣药": 500_000,
    "梦蝶仙酿": 440_000_000,
}
MAX_SQLITE_STONES = 2**63 - 1


def sell_price_of(item: dict[str, Any] | None) -> int:
    if not isinstance(item, dict):
        return 0
    name = str(item.get("name") or "")
    raw = SELL_PRICE_OVERRIDES.get(name, item.get("出售价", 0))
    try:
        price = int(float(raw or 0))
    except (TypeError, ValueError, OverflowError):
        return 0
    return price if 0 <= price <= MAX_SQLITE_STONES else 0


def item_buy_price(item: dict[str, Any], markup: float) -> int:
    return max(0, math.ceil(float(item.get("出售价", 0)) * markup))


def shop_page(
    stock: list[dict[str, Any]],
    page: int,
    per_page: int,
    markup: float,
) -> tuple[list[dict], int, int]:
    """坊市分页：返回 (当前页条目, 总页数, 修正后页码)。"""
    pages = max(1, math.ceil(len(stock) / per_page))
    page = min(max(1, page), pages)
    start = (page - 1) * per_page
    return stock[start : start + per_page], pages, page


def buy(
    doc, item: dict[str, Any], qty: int, markup: float
) -> tuple[bool, str, Any, dict[str, int]]:
    """购买。返回 (ok, msg, doc, 背包增量)。扣款由调用方在事务内完成。"""
    if qty < 1:
        return False, "至少购买 1 件。", doc, {}
    unit = item_buy_price(item, markup)
    if unit <= 0:
        return False, f"「{item.get('name', '该物品')}」为非卖品。", doc, {}
    total = unit * qty
    if doc.stones < total:
        return False, (
            f"灵石不足：{item['name']} 单价 {unit}（坊市价），×{qty} 共需 {total}，"
            f"当前 {doc.stones}。"
        ), doc, {}
    d = doc.model_copy(deep=True)
    d.stones -= total
    return True, (
        f"购得「{item['name']}」×{qty}，花费 {total} 灵石，剩余 {d.stones}。"
    ), d, {item["name"]: qty}


def sell(doc, item: dict[str, Any], qty: int) -> tuple[bool, str, Any]:
    """出售给系统：按统一回收价结算。"""
    from .custom_items import is_private_item

    name = str(item.get("name") or "")
    if item.get("不可出售") or item.get("不可交易") or item.get("unique"):
        return False, f"「{name}」标记为不可出售。", doc
    if name in bound_imperial_of(doc):
        return False, f"「{name}」已认主绑定，不可出售或转让。", doc
    if is_private_item(item):
        return False, f"「{item.get('name') or '该装备'}」为绑定私有装备，不可出售。", doc
    if qty < 1:
        return False, "至少出售 1 件。", doc
    try:
        from .mingge import multiplier
        price_mult = multiplier(doc, "出售价格倍率")
    except (TypeError, ValueError):
        price_mult = 1.0
    price = sell_price_of(item)
    current_stones = int(getattr(doc, "stones", 0) or 0)
    if price <= 0:
        return False, f"「{item['name']}」无人收购（回收价为 0）。", doc
    gross = price * qty * price_mult
    if (not math.isfinite(gross)
            or gross > MAX_SQLITE_STONES - max(0, current_stones)):
        return False, "本次出售金额超过存档可安全记录上限，请联系服主核对物品价格。", doc
    total = int(gross)
    if total <= 0:
        return False, f"「{item['name']}」无人收购（回收价不足 1 灵石）。", doc
    d = doc.model_copy(deep=True)
    d.stones += total
    return True, f"【纳戒·出售】出售「{item['name']}」×{qty}，获得 {total} 灵石，当前 {d.stones}。", d


def _store_aptitude(doc, name: str) -> None:
    """Persist the canonical aptitude and keep legacy-backed snapshots in sync."""
    from . import activity as _activity

    description = _activity.APTITUDE_DESCRIPTIONS.get(name, "")
    doc.ext["aptitude"] = name
    doc.ext["aptitude_description"] = description

    legacy = doc.ext.get("legacy_source")
    if isinstance(legacy, dict):
        legacy["天资等级"] = name
        legacy["天资评价"] = description

    root = doc.ext.get("linggen")
    if isinstance(root, dict) and "资质" in root:
        root["资质"] = name

    daotreasure = doc.ext.get("daotreasure")
    daotreasure = daotreasure if isinstance(daotreasure, dict) else {}
    doc.ext["daotreasure"] = {**daotreasure, "aptitude": name, "summon_aptitude": name}

    try:
        root_eff = float(root.get("eff", 0) or 0) if isinstance(root, dict) else 0.0
    except (TypeError, ValueError):
        root_eff = 0.0
    if root_eff < 300:
        doc.ext["aptitude_wudao_bonus"] = _activity.APTITUDE_WUDAO_BONUS.get(name, 0.0)


def _use_aptitude_pill(doc, qty: int, rng: Any) -> tuple[bool, str, Any, int]:
    """天命轮回丹按原版规则提升天资等级，不触碰灵根快照。"""
    from . import activity as _activity

    current = _activity.aptitude_of(doc)
    if current == "岁云":
        current = "无演无尽"
    elif current == "生而愚痴":
        current = "生而痴傻"

    sequence = _activity.APTITUDE_SEQUENCE
    if current == "无化如是":
        return False, "「无化如是」受天道禁锢，天命轮回丹无法改变此天资；本次未消耗。", doc, 0

    if current == "生而痴傻":
        if int(qty) < 1:
            return False, "此天资尝试洗炼需 1 颗天命轮回丹。", doc, 0
        d = doc.model_copy(deep=True)
        if rng is not None and rng.random() < 0.01:
            target = "天弃之人"
            _store_aptitude(d, target)
            return True, f"奇迹突破：天资「{current}」→「{target}」；消耗 1 颗天命轮回丹。", d, 1
        return True, "天资「生而痴傻」受到先天禁锢，未能改变；消耗 1 颗天命轮回丹。", d, 1

    try:
        rank = sequence.index(current)
    except ValueError:
        rank = sequence.index("平庸之资")
        current = "平庸之资"
    if rank >= sequence.index("万古无双"):
        return False, f"天资「{current}」已达当前可洗炼上限；本次未消耗。", doc, 0

    # 原版按当前等级计算药量；天弃之人以下为 1 颗，之后每阶增加 20 颗。
    required = 1 if rank < 2 else 20 * (rank - 1)
    if int(qty) < required:
        return False, (f"天资「{current}」提升至下一阶需 {required} 颗天命轮回丹；"
                       f"请发送 #使用 天命轮回丹*{required}。本次未消耗。"), doc, 0

    target = sequence[rank + 1]
    d = doc.model_copy(deep=True)
    _store_aptitude(d, target)
    return True, f"天资提升：「{current}」→「{target}」；消耗 {required} 颗天命轮回丹。", d, required


def use_item(
    doc,
    item: dict[str, Any],
    qty: int,
    max_hp: int = 0,
    linggen_table: list[dict[str, Any]] | None = None,
    rng: Any = None,
    now: float | None = None,
) -> tuple[bool, str, Any, bool | int]:
    """使用物品。返回 (ok, msg, doc, 消耗数量；False 表示不消耗)。

    多字段叠加结算（原版丹药可能同时带多种字段）：
    - exp    修为增进（累计制，直接入账）
    - xueqi  血气打熬：气血上限永久 +值（累计存 ext["xueqi"]，聚合时并入血量）
    - HP/HPp 气血回复（固定值 / 上限比例），需调用方传聚合后 max_hp
    - type=洗髓 / linggen  灵根洗髓：按数量逐瓶抽取（洗根水、神心丹）
    - type=天资洗炼  提升天资等级（天命轮回丹），不改变灵根
    - type=补天        重塑为天五灵根，每次固定消耗 1 颗并保留已投入的灵根觉醒阶数
    - type=闭关/凝仙/炼神/仙缘/神赐/魔道值/入魔  品质丹 buff（ext["buffs"]，次数消耗制）
    - type=器灵/锻造上限  炼器天赋提升 / 下次开炉扩容（需已评测炼器师）
    - potential/heart/wudao/xingyun/道心  直投累计字段
    - shouyuan / type=寿命  增寿丹药（W7-0：同日耐药递减，见 lifespan.grant_pill）
    """
    if qty < 1:
        return False, "至少使用 1 件。", doc, False
    name = item.get("name", "?")

    if item.get("class") == "装备":
        return False, f"「{name}」是装备，请使用「#装备 {name}」穿戴。", doc, False

    t = str(item.get("type") or "")
    if t == "天药" and int(item.get("yuanshen") or 0) > 0:
        return False, f"「{name}」需通过「#服食天药 {name}」炼化元神，不使用「#使用」。", doc, False
    if name in {"神火丹", "九转神丹"}:
        return False, f"「{name}」需通过「#服用{name}点燃神火」使用。", doc, False
    if t == "性别":
        return False, (f"「{name}」不通过「#使用」服用。性别设置请使用「#设置性别 男」或「#设置性别 女」；"
                       "每个存档仅可设置一次。"), doc, False
    if t == "突破":
        return False, "「破境丹」会在境界突破时自动生效，成功率 +10 个百分点；请直接发送「#突破」，每次实际突破尝试消耗 1 颗。", doc, False
    if t == "出金率":
        return False, f"「{name}」会在秘境探索时由时代出金系统自动消耗，请发送「#秘境寻宝」，不要使用「#使用」。", doc, False

    restriction = consumable_use_restriction(doc, item)
    if restriction:
        return False, restriction, doc, False

    # deep=True：ext 是嵌套 dict，浅拷贝会与原 doc 共享同一 dict，
    # 写 ext["xueqi"]/["hp"] 会污染调用方档案（纯函数性）。
    d = doc.model_copy(deep=True)
    parts: list[str] = []
    consume_qty = int(qty)

    if t == "补天":
        if not linggen_table:
            return False, "当前缺少灵根数据，无法使用补天丹；本次未消耗。", doc, False
        from . import linggen as _lg

        target_row = next((row for row in linggen_table
                           if isinstance(row, Mapping)
                           and str(row.get("name") or "") == "天五灵根"), None)
        if target_row is None:
            return False, "灵根数据中缺少「天五灵根」，无法使用补天丹；本次未消耗。", doc, False
        target = _lg.snapshot(target_row)
        old_root = d.ext.get("linggen")
        if isinstance(old_root, Mapping):
            target["awaken"] = _lg.awaken_level(old_root)
        d.ext["linggen"] = target
        parts.append("灵根重塑为「天五灵根」，获得证道成帝资格")
        consume_qty = 1

    if t == "探灵" and name == "定灵珠":
        if qty != 1:
            return False, "定灵珠每次使用 1 颗；请发送「#使用 定灵珠 1」。", doc, False
        from . import mentorship as _mentorship
        ok, message = _mentorship.reveal_linggen(d)
        if not ok:
            return False, message, doc, False
        return True, message, d, 1

    # 1) 修为
    if item.get("exp"):
        gained = int(item["exp"]) * qty
        d.exp += gained
        parts.append(f"修为增进 {gained} 点（当前 {d.exp}）")

    # 2) 血气：永久血上限
    try:
        xueqi = float(item.get("xueqi") or 0)
    except (TypeError, ValueError):
        xueqi = 0.0
    if xueqi > 0:
        add = int(xueqi) * qty
        d.ext["xueqi"] = int(d.ext.get("xueqi", 0)) + add
        parts.append(f"血气打熬，气血上限永久 +{add}")

    # 3) 气血回复（固定值 / 上限比例）
    try:
        hp_field = float(item.get("HP") or 0)
    except (TypeError, ValueError):
        hp_field = 0.0
    try:
        hpp_field = float(item.get("HPp") or 0)
    except (TypeError, ValueError):
        hpp_field = 0.0
    healed: int | None = None
    if hp_field > 1 or 0 < hpp_field <= 1:
        if not max_hp or max_hp <= 0:
            return False, "当前无法评估气血回复量。", doc, False
        cur = float(d.ext.get("hp", max_hp))
        if cur >= max_hp:
            healed = 0  # 满血不回，但不阻断其它效果
        else:
            want = 0
            if hp_field > 1:
                want = int(hp_field) * qty
            if 0 < hpp_field <= 1:
                want = max(want, int(max_hp * hpp_field) * qty)
            healed = int(min(want, max_hp - cur))
            d.ext["hp"] = cur + healed
            parts.append(f"气血回复 {healed} 点（当前 {int(d.ext['hp'])} / {max_hp}）")

    # 4) 天资与灵根分开处理：天命轮回丹提升天资等级，洗根水才重抽灵根。
    if t == "天资洗炼":
        ok, aptitude_msg, d, consume_qty = _use_aptitude_pill(d, qty, rng)
        if not ok:
            return False, aptitude_msg, doc, False
        parts.append(aptitude_msg)

    try:
        ling = float(item.get("linggen") or 0)
    except (TypeError, ValueError):
        ling = 0.0
    if t == "洗髓" or ling > 0:
        if not linggen_table or rng is None:
            return False, "当前无法进行灵根洗髓（缺少灵根数据或随机源）；本次未消耗物品。", doc, False
        if name == "一大袋洗根水":
            return False, "「一大袋洗根水」应先拆袋兑换为洗根水；本次未消耗物品。", doc, False
        from . import linggen as _lg

        old, new, d = _lg.refine(d, linggen_table, rng, quantity=qty)
        if not new:
            return False, "当前灵根数据为空，无法洗髓；本次未消耗物品。", doc, False
        parts.append(f"灵根洗髓 {qty} 次：{_lg.describe(old) if old else '原无灵根'} → {_lg.describe(new)}")

    # 5) 品质丹 buff（原版 dy 存档体系，次数消耗制）
    buffs = dict(d.ext.get("buffs") or {})
    if t == "闭关" and float(item.get("biguan") or 0) > 0:
        buffs["biguan"] = {"times": int(qty), "bonus": float(item["biguan"])}
        parts.append(f"辟谷药力：接下来 {qty} 次闭关效率 +{float(item['biguan']) * 100:.0f}%")
    elif t == "凝仙" and float(item.get("机缘") or 0) > 0:
        extend = int(item["机缘"]) * qty
        hit = 0
        for k in ("biguan", "lianti", "ped", "shenci"):
            b = buffs.get(k)
            if isinstance(b, dict) and float(b.get("times", 0) or 0) > 0:
                b["times"] = int(float(b["times"])) + extend
                buffs[k] = b
                hit += extend
        parts.append(f"丹韵入体，体内丹药药效延长 {hit} 次" if hit else "体内并无丹药药效，丹韵散逸了")
    elif t == "炼神" and float(item.get("lianshen") or 0) > 0:
        buffs["lianti"] = {"times": int(qty), "ratio": float(item["lianshen"])}
        parts.append(f"炼神之力：接下来 {qty} 次闭关停止增加修为，按修炼收益的 {float(item['lianshen']) * 100:.0f}% 增加血气")
    elif t == "仙缘" and float(item.get("gailv") or 0) > 0:
        buffs["ped"] = {"times": 5 * qty, "bonus": float(item["gailv"])}
        parts.append(f"仙兽祝福 {float(item['gailv']) * 100:.0f}%：{5 * qty} 次机缘加成（秘境扩展后生效）")
    elif t == "神赐" and float(item.get("概率") or 0) > 0:
        buffs["shenci"] = {"times": int(qty), "bonus": float(item["概率"])}
        parts.append(f"神兽恩赐 {float(item['概率']) * 100:.0f}%：{qty} 次祝福待机（对应系统开放后生效）")
    elif t == "魔道值" and float(item.get("modao") or 0) > 0:
        d.ext["modao"] = int(d.ext.get("modao", 0) or 0) - int(item["modao"]) * qty
        parts.append(f"转生之力：魔道值 -{int(item['modao']) * qty}（当前 {d.ext['modao']}）")
    elif t == "入魔" and float(item.get("modao") or 0) > 0:
        d.ext["modao"] = int(d.ext.get("modao", 0) or 0) + int(item["modao"]) * qty
        parts.append(f"{qty} 道魔气入体：魔道值 +{int(item['modao']) * qty}（当前 {d.ext['modao']}）")
    elif t in ("器灵", "锻造上限"):
        from . import duanzao as _dz

        st = _dz.state_of(d)
        if str(d.ext.get("occupation") or "") != "炼器师" or not st.get("built"):
            return False, f"「{name}」需炼器师完成能力评测后使用；本次未消耗物品。", doc, False
        if qty != 1:
            return False, f"「{name}」每次限用 1 颗；本次未消耗物品。", doc, False
        if int(st.get("status") or 0) == 1:
            return False, f"锻炉炼制中不能使用「{name}」；本次未消耗物品。", doc, False

        if t == "器灵":
            try:
                increase = int(item.get("天赋") or 0)
            except (TypeError, ValueError):
                increase = 0
            talent = int(st.get("talent") or 0)
            new_talent = min(_dz.MAX_TALENT, talent + increase)
            if increase <= 0:
                return False, f"「{name}」的炼器天赋数值无效；本次未消耗物品。", doc, False
            if new_talent <= talent:
                return False, f"炼器天赋已达上限 {_dz.MAX_TALENT}；本次未消耗物品。", doc, False
            st["talent"] = new_talent
            parts.append(f"炼器天赋 +{new_talent - talent}（当前 {new_talent}/{_dz.MAX_TALENT}）")
        else:
            try:
                bonus = int(item.get("额外数量") or 0)
            except (TypeError, ValueError):
                bonus = 0
            if not 1 <= bonus <= _dz.MAX_FURNACE_BONUS:
                return False, f"「{name}」的扩容量无效；本次未消耗物品。", doc, False
            if int(st.get("furnace_bonus") or 0) > 0:
                return False, "已有待用真器丹效果，需先成功开炉；本次未消耗物品。", doc, False
            st["furnace_bonus"] = bonus
            parts.append(f"下一次成功开炉容量 +{bonus}，出炉后消耗")
    if buffs:
        d.ext["buffs"] = buffs

    # 6) 直投累计字段；心神保存在元神子状态中，不写入旧的 ext["heart"]。
    for key, label, store in (
        ("potential", "仙道潜力", "potential"),
        ("wudao", "悟道", "wudao"),
    ):
        if float(item.get(key) or 0) > 0:
            add = int(float(item[key])) * qty
            d.ext[store] = int(d.ext.get(store, 0) or 0) + add
            parts.append(f"{label} +{add}（累计 {d.ext[store]}）")
    try:
        heart_restore = max(0, int(float(item.get("heart") or 0)))
    except (TypeError, ValueError, OverflowError):
        heart_restore = 0
    if heart_restore > 0 and t == "心神恢复":
        from . import yuanshen as _yuanshen
        restored, current, cap = _yuanshen.restore_heart(d, heart_restore * qty, now)
        if restored:
            parts.append(f"心神恢复 {restored}（当前 {current}/{cap}）")
        elif not parts:
            return False, f"心神已满（{current}/{cap}），未消耗「{name}」。", doc, False
        else:
            parts.append(f"心神已满（{current}/{cap}），未额外恢复")

    try:
        heart_max = max(0, int(float(item.get("heartMax") or 0)))
    except (TypeError, ValueError, OverflowError):
        heart_max = 0
    if heart_max > 0 and t == "心神上限":
        from . import yuanshen as _yuanshen
        use_counts = dict(d.ext.get("item_use_counts") or {})
        used_before = max(0, int(use_counts.get(str(name), 0) or 0))
        try:
            use_limit = max(0, int(item.get("useLimit") or 0))
        except (TypeError, ValueError, OverflowError):
            use_limit = 0
        if use_limit and used_before + qty > use_limit:
            return False, (f"「{name}」最多服用 {use_limit} 颗，已服用 {used_before} 颗；"
                           "本次未消耗物品。"), doc, False
        _yuanshen.heart_of(d, now)
        requested_gain = heart_max * qty
        gained = _yuanshen.raise_heart_limit(d, requested_gain)
        if gained != requested_gain:
            return False, (f"心神上限空间不足：本次需增加 {requested_gain} 点，"
                           f"实际可增加 {gained} 点；为避免浪费，本次未消耗「{name}」。"), doc, False
        if use_limit:
            use_counts[str(name)] = used_before + qty
            d.ext["item_use_counts"] = use_counts
        parts.append(f"心神上限永久 +{gained}（当前 {_yuanshen.heart_max(d)}/{_yuanshen.HEART_HARD_CAP}）")

    try:
        insight = max(0, int(float(item.get("insight") or 0)))
    except (TypeError, ValueError, OverflowError):
        insight = 0
    if insight > 0 and t == "功法感悟":
        from . import trib as _trib
        gained = _trib.add_insight(d, insight * qty)
        parts.append(f"功法感悟 +{insight * qty}（累计 {gained}，可用「#分配功法感悟」分配）")
    if float(item.get("xingyun") or 0) > 0:
        buffs2 = dict(d.ext.get("buffs") or {})
        buffs2["lucky"] = {"times": 10 * qty, "bonus": float(item["xingyun"])}
        d.ext["buffs"] = buffs2
        parts.append(f"幸运 +{float(item['xingyun']):g}：接下来 {10 * qty} 次冒险生效")
    if float(item.get("道心") or 0) > 0:
        per = int(float(item["道心"]))
        before = int(d.ext.get("daoxin", 0) or 0)
        after = min(DAOXIN_CAP, before + per * qty)
        d.ext["daoxin"] = after
        parts.append(f"道心 +{after - before}（累计 {after}/{DAOXIN_CAP}）")

    # 7) 寿元类丹药（W7-0）：数据表 shouyuan 字段 / type=寿命
    try:
        sy = float(item.get("shouyuan") or 0)
    except (TypeError, ValueError):
        sy = 0.0
    if sy > 0 or t == "寿命":
        from . import lifespan as _lp

        base = int(sy) if sy > 0 else 10
        gained, note = _lp.grant_pill(
            d, base * qty, now if now is not None else time.time())
        if gained <= 0:
            if parts:
                parts.append(note)
            else:
                return False, note, doc, False   # 药力饱和：不消耗物品
        else:
            parts.append(note)

    if not parts:
        if hp_field > 1 or 0 < hpp_field <= 1:
            return False, f"「{name}」无需使用，气血正满。", doc, False
        return False, f"「{name}」暂时无法直接使用。", doc, False

    rarity_note = (f"【{RARITY_LABELS.get(rarity_of(item), '凡')}品·稀有度 {rarity_of(item)}/10】"
                   if item.get("class") == "丹药" else "")
    msg = f"服下「{name}」{rarity_note}×{qty}：" + "；".join(parts) + "。"
    return True, msg, d, consume_qty
