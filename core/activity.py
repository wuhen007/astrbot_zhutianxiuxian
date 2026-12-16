"""活动系统：星海之缘 / 周年庆（W16-F1）——纯函数状态与结算。"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import random
import math
import time
from typing import Any, Mapping

from .player import PlayerDoc
from .clock import day_key

EXT_KEY = "activity"

DAILY_EXP = 100_000           # 原版每日修为/血气：十万 × 连签天数 × 命格倍率
STREAK_MILESTONE = 7
ANNIVERSARY_TICKETS = 1       # 原版 config/xiuxian/xiuxian.yaml.example Sign.ticket

APTITUDE_SEQUENCE = (
    "无化如是", "生而痴傻", "天弃之人", "先天不足", "平庸之资", "超凡资质",
    "天纵之资", "旷世奇才", "绝世天骄", "万古无双", "无演无尽",
)
APTITUDE_DESCRIPTIONS = {
    "无演无尽": "亘古绝今从未有，演尽诸天万界，此等天资已超脱天道束缚",
    "万古无双": "横推古今未来无对手，为修道而生，为应劫而至，永恒无敌",
    "绝世天骄": "惊才绝艳，具备帝姿，注定为一个时代的天地主角",
    "旷世奇才": "万年难遇，此等资质放眼九天十地也是难寻",
    "天纵之资": "天赋异禀，媲美上古大教的天才",
    "超凡资质": "资质超凡，注定异于常人",
    "平庸之资": "资质平平，勉勉强强",
    "先天不足": "先天有缺，修炼事倍功半",
    "天弃之人": "被天道抛弃，修炼必遭反噬，但仍有希望",
    "生而痴傻": "天生愚笨，修炼难如登天",
    "无化如是": "无用之人，命中注定难有所作为，任何外力都无法改变",
}
APTITUDE_WUDAO_BONUS = {
    "普通灵根": 0.0, "未知": 0.0, "傻子": -0.3, "废品灵根": -0.5,
    "小灵根": -0.1, "垂髫": 0.0, "聪明": 0.05, "天才": 0.1,
    "天骄": 0.2, "超凡": 0.3, "绝世": 0.5,
    "无化如是": -0.30, "生而愚痴": -0.25, "生而痴傻": -0.25,
    "天弃之人": -0.20, "先天不足": -0.10, "平庸之资": 0.0,
    "超凡资质": 0.05, "天纵之资": 0.10, "旷世奇才": 0.15,
    "绝世天骄": 0.20, "万古无双": 0.25, "无演无尽": 0.30, "岁云": 0.30,
}


def _defaults() -> dict[str, Any]:
    return {"xh_day": "", "xh_streak": 0, "draws": 0, "chapters": 0,
            "zhenwo": False, "zn_day": "", "zn_streak": 0}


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
    legacy = ext.get("legacy_source") if isinstance(ext, dict) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    legacy_player = legacy.get("player") if isinstance(legacy.get("player"), Mapping) else legacy
    if not isinstance(raw, dict):
        st["draws"] = max(0, int(legacy_player.get("爱莉希雅召唤次数", 0) or 0))
        st["zhenwo"] = str((getattr(doc, "ext", {}) or {}).get("linggen", {}).get("type") or "") in {
            "真我·人之律者", "始源律者",
        }
        st["_legacyImported"] = True
    if not st.get("xh_day") and legacy.get("xinghailastsign_time"):
        st["xh_day"] = _legacy_date_key(legacy.get("xinghailastsign_time"))
        st["xh_streak"] = int(legacy.get("星海之缘签到天数", 0) or 0)
    if not st.get("zn_day") and legacy.get("lastsign_time2"):
        st["zn_day"] = _legacy_date_key(legacy.get("lastsign_time2"))
        st["zn_streak"] = int(legacy.get("新年签到天数", legacy.get("周年签到天数", 0)) or 0)
    for k in ("xh_streak", "draws", "chapters", "zn_streak"):
        st[k] = int(st.get(k, 0) or 0)
    st["zhenwo"] = bool(st.get("zhenwo"))
    save(doc, st)
    return st


def _legacy_date_key(value: Any) -> str:
    try:
        stamp = float(value)
        if stamp > 10_000_000_000:
            stamp /= 1000
        return _day_key(stamp)
    except (TypeError, ValueError, OverflowError):
        return ""


def _day_key(now: float) -> str:
    return day_key(now).replace("-", "")


def xinghai_sign(doc: PlayerDoc, now: float | None = None, reward_mult: float = 1.0,
                 ticket_count: int = ANNIVERSARY_TICKETS
                 ) -> tuple[bool, str, dict[str, int]]:
    """#星海之缘签到：修为血气×天数 + 群星秘钥 + 召唤次数；7 天里程碑。"""
    now = time.time() if now is None else float(now)
    if int(getattr(doc, "realm_index", 0) or 0) < 41:
        return False, "星海之缘需成仙方可参与（#登仙）。", {}
    st = state_of(doc)
    day = _day_key(now)
    if st.get("xh_day") == day:
        return False, "今日已在往世星海签到——明天再来。", {}
    if int(st.get("xh_streak", 0) or 0) >= 999:
        return False, "已领取往世星海七日礼包。", {}
    legacy_source = (getattr(doc, "ext", {}) or {}).get("legacy_source") or {}
    legacy_player = legacy_source.get("player") if isinstance(legacy_source, Mapping) else None
    legacy_player = legacy_player if isinstance(legacy_player, Mapping) else legacy_source
    if (int(legacy_player.get("星海之缘签到天数", 0) or 0) == 999
            or int(legacy_player.get("周年签到天数", 0) or 0) == 999):
        return False, "已领取往世星海七日礼包。", {}
    yesterday = _day_key(now - 86400)
    streak = int(st.get("xh_streak", 0) or 0) + 1 if st.get("xh_day") == yesterday else 1
    multiplier = max(0.0, float(reward_mult or 1.0))
    days = min(999, streak)
    gain = math.floor(DAILY_EXP * days * multiplier)
    st["xh_day"] = day
    st["xh_streak"] = streak
    if streak == STREAK_MILESTONE:
        st["xh_streak"] = 999
        doc.stones = int(getattr(doc, "stones", 0) or 0) + 200_000
        save(doc, st)
        delta = {"秘境之匙": 5, "真我宝盒": 1, "魔君讨伐令": 3, "群星秘钥": 5}
        return True, "【星海之缘 · 七日礼包】灵石+200,000｜群星秘钥×5｜秘境之匙×5｜魔君讨伐令×3｜真我宝盒×1", delta
    doc.exp = int(getattr(doc, "exp", 0) or 0) + gain
    xq = int(float((getattr(doc, "ext", {}) or {}).get("xueqi", 0) or 0)) + gain
    ext = getattr(doc, "ext", None)
    if isinstance(ext, dict):
        ext["xueqi"] = xq
    st["draws"] = int(st.get("draws", 0) or 0) + 1
    ticket_count = max(0, int(ticket_count))
    star_keys = math.floor(1 * multiplier)
    delta: dict[str, int] = {}
    if star_keys:
        delta["群星秘钥"] = star_keys
    if ticket_count:
        delta["秘境之匙"] = ticket_count
    msg = (f"【星海之缘签到 · 第 {streak} 天】\n"
           f"修为与血气各 +{_format_game_number(gain)}｜群星秘钥 ×1｜召唤次数 +1（现有 {st['draws']}）")
    save(doc, st)
    return True, msg, delta


def gacha(doc: PlayerDoc, times: int, now: float | None = None,
          rng: random.Random | None = None,
          *, exhaustive: bool = False) -> tuple[bool, str, dict[str, int]]:
    """爱莉希雅召唤；疯狂模式消耗全部剩余次数。"""
    now = time.time() if now is None else float(now)
    rng = rng or random.Random()
    st = state_of(doc)
    count = max(0, int(st.get("draws", 0) or 0)) if exhaustive else max(0, int(st.get("draws", 0) or 0))
    if not count:
        return False, "你没有爱莉希雅召唤次数。", {}
    if exhaustive:
        times = count
    else:
        # 普通召唤固定消耗一次；多次抽取只能走明确的一键/疯狂召唤入口。
        times = 1
    times = min(max(1, int(times or 1)), count)
    st["draws"] -= times
    summaries: list[str] = []
    delta: dict[str, int] = {}
    aptitude_before = aptitude_of(doc)
    success_count = 0
    failure_count = 0
    cultivation_gain = 0
    xueqi_gain = 0
    lines: list[str] = []
    for _ in range(times):
        if rng.random() <= 0.2:
            lines.append("召唤未能应答")
            failure_count += 1
            continue
        success_count += 1
        improvement = _improve_aptitude(doc, rng)
        reward_roll = rng.random()
        reward_lines: list[str] = []
        if reward_roll < 0.2:
            delta["真我宝盒"] = delta.get("真我宝盒", 0) + 1
            reward_lines.append("真我宝盒×1")
            for _ in range(2):
                material = ("无瑕水晶花", "誓约之证")[min(1, int(rng.random() * 2))]
                delta[material] = delta.get(material, 0) + 1
                reward_lines.append(f"{material}×1")
        elif reward_roll < 0.5:
            token = ("遣龙令", "遣虎令")[min(1, int(rng.random() * 2))]
            delta[token] = delta.get(token, 0) + 10
            reward_lines.append(f"{token}×10")
        else:
            delta["众生仙钓"] = delta.get("众生仙钓", 0) + 1
            delta["仙品秘境结算卡"] = delta.get("仙品秘境结算卡", 0) + 5
            from . import mingge
            cultivation_gain += math.floor(20_000_000 * max(0.0, 1.0 + mingge.bonus(doc, "修炼加成")))
            xueqi_gain += 20_000_000
            reward_lines.extend(("众生仙钓×1", "仙品秘境结算卡×5"))
        if reward_roll >= 0.5:
            reward_lines.extend(("修为+20,000,000", "血气+20,000,000"))
        if improvement:
            reward_lines.append(f"天资 {improvement[0]}→{improvement[1]}")
        if improvement and len(summaries) < 20:
            summaries.append(f"天资 {improvement[0]}→{improvement[1]}")
        lines.append("召唤成功｜" + "、".join(reward_lines))
    if cultivation_gain:
        doc.exp += cultivation_gain
    if xueqi_gain:
        doc.ext["xueqi"] = int(float(doc.ext.get("xueqi", 0) or 0)) + xueqi_gain
    current_aptitude = aptitude_of(doc)
    save(doc, st)
    if exhaustive:
        rewards_text = "、".join(f"{name}×{amount}" for name, amount in delta.items()) or "本次没有道具奖励"
        return True, (f"【一键召唤·往世乐土】共完成{times}次，成功响应{success_count}次、失败{failure_count}次\n"
                      + "\n".join(summaries[:20])
                      + f"\n天资：{aptitude_before or '平庸之资'}→{current_aptitude or aptitude_before or '平庸之资'}"
                      + f"\n奖励：{rewards_text}"
                      + (f"｜修为+{_format_game_number(cultivation_gain)}｜血气+{_format_game_number(xueqi_gain)}" if xueqi_gain else "")
                      + f"｜剩余召唤次数 {st['draws']}"), delta
    head = "【疯狂召唤 · 爱莉希雅】" if times > 1 else "【召唤 · 爱莉希雅】"
    return True, f"{head}×{times}\n" + "\n".join(lines) + f"\n剩余召唤次数 {st['draws']}", delta


def advance_zhenwo(doc: PlayerDoc, inventory: Mapping[str, int],
                   content: Any, *, active_avatar: str = "") -> tuple[bool, str, dict[str, int]]:
    """The original #真我觉醒 route: advance the Elysia root through two gated stages."""
    from . import extra_cultivation, life_source
    from .linggen import snapshot

    root = doc.ext.get("linggen") if isinstance(doc.ext.get("linggen"), Mapping) else {}
    root_name = str(root.get("name") or "")
    root_type = str(root.get("type") or "").replace("\u200b", "").strip()
    stages = {
        "无瑕之人": (15, "人之律者·爱莉希雅", "真我·人之律者",
                     {"往世乐土的记忆结晶": 5, "永恒的乐园之息": 5}),
        "真我·人之律者": (19, "始源之律者·爱莉希雅", "始源律者",
                           {"无瑕之证": 5, "终焉的启示": 5}),
    }
    stage = stages.get(root_type)
    if stage is None and root_type.replace("\u200b", "").strip() == "始源律者":
        stage = stages.get("真我·人之律者")
        if stage is not None:
            stage = (19, "始源之律者·爱莉希雅", "始源律者",
                     {"无瑕之证": 5, "终焉的启示": 5})
    if root_name not in ("爱莉希雅", "人之律者·爱莉希雅", "始源之律者·爱莉希雅") or stage is None:
        return False, "只有无瑕之人·爱莉希雅或人之律者·爱莉希雅才能开启真我觉醒。", {}
    expected_avatar = "爱莉希雅"
    if active_avatar and active_avatar != expected_avatar:
        return False, f"当前正装载化身【{active_avatar}】，请先发送 #装载化身 本源，再进行真我觉醒。", {}
    if life_source.current(doc) != life_source.maximum(doc):
        return False, f"生命本源未满（{life_source.current(doc):g}/{life_source.maximum(doc):g}），无法承载真我权柄。", {}
    min_level, target_name, target_type, costs = stage
    level = extra_cultivation.level_of(doc, "mijing")
    if level < min_level:
        gate_name = "准帝" if min_level == 15 else "仙王巨头"
        return False, f"需秘境体系达到{gate_name}（第 {min_level} 境，当前第 {level} 境）方可觉醒。", {}
    missing = [(name, count, max(0, int((inventory or {}).get(name, 0) or 0)))
               for name, count in costs.items()
               if int((inventory or {}).get(name, 0) or 0) < count]
    if missing:
        details = "、".join(f"{name}×{count}（现有{have}）" for name, count, have in missing)
        return False, f"真我觉醒材料不足：{details}。", {}
    row = content.by_name("item/灵根列表", target_name) if content else None
    if not isinstance(row, Mapping):
        return False, f"【{target_name}】灵根数据缺失，本次材料未消耗。", {}

    next_stage = 2 if root_type == "无瑕之人" else 3
    previous_max = life_source.maximum(doc)
    current = life_source.current(doc)
    doc.ext["linggen"] = snapshot(row)
    doc.ext.pop("aptitude", None)
    doc.ext.pop("aptitude_description", None)
    next_maximum = life_source.maximum(doc)
    life_source.set_current(doc, min(next_maximum, current + next_maximum - previous_max))
    zt = doc.ext.get("zhutian")
    if isinstance(zt, dict):
        avatars = zt.get("avatars") if isinstance(zt.get("avatars"), dict) else {}
        if zt.get("bound") or zt.get("current") == "爱莉希雅" or root_name != "爱莉希雅" or "爱莉希雅" in avatars:
            from . import zhutian
            if zt.get("bound") and not zt.get("origin_root"):
                # 本源快照记录觉醒前的灵根，供 #装载化身 本源 回切；不能等
                # sync_legacy_avatar_root 在灵根替换后读取新根。
                zt["origin_root"] = dict(root)
                doc.ext["zhutian"] = zt
            zhutian.sync_legacy_avatar_root(doc, row, "爱莉希雅", stage=next_stage)
    delta = {name: -count for name, count in costs.items()}
    return True, f"真我权柄苏醒，灵根进阶为【{target_name}】！", delta


def aptitude_wudao_bonus(doc: PlayerDoc) -> float:
    ext = getattr(doc, "ext", {}) or {}
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    daotreasure = ext.get("daotreasure") if isinstance(ext, Mapping) else None
    daotreasure = daotreasure if isinstance(daotreasure, Mapping) else {}
    root = ext.get("linggen") if isinstance(ext, Mapping) else None
    root = root if isinstance(root, Mapping) else {}
    name = str(ext.get("aptitude") or daotreasure.get("aptitude")
               or legacy.get("天资等级") or root.get("资质") or "")
    if name == "岁云":
        name = "无演无尽"
    if ext.get("aptitude_wudao_bonus") is not None:
        try:
            return max(-0.5, min(0.5, float(ext["aptitude_wudao_bonus"])))
        except (TypeError, ValueError):
            pass
    return float(APTITUDE_WUDAO_BONUS.get(name, 0.0))


def aptitude_of(doc: PlayerDoc) -> str:
    """Current portable name used by progression gates and legacy player fallbacks."""
    ext = getattr(doc, "ext", {}) or {}
    legacy = ext.get("legacy_source") if isinstance(ext, Mapping) else None
    legacy = legacy if isinstance(legacy, Mapping) else {}
    daotreasure = ext.get("daotreasure") if isinstance(ext, Mapping) else None
    daotreasure = daotreasure if isinstance(daotreasure, Mapping) else {}
    root = ext.get("linggen") if isinstance(ext, Mapping) else None
    root = root if isinstance(root, Mapping) else {}
    candidates = (ext.get("aptitude"), daotreasure.get("aptitude"),
                  legacy.get("天资等级"), root.get("资质"), "平庸之资")
    for candidate in candidates:
        if candidate and candidate != "平庸之资":
            return str(candidate)
    return "平庸之资"


def _improve_aptitude(doc: PlayerDoc, rng: random.Random) -> tuple[str, str] | None:
    """原版成功召喚 10% 天资晋升，最高万古无双。"""
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return None
    original = ext.get("daotreasure")
    original = original if isinstance(original, dict) else {}
    legacy = ext.get("legacy_source")
    legacy = legacy if isinstance(legacy, Mapping) else {}
    root = ext.get("linggen") if isinstance(ext.get("linggen"), Mapping) else {}
    current = str(ext.get("aptitude") or original.get("aptitude") or original.get("summon_aptitude")
                  or legacy.get("天资等级") or root.get("资质") or "天纵之资")
    if current == "生而愚痴":
        current = "生而痴傻"
    if current == "岁云":
        current = "无演无尽"
    rank = APTITUDE_SEQUENCE.index(current) if current in APTITUDE_SEQUENCE else 4
    if current == "无化如是":
        return None
    if rng.random() >= 0.1 or rank >= 9:
        return None
    improved = APTITUDE_SEQUENCE[rank + 1]
    ext["aptitude"] = improved
    ext["aptitude_description"] = APTITUDE_DESCRIPTIONS[improved]
    legacy = ext.get("legacy_source")
    if isinstance(legacy, dict):
        legacy["天资等级"] = improved
        legacy["天资评价"] = APTITUDE_DESCRIPTIONS[improved]
    if isinstance(root, dict) and "资质" in root:
        root["资质"] = improved
    ext["daotreasure"] = {**original, "aptitude": improved, "summon_aptitude": improved}
    root = ext.get("linggen")
    if isinstance(root, dict) and float(root.get("eff", 0) or 0) >= 300:
        # The fixed source's divine/immortal-roots already own their whole training lane.
        return current, improved
    ext["aptitude_wudao_bonus"] = APTITUDE_WUDAO_BONUS.get(improved, 0.0)
    return current, improved


def begin_zhenwo(doc: PlayerDoc, inv: Mapping[str, int],
                 now: float | None = None) -> tuple[bool, str, dict[str, int]]:
    """Original first step: one chapter opens the rite, with no material charged yet."""
    st = state_of(doc)
    if isinstance(st.get("zhenwo_pending"), Mapping) and float(
            st["zhenwo_pending"].get("expires_at", 0) or 0) > (time.time() if now is None else float(now)):
        return False, "已有往世乐土仪式进行中，请先完成选择。", {}
    if int((inv or {}).get("往世乐土之章", 0) or 0) < 1:
        return False, '【往世乐土】你尚未获得“往世乐土之章”，无法开启仪式。', {}
    st["zhenwo_pending"] = {"step": "choice", "expires_at": (time.time() if now is None else float(now)) + 30}
    save(doc, st)
    return True, ("诸天万界忽而响起水晶轻鸣，往世乐土在星空中绽放。\n"
                  "【往世乐土】已激活，请选择：\n"
                  "1. 献出此身灵根，觉醒无瑕之人（消耗1章及无瑕水晶花/誓约之证各4）。\n"
                  "2. 与爱莉希雅并肩：之后发送「#奏响往世乐土之章 数量」换取召唤次数。\n"
                  "（30 秒内回复 1 或 2）"), {}


def _close_zhenwo_rite(doc: PlayerDoc, st: dict[str, Any]) -> None:
    st.pop("zhenwo_pending", None)
    save(doc, st)


def choose_zhenwo(doc: PlayerDoc, choice: int, inv: Mapping[str, int],
                  content: Any, now: float | None = None) -> tuple[bool, str, dict[str, int]]:
    st = state_of(doc)
    pending = st.get("zhenwo_pending")
    now = time.time() if now is None else float(now)
    if not isinstance(pending, Mapping) or pending.get("step") != "choice":
        return False, "当前没有待选择的往世乐土仪式，请发送 #奏响往世乐土之章 重新开启。", {}
    if float(pending.get("expires_at", 0) or 0) <= now:
        _close_zhenwo_rite(doc, st)
        return False, "选择已超时，往世乐土之门已闭合，请重新开启仪式。", {}
    if choice == 2:
        have = int((inv or {}).get("往世乐土之章", 0) or 0)
        if have < 1:
            _close_zhenwo_rite(doc, st)
            return False, "【往世乐土】你没有可消耗的往世乐土之章。", {}
        st["zhenwo_pending"] = {"step": "summon_count", "expires_at": now + 30}
        save(doc, st)
        return True, (f"你选择与爱莉希雅并肩作战，当前持有往世乐土之章×{have}。\n"
                      f"发送「#奏响往世乐土之章 数量」兑换召唤次数（1~{have}）。"), {}
    if choice != 1:
        _close_zhenwo_rite(doc, st)
        return False, "请选择1或2。", {}
    if int((inv or {}).get("往世乐土之章", 0) or 0) < 1 or int((inv or {}).get("无瑕水晶花", 0) or 0) < 4 or int((inv or {}).get("誓约之证", 0) or 0) < 4:
        _close_zhenwo_rite(doc, st)
        return False, "材料不足！【无瑕之人】需要往世乐土之章×1、无瑕水晶花×4、誓约之证×4。", {}
    row = content.by_name("item/灵根列表", "爱莉希雅") if content else None
    if not isinstance(row, Mapping):
        _close_zhenwo_rite(doc, st)
        return False, "【往世乐土】无瑕之人灵根数据缺失，本次材料未消耗。", {}
    from . import extra_cultivation, life_source, zhutian
    zt = zhutian.system_of(doc)
    active_avatar = str(zt.get("current") or "") or zhutian.active_legacy_avatar_name(
        (doc.ext.get("linggen") or {}).get("name"))
    if active_avatar:
        _close_zhenwo_rite(doc, st)
        return False, f"当前正装载化身【{active_avatar}】，请先发送 #装载化身 本源，再进行灵根觉醒。", {}
    projection = doc.ext.get("projection")
    if isinstance(projection, Mapping) and time.time() - float(projection.get("ts", 0) or 0) < 900:
        _close_zhenwo_rite(doc, st)
        return False, "当前正在进行诸天投影，请先完成或退出投影。", {}
    import copy
    from .linggen import snapshot
    old_root = doc.ext.get("linggen") if isinstance(doc.ext.get("linggen"), Mapping) else {}
    life_source.maximum(doc)
    life_source.current(doc)
    if old_root.get("name"):
        from . import mingge
        for fate in (mingge.identity_of(doc), *mingge.extra_of(doc)):
            if isinstance(fate, dict) and fate.get("初始效果已应用"):
                mingge.rollback_initial(doc, fate)
                fate.pop("初始效果已应用", None)
        effects = mingge.identity_of(doc).get("effects") if isinstance(mingge.identity_of(doc), Mapping) else {}
        if float((effects or {}).get("生命本源额外", 0) or 0):
            doc.ext["mingge_origin"] = 0
    fresh = snapshot(row)
    doc.ext["linggen"] = fresh
    doc.ext.pop("aptitude", None)
    doc.ext.pop("aptitude_description", None)
    life_source.restore_to_max(doc)
    if zt.get("bound"):
        if not zt.get("origin_root"):
            zt["origin_root"] = copy.deepcopy(dict(old_root)) if old_root else None
        doc.ext["zhutian"] = zt
    st = state_of(doc)
    st.pop("zhenwo_pending", None)
    save(doc, st)
    return True, "【往世乐土】灵根已变更为无瑕之人·爱莉希雅。", {
        "往世乐土之章": -1, "无瑕水晶花": -4, "誓约之证": -4,
    }


def exchange_chapters_for_summons(doc: PlayerDoc, count: int,
                                  inv: Mapping[str, int],
                                  now: float | None = None) -> tuple[bool, str, dict[str, int]]:
    have = int((inv or {}).get("往世乐土之章", 0) or 0)
    quantity = int(count or 0)
    st = state_of(doc)
    pending = st.get("zhenwo_pending")
    if not isinstance(pending, Mapping) or pending.get("step") != "summon_count":
        return False, "请先发送 #奏响往世乐土之章 2 选择与爱莉希雅并肩。", {}
    if float(pending.get("expires_at", 0) or 0) <= (time.time() if now is None else float(now)):
        _close_zhenwo_rite(doc, st)
        return False, "数量输入已超时，请重新发送 #奏响往世乐土之章 开启仪式。", {}
    if quantity < 1 or quantity > have:
        return False, f"请输入1~{have}之间的整数。", {}
    if quantity < 1 or quantity > have:
        return False, f"请输入1~{have}之间的整数。", {}
    st["draws"] = int(st.get("draws", 0) or 0) + quantity
    _close_zhenwo_rite(doc, st)
    return True, f"【系统】消耗往世乐土之章×{quantity}，爱莉希雅召唤次数 +{quantity}。", {
        "往世乐土之章": -quantity,
    }


def anniversary_sign(doc: PlayerDoc, now: float | None = None,
                     rng: random.Random | None = None,
                     reward_mult: float = 1.0, ticket_count: int = 1
                     ) -> tuple[bool, str, dict[str, int]]:
    """#周年签到：原版每日血气+秘境之匙，第七天发一次周年包。"""
    now = time.time() if now is None else float(now)
    rng = rng or random.Random()
    st = state_of(doc)
    day = _day_key(now)
    if st.get("zn_day") == day:
        return False, "今日已行周年签到。", {}
    # 999 是原版七日礼包已领取哨兵，保留其一次性语义。
    if int(st.get("zn_streak", 0) or 0) >= 999:
        return False, "已领取周年七日礼包。", {}
    legacy_source = (getattr(doc, "ext", {}) or {}).get("legacy_source") or {}
    legacy_player = legacy_source.get("player") if isinstance(legacy_source, Mapping) else None
    legacy_player = legacy_player if isinstance(legacy_player, Mapping) else legacy_source
    if int(legacy_player.get("新年签到天数", 0) or 0) == 999 or int(legacy_player.get("周年签到天数", 0) or 0) == 999:
        return False, "已领取周年七日礼包。", {}
    yesterday = _day_key(now - 86400)
    streak = int(st.get("zn_streak", 0) or 0) + 1 if st.get("zn_day") == yesterday else 1
    st["zn_day"] = day
    st["zn_streak"] = streak
    multiplier = max(0.0, float(reward_mult or 1.0))
    tickets_for_daily_reward = max(0, math.floor(max(0, int(ticket_count)) * multiplier))
    if streak == 7:
        delta = {"秘境之匙": 3, "遣虎令": 1}
        rune = None
        if rng.random() > 0.8:
            rune = ("龙", "腾", "虎", "跃")[min(3, int(rng.random() * 4))]
            delta[rune] = 1
        doc.stones = int(getattr(doc, "stones", 0) or 0) + 200_000
        st["zn_streak"] = 999
        save(doc, st)
        rune_note = f"｜道符·{rune}" if rune else ""
        return True, f"【周年签到 · 七日礼包】灵石+200,000｜秘境之匙×3｜遣虎令×1{rune_note}", delta
    blood = math.floor(streak * 3000 * multiplier)
    tickets = tickets_for_daily_reward
    ext = getattr(doc, "ext", None)
    if isinstance(ext, dict):
        ext["xueqi"] = int(float(ext.get("xueqi", 0) or 0)) + blood
    delta = {"秘境之匙": tickets} if tickets else {}
    save(doc, st)
    return True, (f"【周年签到 · 第 {streak} 天】血气+{_format_game_number(blood)}｜秘境之匙×{tickets}"), delta


def qianlong(doc: PlayerDoc, kind: str, times: int, inv: Mapping[str, int],
             now: float | None = None, rng: random.Random | None = None,
             reward_pool: list[Mapping[str, Any]] | None = None,
             ) -> tuple[bool, str, dict[str, int]]:
    """#遣龙 / #遣虎 [数量]：消耗对应令牌抽周年奖池（1 或 10 连）。"""
    now = time.time() if now is None else float(now)
    rng = rng or random.Random()
    times = max(1, min(10, int(times or 1)))
    token = "遣龙令" if kind == "遣龙" else "遣虎令"
    if int((inv or {}).get(token, 0) or 0) < times:
        return False, f"周年签到可得【{token}】——现有 {int((inv or {}).get(token, 0) or 0)}/{times}。", {}
    pool = [row for row in (reward_pool or []) if isinstance(row, Mapping) and row.get("name")]
    if not pool:
        return False, f"【{kind}】奖池暂不可用，未消耗令牌。", {}
    delta = {token: -times}
    lines: list[str] = []
    counts: dict[tuple[str, str], int] = {}
    for _ in range(times):
        reward = pool[min(len(pool) - 1, int(rng.random() * len(pool)))]
        name = str(reward["name"])
        item_class = str(reward.get("class") or "道具")
        quantity = max(1, int(reward.get("数量", 1) or 1))
        delta[name] = delta.get(name, 0) + quantity
        key = (name, item_class)
        counts[key] = counts.get(key, 0) + quantity
    lines.extend(f"· 【{name}】×{quantity}（{item_class}）"
                 for (name, item_class), quantity in sorted(counts.items()))
    return True, f"【{kind} ×{times}】抽取限定奖池：\n" + "\n".join(lines), delta


def _safe_positive(value: Any) -> int:
    try:
        return max(0, int(float(value or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def ten_dispatch(kind: str, inv: Mapping[str, int], reward_pool: list[dict],
                 rng: random.Random | None = None) -> tuple[bool, str, dict[str, int]]:
    """Original #十遣龙/#十遣虎: ten draws with replacement from the route pool."""
    rng = rng or random.Random()
    if kind not in ("遣龙", "遣虎"):
        return False, "派遣类型仅支持遣龙或遣虎。", {}
    token = kind + "令"
    have = int((inv or {}).get(token, 0) or 0)
    if have < 10:
        return False, f"你没有足够的【{token}】，需要10个（当前 {have}）。", {}
    pool = [row for row in (reward_pool or []) if isinstance(row, Mapping) and row.get("name")]
    if not pool:
        return False, f"【{kind}】奖池暂不可用，未消耗令牌。", {}
    delta: dict[str, int] = {token: -10}
    counts: dict[tuple[str, str], int] = {}
    for _ in range(10):
        reward = pool[min(len(pool) - 1, int(rng.random() * len(pool)))]
        name = str(reward["name"])
        item_class = str(reward.get("class") or "道具")
        quantity = max(1, int(reward.get("数量", reward.get("quantity", 1)) or 1))
        delta[name] = delta.get(name, 0) + quantity
        counts[(name, item_class)] = counts.get((name, item_class), 0) + quantity
    lines = [f"【十遣{kind[-1]}】十道金光降临完毕！", f"消耗【{token}】×10，获得："]
    lines.extend(f"· 【{name}】×{quantity}（{item_class}）"
                 for (name, item_class), quantity in sorted(counts.items()))
    return True, "\n".join(lines), delta


def hundred_dispatch(kind: str, inv: Mapping[str, int], reward_pool: list[dict],
                     rng: random.Random | None = None) -> tuple[bool, str, dict[str, int]]:
    """Original #百遣龙/#百遣虎: consume 100 tokens, draw 100 times with replacement."""
    rng = rng or random.Random()
    if kind not in ("遣龙", "遣虎"):
        return False, "派遣类型仅支持遣龙或遣虎。", {}
    token = kind + "令"
    have = int((inv or {}).get(token, 0) or 0)
    if have < 100:
        return False, f"你没有足够的【{token}】，需要100个（当前 {have}）。", {}
    pool = [row for row in (reward_pool or []) if isinstance(row, Mapping) and row.get("name")]
    if not pool:
        return False, f"【{kind}】奖池暂不可用，未消耗令牌。", {}
    delta: dict[str, int] = {token: -100}
    counts: dict[tuple[str, str], int] = {}
    for _ in range(100):
        reward = pool[min(len(pool) - 1, int(rng.random() * len(pool)))]
        name = str(reward["name"])
        quantity = max(1, int(reward.get("数量", reward.get("quantity", 1)) or 1))
        item_class = str(reward.get("class") or "道具")
        delta[name] = delta.get(name, 0) + quantity
        counts[(name, item_class)] = counts.get((name, item_class), 0) + quantity
    lines = [f"【百遣{kind[-1]}】百道金光降临完毕！", f"消耗【{token}】×100，获得："]
    lines.extend(f"· 【{name}】×{quantity}（{item_class}）"
                 for (name, item_class), quantity in sorted(counts.items()))
    if any("仙器" in name or "神物" in name for name, _ in counts):
        lines.append("天降祥瑞！你获得了稀世珍宝！")
    return True, "\n".join(lines), delta


FOUR_RUNE_SET = ("龙", "腾", "虎", "跃")


def four_rune_summon(inv: Mapping[str, int]) -> tuple[bool, str, dict[str, int]]:
    """Validate and return the original four-rune one-shot若陀 summon costs."""
    missing = [name for name in FOUR_RUNE_SET if int((inv or {}).get(name, 0) or 0) < 1]
    if missing:
        return False, f"你缺少【{missing[0]}】字符，召唤失败。", {}
    return True, "四符齐聚，岩之神明所创之物即将再现。", {name: -1 for name in FOUR_RUNE_SET}


def four_rune_summon_available(inv: Mapping[str, int]) -> tuple[bool, str]:
    missing = [name for name in FOUR_RUNE_SET if int((inv or {}).get(name, 0) or 0) < 1]
    if missing:
        return False, f"你没有【{missing[0]}】字符，召唤失败。"
    return True, ""


def panel(doc: Any) -> str:
    st = state_of(doc)
    root = (getattr(doc, "ext", {}) or {}).get("linggen") or {}
    root_stage = str(root.get("name") or root.get("type") or "尚未获得爱莉希雅灵根")
    return "\n".join([
        "--- 活动 · 星海之缘 / 周年庆 ---",
        f"星海连签 {st.get('xh_streak', 0)} 天（今日{'已' if st.get('xh_day') == _day_key(time.time()) else '未'}签）"
        f"｜召唤次数 {st.get('draws', 0)}｜乐土章节请查看纳戒",
        f"爱莉希雅灵根阶段：{root_stage}",
        f"周年连签 {st.get('zn_streak', 0)} 天",
        "指令：#星海之缘签到 / #召唤爱莉希雅 / #疯狂召唤爱莉希雅 / #一键召唤爱莉希雅 / #奏响往世乐土之章 / #真我觉醒 / #周年签到",
    ])
