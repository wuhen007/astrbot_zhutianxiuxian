"""图鉴/楼类查询与物品来源、用途提示（纯函数，无 IO）。

对齐原版 #丹药楼/#装备楼/#功法楼 等图鉴指令与 #哪里有 来源查询：
- 楼类 = 按表分页浏览物品（名称/类型/出售价/关键效果）。
- 来源 = 炼丹配方材料 / 商店货架 / 秘境掉落池 / 坊市可直接购买等渠道反查。
- 用途 = 仅按物品说明、实际指令路由和配方给出作用与使用方法，不猜测缺失数据。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

PER_PAGE = 12


def _effect_brief(item: Mapping) -> str:
    """物品关键效果简述（有数值效果字段时展示）。"""
    keys = (
        ("exp", "修为"), ("xueqi", "血气"), ("linggen", "灵根洗炼"),
        ("biguan", "闭关"), ("gailv", "仙缘"), ("lianshen", "炼神"),
        ("potential", "潜力"), ("heart", "心神"), ("wudao", "悟道"), ("xingyun", "幸运"),
        ("yuanshen", "元神"), ("shouyuan", "寿元"), ("heartMax", "心神上限"),
        ("insight", "功法感悟"), ("daoxin", "道心"),
    )
    parts = []
    try:
        hp = float(item.get("HP") or 0)
        hp_ratio = float(item.get("HPp") or 0)
    except (TypeError, ValueError, OverflowError):
        hp, hp_ratio = 0.0, 0.0
    if hp > 1 and 0 < hp_ratio <= 1:
        parts.append(f"回血 max({int(hp)}, 最大气血×{hp_ratio:.0%})")
    elif hp > 1:
        parts.append(f"血量+{int(hp)}")
    elif 0 < hp_ratio <= 1:
        parts.append(f"回血最大气血×{hp_ratio:.0%}")
    for k, label in keys:
        v = item.get(k)
        if v in (None, 0, "", 0.0):
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv > 0:
            parts.append(f"{label}+{int(fv) if fv >= 1 else fv:g}")
    return " ".join(parts)


def item_purpose(item: Mapping) -> str:
    """Use the item's own explanation/effect fields; never invent an undocumented effect."""
    name = str(item.get("name") or "")
    if name == "定灵珠":
        return ("探灵道具：仅当灵根尚未显露时，使用后显露当前灵根；"
                "灵根已显露时不能重复使用。")
    if name == "破境丹":
        return ("突破丹药：每次实际的练气或炼体突破尝试使成功率增加 10 个百分点，"
                "并消耗 1 颗；一键突破按实际尝试次数消耗。")
    if name == "还春丹":
        try:
            hp = max(0, int(float(item.get("HP") or 0)))
            hp_ratio = max(0.0, float(item.get("HPp") or 0))
        except (TypeError, ValueError, OverflowError):
            hp, hp_ratio = 0, 0.0
        if hp > 0 and 0 < hp_ratio <= 1:
            return (f"每颗回复量取 {hp} 点与最大气血×{hp_ratio:.0%} 中的较大值，"
                    "且不超过当前缺失气血。")
    if name == "世界石":
        return ("用于开辟、演化小世界和升级小世界工坊；也用于建造败天神殿、"
                "孕育仙骨及已接入的合成配方。各玩法所需数量和前置不同。")

    description = str(item.get("desc") or item.get("description") or "").strip()
    if description:
        return description
    effect = _effect_brief(item)
    if effect:
        return effect
    category = "/".join(str(item.get(key) or "") for key in ("class", "type")
                        if str(item.get(key) or "").strip())
    return (f"物品数据未填写具体效果说明（{category}）。" if category
            else "物品数据未填写具体效果说明。")


def item_usage(
    item: Mapping,
    recipes: Sequence[Mapping] = (),
    forge_recipes: Sequence[Mapping] = (),
    synthesis_recipes: Sequence[Mapping] = (),
) -> str:
    """Return only use paths backed by the current command handlers or recipe tables."""
    name = str(item.get("name") or "未知物品")
    item_class = str(item.get("class") or "")
    item_type = str(item.get("type") or "")

    try:
        yuanshen = float(item.get("yuanshen") or 0)
    except (TypeError, ValueError, OverflowError):
        yuanshen = 0.0

    if name == "定灵珠":
        return ("探灵：灵根尚未显露时发送 #使用 定灵珠 1。"
                "已显露灵根不能重复使用；一次使用一颗。")
    if name == "破境丹":
        return ("自动生效：发送 #突破、#炼体突破 或对应的一键突破指令；"
                "每次实际突破尝试消耗 1 颗，成功率 +10 个百分点。不要用 #使用 直接服用。")
    if name == "还春丹":
        return "服用：#使用 还春丹 1。回复量以该丹药效果说明为准。"
    if name == "世界石":
        uses = [
            "开辟小世界：#开辟小世界 世界名（成仙后，首次开辟消耗 1 颗）",
            "演化已有小世界：#演化小世界（按目标等级消耗材料）",
            "升级小世界工坊：#升级小世界工坊 工坊名",
            "建造败天神殿：#建立败天神殿（需小世界、源石×20,000、世界石×15）",
            "孕育仙骨：#孕育仙骨（需五行涅槃法、生命本源满、仙王残魂×3）",
        ]

        def append_recipe_use(rows: Sequence[Mapping], label: str, command: str) -> None:
            for recipe in rows:
                if not isinstance(recipe, Mapping):
                    continue
                if not any(isinstance(material, Mapping)
                           and str(material.get("name") or "") == name
                           for material in recipe.get("materials") or []):
                    continue
                recipe_name = str(recipe.get("name") or "")
                if not recipe_name:
                    continue
                # 时光令 uses its own evaluated recipe state; the generic synthesis
                # command cannot see that state, so only expose its real handler.
                if recipe_name == "时光令":
                    uses.append("炼器配方：#参悟时光令配方 后发送 #合成时光令 1")
                else:
                    uses.append(f"{label}「{recipe_name}」：{command} {recipe_name} 1")

        append_recipe_use(recipes, "炼丹", "#炼丹")
        append_recipe_use(forge_recipes, "锻造", "#锻造")
        append_recipe_use(synthesis_recipes, "合成", "#合成")
        return "材料用途：" + "；".join(dict.fromkeys(uses))

    if item_class == "装备":
        return f"穿戴：#装备 {name}。"
    if item_class == "功法":
        return f"学习：#学习 {name}（需满足资质并持有原本）。"
    if item_class == "宝石":
        return f"镶嵌：#镶嵌 {name} 部位（须先穿戴对应装备）。"
    if item_class == "帝兵" or item_type == "帝兵":
        return f"认主：#认主 {name}（有境界与灵石门槛）。"
    if item_class == "仙宠口粮":
        return (f"喂养：#喂给仙宠 {name} 1；无出战宠且有多只寄养宠时，"
                f"用 #喂给仙宠 仙宠名 {name} 1。")
    if item_class == "道种":
        return f"点燃神火：#借助{name}点燃神火（需位于仙古秘境核心区域）。"
    if name == "幸运草":
        return "用于幸运突破：#幸运突破；持有多株时可用 #一键幸运突破，成功率提高且失败损失减半。"
    if item_type == "天药" and yuanshen > 0:
        return f"服食：#服食天药 {name}。"
    if name in {"神火丹", "九转神丹"}:
        return f"点燃神火：#服用{name}点燃神火。"
    if item_type == "性别":
        return "设置后生效：#设置性别 男 或 #设置性别 女（每个存档限设一次）。"
    if item_type == "突破":
        return "自动生效：直接发送 #突破，每次实际突破尝试消耗 1 颗。"
    if item_type == "出金率":
        return "自动生效：发送 #秘境寻宝 时由出金率系统消耗，不要用 #使用。"
    if item_type == "秘境结算":
        return (f"加速进行中的普通秘境：#使用 {name} 1；"
                "也可用 #一键消耗结算卡 自动使用能生效的结算卡。")
    if item_type == "位面坐标":
        return f"记忆位面坐标：#记坐标 位面名；使用时消耗「{name}」或支付替代灵石。"
    if item_type in {"器灵", "锻造上限"}:
        return f"使用：#使用 {name} 1（需先完成炼器师能力评测）。"
    if item_type == "探灵" and name == "定灵珠":
        return "使用：#使用 定灵珠 1。"
    if item_class == "盒子":
        return f"使用：#使用 {name} 1。"

    direct_fields = (
        "exp", "xueqi", "HP", "HPp", "linggen", "biguan", "gailv", "lianshen",
        "潜力", "potential", "wudao", "xingyun", "道心", "shouyuan", "heartMax",
        "insight", "modao",
    )
    has_direct_effect = any(item.get(key) not in (None, "", 0, 0.0) for key in direct_fields)
    direct_types = {
        "补天", "洗髓", "天资洗炼", "闭关", "凝仙", "炼神", "仙缘", "神赐",
        "魔道值", "入魔", "心神恢复", "心神上限", "功法感悟", "寿命",
    }
    if has_direct_effect or item_type in direct_types:
        return f"使用：#使用 {name} 1。"

    if item_class in {"材料", "草药"}:
        uses: list[str] = []
        for recipe in recipes:
            if not isinstance(recipe, Mapping):
                continue
            if any(isinstance(material, Mapping)
                   and str(material.get("name") or "") == name
                   for material in recipe.get("materials") or []):
                recipe_name = str(recipe.get("name") or "未命名丹方")
                uses.append(f"炼丹「{recipe_name}」：#炼丹 {recipe_name} 1")
        for recipe in forge_recipes:
            if not isinstance(recipe, Mapping):
                continue
            if any(isinstance(material, Mapping)
                   and str(material.get("name") or "") == name
                   for material in recipe.get("materials") or []):
                recipe_name = str(recipe.get("name") or "未命名图纸")
                uses.append(f"锻造「{recipe_name}」：#锻造 {recipe_name}")
        for recipe in synthesis_recipes:
            if not isinstance(recipe, Mapping):
                continue
            materials = recipe.get("materials") or []
            if any(isinstance(material, Mapping)
                   and str(material.get("name") or "") == name
                   for material in materials):
                recipe_name = str(recipe.get("name") or "未命名合成")
                uses.append(f"合成「{recipe_name}」：#合成 {recipe_name} 1")
        if uses:
            unique_uses = list(dict.fromkeys(uses))
            shown = unique_uses[:5]
            suffix = f"；另有 {len(unique_uses) - len(shown)} 种配方" if len(unique_uses) > len(shown) else ""
            return "制作原料：" + "；".join(shown) + suffix
        return "制作材料：查看 #丹药配方、#锻造图纸或 #合成图鉴；当前没有可确认的制作配方。"

    return "当前物品数据没有配置可确认的使用指令；请按物品说明或对应玩法图鉴操作。"


def catalog_page(
    items: Sequence[Mapping], page: int, per_page: int = PER_PAGE
) -> tuple[list[dict], int, int]:
    """楼类分页：返回 (当前页条目, 总页数, 修正页码)。"""
    per_page = max(1, int(per_page))
    pages = max(1, (len(items) + per_page - 1) // per_page)
    page = min(max(1, page), pages)
    start = (page - 1) * per_page
    cur = []
    for it in items[start : start + per_page]:
        if not isinstance(it, Mapping) or not it.get("name"):
            continue
        cur.append({
            "name": str(it["name"]),
            "class": str(it.get("class", "") or ""),
            "type": str(it.get("type", "") or ""),
            "price": int(it.get("出售价", 0) or 0),
            "rarity": it.get("稀有度", ""),
            "effect": _effect_brief(it),
            "desc": str(it.get("desc", "") or ""),
        })
    return cur, pages, page


def where_to_get(
    item_name: str,
    recipes: Sequence[Mapping],
    shop_names: set[str],
    drop_pool_names: set[str],
    *,
    forge_recipes: Sequence[Mapping] = (),
    extra_sources: Sequence[tuple[str, Any]] = (),
    box_rows: Sequence[Mapping] = (),
) -> list[str]:
    """反查实际接入的物品来源，并把配置了但未接通的盒子奖池单独标明。"""
    outs: list[str] = []
    def add(source: str) -> None:
        if source and source not in outs:
            outs.append(source)
    for r in recipes:
        if not isinstance(r, Mapping):
            continue
        for m in r.get("materials") or []:
            if isinstance(m, Mapping) and str(m.get("name") or "") == item_name:
                add(f"炼丹材料：「{r.get('name') or '未命名丹方'}」配方需要")
                break
    if item_name in shop_names:
        add("坊市：#商店 有售")
    if item_name in drop_pool_names:
        add("秘境探索：#秘境寻宝 随机掉落")
        add("沉迷秘境：#沉迷秘境 结算掉落")
    # 产物流：该物品是某配方产物
    for r in recipes:
        if isinstance(r, Mapping) and str(r.get("name") or "") == item_name:
            add("炼丹产物：可直接 #炼丹")
            break
    for r in forge_recipes:
        if not isinstance(r, Mapping):
            continue
        for material in r.get("materials") or []:
            if isinstance(material, Mapping) and str(material.get("name") or "") == item_name:
                add(f"锻造材料：「{r.get('name') or '未命名图纸'}」图纸需要")
                break
        if str(r.get("name") or "") == item_name:
            add("锻造产物：可查看 #锻造图纸 并使用 #锻造 制作")
    for label, rows in extra_sources:
        if _has_named_item(rows, item_name):
            add(label)
    for box in box_rows:
        if not isinstance(box, Mapping) or not isinstance(box.get("contents"), list):
            continue
        box_name = str(box.get("name") or "未命名盒子")
        for outcome in box["contents"]:
            if not isinstance(outcome, Mapping):
                continue
            items = outcome.get("items")
            if not isinstance(items, list) or not any(
                    isinstance(item, Mapping) and str(item.get("name") or "") == item_name
                    for item in items):
                continue
            try:
                rate = float(outcome.get("rate") or 0)
            except (TypeError, ValueError):
                rate = 0.0
            chance = f"，该奖项档概率约 {rate:.0%}" if rate > 0 else ""
            add(f"盒子配置奖池：「{box_name}」{chance}（当前通用开盒未接通）")
    return outs or ["暂无已知渠道：可试试 #商店 搜索或向道友收购。"]


def _has_named_item(rows: Any, item_name: str) -> bool:
    if isinstance(rows, Mapping):
        return str(rows.get("name") or "") == item_name
    if isinstance(rows, Sequence) and not isinstance(rows, (str, bytes)):
        return any(_has_named_item(row, item_name) for row in rows)
    return False
