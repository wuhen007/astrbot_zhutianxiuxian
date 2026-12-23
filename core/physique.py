"""体质进阶（W12-F1/F2）——原版 `model/zhetianPhysiquePath.js` +
`apps/User/linggenjuexing.js`（太阳/太阴/神王两阶段）、`apps/User/lunhui.js`
（九转轮回体）+ `UserHome.js` L4717/6732（命运神道体 / 光阴三品）+
`apps/motou/motou.js`（极道天魔）的纯函数移植。
至尊线（斩骨/试炼/仙骨/重瞳/瞳骨合一）已在 `core/supreme.py`，不重复。

- 太阳 / 太阴 / 神王均按人体秘境第 7 / 15 境分两阶段校验；成功时整条替换灵根快照，
  并核对原版经卷、材料与生命本源条件。
- 九转轮回沿用原版 75% 成功率、轮回点消耗、天牢失败惩罚和成功后的返凡 / 境界重置。
  轮回点由【奇怪的石头】供奉。
- #消耗轮回道果 → 命运神道体（eff 1.75）；#寻找武祖 和武祖权柄进阶沿原版仙武界流程。
- 光阴三品：命运神道体/极道天魔可用，每枚三维 +9,000（原 9,000 万 ÷1000），
  总量上限 90,000（原 9 亿 ÷1000），直接写入灵根快照三维。
- 极道天魔：九重魔功（ext.evil.magic ≥9）+【邪神道果】→ 灵根改名（eff 2.0）。
- 神石小玩法（供奉神石/踏入神界/参悟神石/敲开石头）未搬。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import random
import time
import math
from collections.abc import Sequence
from typing import Any, Mapping

from .wallet import authority as _authority
from .player import PlayerDoc

EXT_KEY = "physique"

LIGHT_STEP = 9_000            # 原 9,000 万 ÷1000
LIGHT_CAP = 90_000            # 原 9 亿 ÷1000
SAMSARA_MAX = 9
SAMSARA_CHANCE = 0.75
SAMSARA_EFF = {1: 0.30, 2: 0.35, 3: 0.40, 4: 0.45, 5: 0.50, 6: 0.55,
               7: 0.60, 8: 0.65, 9: 1.00}
SAMSARA_EFF[9] = 1.00

# 阶段表：key → (阶段, 灵根名, 三维乘数, eff, 权柄门槛, 需已学功法, 需道具)
SUN_PATH = {
    1: ("太阳神体", 2.0, 1.10, 7, ("太阳真经",), ("扶桑神枝",)),
    2: ("太阳圣皇体", 3.5, 1.25, 15, ("太阳真经·仙台卷", "大日涅槃诀"), ()),
}
MOON_PATH = {
    1: ("太阴神体", 2.0, 1.10, 7, ("太阴真经",), ("地命果",)),
    2: ("太阴圣皇体", 3.5, 1.25, 15, ("太阴真经·仙台卷",), ()),
}
KING_PATH = {
    1: ("小成·神王体", 1.5, 1.05, 7, (), ()),
    2: ("大成·神王体", 2.5, 1.20, 15, ("斗字秘",), ()),
}

_ROOT_BASE_NAMES = {"sun": "太阳之体", "moon": "太阴之体", "king": "神王体"}
_SNAPSHOT_FALLBACKS = {
    "太阳神体": {"id": 7010015, "type": "小成神体", "eff": 1.0, "法球倍率": 1.2,
                 "攻击": 1.2, "防御": 1.0, "生命": 0.8, "生命本源": 50, "稀有度": 7},
    "太阳圣皇体": {"id": 7010015, "type": "大成神体", "eff": 3.0, "法球倍率": 1.75,
                   "攻击": 2.2, "防御": 1.8, "生命": 2.0, "生命本源": 100, "稀有度": 8},
    "太阴神体": {"id": 7010016, "type": "小成神体", "eff": 1.2, "法球倍率": 1.4,
                 "攻击": 0.8, "防御": 1.5, "生命": 1.2, "生命本源": 50, "稀有度": 7},
    "太阴圣皇体": {"id": 7010017, "type": "大成神体", "eff": 3.5, "法球倍率": 2.0,
                   "攻击": 1.5, "防御": 2.5, "生命": 2.5, "生命本源": 100, "稀有度": 8},
    "小成·神王体": {"id": 7010015, "type": "小成神王体", "eff": 2.0, "法球倍率": 1.0,
                    "攻击": 1.0, "防御": 0.8, "生命": 0.75, "生命本源": 50, "稀有度": 7},
    "大成·神王体": {"id": 7010015, "type": "大成神王体", "eff": 2.5, "法球倍率": 1.5,
                    "攻击": 2.0, "防御": 1.5, "生命": 1.8, "生命本源": 100, "稀有度": 8},
}


def _defaults() -> dict[str, Any]:
    return {"sun": 0, "moon": 0, "king": 0, "samsara": 0, "points": 0,
            "fortune": False, "demon": False, "light_total": 0,
            "wuzu_approved": False, "wuzu_authority_used": False}


def save(doc: Any, st: Mapping[str, Any]) -> None:
    ext = getattr(doc, "ext", None)
    if isinstance(ext, dict):
        ext[EXT_KEY] = dict(st)


def _sync_samsara_legacy(doc: Any, st: Mapping[str, Any]) -> None:
    """Mirror updated samsara fields for existing consumers of preserved source state."""
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return
    if "lunhui" in ext:
        ext["lunhui"] = int(st.get("samsara", 0) or 0)
    legacy = ext.get("legacy_source")
    updated = dict(legacy) if isinstance(legacy, Mapping) else {}
    updated["lunhui"] = int(st.get("samsara", 0) or 0)
    updated["轮回点"] = int(st.get("points", 0) or 0)
    ext["legacy_source"] = updated


def state_of(doc: Any) -> dict[str, Any]:
    ext = getattr(doc, "ext", None)
    raw = ext.get(EXT_KEY) if isinstance(ext, dict) else None
    st = _defaults()
    if isinstance(raw, dict):
        st.update(raw)
    legacy = ext.get("legacy_source") if isinstance(ext, dict) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    root = ext.get("linggen") if isinstance(ext, Mapping) else None
    root_name = str(root.get("name") or "") if isinstance(root, Mapping) else ""
    chinese_turns = "一二三四五六七八九"
    inferred_turn = next((turn for turn in range(1, SAMSARA_MAX + 1)
                          if root_name in {f"{turn}转轮回体", f"{chinese_turns[turn - 1]}转轮回体",
                                           f"九转轮回体·{turn}转",
                                           f"九转轮回体·{chinese_turns[turn - 1]}转"}), 0)
    if root_name == "九转轮回体":
        inferred_turn = SAMSARA_MAX
    try:
        st["samsara"] = max(int(st.get("samsara", 0) or 0),
                            int(legacy.get("lunhui", legacy.get("轮回", 0)) or 0),
                            inferred_turn)
        st["points"] = max(int(st.get("points", 0) or 0),
                           int(legacy.get("轮回点", legacy.get("lunhui_points", 0)) or 0))
    except (TypeError, ValueError, OverflowError):
        st["samsara"] = max(0, inferred_turn)
    root_stage = {
        "太阳之体": ("sun", 0), "太阳神体": ("sun", 1), "太阳圣皇体": ("sun", 2),
        "太阴之体": ("moon", 0), "太阴神体": ("moon", 1), "太阴圣皇体": ("moon", 2),
        "神王体": ("king", 0), "小成·神王体": ("king", 1), "大成·神王体": ("king", 2),
        # Migrate the two names written by an earlier port to the source's names.
        "神王体·小成": ("king", 1), "神王体·大成": ("king", 2),
    }.get(root_name)
    if root_stage:
        st[root_stage[0]] = root_stage[1]
    if root_name in {"命运神道体", "彼岸·命运神道体"}:
        st["fortune"] = True
    if root_name == "极道天魔":
        st["demon"] = True
    for k in ("sun", "moon", "king", "samsara", "points", "light_total"):
        st[k] = int(st.get(k, 0) or 0)
    st["fortune"] = bool(st.get("fortune"))
    st["demon"] = bool(st.get("demon"))
    st["wuzu_approved"] = bool(st.get("wuzu_approved"))
    st["wuzu_authority_used"] = bool(st.get("wuzu_authority_used"))
    save(doc, st)
    return st


def _lg(doc: Any) -> dict[str, Any]:
    ext = getattr(doc, "ext", None)
    lg = ext.get("linggen") if isinstance(ext, dict) else None
    return lg if isinstance(lg, dict) else {}


def _active_avatar_name(doc: Any) -> str:
    ext = getattr(doc, "ext", {}) or {}
    zt = ext.get("zhutian") if isinstance(ext, Mapping) else None
    zt = zt if isinstance(zt, Mapping) else {}
    current = str(zt.get("current") or "").strip()
    if current:
        return "" if current == "本源" else current
    root_name = str(_lg(doc).get("name") or "")
    try:
        from . import zhutian
        legacy_name = zhutian.active_legacy_avatar_name(root_name)
    except (AttributeError, TypeError, ValueError):
        legacy_name = ""
    if legacy_name:
        return legacy_name
    return ""


def _learned(doc: Any) -> set[str]:
    return {str(x) for x in ((getattr(doc, "ext", {}) or {}).get("gongfa") or [])}


def _rename(doc: Any, name: str, mult: float, eff: float | None = None) -> str:
    lg = _lg(doc)
    old = str(lg.get("name") or "")
    lg["name"] = name
    if mult != 1.0:
        for k in ("atk", "def", "hp"):
            lg[k] = round(float(lg.get(k, 0) or 0) * mult, 3)
    if eff is not None:
        lg["eff"] = float(eff)
    ext = getattr(doc, "ext", None)
    if isinstance(ext, dict):
        ext["linggen"] = lg
    return old


def _generic_awaken(doc: PlayerDoc, path: Mapping[int, tuple], stage_key: str,
                    label: str, inv: Mapping[str, int],
                    now: float | None = None,
                    table: Sequence[Mapping[str, Any]] | None = None
                    ) -> tuple[bool, str, dict[str, int]]:
    now = time.time() if now is None else float(now)
    st = state_of(doc)
    root = _lg(doc)
    root_name = str(root.get("name") or "")
    base_name = _ROOT_BASE_NAMES[stage_key]
    stage_names = [base_name, *(str(path[index][0]) for index in sorted(path))]
    aliases = {"神王体·小成": "小成·神王体", "神王体·大成": "大成·神王体"}
    root_name = aliases.get(root_name, root_name)
    try:
        cur = stage_names.index(root_name)
    except ValueError:
        return False, f"你当前的灵根【{root_name or '未知'}】不属于{label}觉醒线。", {}
    st[stage_key] = cur
    nxt = cur + 1
    if nxt not in path:
        return False, f"【{label}】已至最终形态（{path[max(path)][0]}）。", {}
    name, mult, eff, gate, gongfas, items = path[nxt]
    from . import extra_cultivation, life_source, linggen
    level = extra_cultivation.level_of(doc, "mijing")
    if level < gate:
        return False, f"【{label}·第{nxt}阶】需人体秘境第 {gate} 境，当前第 {level} 境。", {}
    missing_g = [g for g in gongfas if g not in _learned(doc)]
    if missing_g:
        return False, f"需先参悟：{'、'.join(missing_g)}（#学习 功法名）。", {}
    if stage_key == "king" and nxt == 2:
        legacy = doc.ext.get("legacy_source")
        legacy = legacy if isinstance(legacy, Mapping) else {}
        inheritance = doc.ext.get("遮天帝经传承")
        inheritance = inheritance if isinstance(inheritance, Mapping) else legacy.get("遮天帝经传承")
        hengyu = inheritance.get("恒宇经") if isinstance(inheritance, Mapping) else None
        if not (isinstance(hengyu, Mapping) and bool(hengyu.get("completed"))) \
                and "恒宇经" not in _learned(doc):
            return False, "神王体大成需完成姜家恒宇经传承，或已掌握完整《恒宇经》。", {}
    delta: dict[str, int] = {}
    missing_i = []
    for it in items:
        if int((inv or {}).get(it, 0) or 0) < 1:
            missing_i.append(it)
        else:
            delta[it] = -1
    if missing_i:
        return False, f"觉醒材料不足，尚缺：{'、'.join(missing_i)}（#哪里有 {missing_i[0]}）。", {}
    current_life = life_source.current(doc)
    expected_life = life_source.root_base(doc)
    if abs(current_life - expected_life) > 1e-6:
        return False, f"生命本源亏空（{current_life:g}/{expected_life:g}），无法承受体质蜕变。", {}
    row = next((entry for entry in table or ()
                if isinstance(entry, Mapping) and str(entry.get("name") or "") == name), None)
    if row is None:
        row = {"name": name, **_SNAPSHOT_FALLBACKS[name]}
    old = root_name
    snap = linggen.snapshot(row)
    snap["awaken"] = int(root.get("awaken", 0) or 0)
    doc.ext["linggen"] = snap
    life_source.reset_to_root_base(doc)
    st[stage_key] = nxt
    save(doc, st)
    atk, dfn, hp, origin = linggen.stats_of(snap)
    return True, (f"≡≡≡ {label}觉醒 ≡≡≡\n{old} → 【{name}】！\n"
                  f"eff ×{float(snap.get('eff', eff)):g}｜攻击 +{atk:.0%}｜防御 +{dfn:.0%}｜"
                  f"生命 +{hp:.0%}｜生命本源上限 +{_format_game_number(origin, precision=0)}"
                  + (f"｜消耗 {'、'.join(items)}" if items else "")
                  + "｜灵根快照已整体替换"), delta


def awaken_sun(doc: PlayerDoc, inv: Mapping[str, int], now: float | None = None,
               table: Sequence[Mapping[str, Any]] | None = None,
               ) -> tuple[bool, str, dict[str, int]]:
    return _generic_awaken(doc, SUN_PATH, "sun", "太阳体", inv, now, table)


def awaken_moon(doc: PlayerDoc, inv: Mapping[str, int], now: float | None = None,
                table: Sequence[Mapping[str, Any]] | None = None,
                ) -> tuple[bool, str, dict[str, int]]:
    return _generic_awaken(doc, MOON_PATH, "moon", "太阴体", inv, now, table)


def awaken_king(doc: PlayerDoc, inv: Mapping[str, int], now: float | None = None,
                table: Sequence[Mapping[str, Any]] | None = None,
                ) -> tuple[bool, str, dict[str, int]]:
    return _generic_awaken(doc, KING_PATH, "king", "神王体", inv, now, table)


def awaken_liuying(doc: PlayerDoc, inv: Mapping[str, int],
                    table: Sequence[Mapping[str, Any]] | None = None
                    ) -> tuple[bool, str, dict[str, int]]:
    """#流萤觉醒: transform the native Star Rail root into its SAM form."""
    root = _lg(doc)
    if str(root.get("name") or "") != "少女流萤" or str(root.get("type") or "") != "星铁":
        return False, "只有「少女流萤」灵根可以开启流萤觉醒。", {}
    active_avatar = _active_avatar_name(doc)
    if active_avatar and active_avatar != "本源":
        return False, f"请先发送「#装载化身 本源」解除【{active_avatar}】化身，再进行流萤觉醒。", {}
    from . import extra_cultivation, life_source, linggen
    level = extra_cultivation.level_of(doc, "mijing")
    if level < 15:
        return False, f"流萤觉醒需人体秘境达到第 15 境（当前第 {level} 境）。", {}
    current_life = life_source.current(doc)
    expected_life = life_source.root_base(doc)
    if abs(current_life - expected_life) > 1e-6:
        return False, f"生命本源亏空（{current_life:g}/{expected_life:g}），无法承受觉醒仪式。", {}
    costs = {"星核": 10, "命途碎片": 10}
    missing = [f"{name}×{qty}" for name, qty in costs.items()
               if int((inv or {}).get(name, 0) or 0) < qty]
    if missing:
        return False, "流萤觉醒材料不足：" + "、".join(missing) + "。", {}
    target_name = "流萤萨姆机甲"
    row = next((entry for entry in table or ()
                if isinstance(entry, Mapping) and str(entry.get("name") or "") == target_name), None)
    if row is None:
        return False, "灵根表缺少「流萤萨姆机甲」，本次未扣材料。", {}
    old = str(root.get("name") or "少女流萤")
    snap = linggen.snapshot(row)
    snap["awaken"] = int(root.get("awaken", 0) or 0)
    doc.ext["linggen"] = snap
    life_source.reset_to_root_base(doc)
    return True, ("【星核猎手·流萤（萨姆）】\n"
                  "十枚星核与十枚命途碎片完成同步，少女流萤已蜕变为流萤·萨姆机甲。\n"
                  f"灵根快照：{old} → 流萤·萨姆机甲｜eff ×{float(snap.get('eff', 1)):g}；"
                  "生命本源已恢复至新上限。"), {"星核": -10, "命途碎片": -10}


# ---------------------------------------------------------------- 九转轮回

def offer_stone(doc: Any, inv: Mapping[str, int]) -> tuple[bool, str, dict[str, int]]:
    """#供奉奇怪的石头：轮回点 +1。"""
    if int((inv or {}).get("奇怪的石头", 0) or 0) < 1:
        return False, "你并没有【奇怪的石头】——何处机缘见得，供奉便是轮回之资。", {}
    st = state_of(doc)
    st["points"] = int(st["points"]) + 1
    save(doc, st)
    return True, f"【供奉】轮回碑上又亮一盏灯——轮回点 {st['points']}。", {"奇怪的石头": -1}


def reincarnate(doc: PlayerDoc, now: float | None = None,
                rng: random.Random | None = None,
                table: Sequence[Mapping[str, Any]] | None = None
                ) -> tuple[bool, str, dict[str, int]]:
    """#轮回：source's 25% failure, heaven-jail penalty, and rebirth reset."""
    now = time.time() if now is None else float(now)
    rng = rng or random.Random()
    st = state_of(doc)
    if st["samsara"] >= SAMSARA_MAX or st.get("fortune") or st.get("demon") \
            or str(_lg(doc).get("name") or "") in {"九转轮回体", "命运神道体",
                                                    "彼岸·命运神道体", "极道天魔"}:
        return False, "九转已满——生死簿上你的名字早已划去。", {}
    active_avatar = _active_avatar_name(doc)
    if active_avatar and active_avatar != "本源":
        return False, f"当前正装载化身【{active_avatar}】，请先发送「#装载化身 本源」再进行轮回。", {}
    if int(getattr(doc, "realm_index", 0) or 0) < 41:
        return False, "轮回之门只为仙人而开（登仙后方可 #轮回）。", {}
    if st["points"] < 1:
        doc.ext["hp"] = 10
        return True, ("此生轮回点已消耗殆尽，未能躲过天机；未入天牢，"
                      "当前气血降至 10。可用「#供奉奇怪的石头」积累轮回点。"), {}
    shouyuan = int(float((getattr(doc, "ext", {}) or {}).get("shouyuan", 0) or 0))
    if shouyuan <= 500:
        return False, "轮回需真实寿元大于 500 年（当前不足）——先延寿。", {}
    equipment = doc.ext.get("equipment") if isinstance(doc.ext.get("equipment"), Mapping) else {}
    weapon = equipment.get("武器") if isinstance(equipment, Mapping) else None
    if isinstance(weapon, Mapping) and float(weapon.get("HP", 0) or 0) < 0:
        return False, (f"身上携带邪祟之物「{weapon.get('name') or '武器'}」，"
                       "无法轮回；先卸下该武器。"), {}
    n = st["samsara"] + 1
    ext = getattr(doc, "ext", {})
    if rng.random() <= 1.0 - SAMSARA_CHANCE:
        st["points"] = int(st["points"]) - 1
        _sync_samsara_legacy(doc, st)
        save(doc, st)
        from .wallet import set_xueqi as _set_xueqi, xueqi as _xueqi
        doc.ext["hp"] = 1
        doc.exp = max(0, int(doc.exp or 0) - 10_000_000)
        _set_xueqi(doc, _xueqi(doc) + 1_141_919)
        doc.stones = max(0, int(doc.stones or 0) - 10_000_000)
        doc.ext["banned"] = True
        doc.ext["jail_until"] = float(now) + 24 * 60 * 60
        return True, (f"【轮回 · 第 {n} 转失败】未能躲过天机，被天庭搜捕并打入天牢。\n"
                      "当前气血降至 1，修为 -1000 万、灵石 -1000 万、血气 +1141919；轮回点已耗。"), {}
    st["points"] = int(st["points"]) - 1
    st["samsara"] = n
    _sync_samsara_legacy(doc, st)
    legacy = ext.get("legacy_source") if isinstance(ext, dict) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    ward = bool((ext.get("reincarnation_ward") if isinstance(ext, dict) else False)
                or (ext.get("lunhuiBH") if isinstance(ext, Mapping) else False)
                or legacy.get("lunhuiBH"))
    if ward:
        if isinstance(ext, dict):
            ext.pop("reincarnation_ward", None)
            if "lunhuiBH" in ext:
                ext["lunhuiBH"] = 0
            old_legacy = ext.get("legacy_source")
            if isinstance(old_legacy, dict):
                old_legacy["lunhuiBH"] = 0
        from .wallet import xueqi as _ward_xueqi, set_xueqi as _ward_set_xueqi
        doc.exp = max(0, int(doc.exp or 0) - 10_000_000)
        _ward_set_xueqi(doc, max(0, _ward_xueqi(doc) - 10_000_000))
        ward = True
    else:
        ward = False
        from .wallet import set_xueqi as _set_xueqi
        doc.physique_index = max(0, int(math.ceil((int(doc.physique_index) + 1) / 2)) - 1)
        doc.exp = 0
        _set_xueqi(doc, 0)
    doc.realm_index = 8
    from . import life_source, plane as plane_mod, linggen
    plane_state = plane_mod.state_of(doc)
    plane_state["current"] = plane_mod.DEFAULT_PLANE
    plane_state["travel"] = None
    current_root = _lg(doc)
    target_name = f"{n}转轮回体"
    row = next((entry for entry in table or ()
                if isinstance(entry, Mapping) and str(entry.get("name") or "") == target_name), None)
    if row is None:
        row = {
            "id": 700990 + n, "name": target_name, "type": "转生",
            "eff": SAMSARA_EFF.get(n, 0.5),
            "法球倍率": float((0.2, 0.23, 0.26, 0.3, 0.33, 0.36, 0.39, 0.42, 1.0)[n - 1]),
            "攻击": 0, "防御": 0, "生命": 0, "生命本源": 0, "稀有度": n + 1,
        }
    root = linggen.snapshot(row)
    root["awaken"] = int(current_root.get("awaken", 0) or 0)
    doc.ext["linggen"] = root
    life_source.reset_to_root_base(doc)
    save(doc, st)
    technique = f"{n}转轮回"
    delta = {technique: 1}
    tail = "九转功成！生死已超脱，可 #消耗轮回道果 问鼎命运。" if n == SAMSARA_MAX else ""
    if ward:
        tail += " 轮回阵旗护住了修为与血气，只消耗各 1000 万。"
    else:
        tail += " 主境重置至第 9 境，炼体境界折半，修为与血气归零。"
    return True, (f"≡≡≡ 轮回 · 第 {n} 转 ≡≡≡\n"
                  f"灵根蜕变为【{target_name}】（eff ×{SAMSARA_EFF.get(n, 0.5):g}）"
                  f"｜主境降至仙界，位面归凡间。{tail}"), delta


def consume_samsara_fruit(doc: Any, inv: Mapping[str, int],
                          table: Sequence[Mapping[str, Any]] | None = None,
                          ) -> tuple[bool, str, dict[str, int]]:
    """#消耗轮回道果：九转轮回体 → 命运神道体。"""
    st = state_of(doc)
    root = _lg(doc)
    if st["samsara"] < SAMSARA_MAX or str(root.get("name") or "") != "九转轮回体":
        return False, "唯有九转轮回体可吞【轮回道果】。", {}
    if st.get("fortune"):
        return False, "你已是【命运神道体】——因果在握，何须再吞。", {}
    if int((inv or {}).get("轮回道果", 0) or 0) < 1:
        return False, "你并没有【轮回道果】。", {}
    target_name = "命运神道体"
    row = next((entry for entry in table or ()
                if isinstance(entry, Mapping) and str(entry.get("name") or "") == target_name), None)
    if row is None:
        row = {"id": 7010009, "name": target_name, "type": "命运", "归类": "神魔",
               "eff": 1.75, "法球倍率": 1.75, "攻击": 2, "防御": 3,
               "生命": 2, "生命本源": 150, "稀有度": 8}
    from . import life_source, linggen
    snapshot = linggen.snapshot(row)
    snapshot["awaken"] = int(root.get("awaken", 0) or 0)
    doc.ext["linggen"] = snapshot
    life_source.reset_to_root_base(doc)
    st["fortune"] = True
    save(doc, st)
    return True, ("≡≡≡ 命运神道体 ≡≡≡\n因果线在你眼中纤毫毕现——"
                  "eff ×1.75，#消耗光阴火/光阴石/光阴水 已解封。"), {"轮回道果": -1}


def seek_wuzu(doc: Any, inv: Mapping[str, int],
              ) -> tuple[bool, str, dict[str, int]]:
    """#寻找武祖：持有仙武界坐标后，以 10 枚彼岸轮回果和 10 缕纪元之力求见。"""
    st = state_of(doc)
    ext = getattr(doc, "ext", None)
    ext = ext if isinstance(ext, dict) else {}
    legacy_raw = ext.get("legacy_source")
    legacy = legacy_raw if isinstance(legacy_raw, Mapping) else {}

    coordinate_owned = bool(
        ext.get("immortal_world_coordinate_obtained")
        or legacy.get("仙武界坐标已获得")
        or legacy.get("仙武界坐标")
    )
    if not coordinate_owned and int((inv or {}).get("仙武界坐标", 0) or 0) < 1:
        return False, "你尚未寻得仙武界坐标，无法定位武祖叶萧。", {}
    approved = bool(st.get("wuzu_approved") or legacy.get("武祖叶萧认可"))
    if approved:
        return False, "武祖叶萧已认可你的道途，无需再次寻找。", {}

    fruit_count = max(0, int((inv or {}).get("彼岸轮回果", 0) or 0))
    era_count = max(0, int((inv or {}).get("纪元之力", 0) or 0))
    if fruit_count < 10 or era_count < 10:
        return False, (f"武祖叶萧审视着你的积累：彼岸轮回果 {fruit_count}/10，"
                       f"纪元之力 {era_count}/10。"), {}

    st["wuzu_approved"] = True
    save(doc, st)
    legacy_next = dict(legacy)
    legacy_next["仙武界坐标已获得"] = True
    legacy_next["武祖叶萧认可"] = True
    ext["legacy_source"] = legacy_next
    ext["immortal_world_coordinate_obtained"] = True
    doc.ext = ext
    return True, ("你循坐标抵达仙武界。武祖叶萧以武道天心熔炼十枚彼岸轮回果与"
                  "十缕纪元之力，赐下【武祖权柄】。"), {
                      "彼岸轮回果": -10,
                      "纪元之力": -10,
                      "武祖权柄": 1,
                  }


def consume_wuzu_authority(doc: Any, inv: Mapping[str, int],
                           ) -> tuple[bool, str, dict[str, int]]:
    """使用【武祖权柄】：获得原版彼岸·命运神道体，并重置当前生命本源。"""
    st = state_of(doc)
    ext = getattr(doc, "ext", None)
    ext = ext if isinstance(ext, dict) else {}
    legacy_raw = ext.get("legacy_source")
    legacy = legacy_raw if isinstance(legacy_raw, Mapping) else {}
    approved = bool(st.get("wuzu_approved") or legacy.get("武祖叶萧认可"))
    if not approved:
        return False, ("武祖权柄尚未承认你的武道真意；需先持仙武界坐标发送"
                       "【#寻找武祖】，得到武祖叶萧认可。"), {}
    current_root_name = str(_lg(doc).get("name") or "")
    if (st.get("wuzu_authority_used") or legacy.get("武祖权柄已使用")
            or current_root_name == "彼岸·命运神道体"):
        return False, "武祖权柄已融入你的道果，无需再次使用。", {}
    if int((inv or {}).get("武祖权柄", 0) or 0) < 1:
        return False, "你并没有【武祖权柄】。", {}

    from . import linggen, life_source

    root = linggen.snapshot({
        "id": 7010009,
        "name": "彼岸·命运神道体",
        "type": "天命武祖",
        "eff": 5,
        "法球倍率": 5,
        "攻击": 8,
        "防御": 3,
        "生命": 8,
        # UserHome.js explicitly sets the awakened root's life-source value to
        # 100; the current separate life_source balance is BASE + origin = 200.
        "生命本源": 100,
        "稀有度": 9,
    })
    ext["linggen"] = root
    doc.ext = ext
    life_source.reset_to_root_base(doc)
    st["fortune"] = True
    st["wuzu_authority_used"] = True
    save(doc, st)
    legacy_next = dict(legacy)
    legacy_next["武祖权柄已使用"] = True
    legacy_next["彼岸命运神道体"] = True
    ext["legacy_source"] = legacy_next
    return True, ("【武祖权柄·天命加身】灵根极致蜕变为【彼岸·命运神道体】！"
                  "命运长河显化，彼岸金桥已成；当前生命本源已恢复至新灵根上限。"), {
                      "武祖权柄": -1,
                  }


def consume_light(doc: Any, kind: str, inv: Mapping[str, int],
                  ) -> tuple[bool, str, dict[str, int]]:
    """#消耗光阴火/光阴石/光阴水：三维 +9,000/枚（上限 90,000）。"""
    kind = (kind or "").strip()
    if kind not in ("光阴火", "光阴石", "光阴水"):
        return False, "用法：#消耗光阴火 / #消耗光阴石 / #消耗光阴水。", {}
    st = state_of(doc)
    if not (st.get("fortune") or st.get("demon")):
        return False, "光阴三品唯【命运神道体】与【极道天魔】可炼。", {}
    if st["light_total"] >= LIGHT_CAP:
        return False, f"光阴之力已臻上限（+{_format_game_number(LIGHT_CAP)} 三维）。", {}
    if int((inv or {}).get(kind, 0) or 0) < 1:
        return False, f"你并没有【{kind}】。", {}
    gain = min(LIGHT_STEP, LIGHT_CAP - st["light_total"])
    lg = _lg(doc)
    for k in ("atk", "def", "hp"):
        lg[k] = round(float(lg.get(k, 0) or 0) + gain, 3)
    ext = getattr(doc, "ext", None)
    if isinstance(ext, dict):
        ext["linggen"] = lg
    st["light_total"] = int(st["light_total"]) + gain
    save(doc, st)
    return True, (f"【{kind}】化作长河倒灌己身——三维 +{_format_game_number(gain)}"
                  f"（光阴总量 {_format_game_number(st['light_total'])}/{_format_game_number(LIGHT_CAP)}）。"), {kind: -1}


def demon_god(doc: Any, inv: Mapping[str, int],
              table: Sequence[Mapping[str, Any]] | None = None
              ) -> tuple[bool, str, dict[str, int]]:
    """#消耗邪神道果：九重魔功 → 极道天魔。"""
    st = state_of(doc)
    current_root_name = str(_lg(doc).get("name") or "")
    if st.get("demon") or current_root_name == "极道天魔":
        return False, "你已是【极道天魔】——魔威滔天，何须再吞。", {}
    if current_root_name != "九重魔功":
        return False, "邪神道果唯「九重魔功」灵根可吞，当前灵根不相符。", {}
    if int((inv or {}).get("邪神道果", 0) or 0) < 1:
        return False, "你并没有【邪神道果】。", {}
    root = _lg(doc)
    target_name = "极道天魔"
    row = next((entry for entry in table or ()
                if isinstance(entry, Mapping) and str(entry.get("name") or "") == target_name), None)
    if row is None:
        row = {"id": 7010010, "name": target_name, "type": "天魔", "归类": "神魔",
               "eff": 2, "法球倍率": 2, "攻击": 3, "防御": 2,
               "生命": 2, "生命本源": 150, "稀有度": 8}
    from . import life_source, linggen
    snapshot = linggen.snapshot(row)
    snapshot["awaken"] = int(root.get("awaken", 0) or 0)
    doc.ext["linggen"] = snapshot
    life_source.reset_to_root_base(doc)
    st["demon"] = True
    st["samsara"] = 0
    _sync_samsara_legacy(doc, st)
    save(doc, st)
    return True, ("≡≡≡ 极 道 天 魔 ≡≡≡\n九重魔功轰然合流，魔气撕开天幕——"
                  "eff ×2.0，#消耗光阴火/光阴石/光阴水 已解封。"), {"邪神道果": -1}


def panel(doc: Any) -> str:
    st = state_of(doc)
    lg = _lg(doc)
    lines = ["--- 体质进阶 ---",
             f"当前灵根：【{lg.get('name', '?')}】（eff ×{float(lg.get('eff', 1) or 1):g}）",
             f"太阳体：第 {st['sun']} 阶｜太阴体：第 {st['moon']} 阶｜神王体：第 {st['king']} 阶",
             f"轮回：第 {st['samsara']}/9 转｜轮回点 {st['points']}"
             f"｜命运神道体：{'是' if st['fortune'] else '否'}｜极道天魔：{'是' if st['demon'] else '否'}",
             f"光阴三维加成：+{_format_game_number(st['light_total'])}/{_format_game_number(LIGHT_CAP)}",
             "指令：#太阳体觉醒 / #太阴体觉醒 / #神王体觉醒 / #轮回 / #供奉奇怪的石头 / "
             "#消耗轮回道果 / #寻找武祖 / #使用 武祖权柄 / "
             "#消耗光阴火|光阴石|光阴水 / #消耗邪神道果"]
    return "\n".join(lines)
