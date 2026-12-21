"""Pure dynamic stock generation for original RealmEvents merchants.

This is a data-shape adaptation of ``model/realmMerchant.js``. The maintained
content tables use ``atk/def/HP/bao`` while some upstream snapshots use the
Chinese aliases ``攻/防/血/暴``; both are accepted for materials and templates.
No database, plugin singleton, or global content loader is used here.
"""

from __future__ import annotations

import copy
import math
import random
import time
from collections.abc import Mapping, Sequence
from typing import Any

ELEMENTS = ("金", "木", "土", "水", "火")
WHITE_BEARD_MIN_PRICE = 100_000_000_000
WHITE_BEARD_MAX_PRICE = 999_900_000_000
WHITE_BEARD_MIN_POWER = 450
BLACK_MARKET_MAX_PRICE = 3_000_000_000

BLACK_MEDICINE_NAMES = (
    "一级进化液", "二级进化液", "三级进化液",
    "圣品战魂丹", "圣品霸血丹", "九曜天星丹",
    "煌天造化丹", "神域造化丹", "鸿蒙道源丹",
    "梦蝶仙酿", "纪元道果", "九转天药", "万仙无极天药",
    "真龙不死药", "九妙不死药", "蟠桃神药",
)
BLACK_UTILITY_PRICES = {
    "道法仙术一日卡": 300_000_000,
    "位面传送阵": 500_000_000,
    "大位面传送阵": 1_800_000_000,
    "星图": 800_000_000,
    "界隙锚符": 1_200_000_000,
    "欺天石": 25_000_000,
}
BLACK_POTENTIAL_PRICES = {
    "叩仙丹": 600_000_000,
    "问道丹": 1_200_000_000,
    "化仙丹": 2_400_000_000,
}
BLACK_FORBIDDEN_PRICES = {"轮回命签": 2_500_000_000,
                          "命宫拓碑": BLACK_MARKET_MAX_PRICE}

SUFFIX_BLUEPRINTS = (
    {"kind": "five", "coefficient": 1.2, "priceMultiplier": 1},
    {"kind": "four", "coefficient": 1.17, "priceMultiplier": 1.02},
    {"kind": "three", "coefficient": 1.15, "priceMultiplier": 1.04},
    {"kind": "pure", "coefficient": 1.25, "priceMultiplier": 1.06},
    {"kind": "destroy", "coefficient": 1.6, "defensePenalty": 0.5,
     "priceMultiplier": 1.1},
    {"kind": "generate", "coefficient": 1.4, "priceMultiplier": 1.09},
    {"kind": "support", "coefficient": 1.3, "priceMultiplier": 1.07},
    {"kind": "ultimate", "coefficient": 1.3, "priceMultiplier": 1.15},
)

_ATTR_ALIASES = {
    "atk": ("atk", "攻"),
    "def": ("def", "防"),
    "HP": ("HP", "血"),
    "bao": ("bao", "暴"),
}


def _number(value: Any) -> float:
    try:
        result = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return result if math.isfinite(result) else 0.0


def _stat(row: Mapping[str, Any], key: str) -> float:
    return next((_number(row[name]) for name in _ATTR_ALIASES[key] if name in row), 0.0)


def _random_index(rng: Any, length: int) -> int:
    if length <= 0:
        raise ValueError("随机选择池不能为空")
    return min(length - 1, int(rng.randrange(length)))


def _rng_or_seed(rng: Any | None, seed: Any | None) -> Any:
    if rng is not None:
        return rng
    return random.Random(seed)


def _pick(items: Sequence, rng: Any):
    if not items:
        raise ValueError("随机选择池不能为空")
    return items[_random_index(rng, len(items))]


def _shuffle(items: Sequence, rng: Any) -> list:
    result = list(items)
    for index in range(len(result) - 1, 0, -1):
        other = _random_index(rng, index + 1)
        result[index], result[other] = result[other], result[index]
    return result


def _active_elements(material: Mapping[str, Any]) -> list[str]:
    return [element for element in ELEMENTS if _number(material.get(element)) > 0]


def _add_recipe_material(recipe: list[dict], material: Mapping[str, Any], count: int) -> None:
    existing = next((item for item in recipe if item["material"].get("name") == material.get("name")), None)
    if existing:
        existing["count"] += int(count)
    else:
        recipe.append({"material": material, "count": int(count)})


def _suffix_plan(blueprint: Mapping[str, Any], rng: Any) -> dict[str, Any]:
    kind = str(blueprint["kind"])
    result = dict(blueprint)
    if kind == "ultimate":
        return {**result, "suffix": "终极至宝", "elements": []}
    if kind == "five":
        return {**result, "suffix": "五行杂灵", "elements": list(ELEMENTS)}
    if kind == "four":
        return {**result, "suffix": "四圣显化", "elements": _shuffle(ELEMENTS, rng)[:4]}
    if kind == "three":
        return {**result, "suffix": "三灵共堂", "elements": _shuffle(ELEMENTS, rng)[:3]}
    if kind == "pure":
        main = _pick(ELEMENTS, rng)
        return {**result, "suffix": f"纯{main}", "elements": [main], "main": main}

    first_index = _random_index(rng, len(ELEMENTS))
    distance = 1 if kind == "destroy" else 2
    elements = [ELEMENTS[first_index], ELEMENTS[(first_index + distance) % len(ELEMENTS)]]
    ordered = sorted(elements, key=ELEMENTS.index)
    main = ordered[1] if kind == "support" else ordered[0]
    prefix = "毁" if kind == "destroy" else "供" if kind == "support" else "神"
    ending = "灭灵" if kind == "destroy" else "相生"
    return {**result, "suffix": f"{prefix}{main}{ending}", "elements": elements,
            "main": main}


def _core_materials(materials: Sequence[Mapping[str, Any]]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    universe = next((item for item in materials if item.get("name") == "宇宙核心"), None)
    boundary = next((item for item in materials if item.get("name") == "界核"), None)
    if universe is None or boundary is None:
        raise ValueError("白须仙翁缺少宇宙核心或界核锻造材料")
    return universe, boundary


def _create_recipe(item_type: str, suffix: Mapping[str, Any],
                   materials: Sequence[Mapping[str, Any]], rng: Any) -> list[dict]:
    recipe: list[dict] = []
    elemental = [item for item in materials if len(_active_elements(item)) == 1]
    for element in suffix["elements"]:
        candidates = [item for item in elemental if _active_elements(item)[0] == element]
        if not candidates:
            raise ValueError(f"白须仙翁缺少{element}属性锻造材料")
        _add_recipe_material(recipe, _pick(candidates, rng), 1 + _random_index(rng, 3))

    main = suffix.get("main")
    if main and len(suffix["elements"]) == 2:
        totals = {element: 0.0 for element in ELEMENTS}
        for entry in recipe:
            for element in ELEMENTS:
                totals[element] += _number(entry["material"].get(element)) * entry["count"]
        other_max = max(totals[element] for element in suffix["elements"] if element != main)
        if totals[main] <= other_max:
            candidates = [item for item in elemental if _active_elements(item)[0] == main]
            material = max(candidates, key=lambda item: _number(item.get(main)))
            unit = _number(material.get(main))
            if unit <= 0:
                raise ValueError(f"白须仙翁缺少{main}属性锻造材料")
            needed = math.floor((other_max - totals[main]) / unit) + 1
            _add_recipe_material(recipe, material, needed)

    universe, boundary = _core_materials(materials)
    core_count = 2 + _random_index(rng, 29)
    if item_type == "武器":
        _add_recipe_material(recipe, universe, core_count)
    elif item_type == "护具":
        _add_recipe_material(recipe, boundary, core_count)
    else:
        _add_recipe_material(recipe, universe, math.ceil(core_count / 2))
        _add_recipe_material(recipe, boundary, math.floor(core_count / 2))
    return recipe


def _calculate_recipe(recipe: Sequence[Mapping[str, Any]], suffix: Mapping[str, Any]) -> dict[str, Any]:
    totals = {"atk": 0.0, "def": 0.0, "HP": 0.0, "bao": 0.0, "materialCost": 0.0}
    for entry in recipe:
        material = entry["material"]
        count = int(entry["count"])
        totals["atk"] += _stat(material, "atk") * count
        totals["def"] += _stat(material, "def") * count
        totals["HP"] += _stat(material, "HP") * count
        totals["bao"] += _stat(material, "bao") * count
        unit_power = 100 * (_stat(material, "atk") + _stat(material, "def")
                            + _stat(material, "HP") + 2 * _stat(material, "bao"))
        unit_cost = max(_number(material.get("出售价")) / 10_000,
                        unit_power ** 2 * 100_000)
        totals["materialCost"] += unit_cost * count

    coefficient = _number(suffix.get("coefficient"))
    equipment = {
        "atk": math.floor(totals["atk"] * coefficient * 1000) / 1000,
        "def": math.floor(totals["def"] * (coefficient - _number(suffix.get("defensePenalty"))) * 1000) / 1000,
        "HP": math.floor(totals["HP"] * coefficient * 1000) / 1000,
        "bao": math.floor(totals["bao"] * 1000) / 1000,
    }
    power = math.floor(100 * (equipment["atk"] + equipment["def"] + equipment["HP"]
                              + 2 * equipment["bao"]) + 0.5)
    return {"equipment": equipment, "power": power,
            "materialCost": math.ceil(totals["materialCost"]),
            "rawTotal": totals["atk"] + totals["def"] + totals["HP"]}


def calculate_white_beard_price(power: float, material_cost: float,
                                suffix_multiplier: float = 1.0) -> int:
    quote = (float(material_cost) * 0.2 + 500_000 * float(power) ** 2) * 1.25 * float(suffix_multiplier)
    softened = WHITE_BEARD_MAX_PRICE * quote / (WHITE_BEARD_MAX_PRICE + quote)
    rounded = math.ceil(softened / 10_000_000) * 10_000_000
    return min(WHITE_BEARD_MAX_PRICE, max(WHITE_BEARD_MIN_PRICE, rounded))


def _create_white_stock_item(item_type: str, template: Mapping[str, Any],
                             suffix: Mapping[str, Any], materials: Sequence[Mapping[str, Any]],
                             rng: Any, serial: str, item_id: int) -> dict[str, Any]:
    recipe = _create_recipe(item_type, suffix, materials, rng)
    result = _calculate_recipe(recipe, suffix)
    if result["power"] < WHITE_BEARD_MIN_POWER:
        raise ValueError(f"白须仙翁生成了低于{WHITE_BEARD_MIN_POWER}%的装备")
    display_name = f"{template.get('name') or '无名装备'}·{suffix['suffix']}"
    dominant = suffix.get("main") or _pick(ELEMENTS, rng)
    equipment = {
        **copy.deepcopy(dict(template)),
        **result["equipment"],
        "id": ELEMENTS.index(dominant) + 1,
        "name": f"{display_name}{serial}{item_id}",
        "pinji": 6,
        "稀有度": max(3, int(_number(template.get("稀有度")))),
        "出售价": math.floor(1_000_000 * result["rawTotal"]),
        "来源": "白须仙翁",
        "锻造后缀": suffix["suffix"],
        "锻造配方": [{"name": entry["material"].get("name"), "count": entry["count"]}
                    for entry in recipe],
    }
    return {
        "id": item_id,
        "displayName": display_name,
        "name": equipment["name"],
        "type": item_type,
        "suffix": suffix["suffix"],
        "power": result["power"],
        "materialCost": result["materialCost"],
        "price": calculate_white_beard_price(
            result["power"], result["materialCost"], _number(suffix.get("priceMultiplier", 1))),
        "recipe": copy.deepcopy(equipment["锻造配方"]),
        "equipment": equipment,
        "item": copy.deepcopy(equipment),
        "desc": (f"{item_type}｜攻击 {equipment['atk']:.3f}｜防御 {equipment['def']:.3f}｜"
                 f"气血 {equipment['HP']:.3f}｜暴击 {equipment['bao']:.3f}｜"
                 f"锻造后缀：{suffix['suffix']}"),
        "quantity": 1,
        "soldTo": None,
        "soldAt": None,
    }


def create_white_beard_stock(*, weapon_templates: Sequence[Mapping[str, Any]],
                             armor_templates: Sequence[Mapping[str, Any]],
                             treasure_templates: Sequence[Mapping[str, Any]],
                             materials: Sequence[Mapping[str, Any]], rng: Any | None = None,
                             seed: Any | None = None,
                             serial: str | int | None = None,
                             now: float | None = None) -> list[dict[str, Any]]:
    """Generate the original white-beard 3–5 item forge-stock for an event."""
    rng = _rng_or_seed(rng, seed)
    templates = {"武器": list(weapon_templates or ()),
                 "护具": list(armor_templates or ()),
                 "法宝": list(treasure_templates or ())}
    rows = [row for pool in templates.values() for row in pool]
    if any(not pool for pool in templates.values()):
        missing = next(name for name, pool in templates.items() if not pool)
        raise ValueError(f"白须仙翁缺少{missing}模板")
    if not materials:
        raise ValueError("白须仙翁缺少锻造材料")
    if not all(isinstance(row, Mapping) and row.get("name") for row in rows):
        raise ValueError("白须仙翁锻造模板缺少名称")
    current = time.time() if now is None else float(now)
    serial_text = str(serial if serial is not None else int(current * 1000))[-6:]
    count = 3 + _random_index(rng, 3)
    types = ["武器", "护具", "法宝"]
    while len(types) < count:
        types.append(_pick(("武器", "护具", "法宝"), rng))
    blueprints = _shuffle(SUFFIX_BLUEPRINTS, rng)[:count]
    result = []
    for index, item_type in enumerate(types):
        template = _pick(templates[item_type], rng)
        suffix = _suffix_plan(blueprints[index], rng)
        result.append(_create_white_stock_item(
            item_type, template, suffix, materials, rng, serial_text, index + 1))
    return result


def _require_items(names: Sequence[str], pools: Sequence[Sequence[Mapping[str, Any]]]) -> list[Mapping[str, Any]]:
    all_items = [row for pool in pools for row in (pool or ())]
    result = []
    for name in names:
        item = next((row for row in all_items if row.get("name") == name), None)
        if item is None:
            raise ValueError(f"黑衣神秘人缺少商品：{name}")
        if item.get("不可交易"):
            raise ValueError(f"黑衣神秘人不可出售：{name}")
        result.append(item)
    return result


def _create_black_stock_entry(item: Mapping[str, Any], price: int, category: str) -> dict[str, Any]:
    return {
        "displayName": str(item.get("name") or "未知商品"),
        "name": str(item.get("name") or "未知商品"),
        "category": category,
        "description": str(item.get("desc") or "来历不明，效力却真实无虚。"),
        "desc": str(item.get("desc") or "来历不明，效力却真实无虚。"),
        "price": min(BLACK_MARKET_MAX_PRICE, max(1, int(price))),
        "quantity": 1,
        "item": copy.deepcopy(dict(item)),
        "soldTo": None,
        "soldAt": None,
    }


def create_black_market_stock(*, pills: Sequence[Mapping[str, Any]],
                              props: Sequence[Mapping[str, Any]], rng: Any | None = None,
                              seed: Any | None = None) -> list[dict[str, Any]]:
    """Generate the original 5–7 item black-market stock from current content rows."""
    rng = _rng_or_seed(rng, seed)
    medicine_pool = _require_items(BLACK_MEDICINE_NAMES, [pills])
    utility_pool = _require_items(tuple(BLACK_UTILITY_PRICES), [props])
    potential_pool = _require_items(tuple(BLACK_POTENTIAL_PRICES), [pills])
    forbidden_pool = _require_items(tuple(BLACK_FORBIDDEN_PRICES), [props])
    target_count = 5 + _random_index(rng, 3)
    selected: list[dict[str, Any]] = []

    medicine_count = 2 + _random_index(rng, 2)
    for item in _shuffle(medicine_pool, rng)[:medicine_count]:
        price = max(200_000_000, int(_number(item.get("出售价")) * 3))
        selected.append(_create_black_stock_entry(item, price, "丹药神药"))
    utility = _pick(utility_pool, rng)
    selected.append(_create_black_stock_entry(
        utility, BLACK_UTILITY_PRICES[str(utility["name"])], "诸天奇物"))

    if rng.random() < 0.35:
        potential = _pick(potential_pool, rng)
        selected.append(_create_black_stock_entry(
            potential, BLACK_POTENTIAL_PRICES[str(potential["name"])], "潜力丹药"))
    if rng.random() < 0.25:
        sign = next(item for item in forbidden_pool if item.get("name") == "轮回命签")
        selected.append(_create_black_stock_entry(
            sign, BLACK_FORBIDDEN_PRICES["轮回命签"], "禁忌之物"))
    if rng.random() < 0.08:
        tablet = next(item for item in forbidden_pool if item.get("name") == "命宫拓碑")
        selected.append(_create_black_stock_entry(
            tablet, BLACK_FORBIDDEN_PRICES["命宫拓碑"], "禁忌之物"))

    selected_names = {str(entry["displayName"]) for entry in selected}
    remainder = [item for item in _shuffle([*medicine_pool, *utility_pool], rng)
                 if str(item.get("name") or "") not in selected_names]
    while len(selected) < target_count and remainder:
        item = remainder.pop(0)
        utility_price = BLACK_UTILITY_PRICES.get(str(item.get("name") or ""))
        price = utility_price or max(200_000_000, int(_number(item.get("出售价")) * 3))
        selected.append(_create_black_stock_entry(
            item, price, "诸天奇物" if utility_price else "丹药神药"))
    return [{**entry, "id": index} for index, entry in enumerate(selected[:target_count], 1)]
