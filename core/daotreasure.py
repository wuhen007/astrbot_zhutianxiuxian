"""大道炼器 / 文明大道至宝（W8-C3，纯函数无 IO）。

原版取证：`apps/duanzao/DaoTreasure.js`（702 行 / 15 条 rule）、
`model/daoTreasure.js`（584 行 / 状态机）、`model/realmEventClock.js`。

落地口径：
- 全服 `{project, treasure, invites}` 挂 `calamity_state["daotreasure"]`，玩家状态挂 `ext["dt"]`；
  不改表、不注册第三轨、不引入 cron（沿用 `era.years_total` 惰性推进）。
- 世界年 = `era` 的 `years_total`。原版 `((epoch-1)*5+index)*10000+years` 与本移植
  五时代 × 10000 年线性时间线**完全等价**，故直接取总年数。
- 50_000 年 / 5 阶段，每阶段需 ≥3 人镇守；第 5 阶段只能打镜像。
- 燃料在点炉前一次性收齐；阶段本身不耗材料。

shortcut（与原版差异，写清楚便于以后升级）：
1. `#大道至宝` 已被 W7-5a「彼岸铸宝」占用，本批改用 `#大道权柄`（别名 `#文明至宝`）。
2. 原版要求 `炉阶∈{混沌炉,造化仙炉}` + `炉火=道火` + `炼器功法=无上炼器道/熟练度100`；
   C4 锻炉落地后由 `duanzao.gate()` 回填这三项（见 `open_forge`）；未建档的旧存档
   仍回退「炼器师职业等级 ≥20（炉火纯青）」，避免卡死 C3 已有进度。
3. 大道至宝使用原版固定 +1e12（最终加算）、套装乘区加法 +300、暴击 0；
   完整度仅用于本体 / 权柄状态，不缩放属性。领取入纳戒，装备本人本体后生效。
4. 原版「永寂之界复活 / 指定命格表 / 小世界升格大道界」依赖三套本移植没有的外部系统，
   折算为：清寿元救援倒计时 + 道伤 + 渡劫损耗、按 `item/命格词条` 换整条快照、
   记 `dao_world` 旗标（由战斗装配消费，不留无消费者的死字段）。
5. 原版 redis 60 秒改命邀请改用全服 `invites` + 时间戳；无 Promise 串行锁、
   无 cron 成器发放（改由 `#大道权柄` 主动触发），无全服广播。
6. 器劫失败**不降阶也不扣血**（原版同样如此，规划稿「失败降阶」是取证错误）。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import random
import time
from collections.abc import Mapping
from typing import Any

from . import gongfa_teaching

WORLD_KEY = "daotreasure"
EXT_KEY = "dt"

FORGE_YEARS = 50_000
STAGE_YEARS = 10_000
EPOCH_YEARS = 50_000
MAX_ORIGIN = 12
EPOCH_RECOVERY = 4
GUARD_TARGET = 3
INVITE_SECONDS = 60.0

# (阶段名, 绑定的权柄/本体)
STAGES: tuple[tuple[str, str], ...] = (
    ("熔薪", "本体"), ("铸胚", "生死"), ("铭权", "命运"),
    ("养道", "万法"), ("渡劫", "世界"),
)
AUTHORITIES: tuple[str, ...] = ("生死", "命运", "万法", "世界")
REPAIR_TARGETS: tuple[str, ...] = ("本体", *AUTHORITIES)
TECH_TYPES: tuple[str, ...] = ("攻伐", "护道", "轮回", "悟道")

FUEL: dict[str, int] = {
    "众生念力": 1000, "鸿蒙道火": 100, "界核": 50, "宇宙核心": 10,
}
FUEL_SCORE: dict[str, int] = {
    "众生念力": 1, "鸿蒙道火": 10, "界核": 20, "宇宙核心": 100,
}
REPAIR_COST: dict[str, int] = {
    "众生念力": 200, "鸿蒙道火": 20, "界核": 10, "宇宙核心": 2,
}

# 原版 APTITUDE_EVALUATIONS（DaoTreasure.js:51-64），由高到低 10 级
APTITUDES: dict[str, str] = {
    "无演无尽": "亘古绝今从未有，演尽诸天万界，已超脱天道束缚",
    "万古无双": "横推古今未来无对手，为修道而生，为应劫而至",
    "绝世天骄": "惊才绝艳，具备帝姿，注定成为一个时代的主角",
    "旷世奇才": "万年难遇，放眼九天十地亦难寻其一",
    "天纵之资": "天赋异禀，足以比肩上古大教最杰出的传人",
    "超凡资质": "资质超凡，道基之上已有异象显化",
    "平庸之资": "资质平平，尚需以岁月与心志弥补",
    "先天不足": "先天有缺，修炼事倍功半",
    "天弃之人": "被天道抛弃，每一步修行皆有劫难",
    "生而愚痴": "识海混沌，修行之路极其艰难",
}
APTITUDE_MULT: dict[str, float] = {
    "无演无尽": 0.30, "万古无双": 0.24, "绝世天骄": 0.18, "旷世奇才": 0.13,
    "天纵之资": 0.09, "超凡资质": 0.05, "平庸之资": 0.0, "先天不足": -0.05,
    "天弃之人": -0.10, "生而愚痴": -0.15,
}
COST_LIFE, COST_FATE, COST_APT = 6, 3, 3
COST_APT_TOP, COST_TECH, COST_WORLD = 6, 8, 12

# model/daoTreasure.js::createDaoTreasureItem; fixed stats are added after all multipliers.
FLAT_ALL, RATIO_ALL, BAO_FLAT = 1_000_000_000_000, 300.0, 0.0
ITEMS_KEY = "dao_treasure_items"


def _ok(msg: str, delta: dict[str, int] | None = None) -> tuple[bool, str, dict[str, int]]:
    return True, msg, dict(delta or {})


def _no(msg: str) -> tuple[bool, str, dict[str, int]]:
    return False, msg, {}


# ── 状态 ────────────────────────────────────────────────────────────────────
def world_of(calamity: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = (calamity or {}).get(WORLD_KEY) if isinstance(calamity, Mapping) else None
    w = dict(raw) if isinstance(raw, Mapping) else {}
    w.setdefault("project", None)
    w.setdefault("treasure", None)
    w.setdefault("invites", {})
    w.setdefault("history", [])
    w.setdefault("gongfa_registry", [])
    for key in ("invites",):
        if not isinstance(w[key], dict):
            w[key] = {}
    if not isinstance(w["history"], list):
        w["history"] = []
    # 根注册表是当前唯一数据源；把旧的至宝内嵌注册表并进来，避免旧档
    # 在根注册表为空或已有同名条目时被覆盖。根定义优先于旧定义。
    root_gongfa = (calamity or {}).get(gongfa_teaching.DYNAMIC_GONGFA_KEY) \
        if isinstance(calamity, Mapping) else None
    w[gongfa_teaching.DYNAMIC_GONGFA_KEY] = gongfa_teaching.merge_gongfa_rows(
        root_gongfa, w.get("gongfa_registry"))
    from . import ownway
    w[ownway.DYNAMIC_BATTLE_SKILL_KEY] = list(
        (calamity or {}).get(ownway.DYNAMIC_BATTLE_SKILL_KEY) or []) \
        if isinstance(calamity, Mapping) else []
    return w


def set_world(calamity: dict[str, Any], w: Mapping[str, Any]) -> None:
    world = dict(w)
    from . import ownway
    ownway.merge_dynamic_battle_skills(
        calamity, world.pop(ownway.DYNAMIC_BATTLE_SKILL_KEY, []) or [])
    old = calamity.get(WORLD_KEY)
    old = old if isinstance(old, Mapping) else {}
    # 保留根表已有定义，并迁移旧嵌套数据与本次操作新添的功法。这里同时
    # 回写根表供全服消费者读取、保留嵌套副本供旧存档兼容。
    registry = gongfa_teaching.merge_gongfa_rows(
        calamity.get(gongfa_teaching.DYNAMIC_GONGFA_KEY),
        old.get("gongfa_registry"), world.get("gongfa_registry"))
    calamity[gongfa_teaching.DYNAMIC_GONGFA_KEY] = registry
    world["gongfa_registry"] = registry
    calamity[WORLD_KEY] = world


def _player(doc: Any) -> dict[str, Any]:
    st = doc.ext.get(EXT_KEY)
    st = dict(st) if isinstance(st, Mapping) else {}
    legacy = doc.ext.get("daotreasure")
    if isinstance(legacy, Mapping):
        for key in ("owned", "authority", "aptitude", "technique", "dao_world"):
            if key not in st and legacy.get(key):
                st[key] = legacy[key]
    legacy_aptitude = doc.ext.get("legacy_aptitude")
    if not st.get("aptitude") and isinstance(legacy_aptitude, Mapping):
        st["aptitude"] = str(legacy_aptitude.get("name") or "")
    if not st.get("owned"):
        legacy_source = doc.ext.get("legacy_source")
        legacy_source = legacy_source if isinstance(legacy_source, Mapping) else {}
        equipment = doc.ext.get("equipment")
        equipment = equipment if isinstance(equipment, Mapping) else {}
        slot = equipment.get("至宝")
        slot_name = _equipment_name(slot)
        slot_owner = (slot.get("绑定者") or slot.get("author_name") or slot.get("ownerId") or "") \
            if isinstance(slot, Mapping) else ""
        legacy_name = (str(legacy_source.get("当前大道至宝") or "").strip()
                       or str(legacy_source.get("大道至宝") or "").strip())
        if slot_name and is_item(slot) and str(slot_owner or doc.uid) == str(doc.uid):
            st["owned"] = slot_name
            st["owner_id"] = str(doc.uid)
        elif legacy_name and legacy_name != "永恒仙图":
            st["owned"] = legacy_name
            st["owner_id"] = str(doc.uid)
    st.setdefault("owned", "")
    st.setdefault("authority", "")
    st.setdefault("aptitude", "")
    st.setdefault("technique", None)
    st.setdefault("dao_world", "")
    st.setdefault("traces", 0)
    st.setdefault("contribution", 0)
    st.setdefault("rewrites", [])
    return st


def _save(doc: Any, st: Mapping[str, Any]) -> None:
    doc.ext[EXT_KEY] = dict(st)


def _equipment_name(value: Any) -> str:
    return str(value.get("name") or "") if isinstance(value, Mapping) else str(value or "")


def is_item(item: Any) -> bool:
    return isinstance(item, Mapping) and bool(item.get("大道至宝本体")
                                             or item.get("品阶") == "大道至宝")


def is_bound_to(item: Any, uid: str) -> bool:
    if not is_item(item) or item.get("先天投影截止"):
        return False
    owner = item.get("绑定者") or item.get("author_name") or item.get("ownerId")
    return bool(owner) and str(owner) == str(uid)


def create_item(treasure: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the original item fields; the inventory stores its canonical name separately."""
    owner = str(treasure.get("owner_id") or treasure.get("ownerId") or "")
    return {
        "id": 39_000_001, "name": str(treasure.get("name") or ""),
        "class": "装备", "type": "至宝", "品阶": "大道至宝", "大道至宝本体": True,
        "author_name": owner, "绑定者": owner,
        "固定全属性": FLAT_ALL, "全属性倍率加成": RATIO_ALL,
        "atk": 0, "def": 0, "HP": 0, "bao": BAO_FLAT, "全属性": 0,
        "出售价": 0, "pinji": 6, "稀有度": 10, "数量": 1,
        "islockd": 1, "不可交易": True,
        "完整度": int(treasure.get("integrity", 100) or 0),
        "成器世界年": int(treasure.get("completed_year")
                          or treasure.get("completedWorldYear") or 0),
    }


def item_card(doc: Any, name: str) -> dict[str, Any] | None:
    """Resolve owner-scoped civilization and imported DAO bodies without a public registry."""
    name = str(name or "")
    st = _player(doc)
    if name and str(st.get("owned") or "") == name:
        owner = str(st.get("owner_id") or doc.uid)
        if owner != str(doc.uid):
            return None
        card = create_item({"name": name, "owner_id": owner,
                            "integrity": doc.ext.get("dt_integrity", 100),
                            "completed_year": st.get("completed_year", 0)})
        if st.get("display_name"):
            card["自定义名称"] = str(st["display_name"])
        return card
    cards = doc.ext.get(ITEMS_KEY)
    card = cards.get(name) if isinstance(cards, Mapping) else None
    if is_bound_to(card, str(doc.uid)):
        return dict(card)
    return None


def equipped_item(doc: Any, item_lookup: Any = None) -> dict[str, Any] | None:
    equipment = doc.ext.get("equipment")
    value = equipment.get("至宝") if isinstance(equipment, Mapping) else None
    name = _equipment_name(value)
    if not name:
        return None
    card = item_card(doc, name)
    if card is None:
        from . import xtzb
        card = xtzb.eternal_item_card(doc, name)
    if card is None and isinstance(value, Mapping):
        card = dict(value)
    if card is None and item_lookup is not None:
        get = item_lookup.get if hasattr(item_lookup, "get") else item_lookup
        card = get(name)
    return dict(card) if is_bound_to(card, str(doc.uid)) else None


def claim_treasure(doc: Any, inventory: Mapping[str, int], w: dict[str, Any],
                   years_total: int) -> tuple[bool, str, dict[str, int]]:
    """Deliver once, including old delivered markers that never received an inventory item."""
    t = w.get("treasure")
    if not isinstance(t, dict) or str(t.get("owner_id")) != str(doc.uid):
        return _ok(treasure_panel(doc, w, years_total))
    st = _player(doc)
    delivery = t.get("delivery")
    status = delivery.get("status") if isinstance(delivery, Mapping) else delivery
    delta: dict[str, int] = {}
    if status == "pending" or not st.get("inventory_delivered"):
        name = str(t.get("name") or "")
        equipment = doc.ext.get("equipment")
        equipped = _equipment_name(equipment.get("至宝")) if isinstance(equipment, Mapping) else ""
        if name and equipped != name and int(inventory.get(name, 0) or 0) <= 0:
            delta[name] = 1
        st["owned"] = name
        st["owner_id"] = str(doc.uid)
        st["inventory_delivered"] = True
        _save(doc, st)
        t["delivery"] = "delivered"
    sync_treasure(doc, w)
    return _ok(treasure_panel(doc, w, years_total), delta)


def epoch_of(years_total: int) -> int:
    return 1 + max(0, int(years_total)) // EPOCH_YEARS


def _new_project(doc: Any, name: str, years_total: int) -> dict[str, Any]:
    return {
        "name": name,
        "owner_id": str(doc.uid), "owner_name": doc.name or doc.uid[:8],
        "status": "gathering",
        "created_year": int(years_total), "start_year": 0,
        "stage_index": 0,
        "fuel": {k: 0 for k in FUEL},
        "contributors": {},
        "stages": [{"name": s[0], "authority": s[1], "guardians": [],
                    "closed": False, "complete": False} for s in STAGES],
        "completed_year": 0,
    }


def advance(w: dict[str, Any], years_total: int, now: float | None = None) -> list[str]:
    """惰性推进状态机：按当前世界年关阶段 / 成器 / 补算本源。返回事件文案。"""
    notes: list[str] = []
    years = max(0, int(years_total))
    clock = time.time() if now is None else float(now)
    p = w.get("project")
    if isinstance(p, dict) and p.get("status") == "forging":
        start = int(p.get("start_year") or 0)
        target = min(len(STAGES), max(0, (years - start) // STAGE_YEARS))
        stages = p.get("stages") or []
        while int(p.get("stage_index") or 0) < target:
            i = int(p["stage_index"])
            if i < len(stages):
                row = stages[i]
                row["closed"] = True
                row["complete"] = len(row.get("guardians") or []) >= GUARD_TARGET
                notes.append(f"【{row['name']}】阶段闭合：镇守 {len(row.get('guardians') or [])}/3，"
                             f"{'完整' if row['complete'] else '残缺'}")
            p["stage_index"] = i + 1
        if int(p["stage_index"]) >= len(STAGES):
            done = sum(1 for s in stages if s.get("complete"))
            auth = {s.get("authority"): ("完整" if s.get("complete") else "残缺")
                    for s in stages if s.get("authority") != "本体"}
            t = {
                "name": p["name"], "owner_id": p["owner_id"], "owner_name": p["owner_name"],
                "completed_year": years, "completed_epoch": epoch_of(years),
                "integrity": done * 20,
                "body": "完整" if stages and stages[0].get("complete") else "残缺",
                "authorities": auth,
                "origin": MAX_ORIGIN, "last_recovery_epoch": epoch_of(years),
                "uses": {}, "ultimate_technique": None, "dao_world": None,
                "delivery": "pending",
            }
            w["treasure"] = t
            p["status"] = "completed"
            p["completed_year"] = years
            notes.append(f"【大道至宝·{t['name']}】出世！完整度 {t['integrity']}%，"
                         f"器主 {t['owner_name']} 可发 #大道权柄 领取。")
    t = w.get("treasure")
    if isinstance(t, dict):
        ep = epoch_of(years)
        last = int(t.get("last_recovery_epoch") or 1)
        if ep > last:
            t["origin"] = min(MAX_ORIGIN, int(t.get("origin") or 0)
                              + (ep - last) * EPOCH_RECOVERY)
            t["last_recovery_epoch"] = ep
            notes.append(f"【文明本源】跨 {(ep - last)} 纪元恢复，现 {t['origin']}/{MAX_ORIGIN}。")
    for uid, inv in list((w.get("invites") or {}).items()):
        if float(inv.get("exp") or 0) <= clock:
            w["invites"].pop(uid, None)
    return notes


# ── 校验 ────────────────────────────────────────────────────────────────────
def _owner_ok(doc: Any, w: Mapping[str, Any]) -> str | None:
    t = w.get("treasure")
    if not isinstance(t, dict):
        return "诸天尚无文明大道至宝出世。"
    st = _player(doc)
    if str(t.get("owner_id")) != str(doc.uid) or not st.get("owned"):
        return f"唯有器主【{t.get('owner_name')}】且已领取【{t.get('name')}】方能役使大道。"
    return None


def _authority_ok(doc: Any, w: Mapping[str, Any], key: str) -> str | None:
    err = _owner_ok(doc, w)
    if err:
        return err
    t = w["treasure"]
    equipped = equipped_item(doc)
    if not equipped or equipped.get("name") != t.get("name"):
        return f"需先将【{t.get('name')}】装备至至宝槽位，方可行使大道权柄。"
    if t.get("authorities", {}).get(key) != "完整":
        return f"【{key}】权柄残缺，请先 #修复大道权柄 {key}。"
    return None


def _spend(w: dict[str, Any], cost: int, use_key: str | None = None) -> str | None:
    t = w.get("treasure")
    if not isinstance(t, dict):
        return "诸天尚无文明大道至宝出世。"
    if use_key and (t.get("uses") or {}).get(use_key):
        return "这件大道至宝已经用过此等大道伟力（每件仅一次）。"
    if int(t.get("origin") or 0) < cost:
        return f"文明本源不足，当前 {int(t.get('origin') or 0)}/{MAX_ORIGIN} 点（需 {cost}）。"
    t["origin"] = int(t["origin"]) - cost
    if use_key:
        t.setdefault("uses", {})[use_key] = {"cost": cost, "year": t.get("completed_year")}
    return None


# ── 面板 / 帮助 ─────────────────────────────────────────────────────────────
def forge_panel(w: Mapping[str, Any], years_total: int) -> str:
    p = w.get("project")
    cur = epoch_of(years_total)
    lines = [f"【大道熔炉】世界年 {_format_game_number(years_total)}（第 {cur} 纪元）",
             f"历法：五阶段 × {_format_game_number(STAGE_YEARS)} 年 = {_format_game_number(FORGE_YEARS)} 年成器；每阶段需 ≥{GUARD_TARGET} 人镇守。"]
    if not isinstance(p, dict):
        lines.append("大道炉尚未立起。开铸条件见 #大道炼器规则，先由炼器师 #开铸大道至宝 名。")
        return "\n".join(lines)
    lines.append(f"工程【{p.get('name')}】｜器主 {p.get('owner_name')}｜状态 {p.get('status')}")
    if p.get("status") == "gathering":
        for k, need in FUEL.items():
            lines.append(f"　{k}：{int((p.get('fuel') or {}).get(k, 0))}/{need}")
        lines.append("四种燃料齐备即自动点炉（#献祭文明 材料*数）。")
    elif p.get("status") == "forging":
        idx = int(p.get("stage_index") or 0)
        elapsed = max(0, years_total - int(p.get("start_year") or 0))
        lines.append(f"　已历 {_format_game_number(elapsed)}/{_format_game_number(FORGE_YEARS)} 世界年，当前阶段 {idx + 1}/5"
                     f"（{STAGES[min(idx, 4)][0]}）")
        for i, s in enumerate(p.get("stages") or []):
            mark = "✔完整" if s.get("complete") else ("✘残缺" if s.get("closed") else "进行中")
            lines.append(f"　{i + 1}. {s.get('name')}（{s.get('authority')}）："
                         f"镇守 {len(s.get('guardians') or [])}/3　{mark}")
        lines.append("第 5 阶段【渡劫】不接受镇守，须 #渡大道器劫 胜过大道路化身。")
    else:
        lines.append(f"　已于世界年 {_format_game_number(int(p.get('completed_year') or 0))} 成器。")
    if w.get("history"):
        lines.append("近期：" + "；".join(str(x) for x in w["history"][-3:]))
    return "\n".join(lines)


def treasure_panel(doc: Any, w: dict[str, Any], years_total: int) -> str:
    t = w.get("treasure")
    if not isinstance(t, dict):
        return "文明大道至宝尚未出世。发 #大道炼器 查看熔炉进度。"
    st = _player(doc)
    display = st.get("display_name") if str(t.get("owner_id")) == str(doc.uid) else ""
    lines = [
        f"【文明大道至宝 · {display or t.get('name')}】",
        f"本名：{t.get('name')}｜固定三维各 +{_format_game_number(FLAT_ALL)}（最终加算）｜套装层全属性倍率 +{RATIO_ALL:g}",
        "完整度不缩放本体属性；无额外暴击属性，装备本人本体后生效。",
        f"器主：{t.get('owner_name')}｜成器世界年 {_format_game_number(int(t.get('completed_year') or 0))}",
        f"本体：{t.get('body')}｜完整度 {int(t.get('integrity') or 0)}%",
        "权柄：" + "、".join(f"{k} {v}" for k, v in (t.get("authorities") or {}).items()),
        f"文明本源：{int(t.get('origin') or 0)}/{MAX_ORIGIN}（每纪元恢复 {EPOCH_RECOVERY}）",
    ]
    if str(t.get("owner_id")) == str(doc.uid):
        lines.append(f"已领取：{'是' if st.get('owned') else '否（再发一次本指令即可）'}"
                     f"｜敕令权柄：{st.get('authority') or '未设'}")
        lines.append(f"天资：{st.get('aptitude') or '未重塑'}｜终极功法："
                     f"{(st.get('technique') or {}).get('name') if isinstance(st.get('technique'), dict) else '未推演'}"
                     f"｜大道界：{st.get('dao_world') or '未开辟'}")
        lines.append(f"文明道痕 {int(st.get('traces') or 0)}｜薪火贡献 "
                     f"{int(st.get('contribution') or 0)}｜改写记录 {len(st.get('rewrites') or [])}")
    return "\n".join(lines)


def help_text() -> str:
    return "\n".join([
        "【大道炼器 · 指令一览】",
        "#大道炼器 / #大道炼器规则 / #大道炼器帮助　熔炉进度与全部规则",
        "#开铸大道至宝 名　炼器师立炉（1-10 字，全服唯一）",
        "#献祭文明 材料*数　投入四种燃料：众生念力1000 / 鸿蒙道火100 / 界核50 / 宇宙核心10",
        "#镇守大道炉　前四阶段各留一道文明道痕（每阶段需 3 人）",
        "#渡大道器劫　第五阶段打自身镜像，胜者计为镇守",
        "#大道权柄（别名 #文明至宝）　领取成器 + 完整度 / 权柄 / 本源面板",
        "#大道至宝改名 名　改器名（填本名可复原）",
        "#敕令大道 生死|命运|万法|世界　选定战斗开场权柄",
        "#修复大道权柄 本体|生死|命运|万法|世界　耗燃料补残缺、完整度 +20",
        "#改写生死 [目标]　耗 6 本源，消寿元救援倒计时 / 道伤 / 渡劫损耗",
        "#改写命格 命格名 [目标]　耗 3 本源，换整条命格快照",
        "#重塑天资 十级天资名 [目标]　耗 3 本源（无演无尽 6），改天资等级与评价",
        "#同意大道改命　他人在 60 秒内确认改命邀请",
        "#推演终极功法 名 [攻伐|护道|轮回|悟道]　耗 8 本源，每件至宝一次",
        "#开辟大道界 名　耗 12 本源，每件至宝一次",
        "注：原版 #大道至宝 已被本插件「彼岸铸宝」占用，此处改名为 #大道权柄。",
    ])


def rules_text() -> str:
    return "\n".join([
        "【大道炼器 · 规则】",
        "1. 开铸：职业=炼器师、权柄境界≥22（祭道）、职业等级≥20（炉火纯青）。"
        "原版还要求混沌炉/造化仙炉 + 道火 + 无上炼器道 100 熟练度，本移植 C4 前折算为职业等级。",
        f"2. 燃料：四种一次性收齐，齐备自动点炉；每阶段 {_format_game_number(STAGE_YEARS)} 世界年，"
        f"共 {_format_game_number(FORGE_YEARS)} 年（= 一整轮五时代 ≈ 现实 100 小时）。",
        f"3. 镇守：前四阶段每阶段 ≥{GUARD_TARGET} 人，闭合时判定完整；"
        "少一人则对应权柄残缺、完整度 -20%。第五阶段须胜镜像。",
        "4. 器劫：敌方 = 己方攻击 ×(1.05+权柄×0.005)、防御 ×0.9、血量 ×1.25；"
        "失败无任何惩罚、可无限重试；同一人胜利后不可重复渡劫。",
        f"5. 本源：成器 {MAX_ORIGIN} 点，每跨一纪元恢复 {EPOCH_RECOVERY} 点（懒计算，上限 {MAX_ORIGIN}）。"
        "改命 6/3/3（无演无尽 6）、终极功法 8（一次）、大道界 12（一次）。",
        "6. 改命他人：@目标 后须由对方 60 秒内发 #同意大道改命；改自己立即生效。",
        f"7. 三维：本体装备后固定各 +{_format_game_number(FLAT_ALL)}（最终加算），套装层加法 +{RATIO_ALL:g}；"
        "完整度不缩放属性，不提供额外暴击。",
        "8. 权柄需「完整」方能敕令生效：生死=复活、命运=必暴、万法=增伤、世界=减伤。",
        "shortcut：未做全服广播 / 10 分钟 cron 发放 / Promise 串行锁 / 梦幻权柄旁路。",
    ])


def materials_text() -> str:
    return "\n".join([
        "【文明薪火 · 四种燃料】",
        *[f"{k}：目标 {v}（献祭权重 {FUEL_SCORE[k]}/份）" for k, v in FUEL.items()],
        "修复权柄另需：" + "、".join(f"{k}×{v}" for k, v in REPAIR_COST.items()),
        "获取：秘境结算 12% 概率成批投放；界核 / 宇宙核心 / 鸿蒙道火 亦可用愿鳞兑换。",
    ])


# ── 玩法 ────────────────────────────────────────────────────────────────────
def open_forge(doc: Any, name: str, w: dict[str, Any], years_total: int
               ) -> tuple[bool, str, dict[str, int]]:
    name = (name or "").strip()
    if not (1 <= len(name) <= 10) or any(c in name for c in "\r\n<>"):
        return _no("至宝名称需为 1 至 10 个字符，且不可包含换行或尖括号。")
    if isinstance(w.get("treasure"), dict):
        return _no(f"大道至宝【{w['treasure'].get('name')}】已经出世，诸天不容第二件同阶之器。")
    p = w.get("project")
    if isinstance(p, dict) and p.get("status") != "completed":
        return _no(f"大道炉已由 {p.get('owner_name')} 立下，当前正在炼制【{p.get('name')}】。")
    from . import authority as auth_mod
    if str(doc.ext.get("occupation") or "") != "炼器师":
        return _no("唯有炼器师能够立下大道熔炉。")
    if auth_mod.authority_of(doc) < 22:
        return _no("开铸大道至宝需要达到祭道境（权柄境界 ≥22）。")
    # W8-C4 回填：锻炉落地后走原版三项校验（炉阶/炉火/无上炼器道熟练度），
    # 未建档的旧存档仍回退职业等级 ≥20，避免卡死 C3 已有进度。
    try:
        from . import duanzao as _dzl
        gate_ok, gate_msg, strict = _dzl.gate(doc)
    except Exception:
        gate_ok, gate_msg, strict = True, "", False
    if strict:
        if not gate_ok:
            return _no(gate_msg)
    elif int(doc.ext.get("occupation_level") or 0) < 20:
        return _no("需将炼器之道修至「炉火纯青」（职业等级 ≥20），方能承受文明炉火。")
    w["project"] = _new_project(doc, name, years_total)
    w.setdefault("history", []).append(f"世界年 {_format_game_number(years_total)}：{doc.name or doc.uid[:8]} 立炉【{name}】")
    w["history"] = w["history"][-10:]
    return _ok(f"【大道熔炉·{name}】立炉成功！\n" + forge_panel(w, years_total))


def _parse_fuel(arg: str) -> tuple[str, int] | None:
    raw = (arg or "").strip().replace("×", "*").replace("x", "*")
    if "*" not in raw:
        return None
    name, _, num = raw.rpartition("*")
    name = name.strip()
    try:
        n = int(num.strip())
    except ValueError:
        return None
    if name not in FUEL or n <= 0:
        return None
    return name, n


def contribute(doc: Any, inv: Mapping[str, int], arg: str, w: dict[str, Any],
               years_total: int, now: float) -> tuple[bool, str, dict[str, int]]:
    p = w.get("project")
    if not isinstance(p, dict) or p.get("status") != "gathering":
        return _no("当前没有正在募集薪火的大道熔炉。")
    parsed = _parse_fuel(arg)
    if not parsed:
        return _no("格式：#献祭文明 众生念力*100（四种燃料见 #大道炼器规则）")
    name, amount = parsed
    have = int(inv.get(name, 0) or 0)
    if have <= 0:
        return _no(f"纳戒中没有【{name}】。")
    need = int(FUEL[name]) - int((p.get("fuel") or {}).get(name, 0) or 0)
    accepted = min(have, amount, max(0, need))
    if accepted <= 0:
        return _no(f"【{name}】已集满 {FUEL[name]}，无需再献。")
    p.setdefault("fuel", {})[name] = int(p["fuel"].get(name, 0) or 0) + accepted
    c = p.setdefault("contributors", {}).setdefault(str(doc.uid), {"name": doc.name or doc.uid[:8],
                                                                   "total": 0, "fuel": {}})
    c["total"] = int(c.get("total") or 0) + accepted * FUEL_SCORE[name]
    c["fuel"][name] = int((c.get("fuel") or {}).get(name, 0) or 0) + accepted
    st = _player(doc)
    if not int(st.get("contribution") or 0):
        st["traces"] = int(st.get("traces") or 0) + 1       # 首次献祭 +1 文明道痕
    st["contribution"] = int(st.get("contribution") or 0) + accepted * FUEL_SCORE[name]
    _save(doc, st)
    lines = [f"献祭【{name}】×{accepted}，文明薪火贡献 +{accepted * FUEL_SCORE[name]}。"]
    ready = all(int((p["fuel"]).get(k, 0) or 0) >= v for k, v in FUEL.items())
    if ready:
        p["status"] = "forging"
        p["start_year"] = int(years_total)
        p["stage_index"] = 0
        w.setdefault("history", []).append(f"世界年 {_format_game_number(years_total)}：薪火齐备，大道炉点燃")
        lines.append("四种燃料齐备，大道炉点燃！此后按世界年推进五阶段。")
    lines.append(forge_panel(w, years_total))
    return _ok("\n".join(lines), {name: -accepted})


def guard_forge(doc: Any, w: dict[str, Any], years_total: int, now: float
                ) -> tuple[bool, str, dict[str, int]]:
    p = w.get("project")
    if not isinstance(p, dict) or p.get("status") != "forging":
        return _no("大道炉尚未点燃，先集齐四种燃料。")
    idx = int(p.get("stage_index") or 0)
    if idx >= 4:
        return _no("第五阶段【渡劫】不接受镇守，请发 #渡大道器劫。")
    stages = p.get("stages") or []
    row = stages[idx]
    guards = row.setdefault("guardians", [])
    if str(doc.uid) in guards:
        return _no(f"你已在【{row['name']}】阶段留下文明道痕。")
    guards.append(str(doc.uid))
    st = _player(doc)
    st["traces"] = int(st.get("traces") or 0) + 1
    _save(doc, st)
    return _ok(f"【{row['name']}】阶段镇守成功：{len(guards)}/{GUARD_TARGET} 人。"
               + ("　本阶段已稳固。" if len(guards) >= GUARD_TARGET else "　尚需更多道友。")
               + f"｜文明道痕 {st['traces']}")


def tribulation(doc: Any, w: dict[str, Any], years_total: int, stats: Any,
                rng: random.Random, now: float) -> tuple[bool, str, dict[str, int]]:
    from . import authority as auth_mod
    from . import battle
    p = w.get("project")
    if not isinstance(p, dict) or p.get("status") != "forging":
        return _no("大道炉尚未点燃。")
    idx = int(p.get("stage_index") or 0)
    if idx != 4:
        return _no("大道器劫只在第五阶段【渡劫】开放。")
    row = (p.get("stages") or [])[4]
    guards = row.setdefault("guardians", [])
    if str(doc.uid) in guards:
        return _no("你已击破本纪元的大道化身，无需重复渡劫。")
    auth = auth_mod.authority_of(doc)
    me = battle.Unit(doc.name or doc.uid[:8], int(stats.atk), int(stats.defense),
                     int(stats.hp), float(stats.bao), speed=int(getattr(stats, "speed", 100)),
                     crit_damage=getattr(stats, "crit_damage", None),
                     action_bar=int(getattr(stats, "action_bar", 0)))
    foe = battle.Unit(
        f"大道化身·{p.get('name')}",
        max(1, int(stats.atk * (1.05 + auth * 0.005))),
        max(1, int(stats.defense * 0.9)),
        max(1, int(stats.hp * 1.25)),
        float(stats.bao), speed=int(getattr(stats, "speed", 100)),
        crit_damage=getattr(stats, "crit_damage", None),
    )
    winner, _log, _hp, _ = battle.spar_full(me, foe, rng)
    if winner != 0:
        return _no("【大道器劫·未破】你的道果未能胜过大道镜像，本阶段仍可再次挑战（无惩罚）。")
    guards.append(str(doc.uid))
    st = _player(doc)
    st["traces"] = int(st.get("traces") or 0) + 1
    _save(doc, st)
    return _ok(f"【大道器劫·斩道功成】击破大道化身！渡劫镇守 {len(guards)}/{GUARD_TARGET}，"
               f"文明道痕 {st['traces']}。")


def rename(doc: Any, arg: str, w: dict[str, Any], name_exists=None
           ) -> tuple[bool, str, dict[str, int]]:
    err = _owner_ok(doc, w)
    if err:
        return _no(err)
    t = w["treasure"]
    equipment = doc.ext.get("equipment")
    equipped = equipped_item(doc)
    if not equipped or equipped.get("name") != t.get("name"):
        return _no("请先装备已认主的大道至宝，再使用改名指令。")
    zt = doc.ext.get("zhutian")
    if isinstance(zt, Mapping) and str(zt.get("current") or "") not in ("", "本源"):
        return _no("请先发送 #装载化身 本源，再为大道至宝改名。")
    new = (arg or "").strip()
    if not new:
        return _no("格式：#大道至宝改名 新名称（1-10 字；填本名可复原）")
    if (not (1 <= len(new) <= 10)
            or any(c.isspace() or c in "<>#*" or ord(c) < 32 or ord(c) == 127 for c in new)):
        return _no("器名限 1 至 10 字，避开空白、换行、尖括号、# 与 *。")
    st = _player(doc)
    original = str(t.get("name") or "")
    old = str(st.get("display_name") or original)
    if new == old:
        return _no(f"当前器名已是【{new}】，无需重复修改。")
    if new != original and name_exists is not None and name_exists(new):
        return _no(f"诸天已有【{new}】，请另择器名。")
    if new == original:
        st.pop("display_name", None)
    else:
        st["display_name"] = new
    if isinstance(equipment, dict) and isinstance(equipment.get("至宝"), dict):
        equipment["至宝"].pop("自定义名称", None)
        if new != original:
            equipment["至宝"]["自定义名称"] = new
    _save(doc, st)
    return _ok(f"【大道铭名】{old}的器名已改为【{new}】。\n本名【{original}】、绑定、属性与权柄保留；换装仍使用本名。")


def rename_inventory(doc: Any, old_name: str, new_name: str) -> None:
    """Apply a display-only rename to owner-scoped copies, leaving canonical IDs intact."""
    cards = doc.ext.get(ITEMS_KEY)
    if isinstance(cards, dict) and old_name in cards:
        card = cards[old_name]
        if isinstance(card, dict):
            card.pop("自定义名称", None)
            if new_name != old_name:
                card["自定义名称"] = new_name


def decree(doc: Any, arg: str, w: dict[str, Any]) -> tuple[bool, str, dict[str, int]]:
    err = _owner_ok(doc, w)
    if err:
        return _no(err)
    key = (arg or "").strip()
    if key not in AUTHORITIES:
        return _no("格式：#敕令大道 生死|命运|万法|世界")
    err = _authority_ok(doc, w, key)
    if err:
        return _no(err)
    st = _player(doc)
    st["authority"] = key
    _save(doc, st)
    return _ok(f"【敕令大道·{key}】已定为战斗开场权柄。"
               + {"生死": "一场一次复活", "命运": "必定暴击", "万法": "增伤 +25%",
                  "世界": "受伤 -35%"}[key])


def repair(doc: Any, inv: Mapping[str, int], arg: str, w: dict[str, Any]
           ) -> tuple[bool, str, dict[str, int]]:
    err = _owner_ok(doc, w)
    if err:
        return _no(err)
    key = (arg or "").strip()
    if key not in REPAIR_TARGETS:
        return _no("格式：#修复大道权柄 本体|生死|命运|万法|世界")
    t = w["treasure"]
    if key == "本体":
        if t.get("body") == "完整":
            return _no("【本体】已然完整。")
    elif t.get("authorities", {}).get(key) == "完整":
        return _no(f"【{key}】权柄已经完整。")
    lack = {k: v - int(inv.get(k, 0) or 0) for k, v in REPAIR_COST.items()
            if int(inv.get(k, 0) or 0) < v}
    if lack:
        return _no("材料不足：" + "、".join(f"{k} 缺 {v}" for k, v in lack.items()))
    if key == "本体":
        t["body"] = "完整"
    else:
        t.setdefault("authorities", {})[key] = "完整"
    t["integrity"] = min(100, int(t.get("integrity") or 0) + 20)
    return _ok(f"【修复大道权柄·{key}】已补为完整，完整度 {t['integrity']}%。",
               {k: -v for k, v in REPAIR_COST.items()})


# ── 改命 ────────────────────────────────────────────────────────────────────
def _apply_life(target: Any, now: float) -> str:
    target.ext.pop("rescue_deadline", None)
    target.ext.pop("daoshang", None)
    try:
        from . import trib
        trib.consume_revive(target, now)
    except Exception:
        pass
    try:
        from . import xtzb
        st = xtzb.ensure(target)
        for row in st.get("history") or []:
            if row.get("state") == "erased":
                row["state"] = "rewritten"
        xtzb.save(target, st)
    except Exception:
        pass
    return "生死簿上一页被抹去：寿元救援倒计时、道伤与渡劫损耗尽数消解。"


def _apply_fate(target: Any, arg: str, content: Any) -> str | None:
    rows = content.table("item/命格词条") if content else None
    pool = rows if isinstance(rows, list) else []
    hit = next((r for r in pool if str(r.get("name") or "") == arg
                or str(r.get("id") or "") == arg), None)
    if not hit:
        return None
    snap = dict(hit)
    snap["大道改写"] = True
    target.ext["mingge"] = snap
    return f"命格改写为【{snap.get('name')}】。"


def _apply_aptitude(target: Any, arg: str) -> str | None:
    if arg not in APTITUDES:
        return None
    st = _player(target)
    st["aptitude"] = arg
    _save(target, st)
    legacy = target.ext.get("legacy_source")
    legacy = dict(legacy) if isinstance(legacy, Mapping) else {}
    legacy["天资等级"] = arg
    legacy["天资评价"] = APTITUDES[arg]
    target.ext["legacy_source"] = legacy
    return f"天资重塑为【{arg}】：{APTITUDES[arg]}"


def _rewrite_apply(kind: str, arg: str, target: Any, w: dict[str, Any],
                   content: Any, now: float) -> tuple[bool, str]:
    if kind == "life":
        return True, _apply_life(target, now)
    if kind == "fate":
        msg = _apply_fate(target, arg, content)
        return (True, msg) if msg else (False, f"没有名为【{arg}】的命格词条。")
    msg = _apply_aptitude(target, arg)
    return (True, msg) if msg else (False, "天资名须为十级之一（见 #大道炼器规则）。")


def rewrite(doc: Any, target: Any, arg: str, kind: str, w: dict[str, Any],
            content: Any, now: float) -> tuple[bool, str, dict[str, int]]:
    key = {"life": "生死", "fate": "命运", "apt": "命运"}[kind]
    err = _authority_ok(doc, w, key)
    if err:
        return _no(err)
    cost = {"life": COST_LIFE, "fate": COST_FATE,
            "apt": COST_APT_TOP if (arg or "").strip() == "无演无尽" else COST_APT}[kind]
    if kind == "apt" and (arg or "").strip() not in APTITUDES:
        return _no("格式：#重塑天资 " + "|".join(APTITUDES))
    if kind == "fate" and not (arg or "").strip():
        return _no("格式：#改写命格 命格名 [@目标]")
    if int(w["treasure"].get("origin") or 0) < cost:
        return _no(f"文明本源不足，当前 {int(w['treasure'].get('origin') or 0)}/{MAX_ORIGIN}（需 {cost}）。")
    if target is not None and str(target.uid) != str(doc.uid):
        w.setdefault("invites", {})[str(target.uid)] = {
            "by": str(doc.uid), "kind": kind, "arg": arg, "exp": now + INVITE_SECONDS,
        }
        return _ok(f"已向【{target.name or target.uid[:8]}】发出大道改命邀请（{kind}，"
                   f"耗 {cost} 本源）。请对方在 {int(INVITE_SECONDS)} 秒内发 #同意大道改命 生效。")
    err = _spend(w, cost)
    if err:
        return _no(err)
    who = target if target is not None else doc
    ok, msg = _rewrite_apply(kind, arg, who, w, content, now)
    if not ok:
        w["treasure"]["origin"] = int(w["treasure"]["origin"]) + cost   # 回滚本源
        return _no(msg)
    st = _player(doc)
    st.setdefault("rewrites", []).append({"kind": kind, "target": str(who.uid), "at": now})
    _save(doc, st)
    return _ok(f"【大道改命·{kind}】耗 {cost} 本源。\n{msg}")


def accept_rewrite(doc: Any, w: dict[str, Any], content: Any, now: float
                   ) -> tuple[bool, str, dict[str, int]]:
    inv = (w.get("invites") or {}).pop(str(doc.uid), None)
    if not inv:
        return _no("当前没有等待确认的大道改命邀请。")
    if float(inv.get("exp") or 0) <= now:
        return _no("大道改命邀请已经消散。")
    kind = inv.get("kind")
    cost = {"life": COST_LIFE, "fate": COST_FATE,
            "apt": COST_APT_TOP if inv.get("arg") == "无演无尽" else COST_APT}.get(kind, COST_LIFE)
    err = _spend(w, cost)
    if err:
        return _no(err)
    ok, msg = _rewrite_apply(str(kind), str(inv.get("arg") or ""), doc, w, content, now)
    if not ok:
        w["treasure"]["origin"] = int(w["treasure"]["origin"]) + cost
        return _no(msg)
    return _ok(f"【同意大道改命】已应允器主之请（耗 {cost} 本源）。\n{msg}")


def deduce(doc: Any, arg: str, w: dict[str, Any], *,
           existing_names=(), now: float | None = None) -> tuple[bool, str, dict[str, int]]:
    name, kind = technique_request(arg)
    if not name:
        return _no("格式：#推演终极功法 功法名 [攻伐|护道|轮回|悟道]")
    err = _authority_ok(doc, w, "万法")
    if err:
        return _no(err)
    if name in {str(value) for value in existing_names} or name in gongfa_teaching.dynamic_gongfa_index(w):
        return _no(f"诸天已有功法【{name}】，推演不可覆盖既有传承。")
    st = _player(doc)
    existing_technique = (st.get("technique") or st.get("ultimate_technique")
                          or w.get("treasure", {}).get("ultimate_technique"))
    if not existing_technique:
        existing_technique = next((row for row in gongfa_teaching.dynamic_gongfa_index(w).values()
                                   if str(row.get("创造者ID") or "") == str(doc.uid)
                                   and row.get("type") == "终极功法"), None)
    if isinstance(existing_technique, str):
        existing_technique = {"name": existing_technique}
    if isinstance(existing_technique, Mapping) and str(existing_technique.get("name") or ""):
        return _no("此件大道至宝只能推演一次终极功法。")
    err = _spend(w, COST_TECH, "ultimate-technique")
    if err:
        return _no(err)
    now = time.time() if now is None else float(now)
    if not gongfa_teaching.register_dynamic_gongfa(w, {
        "id": int(now * 1000), "name": name, "class": "功法", "type": "终极功法",
        "修炼加成": 20, "终极路线": kind, "创造者": str(doc.name or doc.uid),
        "创造者ID": str(doc.uid),
        "创造时间": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "出售价": 0, "稀有度": 10,
    }):
        # Keep the pure operation failure-atomic if a normalized-name collision
        # appears in a caller-supplied registry.
        w["treasure"]["origin"] = int(w["treasure"].get("origin") or 0) + COST_TECH
        (w["treasure"].get("uses") or {}).pop("ultimate-technique", None)
        return _no(f"诸天已有功法【{name}】，推演不可覆盖既有传承。")
    st["technique"] = {"name": name, "type": kind, "createdAt": int(now * 1000)}
    _save(doc, st)
    learned = doc.ext.get("gongfa")
    learned = list(learned) if isinstance(learned, list) else []
    if name not in learned:
        learned.append(name)
    doc.ext["gongfa"] = learned
    w["treasure"]["ultimate_technique"] = {
        "name": name, "type": kind, "createdAt": int(now * 1000),
    }
    return _ok(f"【推演终极功法】耗 {COST_TECH} 本源，《{name}》（{kind}）成书，"
               "修炼加成 20，已录入已学功法。")


def technique_request(arg: str) -> tuple[str, str]:
    parts = str(arg or "").split()
    if not parts:
        return "", "悟道"
    kind = "悟道"
    if len(parts) > 1 and parts[-1] in TECH_TYPES:
        kind = parts.pop()
    elif len(parts) > 1 and parts[1] in TECH_TYPES:
        kind = parts[1]
    name = " ".join(parts).strip()
    if not (1 <= len(name) <= 10) or any(char in name for char in "\r\n<>"):
        return "", kind
    return name, kind


def create_world(doc: Any, arg: str, w: dict[str, Any]) -> tuple[bool, str, dict[str, int]]:
    err = _authority_ok(doc, w, "世界")
    if err:
        return _no(err)
    name = (arg or "").strip()
    if not (1 <= len(name) <= 10) or any(c in name for c in "\r\n<>"):
        return _no("格式：#开辟大道界 界名（1-10 字）")
    world = doc.ext.get("xiaoshijie")
    if not isinstance(world, dict):
        return _no("需先开辟并演化自己的小世界，才能以其为界胚。")
    err = _spend(w, COST_WORLD, "dao-world")
    if err:
        return _no(err)
    world["原世界名"] = str(world.get("原世界名") or world.get("name") or "")
    world["大道界原等级"] = max(1, min(5, int(world.get("level", 1) or 1)))
    world["name"] = name
    world["level"] = max(6, int(world.get("level", 1) or 1))
    world["大道界"] = True
    world["大道界器主"] = str(w["treasure"].get("name") or "")
    attributes = world.get("attributes")
    if not isinstance(attributes, dict):
        attributes = world["attributes"] = {}
    attributes["灵气浓度"] = max(100_000, int(attributes.get("灵气浓度", 0) or 0))
    attributes["面积"] = "自成位面"
    attributes["时间流速"] = "1:12"
    resources = world.get("特殊资源")
    world["特殊资源"] = list(dict.fromkeys([*(resources if isinstance(resources, list) else []),
                                             "文明本源", "大道结晶"]))
    st = _player(doc)
    st["dao_world"] = name
    _save(doc, st)
    w["treasure"]["dao_world"] = name
    return _ok(f"【开辟大道界】耗 {COST_WORLD} 本源，【{name}】自成位面，"
               "器主此后受伤 -15%。")


# ── 消费点（装备聚合 / 战斗装配 / 秘境投放） ─────────────────────────────────
def bonus(doc: Any, item_lookup: Any = None) -> tuple[float, float, float]:
    """Equipped and bound DAO body: (final flat stats, additive set multiplier, crit)."""
    item = equipped_item(doc, item_lookup)
    if item is None:
        return 0.0, 0.0, 0.0
    try:
        fixed = max(0.0, float(item.get("固定全属性", 0) or 0))
        ratio = max(0.0, float(item.get("全属性倍率加成", RATIO_ALL) or RATIO_ALL))
    except (TypeError, ValueError, OverflowError):
        return 0.0, 0.0, 0.0
    return fixed, ratio, 0.0


def combat(doc: Any) -> dict[str, Any]:
    """战斗开场用完整权柄标记；持续与每击效果由共享战斗引擎结算。"""
    st = _player(doc)
    item = equipped_item(doc)
    if not st.get("owned") or not item or item.get("name") != st.get("owned"):
        return {}
    out: dict[str, Any] = {"authority": "", "technique": st.get("technique"),
                           "dao_world": st.get("dao_world") or ""}
    key = str(st.get("authority") or "")
    full = doc.ext.get("dt_authorities") or {}
    if key and full.get(key) == "完整":
        if key == "生死":
            out["authority"] = key
        elif key == "命运":
            out["authority"] = key
        elif key == "万法":
            out["authority"] = key
        elif key == "世界":
            out["authority"] = key
    return out


def sync_treasure(doc: Any, w: Mapping[str, Any]) -> None:
    """每次 dispatch 把全服至宝的完整度 / 权柄完整状态镜像进玩家档，
    使 aggregate / build_fighter 这类纯读函数无需接触全服状态。"""
    t = w.get("treasure")
    if isinstance(t, dict) and str(t.get("owner_id")) == str(doc.uid):
        st = _player(doc)
        st["owner_id"] = str(doc.uid)
        st["completed_year"] = int(t.get("completed_year") or 0)
        if st.get("owned"):
            st["owned"] = str(t.get("name") or st["owned"])
        _save(doc, st)
        doc.ext["dt_integrity"] = int(t.get("integrity") or 0)
        doc.ext["dt_authorities"] = dict(t.get("authorities") or {})
    else:
        if isinstance(t, dict):
            st = _player(doc)
            if st.get("owned") == t.get("name"):
                st["owner_id"] = str(t.get("owner_id") or "")
                _save(doc, st)
        doc.ext.pop("dt_integrity", None)
        doc.ext.pop("dt_authorities", None)


def roll_drop(rng: random.Random) -> dict[str, int] | None:
    """秘境结算 12% 成批投放燃料（原版四种燃料无发放点，本移植补通道）。"""
    if rng.random() >= 0.12:
        return None
    name = rng.choices(tuple(FUEL), weights=(60, 25, 12, 3), k=1)[0]
    qty = {"众生念力": rng.randint(10, 30), "鸿蒙道火": rng.randint(2, 6),
           "界核": rng.randint(1, 3), "宇宙核心": 1}[name]
    return {name: qty}
