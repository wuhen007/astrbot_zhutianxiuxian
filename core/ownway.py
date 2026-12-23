"""自身之道 · 创造帝经 · 祭道 · 唯一道之上（W11-F1/F2）——原版
`apps/User/daofa.js`（createOwnWay / cultivateOwnWay L1400 / breakthroughOwnWay L1759 /
createEmperorSutra L1865）、`apps/User/zhengdaotixi.js jidao`（L1200/规则 L254）、
`model/realmAuthority.js`（唯一道之上=权柄 25）的纯函数移植。

原版语义：
- #创造自身之道 [攻伐|护体|涅槃|时空|轮回|因果|封禁] [名称]：圣人王境、
  30 分钟修仙状态、潜力 200×双体系等级、修为=血气各 1 兆、圣王法则 1000。
- #修炼自身之道*次数：每次潜力 10、修为=血气 1.5 亿 ×段位乘数（1→256）；
  0~500 段 8 大境（道基→…→仙帝·道源唯一→祭道·祭尽诸我 500），段间 #突破自身之道。
- #创造帝经：大帝（权柄 16）、限 1 部、名 ≤10 字、修为 10 亿；产物 type=帝经。
- #祭道：路尽级仙帝+击杀仙帝 10 位+道心圆满+自身之道修炼 400 次+仙帝阶段推演
  10 次；成功率岁云 100%/其余 50%，失败厄土始祖剧情。
- 唯一道之上：祭道之上+已认主大道至宝本体（绑定/创作/归属三全本人）+
  未装载化身+真身完好+非特殊状态；消耗秘境 2.1 万亿×时代系数（修为血气）。

本移植（shortcut）：
- 圣王法则门槛并入修为门槛；30 分钟修仙状态折算为「当前无行动（state 空闲）」；
  段位表 8 境（0~499）+ 祭道 500，乘数 1→128（+祭道 256）。
- 修炼消耗 = 150,000×段位乘数（原 1.5 亿 ÷1000）、潜力 10×乘数；
  突破消耗 500,000×下段乘数 + 潜力 50×下段乘数；创造修为血气各 10,000,000
  （原 1 兆 ÷1000 后仍超曲线，按「相对成帝 8.19M」二次折算）；帝经修为 1,000,000。
- 祭道门槛折算：自身之道 ≥400 段 + 推演 ≥10 层 + 道心（红尘仙道）圆满 +
  全服证道者 ≥10 位（替代击杀仙帝 10 位，协作定位）；成功率岁云 100%/其余 50%，
  失败修为血气 -50%、道伤 +2。
- 唯一道之上：祭道已成 + daotreasure 已认主（ext["daotreasure"].owned）+
  化身未装载（ext["zhutian"].current 为空）+ 真身 hp>0 + state 空闲 +
  修为血气各 50,000,000（原 2.1 万亿两级折算）；成功写全服
  calamity_state["zhengdao_registry"]["unique_holder"]，诸天不容第二人。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import random
import time
from collections.abc import Mapping, MutableMapping
from typing import Any

from .wallet import authority as _authority, pay_exp_xq as _pay_exp_xq, pay_potential as _pay_potential, set_xueqi as _set_xueqi, xueqi as _xueqi
from .player import PlayerDoc

EXT_KEY = "ownway"

TYPES = ("攻伐", "护体", "涅槃", "时空", "轮回", "因果", "封禁")
CREATE_COST = 10_000_000          # 原 1 兆 ÷1000，再按成帝 8.19M 量级折算
CREATE_GATE = 13                  # 圣人王折算
SEG_MAX = 500
JIDAO_SEG = 400
SUTRA_COST = 1_000_000
SUTRA_GATE = 16                   # 大帝权柄
UNIQUE_COST = 50_000_000          # 原 2.1 万亿 两级折算

OWN_WAY_CREATION_REALMS = {"mijing": 13, "xiangu": 12, "huafen": 12}
OWN_WAY_STAGE_REALMS = {
    1: {"mijing": 14, "xiangu": 13, "huafen": 13},
    2: {"mijing": 15, "xiangu": 14, "huafen": 14},
    3: {"mijing": 16, "xiangu": 15, "huafen": 15},
    4: {"mijing": 17, "xiangu": 16, "huafen": 17},
    5: {"mijing": 18, "xiangu": 17, "huafen": 18},
    6: {"mijing": 20, "xiangu": 21, "huafen": 21},
    7: {"mijing": 21, "xiangu": 22, "huafen": 22},
    8: {"mijing": 22, "xiangu": 23, "huafen": 23},
}

# (段名, 起段, 止段, 消耗乘数)
STAGES: tuple[tuple[str, int, int, int], ...] = (
    ("道基虚道", 0, 10, 1), ("道基实道", 11, 50, 2), ("圣道", 51, 120, 4),
    ("帝道", 121, 200, 8), ("红尘仙·万世融道", 201, 280, 16),
    ("仙王·开界称尊", 281, 350, 32), ("准仙帝·帝光映古", 351, 430, 64),
    ("仙帝·道源唯一", 431, 499, 128),
)
JIDAO_STAGE = ("祭道·祭尽诸我", 500, 500, 256)
DYNAMIC_BATTLE_SKILL_KEY = "battle_skill_registry"


def _defaults() -> dict[str, Any]:
    return {"type": "", "name": "", "seg": 0, "sutra": "", "jidao": False,
            "unique": False, "created_at": 0.0}


def skill_list_type(way_type: str) -> int:
    """Match model/ownWaySkill.js: defense=2, revival ways=3, other=1."""
    if way_type == "护体":
        return 2
    if way_type in {"涅槃", "轮回"}:
        return 3
    return 1


def create_own_way_skill(way_type: str, name: str, creator: str,
                         uid: str = "", now: float | None = None) -> dict[str, Any] | None:
    """Original base skill records from apps/User/daofa.js create*Skill."""
    now = time.time() if now is None else float(now)
    created = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    common = {"name": name, "class": "功法", "pr": 0.05, "cnt": -1,
              "稀有度": 2, "创造者": creator, "创造者ID": str(uid), "创造时间": created}
    if way_type == "攻伐":
        return {**common, "beilv": 1, "other": 0,
                "msg1": f"{creator}施展自身开创的【{name}】，",
                "msg2": f"被{name}的无上威能重创！", "效果类型": "攻伐"}
    if way_type == "护体":
        return {**common, "beilv": -0.1, "other": 0,
                "msg1": f"{creator}施展【{name}】，周身浮现大道符文！",
                "msg2": f"的攻击被{name}的无上护体真法化解！",
                "效果类型": "护体", "反弹伤害": 0.1, "优先级": 3}
    if way_type == "涅槃":
        return {**common, "msg1": f"{creator}施展【{name}】，大道本源护体！",
                "msg2": "从死亡边缘涅槃归来，恢复部分状态！", "效果类型": "涅槃",
                "复活技能": 1, "恢复比例": 0.5, "免控": 1,
                "攻击加成": 0, "防御加成": 0, "生命加成": 0}
    if way_type == "时空":
        return {**common, "beilv": 1, "other": 0,
                "msg1": f"展开【{name}】，时空长河在脚下倒卷！",
                "msg2": "被时空乱流拖慢，攻势出现断层！", "效果类型": "时空",
                "拉条": 100, "推条": 80, "速度加成": 0.05}
    if way_type == "轮回":
        return {**common, "msg1": f"催动【{name}】，轮回门在身后缓缓开启！",
                "msg2": "真灵坠入轮回又归来，重燃生机！", "效果类型": "轮回",
                "复活技能": 1, "恢复比例": 0.2, "免控": 1,
                "免控类型": ["轮回隔世"], "攻击加成": 0.15,
                "防御加成": 0.15, "生命加成": 0, "轮回印": 1}
    if way_type == "因果":
        return {**common, "beilv": 1.1, "other": 0,
                "msg1": f"拨动【{name}】，因果丝线缠上对手命数！",
                "msg2": "承受因果反噬，伤势将在未来回响！", "效果类型": "因果",
                "负面效果": True, "负面回合": 2, "负面类型": "因果反噬", "因果印记": 1}
    if way_type == "封禁":
        return {**common, "beilv": 0.8, "other": 0,
                "msg1": f"结出【{name}】，万道锁链封住虚空！",
                "msg2": "周身法则被封，暂时无法行动！", "效果类型": "封禁",
                "控制": 1, "推条": 120}
    return None


def dynamic_battle_skill_rows(world: Mapping[str, Any] | None,
                              list_type: int | None = None) -> list[dict[str, Any]]:
    rows = world.get(DYNAMIC_BATTLE_SKILL_KEY) if isinstance(world, Mapping) else None
    if not isinstance(rows, list):
        return []
    result = []
    for entry in rows:
        if not isinstance(entry, Mapping):
            continue
        skill = entry.get("skill")
        try:
            kind = int(entry.get("list_type", 0))
        except (TypeError, ValueError):
            continue
        if (kind not in (1, 2, 3) or (list_type is not None and kind != list_type)
                or not isinstance(skill, Mapping) or not str(skill.get("name") or "").strip()):
            continue
        result.append({"list_type": kind, "skill": dict(skill)})
    return result


def dynamic_battle_skill_index(world: Mapping[str, Any] | None,
                               list_type: int | None = None) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for entry in dynamic_battle_skill_rows(world, list_type):
        skill = entry["skill"]
        result[str(skill["name"])] = skill
    return result


def merge_dynamic_battle_skills(world: dict[str, Any], imported: Any) -> int:
    current = dynamic_battle_skill_rows(world)
    keys = {(row["list_type"], str(row["skill"].get("name") or "")) for row in current}
    added = 0
    for entry in imported if isinstance(imported, list) else []:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("skill"), Mapping):
            continue
        try:
            kind = int(entry.get("list_type", 0))
        except (TypeError, ValueError):
            continue
        skill = dict(entry["skill"])
        name = str(skill.get("name") or "").strip()
        key = (kind, name)
        if kind not in (1, 2, 3) or not name or key in keys:
            continue
        current.append({"list_type": kind, "skill": skill})
        keys.add(key)
        added += 1
    world[DYNAMIC_BATTLE_SKILL_KEY] = current
    return added


def register_dynamic_battle_skill(world: dict[str, Any], skill: Mapping[str, Any],
                                  list_type: int, *, replace_owner: str = "") -> bool:
    name = str(skill.get("name") or "").strip()
    if list_type not in (1, 2, 3) or not name or skill.get("class") != "功法":
        return False
    rows = dynamic_battle_skill_rows(world)
    for index, row in enumerate(rows):
        current = row["skill"]
        if row["list_type"] != list_type or str(current.get("name")) != name:
            continue
        owner = str(current.get("创造者ID") or "")
        if not replace_owner or owner != replace_owner:
            return False
        if dict(current) == dict(skill):
            return False
        rows[index] = {"list_type": list_type, "skill": dict(skill)}
        world[DYNAMIC_BATTLE_SKILL_KEY] = rows
        return True
    rows.append({"list_type": list_type, "skill": dict(skill)})
    world[DYNAMIC_BATTLE_SKILL_KEY] = rows
    return True


def add_authored_battle_skill(doc: Any, world: dict[str, Any],
                              now: float | None = None) -> bool:
    skill = skill_definition(doc, now, world)
    if not skill:
        return False
    st = state_of(doc)
    changed = st.get("skill") != skill
    st["skill"] = dict(skill)
    save(doc, st)
    return register_dynamic_battle_skill(
        world, skill, skill_list_type(str(state_of(doc).get("type") or "")),
        replace_owner=str(getattr(doc, "uid", ""))) or changed


def authored_own_way_definition(doc: Any, now: float | None = None,
                                world: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    st = state_of(doc)
    name = str(st.get("name") or "").strip()
    if not name:
        return None
    skill = skill_definition(doc, now, world)
    if not skill:
        return None
    created = float(st.get("created_at", 0) or 0)
    created_ms = int(created * 1000) if created < 1_000_000_000_000 else int(created)
    if not created_ms:
        created_ms = int((time.time() if now is None else float(now)) * 1000)
    return {
        "id": created_ms, "name": name, "class": "功法", "type": "道与法",
        "修炼加成": 5, "出售价": 180_000_000,
        "创造者": str(getattr(doc, "name", "") or getattr(doc, "uid", "")),
        "创造者ID": str(getattr(doc, "uid", "")),
        "创造时间": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created_ms / 1000)),
        "关联技能": name,
    }


def skill_definition(doc: Any, now: float | None = None,
                     world: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    st = state_of(doc)
    name = str(st.get("name") or "").strip()
    way_type = str(st.get("type") or "").strip()
    if not name or way_type not in TYPES:
        return None
    skill = st.get("skill")
    if isinstance(skill, Mapping) and str(skill.get("name") or "") == name:
        return dict(skill)
    existing = dynamic_battle_skill_index(world, skill_list_type(way_type)).get(name)
    if isinstance(existing, Mapping) and str(existing.get("创造者ID") or "") == str(doc.uid):
        return dict(existing)
    legacy = getattr(doc, "ext", {}).get("legacy_source")
    player = legacy.get("player") if isinstance(legacy, Mapping) else None
    if not isinstance(player, Mapping):
        player = legacy
    if isinstance(player, Mapping):
        legacy_skill = player.get("自身之道技能")
        if isinstance(legacy_skill, Mapping) and str(legacy_skill.get("name") or "") == name:
            return dict(legacy_skill)
    return create_own_way_skill(way_type, name, str(getattr(doc, "name", "") or doc.uid),
                                str(doc.uid), now)


def _advance_skill(skill: dict[str, Any], way_type: str, cultivation_count: int,
                   rng: Any) -> None:
    """Apply original createOwnWaySkill training deltas to one successful step."""
    pr = float(skill.get("pr", 0.05) or 0.05)
    beilv = float(skill.get("beilv", 1) if skill.get("beilv") is not None else 1)
    if way_type == "攻伐":
        skill["pr"] = min(0.85, pr + 0.005)
        skill["beilv"] = beilv + 0.1
        if rng.random() < 0.05:
            key = rng.choice(("不可防御", "不可复活", "控制"))
            skill[key] = 1 if not skill.get(key) else float(skill[key]) + 0.1
    elif way_type == "护体":
        skill["pr"] = min(0.85, pr + 0.005)
        skill["beilv"] = max(-0.95, beilv - 0.01)
        if rng.random() < 0.05:
            skill["反弹伤害"] = min(0.5, float(skill.get("反弹伤害") or 0.1) + 0.005)
    elif way_type == "涅槃":
        skill["pr"] = min(1.0, pr + 0.01)
        skill["恢复比例"] = min(0.95, float(skill.get("恢复比例") or 0.5) + 0.01)
        skill["免控"] = min(5, float(skill.get("免控") or 1) + 0.1)
        for key in ("攻击加成", "防御加成", "生命加成"):
            skill[key] = min(0.5, float(skill.get(key) or 0) + 0.005)
    elif way_type == "时空":
        skill["pr"] = min(0.75, pr + 0.005)
        skill["beilv"] = beilv + 0.03
        skill["拉条"] = min(300, int(skill.get("拉条") or 100) + 5)
        skill["推条"] = min(250, int(skill.get("推条") or 80) + 5)
        skill["速度加成"] = min(0.3, float(skill.get("速度加成") or 0.05) + 0.002)
    elif way_type == "轮回":
        skill["pr"] = min(0.85, pr + 0.005)
        skill["恢复比例"] = min(0.65, float(skill.get("恢复比例") or 0.2) + 0.005)
        skill["免控"] = min(5, float(skill.get("免控") or 1) + 0.1)
        skill["攻击加成"] = min(1, float(skill.get("攻击加成") or 0.15) + 0.01)
        skill["防御加成"] = min(1, float(skill.get("防御加成") or 0.15) + 0.01)
    elif way_type == "因果":
        skill["pr"] = min(0.85, pr + 0.005)
        skill["beilv"] = beilv + 0.05
        skill["负面回合"] = min(5, max(1, int(skill.get("负面回合") or 2)))
        if cultivation_count % 20 == 0:
            skill["负面回合"] = min(5, skill["负面回合"] + 1)
    elif way_type == "封禁":
        skill["pr"] = min(0.7, pr + 0.004)
        skill["beilv"] = beilv + 0.02
        skill["推条"] = min(300, int(skill.get("推条") or 120) + 4)
        skill["控制"] = 1


def sync_created_skill(doc: Any, world: dict[str, Any], now: float | None = None,
                       *, train_count: int = 0, rng: Any = None) -> bool:
    st = state_of(doc)
    skill = skill_definition(doc, now, world)
    if not skill:
        return False
    count = int(st.get("cultivation_count", train_count) or 0)
    rng = rng or random
    for offset in range(max(0, int(train_count))):
        _advance_skill(skill, st["type"], count - int(train_count) + offset + 1, rng)
    realm, _mult = stage_of(st["seg"])
    skill["自身之道阶段"] = next((index for index, (_stage, low, high, _m) in enumerate(STAGES)
                                  if low <= st["seg"] <= high), len(STAGES))
    skill["自身之道境界"] = realm
    if skill["自身之道阶段"] >= 4:
        skill["道源根基"] = "无缺帝道"
    st["skill"] = dict(skill)
    save(doc, st)
    register_dynamic_battle_skill(world, skill, skill_list_type(st["type"]),
                                  replace_owner=str(getattr(doc, "uid", "")))
    return True


def save(doc: Any, st: Mapping[str, Any]) -> None:
    ext = getattr(doc, "ext", None)
    if isinstance(ext, dict):
        ext[EXT_KEY] = dict(st)


def state_of(doc: Any) -> dict[str, Any]:
    ext = getattr(doc, "ext", None)
    raw = ext.get(EXT_KEY) if isinstance(ext, dict) else None
    st = _defaults()
    if isinstance(raw, dict):
        st.update(raw)
    elif isinstance(ext, dict):
        legacy = ext.get("legacy_source")
        player = legacy.get("player") if isinstance(legacy, Mapping) else None
        if not isinstance(player, Mapping):
            player = legacy
        if (isinstance(player, Mapping) and player.get("已创自身之道")
                and player.get("自身之道名称")):
            count = max(0, int(player.get("修炼次数", 0) or 0))
            st.update({"type": str(player.get("自身之道类型") or ""),
                       "name": str(player.get("自身之道名称") or ""),
                       "seg": count, "cultivation_count": count,
                       "created_at": float(getattr(doc, "created_at", 0) or 0)})
    st["seg"] = int(st.get("seg", 0) or 0)
    for k in ("jidao", "unique"):
        st[k] = bool(st.get(k))
    save(doc, st)
    return st


def stage_of(seg: int) -> tuple[str, int]:
    """(段名, 消耗乘数)。"""
    for name, lo, hi, mult in STAGES:
        if lo <= seg <= hi:
            return name, mult
    if seg >= JIDAO_STAGE[1]:
        return JIDAO_STAGE[0], JIDAO_STAGE[3]
    return STAGES[0][0], STAGES[0][3]


def _wound_zero(doc: Any) -> tuple[bool, str]:
    try:
        from . import zhengdao as _dz
        w = _dz.peek(doc)
        if w > 0:
            return False, f"身负道伤 {w:.1f}，大道残缺——先 #修复道伤 归零。"
    except Exception:
        pass
    return True, ""


# ---------------------------------------------------------------- 创造 / 修炼 / 突破

def create(doc: PlayerDoc, typ: str, name: str, now: float | None = None,
           ) -> tuple[bool, str]:
    now = time.time() if now is None else float(now)
    st = state_of(doc)
    if st.get("name"):
        return False, f"你已开创自身之道「{st['name']}」（{st['type']}），万道不二。"
    typ = (typ or "").strip()
    if typ not in TYPES:
        return False, "用法：#创造自身之道 攻伐/护体/涅槃/时空/轮回/因果/封禁 名称。"
    name = (name or "").strip()
    if not (2 <= len(name) <= 6):
        return False, "道名 2~6 字，例：#创造自身之道 攻伐 杀伐剑道。"
    from . import extra_cultivation
    route = extra_cultivation.active_route(doc)
    required_realm = OWN_WAY_CREATION_REALMS.get(route, OWN_WAY_CREATION_REALMS["mijing"])
    current_realm = extra_cultivation.level_of(doc, route)
    if current_realm < required_realm:
        return False, (f"创造自身之道需{extra_cultivation.TRACK_NAMES[route]}达到第 {required_realm} 境，"
                       f"当前第 {current_realm} 境。")
    ok, why = _wound_zero(doc)
    if not ok:
        return False, why
    if str(getattr(doc, "state", "空闲") or "空闲") != "空闲":
        return False, "开创大道需凝神静修 30 分钟；当前正在其他行动中，请结束后再试。"
    if _pay_potential(doc, 200):
        return False, "开创需仙道潜力 200 点。"
    err = _pay_exp_xq(doc, CREATE_COST)
    if err:
        # 潜力已扣，回滚
        ext = getattr(doc, "ext", {})
        ext["potential"] = float(ext.get("potential", 0) or 0) + 200
        return False, err
    st["type"], st["name"], st["created_at"], st["route"] = typ, name, now, route
    st["skill"] = create_own_way_skill(typ, name, str(getattr(doc, "name", "") or doc.uid),
                                        str(doc.uid), now)
    save(doc, st)
    learned = list(doc.ext.get("gongfa") or [])
    if name not in learned:
        learned.append(name)
        doc.ext["gongfa"] = learned
    return True, (f"≡≡≡ 大道初开 ≡≡≡\n"
                  f"你以【{typ}】为基，开创自身之道——「{name}」！\n"
                  f"段位 0（道基虚道）｜消耗潜力 200、修为血气各 {_format_game_number(CREATE_COST)}。\n"
                  f"#修炼自身之道*次数 累积段位，段满 #突破自身之道 入下一境。")


def cultivate(doc: PlayerDoc, times: int, now: float | None = None,
              rng: Any = None,
              ) -> tuple[bool, str]:
    now = time.time() if now is None else float(now)
    st = state_of(doc)
    if not st.get("name"):
        return False, "尚未开创自身之道——#创造自身之道 类型 名称。"
    times = max(1, min(50, int(times or 1)))
    total = 0
    pot_total = 0
    seg = st["seg"]
    skill = skill_definition(doc, now)
    rng = rng or random
    bounds = (10, 50, 120, 200, 280, 350, 430, 499)
    for _ in range(times):
        if seg >= SEG_MAX:
            break
        if seg in bounds:
            break
        _, mult = stage_of(seg)
        c_exp, c_pot = 150_000 * mult, 10 * mult
        perr = _pay_potential(doc, c_pot)          # 先验潜力（不足时不扣，杜绝凭空退款）
        if perr:
            if total == 0:
                return False, perr
            break
        err = _pay_exp_xq(doc, c_exp)
        if err:
            ext = getattr(doc, "ext", {})          # 已扣潜力，回滚
            ext["potential"] = float(ext.get("potential", 0) or 0) + c_pot
            break
        seg += 1
        total += 1
        pot_total += c_pot
        _advance_skill(skill, st["type"], int(st.get("cultivation_count", 0) or 0) + total, rng)
    st["seg"] = seg
    st["cultivation_count"] = int(st.get("cultivation_count", 0) or 0) + total
    if skill:
        skill["自身之道阶段"] = next((index for index, (stage, low, high, _mult) in enumerate(STAGES)
                                      if low <= seg <= high), len(STAGES))
        skill["自身之道境界"] = stage_of(seg)[0]
        if skill["自身之道阶段"] >= 4:
            skill["道源根基"] = "无缺帝道"
        st["skill"] = skill
    save(doc, st)
    if total == 0:
        if seg in bounds:
            return False, (f"己道已至本境之巅（第 {seg} 段）——"
                           "#突破自身之道 方可破入下一段。")
        return False, "资源不足（潜力/修为/血气），或段位已满。"
    sname, mult = stage_of(seg)
    return True, (f"【修炼自身之道 · {st['name']}】己道精进 {total} 次 → 第 {seg} 段"
                  f"（{sname}｜乘数 ×{mult}）｜消耗潜力 {pot_total}。"
                  + ("\n段位已至本境之巅，#突破自身之道 破入下一段！" if seg in
                     (10, 50, 120, 200, 280, 350, 430, 499) else ""))


def breakthrough(doc: PlayerDoc, now: float | None = None) -> tuple[bool, str]:
    now = time.time() if now is None else float(now)
    st = state_of(doc)
    if not st.get("name"):
        return False, "尚未开创自身之道。"
    seg = st["seg"]
    if seg >= SEG_MAX:
        return False, "己道已至【祭道·祭尽诸我】，万道尽头再无段位。"
    bounds = (10, 50, 120, 200, 280, 350, 430, 499)
    if seg not in bounds:
        sname, _ = stage_of(seg)
        return False, f"当前第 {seg} 段（{sname}）未至境巅——先 #修炼自身之道*次数。"
    nxt_seg = seg + 1
    nxt_name, nxt_mult = stage_of(nxt_seg)
    from . import extra_cultivation
    route = str(st.get("route") or extra_cultivation.active_route(doc))
    stage_index = 8 if nxt_seg >= JIDAO_STAGE[1] else next(
        (index for index, (_name, low, high, _mult)
         in enumerate(STAGES) if low <= nxt_seg <= high), 0)
    required_realm = OWN_WAY_STAGE_REALMS.get(stage_index, {}).get(route)
    if required_realm and extra_cultivation.level_of(doc, route) < required_realm:
        return False, (f"自身之道进入「{nxt_name}」需{extra_cultivation.TRACK_NAMES[route]}达到第 "
                       f"{required_realm} 境；当前第 {extra_cultivation.level_of(doc, route)} 境。")
    cost = 500_000 * nxt_mult
    if _pay_potential(doc, 50 * nxt_mult):
        return False, f"【大道突破·仙道潜力不足】突破需仙道潜力 {50 * nxt_mult} 点。"
    err = _pay_exp_xq(doc, cost)
    if err:
        ext = getattr(doc, "ext", {})
        ext["potential"] = float(ext.get("potential", 0) or 0) + 50 * nxt_mult
        return False, err
    st["seg"] = nxt_seg
    skill = skill_definition(doc, now)
    if skill:
        skill["pr"] = min(1, float(skill.get("pr", 0.05) or 0.05) + 0.01)
        skill["自身之道阶段"] = next((index for index, (stage, low, high, _mult) in enumerate(STAGES)
                                      if low <= nxt_seg <= high), len(STAGES))
        skill["自身之道境界"] = stage_of(nxt_seg)[0]
        if skill["自身之道阶段"] >= 4:
            skill["道源根基"] = "无缺帝道"
        st["skill"] = skill
    save(doc, st)
    if nxt_seg == SEG_MAX:
        return True, (f"≡≡≡ 己道大圆满 ≡≡≡\n「{st['name']}」第 500 段——"
                      "祭道·祭尽诸我！可 #祭道。")
    return True, (f"【突破自身之道】第 {seg} → {nxt_seg} 段，"
                  f"踏入「{nxt_name}」（乘数 ×{nxt_mult}）｜"
                  f"消耗潜力 {50 * nxt_mult}、修为血气各 {_format_game_number(cost)}。")


# ---------------------------------------------------------------- 创造帝经

def emperor_sutra(doc: PlayerDoc, name: str, now: float | None = None,
                  ) -> tuple[bool, str, dict[str, int]]:
    now = time.time() if now is None else float(now)
    st = state_of(doc)
    existing_sutra = authored_sutra_name(doc) or str(st.get("sutra") or "")
    if existing_sutra:
        return False, f"你已著就帝经《{existing_sutra}》——一人一部，万古不刊。", {}
    from . import extra_cultivation
    route = str(st.get("route") or extra_cultivation.active_route(doc))
    selected_route = extra_cultivation.selected_track(doc)
    if selected_route and selected_route != route:
        return False, (f"自创体系绑定「{extra_cultivation.TRACK_NAMES.get(route, route)}」，"
                       f"当前主修为「{extra_cultivation.TRACK_NAMES[selected_route]}」；"
                       "需先恢复同一修炼路线。"), {}
    route_power = extra_cultivation.route_authority(doc, route)
    if route_power < SUTRA_GATE:
        return False, (f"著帝经需{extra_cultivation.TRACK_NAMES[route]}达到等效权柄 "
                       f"≥{SUTRA_GATE}（大帝折算），当前 {route_power}。"), {}
    name = (name or "").strip().strip("《》")
    if not (1 <= len(name) <= 10):
        return False, "帝经名需为 1~10 字，例：#创造帝经 岁月剑经。", {}
    if name in set((getattr(doc, "ext", {}) or {}).get("gongfa") or []):
        return False, f"你已掌握【{name}】，无需再创。", {}
    if _pay_exp_xq(doc, SUTRA_COST):
        return False, f"著经需修为 {_format_game_number(SUTRA_COST)}（原 10 亿 ÷1000）。", {}
    st["sutra"] = name
    st["sutra_created_at"] = int(now * 1000)
    save(doc, st)
    learned = list((getattr(doc, "ext", {}) or {}).get("gongfa") or [])
    if name not in learned:
        learned.append(name)
        ext = getattr(doc, "ext", None)
        if isinstance(ext, dict):
            ext["gongfa"] = learned
    return True, (f"【创造帝经】以己道为骨、万古为墨——《{name}》成！\n"
                  f"已录入你的功法谱（帝经 · 修炼加成 5）｜消耗修为 {_format_game_number(SUTRA_COST)}。"), {}


def emperor_sutra_definition(doc: PlayerDoc, now: float | None = None) -> dict[str, Any] | None:
    """Source-compatible global row for a sutra already committed to the player."""
    st = state_of(doc)
    legacy = doc.ext.get("legacy_source") if isinstance(doc.ext, Mapping) else {}
    legacy_player = legacy.get("player") if isinstance(legacy, Mapping) else None
    if not isinstance(legacy_player, Mapping):
        legacy_player = legacy
    name = authored_sutra_name(doc)
    if not name:
        return None
    if isinstance(legacy_player, Mapping):
        rows = legacy.get("玩家自创帝经") if isinstance(legacy, Mapping) else None
        if not isinstance(rows, list):
            rows = legacy_player.get("玩家自创帝经")
        if not isinstance(rows, list):
            rows = legacy_player.get("自创帝经列表")
        if isinstance(rows, list):
            matching = next((row for row in rows if isinstance(row, Mapping)
                             and str(row.get("name") or row.get("名称") or "").strip() == name
                             and row.get("class") == "功法"), None)
            if matching:
                return dict(matching)
    author = (legacy_player.get("name") or legacy_player.get("名号") or doc.name) \
        if isinstance(legacy_player, Mapping) else doc.name
    created = st.get("sutra_created_at") or int(float(getattr(doc, "created_at", 0) or 0) * 1000)
    if not created and now is not None:
        created = int(float(now) * 1000)
    return {
        "id": created, "name": name, "class": "功法", "type": "帝经",
        "修炼加成": 5, "出售价": 180_000_000,
        "创造者": str(author or doc.uid), "创造者ID": str(doc.uid),
        "创造时间": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created / 1000)),
    }


def authored_sutra_name(doc: Any) -> str:
    """Return the current or preserved source authored sutra name, if any."""
    st = state_of(doc)
    if st.get("sutra"):
        return str(st["sutra"])
    ext = getattr(doc, "ext", {}) or {}
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    player = legacy.get("player") if isinstance(legacy, Mapping) else None
    if not isinstance(player, Mapping):
        player = legacy
    if isinstance(player, Mapping):
        name = str(player.get("帝经名称") or player.get("自创帝经") or "").strip()
        if name:
            return name
    rows = legacy.get("玩家自创帝经") if isinstance(legacy, Mapping) else None
    if not isinstance(rows, list) and isinstance(player, Mapping):
        rows = player.get("玩家自创帝经")
    if isinstance(rows, list):
        row = next((item for item in rows if isinstance(item, Mapping)
                    and item.get("class") == "功法" and item.get("name")), None)
        if row:
            return str(row["name"])
    return ""


# ---------------------------------------------------------------- 祭道

def sacrifice(doc: PlayerDoc, reg: Mapping[str, Any], now: float | None = None,
              rng: random.Random | None = None,
              ) -> tuple[bool, str, dict[str, int]]:
    now = time.time() if now is None else float(now)
    rng = rng or random.Random()
    st = state_of(doc)
    route = str(st.get("route") or "").strip()
    from . import extra_cultivation as extra_route
    selected_route = extra_route.selected_track(doc)
    if route not in ("mijing", "xiangu", "huafen"):
        route = selected_route or extra_route.realm_authority_path(doc)
    elif selected_route and selected_route != route:
        return False, (f"自身之道绑定「{extra_route.TRACK_NAMES.get(route, route)}」，"
                       f"当前主修为「{extra_route.TRACK_NAMES[selected_route]}」；"
                       "需先恢复同一修炼路线，祭道未扣资源。"), {}
    if st.get("jidao"):
        return False, "你已祭道——祭尽诸我，万道唯余己身。", {}
    if not _reached(doc):
        return False, "祭道需先 #证道成帝（路尽级仙帝）。", {}
    route_level = extra_route.level_of(doc, route)
    route_authority = extra_route.authority_level(doc, route) + 1
    from . import selfdao as selfdao_mod
    system_route = str(selfdao_mod.state_of(doc).get("route") or "").strip()
    if system_route and system_route != route:
        return False, (f"自创体系绑定「{extra_route.TRACK_NAMES.get(system_route, system_route)}」，"
                       f"不能用于「{extra_route.TRACK_NAMES[route]}」祭道；本次未扣资源。"), {}
    if route_authority != 21:
        return False, (f"祭道需当前主修路线達到祭道前的路尽仙帝境（等效权柄 21）；"
                       f"当前{extra_route.TRACK_NAMES[route]}第 {route_level} 境。"), {}
    cultivation_count = int(st.get("cultivation_count", st["seg"]) or 0)
    if st["seg"] < 431 or cultivation_count < 400:
        return False, (f"祭道需自身之道进入仙帝阶段（第 431 段起）且累计修炼 400 次；"
                       f"当前第 {st['seg']} 段、累计 {cultivation_count} 次。"), {}
    try:
        from . import selfdao as _sd
        if _sd.state_of(doc)["layers"] < 10:
            return False, "祭道需己道推演 ≥10 层——#推演己道。", {}
    except Exception:
        pass
    try:
        from . import wudao as _wd
        if "红尘仙道" not in (_wd.state_of(doc).get("completed") or []):
            return False, "祭道需道心圆满（红尘仙道节点圆满）——#悟道。", {}
    except Exception:
        pass
    try:
        from . import selfdao as _sd
        attempts = int(_sd.state_of(doc).get("sacrifice_attempts", 0) or 0)
    except Exception:
        attempts = 0
    if attempts < 10:
        return False, f"祭道需完成仙帝阶段十次独立己道推演（当前 {attempts}/10）——#推演己道。", {}
    emperors = list((reg or {}).get("emperors") or [])
    if len(emperors) < 10:
        return False, (f"祭道需当世证道者 ≥10 位镇压万道（现 {len(emperors)} 位）——"
                       "协作共渡，方能祭天。"), {}
    err = _pay_exp_xq(doc, 8_192_000)
    if err:
        return False, err, {}
    try:
        from . import suiyun as _sy
        lucky = len((_sy.state_of(doc) or {}).get("seals") or {}) >= 5
    except Exception:
        lucky = False
    chance = 1.0 if lucky else 0.5
    if rng.random() >= chance:
        doc.exp = int(doc.exp * 0.5)
        _set_xueqi(doc, int(_xueqi(doc) * 0.5))
        # Source `zhengdaotixi.js` reverts the Mijing route to level 20 and
        # Xiangu/Flower routes to level 21 after the failed Sacrifice attempt.
        extra_route.set_level(doc, route, max(1, route_level - 1))
        try:
            from . import worldline
            line = worldline.state_of(doc)
            records = line.get("tribulations") if isinstance(line.get("tribulations"), dict) else {}
            if isinstance(records, dict):
                records.pop(route, None)
            line.setdefault("history", []).append({
                "type": "帝路资格", "result": "revoked", "route": route,
                "at": float(now), "reason": "祭道失败"})
            line["history"] = line["history"][-worldline.MAX_HISTORY:]
        except Exception:
            pass
        try:
            from . import zhengdao as _dz
            _dz.add_wounds(doc, 2.0, "祭道失败·厄土低语", now)
        except Exception:
            pass
        try:
            from . import selfdao as _sd
            deduction = _sd.state_of(doc)
            deduction["layers"] = 0
            deduction["sacrifice_attempts"] = 0
            deduction["death_until"] = 0.0
            _sd.save(doc, deduction)
        except Exception:
            pass
        return True, ("【祭道 · 失败】厄土始祖自高原投来一瞥——祭台崩碎，"
                      f"修为血气折半、道伤 +2；{extra_route.TRACK_NAMES[route]}跌落至第 "
                      f"{extra_route.level_of(doc, route)} 境，破王成帝凭据失效。\n"
                      "大道未成，先求生。"), {}
    st["jidao"] = True
    save(doc, st)
    target = extra_route.advance_track(doc, route)
    try:
        from . import zhengdao as _dz
        _s = _dz.state_of(doc, now)
        _s["power_bonus"] = 3.0
        _dz.save(doc, _s)
    except Exception:
        pass
    return True, ("≡≡≡ 祭 道 ≡≡≡\n"
                  "以自身之道为祭，祭尽诸我——万道寂灭，唯你独尊。\n"
                  f"帝威拉满（+200%）｜{extra_route.TRACK_NAMES[route]}晋升至第 {target} 境·祭道。\n"
                  "集齐 #唯一道之上 之资，可再问鼎那最后一步。"), {}


def _reached(doc: Any) -> bool:
    try:
        from . import zhengdao as _dz
        if _dz.state_of(doc).get("reached"):
            return True
    except Exception:
        pass
    try:
        from . import extra_cultivation
        route = extra_cultivation.selected_track(doc)
        if route:
            # Original Mijing/Ancient/Flower route level 21 is the shared
            # Immortal Emperor authority gate for sacrifice; do not require the
            # Mijing-only global Emperor receipt on the other two source routes.
            return extra_cultivation.authority_level(doc, route) + 1 >= 21
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return False


# ---------------------------------------------------------------- 唯一道之上

def unique_dao(doc: PlayerDoc, reg: dict[str, Any], now: float | None = None,
               ) -> tuple[bool, str, dict[str, int], dict[str, Any]]:
    """#唯一道之上：七项前置检查（差一项都会被拦）。返回 (ok,msg,delta,reg)。"""
    now = time.time() if now is None else float(now)
    st = state_of(doc)
    route = str(st.get("route") or "").strip()
    from . import extra_cultivation
    selected_route = extra_cultivation.selected_track(doc)
    if route not in extra_cultivation.TRACKS:
        route = selected_route or extra_cultivation.realm_authority_path(doc)
    elif selected_route and selected_route != route:
        return False, (f"自身之道绑定「{extra_cultivation.TRACK_NAMES.get(route, route)}」，"
                       f"当前主修为「{extra_cultivation.TRACK_NAMES[selected_route]}」；"
                       "需先恢复同一修炼路线。"), {}, reg
    route_level = extra_cultivation.level_of(doc, route)
    route_authority = extra_cultivation.authority_level(doc, route) + 1
    selfdao_state = (getattr(doc, "ext", {}) or {}).get("selfdao")
    selfdao_state = selfdao_state if isinstance(selfdao_state, Mapping) else {}
    system_route = str(selfdao_state.get("route") or "").strip()
    if system_route and system_route != route:
        return False, (f"自创体系绑定「{extra_cultivation.TRACK_NAMES.get(system_route, system_route)}」，"
                       f"不能用于「{extra_cultivation.TRACK_NAMES[route]}」唯一道之上。"), {}, reg
    if st.get("unique"):
        return False, "你已立于唯一道之上——诸天万界，再无 higher。", {}, reg
    existing_holder = str((reg or {}).get("unique_holder") or "")
    if existing_holder and existing_holder != str(getattr(doc, "uid", "") or ""):
        return False, "唯一道之上已有道友证得，此世唯一席位已定。", {}, reg
    if route_authority != 23:
        return False, (f"唯一道之上需先立于祭道之上（等效权柄 23）；"
                       f"当前{extra_cultivation.TRACK_NAMES[route]}第 {route_level} 境。"), {}, reg
    if not st.get("jidao"):
        return False, "需已达「祭道」——先 #祭道。", {}, reg
    from . import sacrifice as sacrifice_mod
    bubble = sacrifice_mod.state_of(doc).get("bubble")
    if not isinstance(bubble, Mapping) or bubble.get("status") != "transcended" \
            or str(bubble.get("route") or "") != route:
        return False, "需先经历本人祭道路线的始祖永祭，并在 720 分钟后挣脱「#空间泡影」。", {}, reg
    dt = (getattr(doc, "ext", {}) or {}).get("daotreasure")
    dt = dt if isinstance(dt, Mapping) else {}
    if not dt.get("owned"):
        return False, "需持有已认主的大道至宝本体（#至宝图鉴 / 大道炼器成器认主）。", {}, reg
    zt = (getattr(doc, "ext", {}) or {}).get("zhutian")
    zt = zt if isinstance(zt, Mapping) else {}
    if str(zt.get("current") or "") not in ("", "本源"):
        return False, "仍装载着诸天化身——#装载化身 本源 卸下后再来。", {}, reg
    if float((getattr(doc, "ext", {}) or {}).get("hp", 1) or 0) <= 0:
        return False, "真身残灭——先 #回血 / 疗伤。", {}, reg
    if str(getattr(doc, "state", "空闲") or "空闲") != "空闲":
        return False, "身有行动未了（渡劫/秘境/泡影皆不可）——先了结当下。", {}, reg
    err = _pay_exp_xq(doc, UNIQUE_COST)
    if err:
        return False, err, {}, reg
    st["unique"] = True
    save(doc, st)
    target = extra_cultivation.advance_track(doc, route)
    r = dict(reg or {})
    r["unique_holder"] = str(getattr(doc, "uid", "") or "")
    r.setdefault("emperors", [])
    r["emperors"] = list(r["emperors"]) + [{"uid": str(getattr(doc, "uid", "") or ""),
                                            "name": str(getattr(doc, "name", "") or ""),
                                            "title": "唯一道之上", "method": "唯一", "ts": int(now)}][-30:]
    return True, ("≡≡≡ 唯 一 道 之 上 ≡≡≡\n"
                  "祭尽诸我之后，你把「道」本身也祭了——\n"
                  "自此诸天万界，唯此一道，唯一人立。\n"
                  f"境界：{extra_cultivation.TRACK_NAMES[route]}第 {target} 境·唯一道之上｜"
                  "气血补满｜此位诸天唯一。"), {}, r


def panel(doc: Any) -> str:
    st = state_of(doc)
    sname, mult = stage_of(st["seg"])
    lines = ["--- 自身之道 ---"]
    if st.get("name"):
        lines.append(f"道名：「{st['name']}」（{st['type']}）｜段位 {st['seg']}/{SEG_MAX}"
                     f"（{sname}｜乘数 ×{mult}）")
        lines.append(f"帝经：{'《' + st['sutra'] + '》' if st.get('sutra') else '未著（#创造帝经）'}"
                     f"｜祭道：{'已成' if st.get('jidao') else '未成'}"
                     f"｜唯一道之上：{'已立' if st.get('unique') else '未立'}")
    else:
        lines.append("未开创——#创造自身之道 类型 名称（权柄≥13，圣人王折算）")
    lines.append("指令：#修炼自身之道*次数 ｜ #突破自身之道 ｜ #创造帝经 ｜ #祭道 ｜ #唯一道之上")
    return "\n".join(lines)
