"""仙古今世法早期冲关（第 2--7 境）的纯逻辑适配层。

这个模块只负责把原版 ``apps/User/xiangujinshi.js`` 的早期阶段门槛、
资源扣除和仙古路线状态转换成一个可事务化调用的函数。它不读写数据库，
也不碰普通练气主境的 ``core.zhengdao.charge``。

``breakthrough`` 永远在 ``doc`` 的深拷贝上工作，返回
``(ok, message, inventory_delta, updated_doc)``。因此调用方可以把玩家档和
``inventory_delta`` 放进同一事务；调用失败时传入的 ``doc`` 不会被改变。
资源不足/门槛不满足时 ``inventory_delta`` 为空；原版会在炼丹失败或神火
点燃失败时先扣除本源和材料，这类“尝试失败但已消耗”的结果会返回
``ok=False``、非空 delta，以及已经扣费的 ``updated_doc``，调用方仍应落库。

原版阶段（当前等级 → 结果）：

* 2 → 3 洞天：猴儿酒×10、不老泉×1、太一真水×1、金翅大鹏鸟血肉×1，
  且需《原始真解神引篇》；
* 2 极境：血气 1,000,000（荒古圣体/天生至尊可免）+ 九种真血中任三种；
* 3 → 4 化灵：搬血极境与洞天极境；
* 3 极境：十洞天 + 柳神本源×1；
* 4 → 5 铭文：化灵极境 + 六种强大宝术中至少三种；
* 4 极境：化灵三阶段 + 鲲鹏神液×5；
* 5 → 6 列阵：铭文极境 +《原始真解神引篇》；
* 5 极境：原始真解神引篇；
* 6 → 7 尊者：药神秘典、白玉骨鼎、地脉灵焰及五种草药各一；
  炼丹失败仍保留本源与材料扣除；
* 6 极境：万灵图×1（原版只检查，不消耗）;
* 7 → 8 神火：自身点燃，无物品前置，原版成本倍率 ×25；
* 7 极境：雷池真液×3、血魂草×1、五行本源×5，作为独立尊者雷劫
  资源包处理，不接入高阶渡劫减伤逻辑。
"""

from __future__ import annotations

from copy import deepcopy
import math
import random
import time
from collections.abc import Mapping
from typing import Any

try:
    from ..infra.number_format import format_large_number as _format_number
except ImportError:  # pragma: no cover - direct module loading fallback
    from infra.number_format import format_large_number as _format_number

from . import extra_cultivation
from .wallet import set_xueqi, xueqi


# 原版 ``calculateBaseNeedExp`` 的阶段费用；倍率是原版各分支实际使用值。
BASE_COST = 500_000
NORMAL_MULTIPLIERS = {6: 15, 7: 25}
EXTREME_MULTIPLIERS = {7: 30}
POTENTIAL_COST = 10

_SCRIPT = "原始真解神引篇"
_MEDICINE_SCRIPT = "药神秘典"
_POWERFUL_TECHNIQUES = (
    "鲲鹏宝术", "真龙宝术", "雷帝宝术", "饕餮宝术", "朱雀宝术", "青天鹏宝术",
)
_BLOOD_TYPES = (
    "朱雀真血", "狻猊真血", "饕餮真血", "真龙真血", "真凰真血",
    "鲲鹏真血", "雷帝真血", "朱厌真血", "螭龙真血",
)
_EXTREME_GATE_BLOODS = frozenset({
    "朱雀真血", "狻猊真血", "饕餮真血", "雷帝真血", "朱厌真血", "螭龙真血",
})
_OPENING_BLOODS = ("朱厌真血", "螭龙真血", "饕餮真血", "穷奇真血")
_OPENING_TECHNIQUES = (
    "青鳞鹰宝术", "狻猊宝术", "朱雀宝术", "饕餮宝术", "穷奇宝术", "朱厌宝术",
    "原始真解", "鲲鹏宝术", "真凰宝术", "雷帝宝术", "草字剑诀", "六道轮回天功", "柳神法",
)

_DONGTIAN_MATERIALS = {
    "猴儿酒": 10,
    "不老泉": 1,
    "太一真水": 1,
    "金翅大鹏鸟血肉": 1,
}
_ZUNZHE_MATERIALS = {
    "白玉骨鼎": 1,
    "地脉灵焰": 1,
    "黄泉竹": 1,
    "龟叶兰": 1,
    "血凰藤": 1,
    "黄金草": 1,
    "紫星兰": 1,
}
_ZUNZHE_EXTREME_MATERIALS = {
    "雷池真液": 3,
    "血魂草": 1,
    "五行本源": 5,
}

_REALM_NAMES = {
    2: "搬血境", 3: "洞天境", 4: "化灵境", 5: "铭文境",
    6: "列阵境", 7: "尊者境", 8: "神火境",
}


def _ext(doc: Any) -> dict[str, Any]:
    raw = getattr(doc, "ext", None)
    if not isinstance(raw, dict):
        raw = {}
        setattr(doc, "ext", raw)
    return raw


def _inventory_count(inventory: Mapping[str, Any], name: str) -> int:
    try:
        return max(0, int(inventory.get(name, 0) or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _missing(inventory: Mapping[str, Any], requirements: Mapping[str, int]) -> list[str]:
    return [
        f"{name}×{quantity}（现有 {_inventory_count(inventory, name)}）"
        for name, quantity in requirements.items()
        if _inventory_count(inventory, name) < int(quantity)
    ]


def _active_fortune(doc: Any, now: float) -> bool:
    ext = _ext(doc)
    fortune = ext.get("red_dust_fortune")
    if not isinstance(fortune, Mapping):
        legacy = ext.get("legacy_source")
        fortune = legacy.get("红尘仙缘签") if isinstance(legacy, Mapping) else None
    if not isinstance(fortune, Mapping) or fortune.get("type") != "question":
        return False
    try:
        expires = float(fortune.get("expiresAt", fortune.get("expires_at", 0)) or 0)
    except (TypeError, ValueError, OverflowError):
        return False
    if expires > 1_000_000_000_000:
        expires /= 1000
    return expires > float(now)


def _question_cost(doc: Any, amount: int, now: float) -> int:
    amount = max(0, int(amount))
    return int(math.ceil(amount * 0.8)) if _active_fortune(doc, now) else amount


def _route_level(doc: Any) -> int:
    try:
        return int(extra_cultivation.level_of(doc, "xiangu"))
    except (AttributeError, KeyError, TypeError, ValueError):
        ext = _ext(doc)
        legacy = ext.get("legacy_source")
        raw = legacy.get("xiangulevel_id", 1) if isinstance(legacy, Mapping) else 1
        try:
            return int(raw)
        except (TypeError, ValueError, OverflowError):
            return 1


def _route_state(doc: Any) -> dict[str, Any]:
    ok, reason, _level = extra_cultivation.begin_track(doc, "xiangu")
    if not ok:
        raise ValueError(reason)
    return extra_cultivation.state_of(doc)


def _set_level(doc: Any, target: int) -> None:
    _route_state(doc)
    extra_cultivation.set_level(doc, "xiangu", int(target))


def _extreme_ids(doc: Any) -> set[int]:
    ext = _ext(doc)
    xiangu = ext.get("xiangu")
    values: set[int] = set()
    if isinstance(xiangu, Mapping):
        raw = xiangu.get("extremes")
        if isinstance(raw, (list, tuple, set)):
            for value in raw:
                try:
                    stage = int(value)
                except (TypeError, ValueError, OverflowError):
                    continue
                if 2 <= stage <= 7:
                    values.add(stage)
    state = ext.get("extra_cultivation")
    if isinstance(state, Mapping):
        raw = state.get("xiangu_extreme_ids")
        if isinstance(raw, (list, tuple, set)):
            # extra_cultivation stores the six early extremes as 1..6;
            # map them to the source game's stages 2..7.
            for value in raw:
                try:
                    stage = int(value) + 1
                except (TypeError, ValueError, OverflowError):
                    continue
                if 2 <= stage <= 7:
                    values.add(stage)
    legacy = ext.get("legacy_source")
    raw = legacy.get("极境") if isinstance(legacy, Mapping) else None
    if isinstance(raw, (list, tuple, set)):
        for value in raw:
            try:
                stage = int(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if 2 <= stage <= 7:
                values.add(stage)
    return values


def _mark_extreme(doc: Any, stage: int) -> None:
    ext = _ext(doc)
    xiangu = ext.setdefault("xiangu", {})
    if not isinstance(xiangu, dict):
        xiangu = ext["xiangu"] = {}
    values = _extreme_ids(doc)
    values.add(int(stage))
    xiangu["extremes"] = sorted(values)
    # The route state uses six ordinal slots (1..6) for source stages 2..7.
    state = extra_cultivation.state_of(doc)
    state["xiangu_extreme_ids"] = sorted(value - 1 for value in values)
    state["xiangu_extremes"] = len(values)


def _learned(doc: Any) -> set[str]:
    ext = _ext(doc)
    raw = ext.get("gongfa")
    if not isinstance(raw, (list, tuple, set)):
        legacy = ext.get("legacy_source")
        raw = legacy.get("学习的功法", []) if isinstance(legacy, Mapping) else []
    return {str(value) for value in raw if str(value or "").strip()}


def _legacy_or_ext_int(doc: Any, key: str, default: int = 0) -> int:
    ext = _ext(doc)
    value = ext.get(key)
    if value in (None, ""):
        legacy = ext.get("legacy_source")
        value = legacy.get(key) if isinstance(legacy, Mapping) else None
    try:
        return int(value if value not in (None, "") else default)
    except (TypeError, ValueError, OverflowError):
        return int(default)


def _is_alchemist(doc: Any) -> bool:
    value = _ext(doc).get("occupation", _ext(doc).get("职业", ""))
    if isinstance(value, (list, tuple, set)):
        return any(str(row) in ("炼丹师", "炼丹") for row in value)
    return str(value or "") in ("炼丹师", "炼丹")


def _physique_name(doc: Any) -> str:
    ext = _ext(doc)
    for key in ("physique_name", "体质", "特殊体质"):
        value = ext.get(key)
        if isinstance(value, Mapping):
            value = value.get("name") or value.get("名称")
        if str(value or "").strip():
            return str(value).strip()
    linggen = ext.get("linggen")
    if isinstance(linggen, Mapping):
        return str(linggen.get("name") or linggen.get("名称") or "").strip()
    legacy = ext.get("legacy_source")
    if isinstance(legacy, Mapping):
        for key in ("Physique_id", "体质", "特殊体质"):
            value = legacy.get(key)
            if isinstance(value, Mapping):
                value = value.get("name") or value.get("名称")
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _special_physique(doc: Any) -> bool:
    name = _physique_name(doc)
    return name in {"荒古圣体", "天生至尊"} or "荒古圣体" in name or "天生至尊" in name


def _pay_energy(doc: Any, amount: int) -> bool:
    exp = int(getattr(doc, "exp", 0) or 0)
    blood = xueqi(doc)
    if exp < amount or blood < amount:
        return False
    doc.exp = exp - amount
    set_xueqi(doc, blood - amount)
    return True


def _potential(doc: Any) -> int:
    return max(0, int(float(_ext(doc).get("potential", 0) or 0)))


def _pay_potential(doc: Any, now: float) -> int:
    cost = _question_cost(doc, POTENTIAL_COST, now)
    current = _potential(doc)
    if current < cost:
        return 0
    _ext(doc)["potential"] = current - cost
    return cost


def _requirements_text(missing: list[str]) -> str:
    return "；".join(missing) if missing else ""


def _apply_material_delta(delta: dict[str, int], requirements: Mapping[str, int]) -> None:
    for name, quantity in requirements.items():
        delta[name] = delta.get(name, 0) - int(quantity)


def _set_hualing_damage(doc: Any) -> None:
    """保留原版化灵极境的阴阳熬炼伤害；不存在血量字段的档案不强行造字段。"""
    ext = _ext(doc)
    maximum = ext.get("hp_max", ext.get("血量上限"))
    current = ext.get("hp", ext.get("当前血量"))
    try:
        maximum = max(0, int(maximum))
        current = max(0, int(current))
    except (TypeError, ValueError, OverflowError):
        return
    if maximum <= 0 or current <= 0:
        return
    current = max(1, current - int(maximum * 0.5))
    if "hp" in ext:
        ext["hp"] = current
    else:
        ext["当前血量"] = current


def _success(doc: Any, current: int, target: int, now: float,
             delta: dict[str, int], *, stage: int | None = None) -> tuple[bool, str, dict[str, int], Any]:
    if _potential(doc) < _question_cost(doc, POTENTIAL_COST, now):
        return False, f"【仙道潜力不足】本次冲关需 {_question_cost(doc, POTENTIAL_COST, now)} 点仙道潜力。", {}, doc
    _set_level(doc, target)
    if stage is not None:
        _mark_extreme(doc, stage)
    potential_cost = _pay_potential(doc, now)
    suffix = f"；仙道潜力 -{potential_cost}" if potential_cost else ""
    return True, f"【仙古今世法·{_REALM_NAMES.get(target, f'第{target}境')}】冲关成功{suffix}", delta, doc


def breakthrough(doc: Any, inventory: Mapping[str, Any] | None = None, *,
                extreme: bool = False, now: float | None = None,
                rng: Any | None = None, defense: int | None = None,
                max_hp: int | None = None) -> tuple[bool, str, dict[str, int], Any]:
    """尝试一次早期仙古冲关。

    ``doc`` 不会被修改。普通/极境均按当前仙古等级分派；结果中的第四项
    是可供调用方原子保存的玩家副本。随机失败（尊者炼丹、神火点燃）会
    返回 ``ok=False`` 但保留已经扣除的资源与 delta，符合原版先扣后判定。
    """
    now = time.time() if now is None else float(now)
    source = deepcopy(doc)
    inventory = inventory or {}
    rng = rng or random.Random()
    try:
        entered, entry_message, _entry_level = extra_cultivation.begin_track(source, "xiangu")
        if not entered:
            return False, entry_message, {}, source
        current = _route_level(source)
    except Exception as exc:
        return False, f"仙古路线状态异常：{exc}", {}, source
    if current < 1 or current > 7:
        return False, f"当前仙古境界为 {_REALM_NAMES.get(current, f'第{current}境')}，早期冲关仅处理第 1 至第 7 境。", {}, source
    if current == 1 and extreme:
        return False, "【搬血境·极境未开】普通人踏入仙古路线须先使用「#冲关」完成搬血；本次未扣资源。", {}, source

    try:
        required_potential = _question_cost(source, POTENTIAL_COST, now)
        if _potential(source) < required_potential:
            return False, f"【仙道潜力不足】本次冲关需 {required_potential} 点，当前 {_potential(source)}。", {}, source

        extreme_stage = {2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7}.get(current)
        if extreme and extreme_stage is not None and extreme_stage in _extreme_ids(source):
            return False, f"【第 {extreme_stage} 境极境已成】无需重复修炼，不扣资源。", {}, source

        delta: dict[str, int] = {}
        learned = _learned(source)
        if current == 1:
            blood = next((name for name in _OPENING_BLOODS
                          if _inventory_count(inventory, name) > 0), "")
            if not blood:
                return False, "【搬血未成】需先得到朱厌、螭龙、饕餮或穷奇真血之一。", {}, source
            technique = next((name for name in _OPENING_TECHNIQUES if name in learned), "")
            if not technique:
                return False, "【搬血未成】需先参悟一种太古宝术或完整古经，方能熔炼骨文于血。", {}, source
            blood_cost = _question_cost(source, BASE_COST, now)
            if xueqi(source) < blood_cost:
                return False, (f"【搬血本源不足】需血气 {_format_number(blood_cost)}，"
                               f"当前 {_format_number(xueqi(source))}。"), {}, source
            set_xueqi(source, xueqi(source) - blood_cost)
            delta[blood] = -1
            ok, msg, delta, updated = _success(source, 1, 2, now, delta)
            return ok, msg + f"；消耗血气 {_format_number(blood_cost)} 与【{blood}】×1", delta, updated

        if current == 2 and extreme:
            # 原版特殊体质仅免除血气门槛，真血仍必须三种。
            blood_types = [name for name in _BLOOD_TYPES if _inventory_count(inventory, name) > 0]
            gate_bloods = [name for name in blood_types if name in _EXTREME_GATE_BLOODS]
            if len(gate_bloods) < 3:
                return False, ("【搬血极境·条件不足】准入需朱雀、狻猊、饕餮、雷帝、朱厌、螭龙真血中任三种，"
                               f"当前仅 {len(gate_bloods)} 种；成功后按真血目录顺序消耗前三种。"), {}, source
            if not _special_physique(source) and xueqi(source) < 1_000_000:
                return False, f"【搬血极境·血气不足】需血气 1,000,000，当前 {_format_number(xueqi(source))}。", {}, source
            # 原版 ``consumeExtremeResources`` 仍会扣除 1,000,000 血气；
            # 特殊体质只绕过前置检查，扣费由钱包的下限语义负责。
            set_xueqi(source, max(0, xueqi(source) - 1_000_000))
            for name in blood_types[:3]:
                delta[name] = -1
            ok, msg, delta, updated = _success(source, current, current, now, delta, stage=2)
            return ok, msg + "；三种太古真血已消耗", delta, updated

        if current == 2 and not extreme:
            if _SCRIPT not in learned:
                return False, f"【洞天未开】需先参悟《{_SCRIPT}》。", {}, source
            missing = _missing(inventory, _DONGTIAN_MATERIALS)
            if missing:
                return False, f"【洞天材料不足】{_requirements_text(missing)}。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now)
            if not _pay_energy(source, cost):
                return False, f"【洞天本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _apply_material_delta(delta, _DONGTIAN_MATERIALS)
            ext = _ext(source)
            ext["dongtian_count"] = 10
            ok, msg, delta, updated = _success(source, current, 3, now, delta)
            return ok, msg + "；开辟十洞天", delta, updated

        if current == 3 and extreme:
            if _legacy_or_ext_int(source, "dongtian_count") != 10:
                return False, "【洞天极境·根基未固】需先开辟十口洞天。", {}, source
            requirements = {"柳神本源": 1}
            missing = _missing(inventory, requirements)
            if missing:
                return False, f"【洞天极境·神物不足】{_requirements_text(missing)}。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now)
            if not _pay_energy(source, cost):
                return False, f"【洞天极境·本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _apply_material_delta(delta, requirements)
            ok, msg, delta, updated = _success(source, current, current, now, delta, stage=3)
            return ok, msg + "；洞天神环成形", delta, updated

        if current == 3 and not extreme:
            completed = _extreme_ids(source)
            missing = [str(stage) for stage in (2, 3) if stage not in completed]
            if missing:
                return False, "【化灵未开】需先完成搬血极境与洞天极境。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now)
            if not _pay_energy(source, cost):
                return False, f"【化灵本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _ext(source)["hualing_stage"] = 3
            ok, msg, delta, updated = _success(source, current, 4, now, delta)
            return ok, msg + "；三阶段化灵完成", delta, updated

        if current == 4 and extreme:
            if _legacy_or_ext_int(source, "hualing_stage") != 3:
                return False, "【化灵极境·条件不足】需先完成化灵三阶段修行。", {}, source
            requirements = {"鲲鹏神液": 5}
            missing = _missing(inventory, requirements)
            if missing:
                return False, f"【化灵极境·神物不足】{_requirements_text(missing)}。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now)
            if not _pay_energy(source, cost):
                return False, f"【化灵极境·本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _apply_material_delta(delta, requirements)
            _set_hualing_damage(source)
            ok, msg, delta, updated = _success(source, current, current, now, delta, stage=4)
            return ok, msg + "；阴阳熬炼完成", delta, updated

        if current == 4 and not extreme:
            if 4 not in _extreme_ids(source):
                return False, "【铭文未开】需先完成化灵极境。", {}, source
            techniques = learned.intersection(_POWERFUL_TECHNIQUES)
            if len(techniques) < 3:
                return False, f"【铭文未开】需掌握至少三种强大宝术，当前 {len(techniques)} 种。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now)
            if not _pay_energy(source, cost):
                return False, f"【铭文本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _ext(source)["mingwen_count"] = len(techniques)
            ok, msg, delta, updated = _success(source, current, 5, now, delta)
            return ok, msg + f"；铭刻宝术 {len(techniques)} 种", delta, updated

        if current == 5 and extreme:
            if _SCRIPT not in learned:
                return False, f"【铭文极境·真解未悟】需先参悟《{_SCRIPT}》。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now)
            if not _pay_energy(source, cost):
                return False, f"【铭文极境·本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _ext(source)["符文掌握"] = "万符归一"
            ok, msg, delta, updated = _success(source, current, current, now, delta, stage=5)
            return ok, msg + "；万符归一", delta, updated

        if current == 5 and not extreme:
            if 5 not in _extreme_ids(source):
                return False, "【列阵未开】需先完成铭文极境。", {}, source
            if _SCRIPT not in learned:
                return False, f"【列阵未开】需先参悟《{_SCRIPT}》。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now)
            if not _pay_energy(source, cost):
                return False, f"【列阵本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _ext(source)["liezhen_type"] = "原始阵纹"
            ok, msg, delta, updated = _success(source, current, 6, now, delta)
            return ok, msg + "；原始阵纹初成", delta, updated

        if current == 6 and extreme:
            requirements = {"万灵图": 1}
            missing = _missing(inventory, requirements)
            if missing:
                return False, f"【列阵极境·神物不足】{_requirements_text(missing)}。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now)
            if not _pay_energy(source, cost):
                return False, f"【列阵极境·本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            # 原版仅检查万灵图，不从纳戒扣除。
            _ext(source)["阵法掌握"] = "诸天阵道"
            ok, msg, delta, updated = _success(source, current, current, now, delta, stage=6)
            return ok, msg + "；万灵衍阵完成（万灵图未消耗）", delta, updated

        if current == 6 and not extreme:
            learned = _learned(source)
            if _MEDICINE_SCRIPT not in learned:
                return False, f"【尊者未开】需先参悟《{_MEDICINE_SCRIPT}》。", {}, source
            missing = _missing(inventory, _ZUNZHE_MATERIALS)
            if missing:
                return False, f"【尊者材料不足】{_requirements_text(missing)}。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now) * NORMAL_MULTIPLIERS[6]
            if not _pay_energy(source, cost):
                return False, f"【尊者本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _apply_material_delta(delta, _ZUNZHE_MATERIALS)
            # 原版材料、修为和血气先扣，再以炼丹师等级修正 75% 基础成功率。
            occupation_level = max(0, _legacy_or_ext_int(source, "occupation_level"))
            alchemist_bonus = occupation_level * 0.01 if _is_alchemist(source) else 0.0
            alchemy_roll = float(rng.random()) + alchemist_bonus
            success_chance = min(1.0, max(0.0, 0.25 + alchemist_bonus))
            if alchemy_roll < 0.75:
                return False, (f"【炼丹失败·尊者未成】本次成功率 {success_chance:.0%}，"
                               "材料与修为/血气已消耗。"), delta, source
            _ext(source)["zunzhe_alchemy"] = "小涅槃丹"
            ok, msg, delta, updated = _success(source, current, 7, now, delta)
            return ok, msg + "；小涅槃丹炼成", delta, updated

        if current == 7 and extreme:
            if "五行涅槃法" not in learned:
                return False, "【尊者极境·涅槃未成】需先参悟《五行涅槃法》。", {}, source
            try:
                from . import plane as plane_mod
                current_plane = plane_mod.current(plane_mod.state_of(source))
            except Exception:
                current_plane = str((_ext(source).get("plane") or {}).get("current") or "")
            if current_plane != "九天十地":
                legacy = _ext(source).get("legacy_source")
                legacy_place = legacy.get("power_place") if isinstance(legacy, Mapping) else None
                try:
                    from . import plane as plane_mod
                    current_plane = plane_mod.original_name(legacy_place)
                except Exception:
                    if legacy_place in (2.5, "2.5"):
                        current_plane = "九天十地"
            if current_plane != "九天十地":
                return False, f"【尊者极境·位面不符】当前位面为「{current_plane or '未知'}」，需身处九天十地。", {}, source
            missing = _missing(inventory, _ZUNZHE_EXTREME_MATERIALS)
            if missing:
                return False, f"【尊者极境·雷劫资源不足】{_requirements_text(missing)}。", {}, source
            cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now) * EXTREME_MULTIPLIERS[7]
            if not _pay_energy(source, cost):
                return False, f"【尊者极境·本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
            _apply_material_delta(delta, _ZUNZHE_EXTREME_MATERIALS)
            ext = _ext(source)
            hp_max = max(1, int(max_hp or ext.get("hp_max", ext.get("base_hp", 1)) or 1))
            hp = max(0, min(hp_max, int(ext.get("hp", hp_max) or 0)))
            defense_value = max(0, int(defense or ext.get("base_defense", 0) or 0))
            defense_reduction = min(0.6, defense_value / (defense_value + 500_000))
            liquid_reduction = min(0.5, _ZUNZHE_EXTREME_MATERIALS["雷池真液"] * 0.1)
            stages = (
                (0.10, "五行雷罚：五行神雷轰击，肉身几近崩解"),
                (0.15, "仙道虚影：真龙、仙凰、雷帝虚影联手攻伐"),
                (0.20, "心魔劫：内心魔障显现，道心震颤"),
                (0.30, "终极雷海：雷海淹没天地，万物俱灭"),
            )
            blood_grass_ready = True
            immune_next = False
            battle_log: list[str] = []
            for rate, description in stages:
                immune = immune_next
                immune_next = False
                damage = 0 if immune else max(0, math.floor(
                    hp_max * rate * (1.0 - liquid_reduction)
                    * (1.0 - defense_reduction)))
                hp = max(0, hp - damage)
                if blood_grass_ready and hp / hp_max < 0.3:
                    blood_grass_ready = False
                    recovery = math.floor(hp_max * 0.4)
                    hp = min(hp_max, hp + recovery)
                    immune_next = True
                    battle_log.append(
                        f"血魂草激发潜能，恢复 {_format_number(recovery)} 点生命，护持下一重雷劫。")
                reduction_note = (f"雷池减伤 {liquid_reduction:.0%}、"
                                  f"防御减免 {defense_reduction:.0%}")
                stage_result = (f"{description}\n"
                                + ("血魂草护持生效，本重雷劫伤害免疫。" if immune else
                                   f"造成 {_format_number(damage)} 点伤害（{reduction_note}）。")
                                + f"当前生命：{_format_number(hp)}/{_format_number(hp_max)}")
                battle_log.append(stage_result)
                if hp <= 0:
                    lost = rng.choice(sorted(learned)) if learned else ""
                    if lost:
                        remaining = [name for name in _learned(source) if name != lost]
                        ext["gongfa"] = remaining
                        legacy = ext.get("legacy_source")
                        if isinstance(legacy, dict) and isinstance(legacy.get("学习的功法"), list):
                            legacy["学习的功法"] = [name for name in legacy["学习的功法"]
                                                   if str(name) != lost]
                    ext["hp_max"] = hp_max
                    ext["hp"] = 0
                    ext["zunzhe_extreme_trial"] = {
                        "resources_consumed": True, "status": "failed",
                        "failed_at": now, "lost_gongfa": lost,
                    }
                    message = ("【尊者极境·渡劫失败】五行雷劫未能渡过；四项资源与修为/血气已消耗。"
                               + (f"道基受损，失去功法《{lost}》。" if lost else ""))
                    return False, message + "\n" + "\n".join(battle_log), delta, source

            _mark_extreme(source, 7)
            ext["hp_max"] = hp_max
            ext["hp"] = hp
            ext["五行抗性"] = "圆满"
            ext["法力免疫"] = "初级"
            five_powers = ("庚金剑气", "乙木回春", "玄水真罡", "离火神焰", "戊土圣盾")
            ext["五行神通"] = rng.choice(five_powers)
            ext["zunzhe_extreme_trial"] = {
                "resources_consumed": True, "status": "passed", "passed_at": now,
            }
            ok, msg, delta, updated = _success(source, current, current, now, delta, stage=7)
            return (ok,
                    msg + f"；五行涅槃四重雷劫渡尽，五行神通【{ext['五行神通']}】\n"
                    + "\n".join(battle_log), delta, updated)

        # current == 7, ordinary: 自身修炼点燃神火，失败仍扣本源。
        cost = _question_cost(source, BASE_COST * 2 ** (current - 1), now) * NORMAL_MULTIPLIERS[7]
        if not _pay_energy(source, cost):
            return False, f"【神火未燃·本源不足】需修为与血气各 {_format_number(cost)}。", {}, source
        if float(rng.random()) >= 0.60:
            return False, "【神火未燃·道基不稳】自身修炼点燃失败，修为与血气已消耗。", {}, source
        xiangu = _ext(source).setdefault("xiangu", {})
        if not isinstance(xiangu, dict):
            xiangu = _ext(source)["xiangu"] = {}
        xiangu["shenhuo"] = {
            "已点燃": True, "点燃方式": "自身修炼", "神火品质": "下品",
            "属性倍率": 0.3, "极境达成": False, "点燃时间": now,
            "属性加成": {}, "突破前境界": 7, "突破后境界": 8,
        }
        xiangu["xianqi"] = 0
        xiangu["xianqi_detail"] = []
        ok, msg, delta, updated = _success(source, current, 8, now, {})
        return ok, msg + "；自身修炼点燃下品神火", delta, updated
    except ValueError as exc:
        return False, str(exc), {}, source


__all__ = ["breakthrough"]
