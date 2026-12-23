"""17 境通用证道与黑暗牢笼（原版 `apps/User/Level.js:1403-1569`）。

原版 `10 < mijinglevel_id < 18` 的通用块只在 17 境真正执行：10-16 境在更早的分支里
直接返回各自的劫数提示。原版成功分支缺少 `else`（`rand <= prob` 时无任何动作），
本移植按概率本意把 `rand <= prob` 当作正常晋升；失败后依次走
莫晓羽庇护 → 理想 → 剑云海庇护（黑暗牢笼豁免 ×5）→ 90 分钟黑暗牢笼。

黑暗牢笼在本移植落为 `doc.ext["黑暗牢笼"]` + `doc.state == "黑暗牢笼中"`；到期在
`_require_player` 惰性解除，下一次 `#证道` 补放原版「挣脱」文案。
"""
from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import math
from collections.abc import Mapping, Sequence
from typing import Any

MIJING17_LEVEL = 17
MIJING17_BASE_COST = 2 ** 17 * 250           # 原版 2^17×250000，按 /1000 口径折算
DARK_CAGE_SECONDS = 90 * 60
DARK_CAGE_RESOURCE_RATE = 0.3
_REALM_NAME_FALLBACK = {
    17: "仙台秘境——红尘仙", 18: "仙道领域——仙王",
    19: "仙道领域——仙王巨头", 20: "仙道领域——道祖准仙帝",
    21: "仙道领域——路尽级仙帝", 22: "祭道", 23: "祭道之上",
    24: "唯一道之上",
}

DARK_CAGE_FREED_TEXT = (
    "【黑暗牢笼】\n"
    "经过漫长的煎熬，你终于挣脱了黑暗枷锁！\n"
    "元神从永恒的沉沦中归来，重见天日！"
)

_MOXAOYU_TEXT = (
    "【天外来援】\n"
    "{name}盘坐于星空深处，周身道则轰鸣，血气如亿万星河奔腾！\n"
    "就在元神即将超脱的刹那，\n"
    "无尽黑雾自虚空裂缝中汹涌而出！\n"
    "亿万条冰冷的秩序锁链缠绕元神，\n"
    "接引古殿虚影显化，欲将其拖入永恒的沉沦！\n"
    "就在危急关头，忽然九天之上一只晶莹如玉的手掌压落，无量神辉驱散永恒黑暗！\n"
    "一位超然身影踏着岁月长河而来！\n"
    "他英姿伟岸，黑发如瀑，眸光开阖间有亿万宇宙生灭的景象浮现，浑身透发着睥睨万古的无敌气魄。\n"
    "神慧之光缭绕其身，每一步踏出，天地都在颤栗，大道都在哀鸣！\n"
    "举手投足间，命运洪流为之凝滞，万道法则为之俯首！\n"
    "不必害怕，一切有我！\n"
    "青年声如洪钟大吕，震得接引古殿剧烈摇晃，青铜巨门寸寸龟裂！\n"
    "其音波化作实质的金色符文，将缠绕{name}的黑暗锁链尽数震碎！\n"
    "无尽黑暗中，他如永恒神阳普照十方，\n"
    "黑暗物质触其神辉如冰雪消融，接引古殿在其威压下哀鸣解体！\n"
    "青年眸光一转，岁月长河被截断，万古前的恐怖存在在时间长河中显化身影却不敢踏出！\n"
    "有本座庇护，诸天万界无人可动你分毫！\n"
    "声震万古星河，永恒不朽的气息弥漫苍茫宇宙！\n"
    "黑暗牢笼在此威压下彻底崩灭，化作虚无！"
)

_IDEAL_TEXT = "【理想】捷克罗姆击碎黑暗锁链，本次免于囚禁；请再次尝试证道。"

_WARD_TEXT = (
    "【帝主护道】\n"
    "{name}盘坐于星空深处，周身道则轰鸣，血气如亿万星河奔腾！\n"
    "就在元神即将超脱的刹那，\n"
    "无尽黑雾自虚空裂缝中汹涌而出！\n"
    "亿万条冰冷的秩序锁链缠绕元神，\n"
    "接引古殿虚影显化，欲将其拖入永恒的沉沦！\n"
    "突然！\n"
    "一道贯穿古今的剑光撕裂黑暗！\n"
    "\"区区接引古殿，也敢动我剑云海之人？\"\n"
    "剑魔帝主的声音震碎万古虚空！\n"
    "三道帝级剑气：\n"
    "- 一道斩断秩序锁链\n"
    "- 一道劈开青铜巨门\n"
    "- 一道贯穿接引古殿！\n"
    "黑暗物质如潮水般退去，\n"
    "剑魔帝主虚影护住{name}元神：\n"
    "剩余庇护次数：{remaining}次"
)

_CAGE_TEXT = (
    "{name}盘坐星空，道则轰鸣，欲冲击境界壁垒。\n"
    "元神即将超脱时，大道反噬骤起！黑雾化作秩序锁链缠绕元神。\n"
    "\"黑暗侵袭！接引古殿的召唤！\" {name} 瞬间明悟。\n"
    "虚空裂开，青铜巨殿显化——接引古殿镇压万古轮回。\n"
    "元神被黑暗神链贯穿，意识在冰冷中沉沦。\n"
    "肉身因元神剥离而崩解，元神被关入永无天日的黑暗牢笼。\n"
    "等待的是永恒放逐，最终化为黑暗源头的一部分。"
)


def _ext(doc: Any) -> dict[str, Any]:
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        ext = {}
        setattr(doc, "ext", ext)
    return ext


def mijing17_cost(era_rate: float) -> int:
    return max(1, int(math.ceil(MIJING17_BASE_COST * float(era_rate))))


def dark_cage_until(doc: Any) -> float:
    cage = _ext(doc).get("黑暗牢笼")
    if not isinstance(cage, Mapping):
        return 0.0
    try:
        return float(cage.get("until", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0


def clear_dark_cage(doc: Any) -> bool:
    cage = _ext(doc).pop("黑暗牢笼", None)
    if not isinstance(cage, Mapping):
        return False
    _ext(doc)["黑暗牢笼刚挣脱"] = True
    if getattr(doc, "state", "") == "黑暗牢笼中":
        doc.state, doc.state_start = "空闲", 0.0
    return True


def _moxaoyu_protected(doc: Any) -> bool:
    ext = _ext(doc)
    legacy = ext.get("legacy_source")
    for holder in (ext, legacy if isinstance(legacy, Mapping) else None):
        if not isinstance(holder, Mapping):
            continue
        try:
            if int(holder.get("莫晓羽庇护", 0) or 0) == 1:
                return True
        except (TypeError, ValueError, OverflowError):
            continue
    return False


def _era_note(era_rate: float, era_name: str) -> tuple[str, str, str]:
    if float(era_rate) == 1.0:
        return f"当前时代: {era_name}", "", ""
    pct = abs(100 - int(round(float(era_rate) * 100)))
    change = "增加" if float(era_rate) > 1 else "减少"
    return (f"当前时代: {era_name} (消耗{change}{pct}%)",
            f"(×{float(era_rate):g})",
            f"【{era_name}影响】消耗{change}{pct}%")


def _advance17(doc: Any, cost: int) -> int:
    from . import extra_cultivation, wallet
    doc.exp = int(doc.exp) - int(cost)
    wallet.set_xueqi(doc, wallet.xueqi(doc) - int(cost))
    return extra_cultivation.advance_track(doc, "mijing")


def _success_messages(*, cost: int, era_rate: float, era_name: str,
                      target: int, realm_names: Sequence[Any] | None = None) -> list[str]:
    era_line, modifier, era_info = _era_note(era_rate, era_name)
    del era_line
    realm = ""
    for row in realm_names or ():
        if not isinstance(row, Mapping):
            continue
        try:
            matches = int(row.get("level_id", 0) or 0) == int(target)
        except (TypeError, ValueError, OverflowError):
            matches = False
        if matches:
            realm = str(row.get("level") or "").strip()
            break
    realm = realm or _REALM_NAME_FALLBACK.get(int(target), f"人体秘境第 {target} 境")
    lines = [
        "证道成功！当前时代：" + era_name,
        f"基础消耗：{_format_game_number(MIJING17_BASE_COST)}",
        f"实际消耗：{_format_game_number(cost)} {modifier}".rstrip(),
    ]
    if era_info:
        lines.append(era_info)
    lines.append(f"证道体系境界：{realm}")
    return ["\n".join(lines)]


def attempt_mijing17(doc: Any, *, now: float, era_rate: float, era_name: str,
                     rng: Any, ideal_authority: bool = False,
                     realm_names: Sequence[Any] | None = None) -> dict[str, Any]:
    """One original level-17 (#证道) attempt; caller persists doc on advance/notice."""
    from . import extra_cultivation, faction, wallet
    if extra_cultivation.level_of(doc, "mijing") != MIJING17_LEVEL:
        return {"kind": "unsupported", "messages": [], "advance": False}
    name = str(getattr(doc, "name", "") or getattr(doc, "uid", "") or "道友")
    cost = mijing17_cost(era_rate)
    missing_exp = max(0, cost - int(doc.exp))
    missing_blood = max(0, cost - wallet.xueqi(doc))
    if missing_exp or missing_blood:
        era_line, modifier, _ = _era_note(era_rate, era_name)
        lines = [
            "证道失败！资源不足",
            era_line,
            f"基础需求: {_format_game_number(MIJING17_BASE_COST)}",
            f"实际需求: {_format_game_number(cost)} {modifier}".rstrip(),
            f"修为差: {_format_game_number(missing_exp)}",
            f"血气差: {_format_game_number(missing_blood)}",
        ]
        return {"kind": "insufficient", "messages": ["\n".join(lines)],
                "cost": cost, "advance": False}

    messages: list[str] = []
    until = dark_cage_until(doc)
    if until and until <= float(now):
        clear_dark_cage(doc)
        messages.append(DARK_CAGE_FREED_TEXT)
    elif until:
        left = max(0, int(float(until) - float(now)))
        minutes, seconds = divmod(left, 60)
        messages.append("\n".join([
            "【元神囚禁】",
            f"{name}的元神被囚禁在黑暗牢笼中！",
            "冰冷的秩序锁链贯穿元神，",
            "粘稠的黑暗物质侵蚀着你的生命印记。",
            "接引古殿的青铜巨门隔绝了所有光明，",
            "你的意识在无尽的黑暗中沉沦...",
            f"剩余刑期：{minutes}分{seconds}秒",
            "无法证道！",
        ]))
        return {"kind": "caged", "messages": messages, "cost": cost, "advance": False}

    if float(rng.random()) > (0.7 - MIJING17_LEVEL / 100):
        if _moxaoyu_protected(doc):
            target = _advance17(doc, cost)
            messages.append(_MOXAOYU_TEXT.format(name=name))
            messages += _success_messages(cost=cost, era_rate=era_rate,
                                          era_name=era_name, target=target,
                                          realm_names=realm_names)
            return {"kind": "moxaoyu", "messages": messages, "cost": cost, "advance": True}

        ok, remaining, source = faction.consume_jyh_dark_cage_protection(
            doc, has_ideal_authority=bool(ideal_authority))
        if source == "理想":
            messages.append(_IDEAL_TEXT)
            return {"kind": "ideal", "messages": messages, "cost": cost, "advance": False}
        if ok:
            messages.append(_WARD_TEXT.format(name=name, remaining=remaining))
            return {"kind": "ward", "messages": messages, "cost": cost,
                    "advance": False, "ward_remaining": remaining}

        ext = _ext(doc)
        ext["黑暗牢笼"] = {"until": float(now) + DARK_CAGE_SECONDS, "started_at": float(now)}
        if hasattr(doc, "state"):
            doc.state, doc.state_start = "黑暗牢笼中", float(now)
        doc.exp = int(int(doc.exp) * DARK_CAGE_RESOURCE_RATE)
        wallet.set_xueqi(doc, int(wallet.xueqi(doc) * DARK_CAGE_RESOURCE_RATE))
        messages.append(_CAGE_TEXT.format(name=name))
        return {"kind": "cage", "messages": messages, "cost": cost, "advance": False,
                "cage_until": ext["黑暗牢笼"]["until"]}

    target = _advance17(doc, cost)
    messages += _success_messages(cost=cost, era_rate=era_rate,
                                  era_name=era_name, target=target,
                                  realm_names=realm_names)
    return {"kind": "success", "messages": messages, "cost": cost, "advance": True}
