from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import copy
import math
import random
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from . import secret, wenxian
from .clock import day_key

_date_key = day_key
WENXIAN_DUNGEON_CLUE_CHANCE = 0.01
WENXIAN_DUNGEON_CLUE_PITY = 30

# 普通降临入口的副本表，覆盖原版秘境及各位面副本；此处按「可进入顺序」排序。
TABLES: dict[str, str] = {
    "秘境": "item/副本/地点列表",
    "仙府": "Timelimit/限定仙府",
    "禁地": "item/副本/禁地列表",
    "仙境": "item/副本/仙境列表",
    "下界八域": "item/副本/下界八域列表",
    "九天十地": "item/副本/九天十地",
    "遮天位面": "item/副本/遮天宇宙列表",
    "界海": "item/副本/界海列表",
}

FEE_RATE = 0.02
FEE_MIN = 5_000
# (Price 上限, 境界门槛) —— 旧层数探索兼容入口使用。
GATE_TIERS: tuple[tuple[int, int], ...] = (
    (100_000, 0), (1_000_000, 12), (10_000_000, 25),
    (100_000_000, 38), (10 ** 18, 50),
)
RARITY_BY_TIER = {"one": 2, "two": 4, "three": 6}

# 真身位面沉迷（原版 SecretPlaceplus.js Gozhetian/Goxiajie/Gojiutianshidi）：
# N 组 = 10N 轮；每轮分钟数来自原版 baseTime = i * 10 * {12, 10, 10}；
# 资源按单程报价 ×10N 计，秘境之匙 N 把（岁云免费）。每轮判定沿用上苍式权柄胜率
# （原版为遭遇战，本移植无逐轮战斗引擎，按 authority − Price 档位差折算）。
PLANE_ADDICT_MINUTES: dict[str, int] = {"秘境": 7, "禁地": 7, "仙境": 7,
                                           "遮天位面": 12, "下界八域": 10,
                                           "九天十地": 10}
PLANE_ADDICT_KINDS: tuple[str, ...] = tuple(PLANE_ADDICT_MINUTES)
ADDICT_ROUNDS_PER_COUNT = 10
ADDICT_MAX_COUNT = 12
PLANE_ADDICT_KEY = "plane_addiction"
LEGACY_LAYERED_KIND = "层数秘境"

# 原版 SecretPlace 的定时历练入口。此目录独立于逐层寻宝 TABLES，
# 避免旧 #降临秘境 命令把定时玩法悄悄变成新的随机地层玩法。
ORIGINAL_TABLES: dict[str, str] = {
    "秘境": "item/副本/地点列表",
    "禁地": "item/副本/禁地列表",
    "仙境": "item/副本/仙境列表",
    "下界八域": "item/副本/下界八域列表",
    "九天十地": "item/副本/九天十地",
    "遮天位面": "item/副本/遮天宇宙列表",
    "界海": "item/副本/界海列表",
    "仙府": "Timelimit/限定仙府",
}

# 月份及未衰减费用取原版 config/xiuxian/xiuxian.yaml 和 SecretPlace.js。
# 仙府与长河初始仍随机抽图，数据条目只作为实际战斗/掉落目标。
ORIGINAL_ROUTE_RULES: dict[str, dict[str, Any]] = {
    "秘境": {"minutes": 7, "plane": "凡间"},
    "禁地": {"minutes": 7, "min_level": 22},
    "仙境": {"minutes": 7, "min_level": 42, "plane": "仙界"},
    "下界八域": {"minutes": 10, "plane": "下界八域"},
    "九天十地": {"minutes": 10, "plane": "九天十地"},
    "遮天位面": {"minutes": 10, "plane": "遮天位面", "min_level": 22},
    "界海": {"minutes": 30, "plane": "界海"},
    "上苍之上": {"minutes": 60, "plane": "上苍之上"},
    "仙府": {"minutes": 7, "min_level": 21, "fixed_price": 50_000,
              "experience_cost": 100_000},
}
ORIGINAL_PLACE_LEVELS: dict[str, int] = {
    "永恒海": 55,
    "永恒海尽头": 63,
    "诸神黄昏·旧神界": 46,
    "始源·混沌初开之地": 64,
    "接引古殿": 18,
    "终极古地": 21,
    "鲲鹏巢": 0,
    "百断山脉": 0,
    "杀神崖": 50,
}


SETTLEMENT_CARD_SECONDS = {
    "帝品秘境结算卡": 1800,
    "圣品秘境结算卡": 600,
    "仙品秘境结算卡": 300,
    "灵品秘境结算卡": 180,
    "玄品秘境结算卡": 60,
    "凡品秘境结算卡": 30,
}


def allocate_settlement_cards(inventory: Mapping[str, int], remaining_seconds: int
                             ) -> tuple[dict[str, int], int]:
    remaining = max(0, int(remaining_seconds))
    used: dict[str, int] = {}
    total = 0
    for name, seconds in sorted(SETTLEMENT_CARD_SECONDS.items(), key=lambda row: row[1]):
        owned = max(0, int(inventory.get(name, 0) or 0))
        count = min(owned, remaining // seconds)
        if count <= 0:
            continue
        used[name] = count
        reduction = count * seconds
        total += reduction
        remaining -= reduction
    return used, total


def accelerate_original_expedition(action: Mapping[str, Any], requested_seconds: int,
                                   now: float) -> tuple[dict[str, Any], int]:
    """Shorten the existing timed action deadline without changing its reward seed."""
    updated = copy.deepcopy(dict(action))
    try:
        ends_at = float(updated.get("ends_at") or 0)
        now = float(now)
        requested = max(0, int(requested_seconds))
    except (TypeError, ValueError, OverflowError):
        return updated, 0
    if ends_at <= now or requested <= 0:
        return updated, 0
    reduced = min(requested, max(0, int(ends_at - now)))
    updated["ends_at"] = max(now, ends_at - reduced)
    if "end_time" in updated:
        updated["end_time"] = updated["ends_at"]
    updated["remaining_time"] = max(0.0, updated["ends_at"] - now)
    if "next_settle_time" in updated:
        updated["next_settle_time"] = min(float(updated["next_settle_time"] or updated["ends_at"]),
                                           updated["ends_at"])
    return updated, reduced


def original_duration_minutes(doc: Any, kind: str, daofa_active: bool = False,
                              extra_reduction: float = 0.0,
                              configured_minutes: int | None = None) -> int:
    """config/xiuxian CD 和 SecretPlace.calculateTimeReduction 的基础历练计时。"""
    rule = ORIGINAL_ROUTE_RULES.get(str(kind), {})
    base = max(0, int(configured_minutes if configured_minutes is not None
                      else rule.get("minutes", 0)))
    ext = getattr(doc, "ext", {}) or {}
    legacy = ext.get("legacy_source", {}) if isinstance(ext, Mapping) else {}
    legacy = legacy if isinstance(legacy, Mapping) else {}
    learned = legacy.get("学习的功法") or ext.get("gongfa") or []
    learned = {str(name) for name in learned} if isinstance(learned, (list, tuple, set)) else set()
    from . import extra_cultivation
    secret_level = extra_cultivation.level_of(doc, "mijing")
    reduction = 0
    if "行字秘" in learned:
        reduction = 2 + int(secret_level >= 9) + int(secret_level >= 16)
    elif "天璇步法" in learned:
        reduction = 1
    reduction += 2 if daofa_active else 0
    reduction += max(0, int(extra_reduction))
    return max(0, base - reduction)


def begin_original_expedition(
    doc: Any,
    name: str,
    kind: str,
    content: Callable[[str], Any],
    rng: random.Random,
    now: float,
    *,
    plane: str | None = None,
    free_entry: bool = False,
    pass_available: bool = False,
    coupon_available: bool = False,
    partner_intimacy: int | None = None,
    daofa_active: bool = False,
    extra_reduction: float = 0.0,
    configured_minutes: int | None = None,
    experience_discount: float = 1.0,
    entry_discount: float = 1.0,
    xiangu_max: int | None = None,
    destroyed_planes: Mapping[str, Any] | None = None,
) -> tuple[bool, str, dict | None]:
    """对 bundled original-place rows 预检并建立带怪物快照的定时历练行动。"""
    from . import secret

    palace_random = kind == "仙府" and str(name).strip() in ("", "随机", "地图")
    map_place = str(name).strip()
    fake_map = False
    map_fee = 0
    if palace_random:
        map_roll = rng.random()
        fake_map = rng.random() > 0.9
        map_place = "无欲天仙" if map_roll < 0.5 else "仙遗之地"
        # 原版 10% 假地图在门槛/入府价格核对前收走地图费并结束。
        if fake_map:
            map_fee = 0 if pass_available or free_entry else 50_000
            if int(getattr(doc, "stones", 0) or 0) < map_fee:
                return False, f"购买地图需 {_format_game_number(map_fee)} 灵石。", None
            doc.stones = int(doc.stones) - map_fee
            return False, f"仙府地图显示「{map_place}」，实为游乐场，损失 {_format_game_number(map_fee)} 灵石后未能入府。", None
        name = map_place

    found = original_find(name, content)
    if not found or found[1] != str(kind):
        return False, f"没有找到「{name}」的{kind}地点。", None
    row, _kind = found
    quote = original_entry_quote(doc, row, kind, plane,
                                free_entry=free_entry,
                                pass_available=(pass_available or kind == "仙府"),
                                coupon_available=coupon_available,
                                partner_intimacy=partner_intimacy,
                                entry_discount=entry_discount,
                                experience_discount=experience_discount,
                                xiangu_max=xiangu_max,
                                destroyed_planes=destroyed_planes)
    if not quote["ok"]:
        return False, str(quote.get("reason") or "当前条件不满足。"), None
    if kind == "仙府":
        # 成功地图只收地点 Price；50,000 灵石只在原版的假地图分支扣除。
        quote["price"] = (0 if free_entry or pass_available else
                           math.ceil(int(row.get("Price", 0) or 0) * entry_discount))
        quote["experience"] = (0 if free_entry or pass_available else
                                math.ceil(100_000 * experience_discount))
        quote["xueqi"] = 0
        quote["shouyuan"] = 0
        if int(getattr(doc, "stones", 0) or 0) < int(quote["price"]):
            return False, f"仙府入府需 {_format_game_number(int(quote['price']))} 灵石。", None
        if int(getattr(doc, "exp", 0) or 0) < int(quote["experience"]):
            return False, f"进入仙府需积累 {_format_game_number(int(quote['experience']))} 修为。", None
    route = quote.get("route") or {}
    minutes = original_duration_minutes(doc, kind, daofa_active, extra_reduction,
                                         configured_minutes or int(route.get("minutes", 0) or 0))
    seconds = minutes * 60
    duration_multiplier = 1.0
    try:
        from . import timed_action
        duration_multiplier = timed_action.multiplier(doc, float(now))
    except (ImportError, TypeError, ValueError):
        pass
    expires = float(now) + seconds * duration_multiplier
    place_id = row.get("id")
    xianfu_tier = int(row.get("XF", -1)) if row.get("XF") is not None else -1
    encounter = secret.original_monster(map_place, rng, content, xianfu_tier,
                                        int(place_id) if place_id is not None else None)
    action = secret.original_session(map_place, kind, row, encounter,
                                     float(now), expires,
                                     f"{getattr(doc, 'uid', '')}:{kind}:{name}:{float(now)}")
    action["encounter_table"] = secret.original_monster_table(
        map_place, xianfu_tier, int(place_id) if place_id is not None else None)
    action["xianfu_tier"] = xianfu_tier
    action["settlement_id"] = str(action.get("seed") or f"{getattr(doc, 'uid', '')}:{float(now)}")
    # The maintained source rolls the reward tier after the encounter battle.
    # Keep old pending actions' saved `loot` as a migration-compatible snapshot.
    action["loot"] = None
    action["encounter_table"] = secret.original_monster_table(
        map_place, xianfu_tier, int(place_id) if place_id is not None else None)
    action["price_paid"] = int(quote.get("price", 0) or 0)
    action["minutes"] = minutes
    action["expected_plane"] = str(route.get("plane") or "")
    action["experience_paid"] = int(quote.get("experience", 0) or 0)
    action["xueqi_paid"] = int(quote.get("xueqi", 0) or 0)
    action["shouyuan_paid"] = int(quote.get("shouyuan", 0) or 0)
    doc.stones = int(doc.stones) - action["price_paid"]
    doc.exp = max(0, int(doc.exp) - action["experience_paid"])
    ext = doc.ext if isinstance(doc.ext, dict) else {}
    ext["xueqi"] = max(0, int(ext.get("xueqi", 0) or 0) - action["xueqi_paid"])
    if action["shouyuan_paid"]:
        from .lifespan import spend as spend_lifespan
        spend_lifespan(doc, action["shouyuan_paid"])
    ext["original_expedition"] = action
    ext["last_dungeon"] = map_place
    ext["original_expedition_state_owner"] = {
        "settlement_id": str(action.get("settlement_id") or ""),
        "state": str(getattr(doc, "state", "空闲") or "空闲"),
        "state_start": float(getattr(doc, "state_start", 0.0) or 0.0),
        "action_state_start": float(now),
    }
    doc.ext = ext
    doc.state = "秘境中"
    doc.state_start = float(now)
    return True, (f"已开始「{map_place}」历练，预计 {minutes} 分钟后归来；"
                  f"消耗 {_format_game_number(action['price_paid'])} 灵石、{_format_game_number(action['experience_paid'])} 修为、"
                  f"{_format_game_number(action['xueqi_paid'])} 血气、{_format_game_number(action['shouyuan_paid'])} 寿元。"), action


def plane_addict_rate(doc: Any, row: Mapping) -> float:
    """逐轮胜率：权柄 − Price 档位差折算（与上苍历练同式，钳 25%~90%）。"""
    from . import authority
    edge = int(authority.authority_of(doc)) - gate_of(int(row.get("Price", 0) or 0))
    return max(0.25, min(0.90, 0.55 + edge * 0.02))


def begin_plane_addiction(doc: Any, kind: str, place: str, count: int, now: float,
                          content: Callable[[str], Any], rng: Any,
                          *, free_entry: bool = False, keys: int = 0,
                          destroyed_planes: Mapping[str, Any] | None = None,
                          keys_paid: bool = False
                          ) -> tuple[bool, str]:
    """真身位面沉迷（原版 Gozhetian/Goxiajie/Gojiutianshidi）：10N 轮队列，费用 10N 计。

    境界/位面/灵根等门槛复用 original_entry_quote（free_entry 只免秘境之匙，不免资源，
    与原版 entryKeys = 0 语义一致）。
    """
    if kind not in PLANE_ADDICT_KINDS and kind not in ("仙府", "界海"):
        return False, "该位面暂未开放沉迷连探。"
    try:
        count = int(count)
    except (TypeError, ValueError, OverflowError):
        return False, f"沉迷组数需在 1-{ADDICT_MAX_COUNT} 之间。"
    if count < 1 or count > ADDICT_MAX_COUNT:
        return False, f"沉迷组数需在 1-{ADDICT_MAX_COUNT} 之间。"
    current = current_plane_name(doc)
    found = original_find(place, content)
    if not found or found[1] != kind:
        return False, f"没有找到「{place}」的{kind}地点。"
    row, _kind = found
    quote = original_entry_quote(doc, row, kind, current, free_entry=False,
                                 destroyed_planes=destroyed_planes)
    if not quote.get("ok"):
        return False, str(quote.get("reason") or "当前条件不满足。")
    ext = getattr(doc, "ext", {}) or {}
    if isinstance(ext.get(PLANE_ADDICT_KEY), Mapping):
        return False, "已有进行中的位面沉迷，先发送原指令结算收获。"
    if isinstance(ext.get("addiction"), Mapping):
        return False, "已有普通沉迷秘境正在进行，请先发送 #沉迷收获结算，不能同时开启位面沉迷。"
    if str(getattr(doc, "state", "空闲") or "空闲") != "空闲":
        return False, f"道友正在「{getattr(doc, 'state', '历练中')}」中，无法开启位面沉迷。"
    mult = ADDICT_ROUNDS_PER_COUNT * count
    price = int(quote.get("price", 0) or 0) * mult
    experience = int(quote.get("experience", 0) or 0) * mult
    xueqi = int(quote.get("xueqi", 0) or 0) * mult
    shouyuan = int(quote.get("shouyuan", 0) or 0) * mult
    if price and int(getattr(doc, "stones", 0) or 0) < price:
        return False, f"没有灵石寸步难行，攒到 {_format_game_number(price)} 灵石才够哦～"
    if experience and int(getattr(doc, "exp", 0) or 0) < experience:
        return False, f"你需要积累 {_format_game_number(experience)} 修为，才能抵抗{kind}魔气！"
    blood = int(ext.get("xueqi", 0) or 0)
    if xueqi and blood < xueqi:
        return False, f"血气不足：需 {_format_game_number(xueqi)}。"
    if shouyuan:
        try:
            from . import lifespan
            cur_sy = int(lifespan.shouyuan_of(doc))
        except Exception:
            cur_sy = int(ext.get("shouyuan", 0) or 0)
        if cur_sy < shouyuan:
            return False, "道友这点寿元就不要去了吧，免得原地坐化了。"
    entry_keys = 0 if free_entry or keys_paid else max(1, int(count))
    if entry_keys and int(keys or 0) < entry_keys:
        return False, f"你需要 {entry_keys} 个秘境之匙才能沉迷此地。"
    doc.stones = max(0, int(getattr(doc, "stones", 0) or 0) - price)
    doc.exp = max(0, int(getattr(doc, "exp", 0) or 0) - experience)
    if xueqi:
        ext["xueqi"] = max(0, blood - xueqi)
    if shouyuan:
        try:
            from .lifespan import spend as spend_sy
            spend_sy(doc, shouyuan)
        except Exception:
            ext["shouyuan"] = max(1, int(ext.get("shouyuan", 0) or 0) - shouyuan)
    rounds = ADDICT_ROUNDS_PER_COUNT * count
    minutes = PLANE_ADDICT_MINUTES.get(kind, int(quote.get("minutes") or 10))
    interval = minutes * 60
    settlement_seed = f"plane-addict:{getattr(doc, 'uid', '')}:{kind}:{row.get('name')}:{float(now)}"
    ext[PLANE_ADDICT_KEY] = {
        "kind": kind, "place": str(row.get("name")), "row": dict(row),
        "count": count, "rounds_total": rounds, "rounds_done": 0,
        "interval": float(interval), "start_at": float(now),
        "end_at": float(now) + rounds * interval,
        "settlement_seed": settlement_seed,
    }
    ext["plane_addiction_state_owner"] = {
        "settlement_seed": settlement_seed,
        "state": str(getattr(doc, "state", "空闲") or "空闲"),
        "state_start": float(getattr(doc, "state_start", 0.0) or 0.0),
        "action_state_start": float(now),
    }
    doc.ext = ext
    doc.state = "历练中"
    doc.state_start = float(now)
    cost_parts = [f"{label}×{_format_game_number(amount)}" for label, amount in
                  (("灵石", price), ("修为", experience), ("血气", xueqi), ("寿元", shouyuan)) if amount]
    if entry_keys:
        cost_parts.append(f"秘境之匙×{entry_keys}")
    return True, (f"开始沉迷{kind}「{row.get('name')}」×{count} 组：共 {rounds} 轮，"
                  f"每轮 {minutes} 分钟（总 {minutes * rounds} 分钟），逐轮自动结算。\n"
                  f"消耗 {'、'.join(cost_parts) or '无'}。\n"
                  f"再次发送原指令或 #沉迷收获 查看进度并领取已到轮次。")


def original_dungeon_wish_items(doc: Any, row: Mapping[str, Any], rng: Any
                                ) -> tuple[dict[str, int], list[str]]:
    """Original wish-avatar guaranteed extra rolls before named-place events."""
    root = (getattr(doc, "ext", {}) or {}).get("linggen")
    root_type = str(root.get("type") or "") if isinstance(root, Mapping) else ""
    from . import suiyun
    madoka = root_type == "圆环之理" or bool(suiyun.effects(doc).get("madoka"))
    if root_type not in {"愿望化身", "希望化身"} and not madoka:
        return {}, []
    items: dict[str, int] = {}
    notes: list[str] = []

    def draw(tier: str, amount: int) -> None:
        pool = [entry for entry in (row.get(tier) or ())
                if isinstance(entry, Mapping) and str(entry.get("name") or "").strip()]
        if not pool:
            return
        picked = rng.choice(pool)
        name = str(picked.get("name") or "")
        items[name] = items.get(name, 0) + amount
        notes.append(f"【{root_type or '岁云圆环'}】额外获得【{name}】×{amount}。")

    if root_type == "愿望化身":
        draw("one", 3)
    elif root_type == "希望化身":
        draw("one", 6)
        draw("two", 6)
    elif madoka:
        draw("one", 9)
        draw("two", 9)
        draw("three", 9)
    return items, notes


def _settle_original_dungeon_round(doc: Any, row: Mapping[str, Any], action: Mapping[str, Any],
                                   now: float, rng: Any, *, battle_runner,
                                   innate_state: Mapping[str, Any] | None = None,
                                   daily_context: Mapping[str, Any] | None = None,
                                   pet_food_rows: Sequence[Mapping[str, Any]] = (),
                                   loot_rates: tuple[float, float, float] | None = None,
                                   inventory: Mapping[str, int] | None = None,
                                   item_lookup: Callable[[str], Mapping[str, Any] | None] | None = None,
                                   victory_callback=None, defeat_callback=None,
                                   post_round_callback=None, pre_battle_callback=None,
                                   location_event_callback=None,
                                   round_no: int = 0, sect_addiction: bool = False,
                                   addiction_callback: bool = False
                                   ) -> tuple[bool, str, dict[str, int], dict[str, Any]]:
    """Run one original round: battle, tier, calamity, common bonus, raw A/B branch."""
    from . import dungeon_malignant, secret as secret_mod

    battle = battle_runner(doc, dict(action), rng)
    if not isinstance(battle, Mapping) or battle.get("winner") not in (0, 1):
        return False, "历练战斗暂未完成结算，行动状态已保留，请稍后查看。", {}, {}
    battle = dict(battle)
    raw_won = int(battle["winner"]) == 0
    hp_after_battle = battle.get("hp", battle.get("a_hp"))
    ext = doc.ext if isinstance(getattr(doc, "ext", None), dict) else {}
    doc.ext = ext
    if hp_after_battle is not None:
        ext["hp"] = max(0, int(hp_after_battle or 0))
    if callable(pre_battle_callback):
        pre_battle_callback(doc, row, battle, rng)

    receipt = str(action.get("settlement_id") or "")
    existing = [str(value) for value in (ext.get("dungeon_action_receipts") or ())]
    if receipt and receipt in existing:
        return False, "本轮已结算，未重复发放。", {}, {}
    victory_receipt = str(action.get("collector_receipt") or receipt)
    if victory_receipt.endswith(":success"):
        victory_receipt = victory_receipt[:-8]
    victory_receipts = [str(value) for value in (ext.get("original_dungeon_victory_receipts") or ())]
    if raw_won and victory_receipt and victory_receipt in victory_receipts:
        return True, "本场副本已结算，未重复发放；仅回收本轮行动。", {}, {
            "won": True, "action": dict(action), "event_text": "", "duplicate": True}
    place = str(action.get("place") or row.get("name") or "")
    from . import era as era_mod
    gift_keys = ("岁月馈赠记录", "岁月馈赠次数", "suiyun_gift_charges")
    gift_state_before = {key: (key in doc.ext, copy.deepcopy(doc.ext.get(key)))
                         for key in gift_keys}
    legacy_before = doc.ext.get("legacy_source")
    legacy_gift_before = (isinstance(legacy_before, Mapping),
                          "岁月馈赠次数" in legacy_before if isinstance(legacy_before, Mapping) else False,
                          copy.deepcopy(legacy_before.get("岁月馈赠次数"))
                          if isinstance(legacy_before, Mapping) else None)
    current_rates = loot_rates if loot_rates is not None else secret_mod.DEFAULT_LOOT_RATES
    effective_rates, pill_debits, hidden_chance, pill_name = era_mod.prepare_exploration_loot(
        doc, inventory or {}, item_lookup, current_rates)
    loot = secret_mod.original_drop(
        row, rng, effective_rates,
        doc=doc, item_lookup=item_lookup)
    loot = dict(loot or {})
    has_tier = str(loot.get("tier") or "none") != "none"
    tier_jyh_consumed = bool(loot.get("tier_jyh_consumed"))
    wish_items, wish_notes = original_dungeon_wish_items(doc, row, rng)
    location_items: dict[str, int] = {}
    location_notes: list[str] = []
    if callable(location_event_callback):
        event_world = daily_context.get("calamity") if isinstance(daily_context, Mapping) else None
        event_result = location_event_callback(
            doc, place, float(now), rng, inventory or {}, item_lookup,
            plane_name=(str(daily_context.get("settlement_plane") or "")
                        if isinstance(daily_context, Mapping) else ""),
            loot=loot, world=event_world, raw_won=raw_won,
            phase="before_malignant")
        if isinstance(event_result, Mapping):
            location_items = {str(name): int(amount or 0)
                              for name, amount in (event_result.get("items") or {}).items()}
            location_notes = [str(value) for value in (event_result.get("notes") or ()) if value]
    event_inventory = inventory or {}
    if callable(location_event_callback):
        from . import dungeon_location_events
        event_inventory = dungeon_location_events.malignant_location_inventory(
            inventory or {}, location_items)
    malignant_items, malignant_notes = dungeon_malignant.apply_dungeon_malignant(
        doc, place, float(now), rng, event_inventory, item_lookup)
    after_event_items: dict[str, int] = {}
    after_event_notes: list[str] = []
    if callable(location_event_callback):
        event_result = location_event_callback(
            doc, place, float(now), rng, inventory or {}, item_lookup,
            plane_name=(str(daily_context.get("settlement_plane") or "")
                        if isinstance(daily_context, Mapping) else ""),
            loot=loot, world=(daily_context.get("calamity")
                              if isinstance(daily_context, Mapping) else None),
            raw_won=raw_won, phase="after_malignant")
        if isinstance(event_result, Mapping):
            after_event_items = {str(name): int(amount or 0)
                                 for name, amount in (event_result.get("items") or {}).items()}
            after_event_notes = [str(value) for value in (event_result.get("notes") or ()) if value]
    loot = secret_mod.apply_original_dungeon_post_location_modifiers(
        doc, loot, row, rng, item_lookup=item_lookup) or loot
    multipliers = prepare_original_dungeon_rewards(
        doc, float(now), innate_state, has_item_drop=has_tier,
        tier_jyh_consumed=tier_jyh_consumed)
    food_state = prepare_original_dungeon_pet_food(doc)
    snapshot = {"round_index": int(round_no), "receipt": receipt,
                "loot": loot, "loot_multiplier_state": multipliers,
                "pet_food_state": food_state, "daily_context": daily_context or {},
                "inventory": inventory or {}}

    protector: Mapping[str, Any] = {}
    if not raw_won and callable(defeat_callback):
        rescued = defeat_callback(doc, row, battle, snapshot)
        if isinstance(rescued, Mapping):
            protector = rescued
    saved = bool(protector.get("saved"))
    resource_multiplier = max(1, int(multipliers.get("resource_multiplier", 1) or 1))
    base_items = original_dungeon_tier_items(doc, loot, multipliers, inventory, item_lookup)
    if not base_items and loot.get("name") and not has_tier:
        base_items = {str(loot["name"]): max(0, int(loot.get("quantity", 1) or 1))}
    side_items = {str(name): int(amount or 0) for name, amount in wish_items.items()}
    for source in (location_items, after_event_items):
        for name, amount in source.items():
            side_items[str(name)] = side_items.get(str(name), 0) + int(amount or 0)
    for name, amount in malignant_items.items():
        side_items[str(name)] = side_items.get(str(name), 0) + int(amount or 0)
    notes = [*wish_notes, *location_notes, *malignant_notes, *after_event_notes]
    if pill_name:
        definition = item_lookup(pill_name) if item_lookup else {}
        bonus = float((definition or {}).get("chujin", 50) or 0)
        notes.append(f"【时代出金】「{pill_name}」效果生效，最高档出金率 +{bonus:g} 个百分点。")
    for name, amount in pill_debits.items():
        side_items[name] = side_items.get(name, 0) + int(amount)
        notes.append(f"【时代出金】本次探索自动消耗「{name}」×{-int(amount)}。")
    gift_items, gift_note = secret_mod.settle_suiyun_gift(
        doc, receipt or f"{getattr(doc, 'uid', '')}:{place}:{round_no}",
        raw_won, rng, item_lookup)
    for name, amount in gift_items.items():
        side_items[name] = side_items.get(name, 0) + int(amount)
    if gift_note:
        notes.append(gift_note)
    event_text = ""
    if raw_won:
        from . import wenxian
        base = secret_mod.original_settlement(
            True, {**dict(action), "loot": loot},
            max(1, int(getattr(doc, "realm_index", 0) or 0) + 1),
            max(1, int(getattr(doc, "physique_index", 0) or 0) + 1), rng)
        resources = {"exp": int(base.get("exp", 0) or 0) * resource_multiplier,
                     "xueqi": int(base.get("xueqi", 0) or 0) * resource_multiplier}
        collector_receipt = receipt
        if addiction_callback:
            collector_receipt = f"{receipt}:success"
        if addiction_callback:
            snapshot["collector_receipt"] = collector_receipt
        if callable(victory_callback):
            if addiction_callback:
                collected = victory_callback(doc, row, round_no, battle, snapshot, base_items)
            else:
                collected = victory_callback(doc, {**dict(action), "row": dict(row)}, battle, snapshot)
        else:
            collected = collect_original_dungeon_rewards(
                doc, place, collector_receipt, now, rng, innate_state=innate_state,
                daily_coordinate=daily_context, pet_food_rows=pet_food_rows,
                has_item_drop=has_tier, location_clear=not sect_addiction,
                reward_row=row, base_items=base_items, sect_addiction=sect_addiction,
                item_lookup=item_lookup, pet_food_state=food_state,
                loot_multiplier_state=multipliers)
        if isinstance(collected, Mapping):
            if collected.get("applied") is False:
                for key, (present, value) in gift_state_before.items():
                    if present:
                        ext[key] = value
                    else:
                        ext.pop(key, None)
                legacy_is_mapping, legacy_had_gift, legacy_gift_value = legacy_gift_before
                current_legacy = ext.get("legacy_source")
                if legacy_is_mapping and isinstance(current_legacy, Mapping):
                    restored_legacy = dict(current_legacy)
                    if legacy_had_gift:
                        restored_legacy["岁月馈赠次数"] = legacy_gift_value
                    else:
                        restored_legacy.pop("岁月馈赠次数", None)
                    ext["legacy_source"] = restored_legacy
                return True, "本场副本已结算，未重复发放；仅回收本轮行动。", {}, {
                    "won": raw_won, "action": dict(action), "event_text": "",
                    "duplicate": True, "protector": dict(protector)}
            side_items.update({str(name): side_items.get(str(name), 0) + int(amount or 0)
                               for name, amount in (collected.get("items") or {}).items()})
            notes.extend(str(value) for value in collected.get("notes", ()) if value)
            event_text = str(collected.get("event_text") or "")
        if has_tier:
            consume_original_dungeon_pet_food(doc)
    else:
        override = protector.get("resource_base_override")
        override = override if isinstance(override, Mapping) else secret_mod.original_loss_rewards()
        resources = {"exp": int(override.get("exp", 800) or 0) * resource_multiplier,
                     "xueqi": int(override.get("xueqi", 0) or 0) * resource_multiplier}
        if not has_tier and loot.get("name"):
            base_items = {str(loot["name"]): max(0, int(loot.get("quantity", 1) or 1))}
        if has_tier and not saved:
            base_items = {}
        notes.extend(str(value) for value in protector.get("notes", ()) if value)
        side_items.update({str(name): side_items.get(str(name), 0) + int(amount or 0)
                           for name, amount in (protector.get("items") or {}).items()})

    if protector.get("triggered"):
        updates = protector.get("state_updates")
        if isinstance(updates, Mapping):
            for key, value in updates.items():
                if key not in {"hp", "fashan"} and isinstance(value, Mapping):
                    ext[str(key)] = copy.deepcopy(dict(value))
        if saved:
            ext["hp"] = max(1, int(protector.get("hp", 1) or 1))

    doc.exp = max(0, int(getattr(doc, "exp", 0) or 0) + resources["exp"])
    ext["xueqi"] = max(0, int(ext.get("xueqi", 0) or 0) + resources["xueqi"])
    if callable(post_round_callback):
        report = post_round_callback(doc, row, round_no, battle, snapshot)
        if isinstance(report, Mapping):
            notes.extend(str(value) for value in report.get("notes", ()) if value)
    gains = dict(base_items)
    for name, amount in side_items.items():
        gains[str(name)] = gains.get(str(name), 0) + int(amount or 0)
    result = {"won": raw_won, "action": {**dict(action), "row": dict(row), "loot": loot},
              "battle": battle, "loot": loot, "loot_multiplier_state": multipliers,
              "resource": resources, "base_items": base_items, "side_items": side_items,
              "protector": dict(protector), "event_text": event_text,
              "duplicate": False,
              "resource_extra": 0}
    text = f"【{place}】{'胜利' if raw_won else '战败'}，修为 +{_format_game_number(resources['exp'])}、血气 +{_format_game_number(resources['xueqi'])}。"
    item_lines = [f"{name}×{amount}" for name, amount in gains.items() if int(amount or 0) > 0]
    return True, "\n".join([text, *item_lines, *notes]), gains, result


def settle_plane_addiction(doc: Any, now: float, rng: Any, *, battle_runner=None,
                           victory_callback=None, defeat_callback=None,
                           post_round_callback=None,
                               location_event_callback=None,
                           innate_state: Mapping[str, Any] | None = None,
                           daily_coordinate: Mapping[str, Any] | None = None,
                           daily_context: Mapping[str, Any] | None = None,
                           pet_food_rows: Sequence[Mapping[str, Any]] = (),
                           inventory: Mapping[str, int] | None = None,
                           item_lookup: Callable[[str], Mapping[str, Any] | None] | None = None,
                           loot_rates: tuple[float, float, float] | None = None,
                           pre_battle_callback=None
                           ) -> tuple[bool, str, dict[str, int]]:
    """Settle exactly one due timed round while keeping raw-win and raw-loss hooks distinct."""
    ext = getattr(doc, "ext", {}) or {}
    record = ext.get(PLANE_ADDICT_KEY)
    if not isinstance(record, Mapping) or not record.get("rounds_total"):
        return False, "", {}
    interval = max(60.0, float(record.get("interval") or 600))
    start = float(record.get("start_at") or now)
    total = max(1, int(record["rounds_total"]))
    done = max(0, int(record.get("rounds_done") or 0))
    elapsed = max(0.0, float(now) - start + min(60.0, interval * 0.5) - 1e-6)
    due = min(total, max(done, int(elapsed // interval)), done + 1)
    if due <= done:
        left = max(0, int(start + interval * total - now))
        return False, f"【{record.get('kind')}·{record.get('place')}】沉迷进行中 {done}/{total} 轮，还需约 {left // 60} 分钟。", {}
    if not callable(battle_runner):
        return False, "位面沉迷战斗暂未完成结算，行动状态已保留，请稍后查看。", {}

    row = record.get("row") if isinstance(record.get("row"), Mapping) else {"name": record.get("place")}
    place, kind = str(record.get("place") or row.get("name") or ""), str(record.get("kind") or "")
    round_no = done
    task = str(record.get("taskId") or record.get("start_time") or record.get("end_time")
               or record.get("settlement_seed") or f"{getattr(doc, 'uid', '')}:{start}")
    receipt = f"round:{task}:{place}:{round_no}"
    if receipt in [str(value) for value in (ext.get("dungeon_action_receipts") or ())]:
        _complete_plane_addiction_round(
            doc, ext, record, total, done,
            str(record.get("settlement_seed") or task), now)
        doc.ext = ext
        return True, f"【{kind}·{place}】本轮已结算，未重复发放。", {}
    action = {"kind": kind, "place": place, "settlement_id": receipt}
    settled, text, gains, result = _settle_original_dungeon_round(
        doc, row, action, now, rng, battle_runner=battle_runner,
        innate_state=innate_state,
        daily_context=daily_context if daily_context is not None else daily_coordinate,
        pet_food_rows=pet_food_rows, loot_rates=loot_rates, inventory=inventory,
        item_lookup=item_lookup,
        victory_callback=(lambda actor, _row, index, battle, snapshot, base_items:
                         victory_callback(actor, _row, index, battle, snapshot, base_items))
                         if callable(victory_callback) else None,
        defeat_callback=defeat_callback, post_round_callback=post_round_callback,
        pre_battle_callback=pre_battle_callback,
        location_event_callback=location_event_callback,
        round_no=round_no, sect_addiction=(kind == "宗门秘境"),
        addiction_callback=True)
    if not settled:
        return False, text, gains
    round_receipts = [str(value) for value in (ext.get("dungeon_action_receipts") or ())]
    if receipt not in round_receipts:
        round_receipts.append(receipt)
    ext["dungeon_action_receipts"] = round_receipts[-128:]
    _complete_plane_addiction_round(
        doc, ext, record, total, done, str(record.get("settlement_seed") or task), now)
    doc.ext = ext
    return True, f"【{kind}·{place}】进度 {record['rounds_done']}/{total} 轮：\n{text}", gains


def _complete_plane_addiction_round(doc: Any, ext: dict[str, Any], record: Mapping[str, Any],
                                    total: int, done: int, settlement_seed: str,
                                    now: float) -> None:
    record["rounds_done"] = min(total, done + 1)
    if record["rounds_done"] < total:
        return
    owner = ext.get("plane_addiction_state_owner")
    if (isinstance(owner, Mapping)
            and str(owner.get("settlement_seed") or "") == str(settlement_seed)
            and getattr(doc, "state", None) == "历练中"
            and float(getattr(doc, "state_start", 0.0) or 0.0)
            == float(owner.get("action_state_start", -1) or 0)):
        doc.state = str(owner.get("state") or "空闲")
        doc.state_start = float(owner.get("state_start", 0.0) or 0.0)
    elif (not isinstance(owner, Mapping)
          and getattr(doc, "state", None) == "历练中"
          and float(getattr(doc, "state_start", 0.0) or 0.0)
          == float(record.get("start_at", -1) or 0)):
        doc.state, doc.state_start = "空闲", 0.0
    if (isinstance(owner, Mapping)
            and str(owner.get("settlement_seed") or "") == str(settlement_seed)):
        ext.pop("plane_addiction_state_owner", None)
    ext.pop(PLANE_ADDICT_KEY, None)


def settle_original_expedition(doc: Any, now: float, rng: Any, *, battle_runner=None,
                               pre_battle_callback=None, defeat_callback=None,
                               victory_callback=None, post_round_callback=None,
                               location_event_callback=None,
                               innate_state: Mapping[str, Any] | None = None,
                               daily_coordinate: Mapping[str, Any] | None = None,
                               pet_food_rows: Sequence[Mapping[str, Any]] = (),
                               loot_rates: tuple[float, float, float] | None = None,
                               inventory: Mapping[str, int] | None = None,
                               item_lookup: Callable[[str], Mapping[str, Any] | None] | None = None
                               ) -> tuple[bool, str, dict[str, int], dict[str, Any]]:
    """Settle one timed true-body location fight with source A/B hooks."""
    ext = getattr(doc, "ext", {}) or {}
    action = ext.get("original_expedition")
    if not isinstance(action, Mapping) or not action.get("ends_at"):
        return False, "", {}, {}
    ends = float(action["ends_at"])
    if float(now) < ends:
        left = int(ends - now)
        return False, f"「{action.get('place')}」历练中，还需 {left // 60} 分 {left % 60} 秒。", {}, {}
    row = action.get("row") if isinstance(action.get("row"), Mapping) else {"name": action.get("place")}
    settlement_id = str(action.get("settlement_id") or "")
    receipts = [str(value) for value in (ext.get("dungeon_action_receipts") or ())]
    victories = [str(value) for value in (ext.get("original_dungeon_victory_receipts") or ())]
    success_receipt = f"{settlement_id}:success"
    if settlement_id and (settlement_id in receipts or success_receipt in victories):
        ext.pop("original_expedition", None)
        _restore_original_expedition_state(doc, ext, settlement_id)
        doc.ext = ext
        return True, "本场副本已结算，未重复发放。", {}, {"won": False, "event_text": ""}
    if not callable(battle_runner):
        return False, "历练战斗暂未完成结算，行动状态已保留，请稍后查看。", {}, {}

    def success(actor, _action, battle, snapshot):
        if not callable(victory_callback):
            return {}
        snapshot = dict(snapshot)
        snapshot["collector_receipt"] = success_receipt
        return victory_callback(actor, {**dict(action), "row": dict(row)}, battle, snapshot)

    def defeat(actor, _row, battle, snapshot):
        if not callable(defeat_callback):
            return {}
        return defeat_callback(actor, {**dict(action), "row": dict(row)}, battle, snapshot)

    settled, text, gains, result = _settle_original_dungeon_round(
        doc, row, action, now, rng,
        battle_runner=lambda actor, _action, battle_rng: battle_runner(actor, dict(action), battle_rng),
        innate_state=innate_state, daily_context=daily_coordinate,
        pet_food_rows=pet_food_rows, loot_rates=loot_rates, inventory=inventory,
        item_lookup=item_lookup,
        victory_callback=success if callable(victory_callback) else None,
        defeat_callback=defeat if callable(defeat_callback) else None,
        post_round_callback=post_round_callback,
        location_event_callback=location_event_callback,
        pre_battle_callback=pre_battle_callback)
    if not settled:
        return False, text, gains, result
    if result.get("duplicate"):
        ext.pop("original_expedition", None)
        _restore_original_expedition_state(doc, ext, settlement_id)
        doc.ext = ext
        return True, text, gains, result
    ext.pop("original_expedition", None)
    action_receipts = [str(value) for value in (ext.get("dungeon_action_receipts") or ())]
    if settlement_id and settlement_id not in action_receipts:
        action_receipts.append(settlement_id)
    ext["dungeon_action_receipts"] = action_receipts[-128:]
    _restore_original_expedition_state(doc, ext, settlement_id)
    doc.ext = ext
    return True, f"【历练归来·{'胜利' if result.get('won') else '败北'}】{action.get('place')}：\n{text}", gains, result


def _restore_original_expedition_state(doc: Any, ext: dict[str, Any], settlement_id: str) -> None:
    owner = ext.get("original_expedition_state_owner")
    if not isinstance(owner, Mapping):
        return
    if str(owner.get("settlement_id") or "") != str(settlement_id or ""):
        return
    if (getattr(doc, "state", None) == "秘境中"
            and float(getattr(doc, "state_start", 0.0) or 0.0)
            == float(owner.get("action_state_start", -1) or 0)):
        doc.state = str(owner.get("state") or "空闲")
        doc.state_start = float(owner.get("state_start", 0.0) or 0.0)
    ext.pop("original_expedition_state_owner", None)

def plane_addict_status(doc: Any, now: float) -> str:
    ext = getattr(doc, "ext", {}) or {}
    rec = ext.get(PLANE_ADDICT_KEY)
    if not isinstance(rec, Mapping) or not rec.get("rounds_total"):
        return ""
    left = max(0, int((float(rec.get("start_at") or now)
                       + float(rec.get("interval") or 600) * int(rec["rounds_total"])) - now))
    return (f"{doc.name or doc.uid}正在沉迷{rec.get('kind')}「{rec.get('place')}」，"
            f"进度 {int(rec.get('rounds_done') or 0)}/{int(rec['rounds_total'])} 轮，"
            f"约 {left // 60} 分钟后全部归来。")


def begin_sect_addiction(doc: Any, place: str, count: int, now: float,
                         content: Callable[[str], Any], *, keys: int = 0,
                         sect_name: str = "", sect_power: int = 0,
                         residence: str = "") -> tuple[bool, str, int]:
    """沉迷宗门秘境（原版 BlessPlace.js Go_Guild_Secretsplus）。

    费用 Price×10×N 灵石、秘境之匙 N 把（硬性要求）、其中 5% 入宗门灵石池；
    共 10N 轮，总时长 N×10×5+10 分钟。结算复用 settle_plane_addiction 同一队列槽。
    """
    sect_table = content("item/副本/宗门秘境") or []
    try:
        count = int(count)
    except (TypeError, ValueError, OverflowError):
        count = 0
    if not 1 <= count <= ADDICT_MAX_COUNT:
        return False, f"沉迷组数需在 1-{ADDICT_MAX_COUNT} 之间。", 0
    row = next((r for r in sect_table
                if isinstance(r, Mapping) and str(r.get("name")) == str(place or "").strip()), None)
    if row is None:
        names = "、".join(str(r.get("name")) for r in sect_table if isinstance(r, Mapping))
        return False, f"没有「{place}」这处宗门秘境。可选：{names}", 0
    if not sect_name:
        return False, "请先加入宗门。", 0
    if not residence:
        return False, "宗门尚无驻地，不能探索宗门秘境。", 0
    ext = getattr(doc, "ext", {}) or {}
    if isinstance(ext.get(PLANE_ADDICT_KEY), Mapping):
        return False, "已有进行中的沉迷行动，先发送 #沉迷收获。", 0
    if isinstance(ext.get("addiction"), Mapping):
        return False, "已有普通沉迷秘境正在进行，请先发送 #沉迷收获结算。", 0
    if str(getattr(doc, "state", "空闲") or "空闲") != "空闲":
        return False, f"道友正在「{getattr(doc, 'state', '历练中')}」中，无法开启宗门沉迷。", 0
    price = int(row.get("Price", 0) or 0) * ADDICT_ROUNDS_PER_COUNT * count
    if price and int(getattr(doc, "stones", 0) or 0) < price:
        return False, f"没有灵石寸步难行，攒到 {_format_game_number(price)} 灵石才够哦～", 0
    if int(keys or 0) < count:
        return False, f"你没有足够数量的秘境之匙（需 {count} 把）。", 0
    doc.stones = max(0, int(getattr(doc, "stones", 0) or 0) - price)
    sect_fund_delta = int(price * 0.05)
    rounds = ADDICT_ROUNDS_PER_COUNT * count
    total_minutes = count * ADDICT_ROUNDS_PER_COUNT * 5 + 10   # 原版 i*10*5+10 分钟
    interval = round(total_minutes * 60 / rounds, 1)
    action_row = dict(row)
    action_row["_sect_xianfu_tier"] = int(bool(sect_power))
    ext[PLANE_ADDICT_KEY] = {
        "kind": "宗门秘境", "place": str(row.get("name")), "row": action_row,
        "sect_name": str(sect_name), "sect_residence": str(residence),
        "platform_id": "", "group_id": "",
        "count": count, "rounds_total": rounds, "rounds_done": 0,
        "interval": float(interval), "start_at": float(now),
        "end_at": float(now) + total_minutes * 60,
        "settlement_seed": f"sect-addict:{getattr(doc, 'uid', '')}:{row.get('name')}:{float(now)}",
    }
    ext["plane_addiction_state_owner"] = {
        "settlement_seed": ext[PLANE_ADDICT_KEY]["settlement_seed"],
        "state": str(getattr(doc, "state", "空闲") or "空闲"),
        "state_start": float(getattr(doc, "state_start", 0.0) or 0.0),
        "action_state_start": float(now),
    }
    doc.ext = ext
    doc.state = "历练中"
    doc.state_start = float(now)
    return True, (f"开始探索「{row.get('name')}」宗门秘境 ×{count} 组：共 {rounds} 轮，"
                  f"总时长 {total_minutes} 分钟，逐轮自动结算。\n"
                  f"消耗 灵石 {_format_game_number(price)}、秘境之匙×{count}（其中 {_format_game_number(int(price * 0.05))} 灵石注入宗门灵石池）。"
                  f"\n再次发送原指令或 #沉迷收获 查看进度并领取已到轮次。"), sect_fund_delta


def add_base_success_resources(doc: Any, base: Mapping[str, Any], multiplier: int) -> tuple[int, int]:
    """Apply the source reward multiplier once to the already credited base resources."""
    multiplier = max(1, int(multiplier or 1))
    exp_extra = max(0, int(base.get("exp", 0) or 0)) * (multiplier - 1)
    blood_extra = max(0, int(base.get("xueqi", 0) or 0)) * (multiplier - 1)
    doc.exp = max(0, int(getattr(doc, "exp", 0) or 0) + exp_extra)
    ext = getattr(doc, "ext", {})
    if not isinstance(ext, dict):
        ext = {}
        doc.ext = ext
    ext["xueqi"] = max(0, int(ext.get("xueqi", 0) or 0) + blood_extra)
    return exp_extra, blood_extra


def realm_event_eligible(doc: Any) -> bool:
    from . import extra_cultivation
    return extra_cultivation.realm_authority_level(doc) >= wenxian.MIN_REALM


def _add_wenxian_exp(w: dict[str, Any], amount: int) -> int:
    """Source addWenXianExp semantics, including capped pre-activation banking."""
    requested = max(0, int(amount))
    if not requested:
        return 0
    if not bool(w.get("active")):
        before = min(wenxian.PENDING_EXP_CAP,
                     max(0, int(w.get("pending_exp", 0) or 0)))
        w["pending_exp"] = min(wenxian.PENDING_EXP_CAP, before + requested)
        return int(w["pending_exp"]) - before
    old_exp = max(0, int(w.get("exp", 0) or 0))
    old_level = min(wenxian.MAX_LEVEL, max(0, int(w.get("level", 0) or 0)))
    exp_total = min(wenxian.MAX_LEVEL * wenxian.EXP_PER_LEVEL, old_exp + requested)
    w["exp"] = exp_total
    w["level"] = min(wenxian.MAX_LEVEL, exp_total // wenxian.EXP_PER_LEVEL)
    return exp_total - old_exp


def _record_wenxian_dungeon_clear(w: dict[str, Any], now: float) -> dict[str, Any]:
    """Original daily 3/one-500-XP and weekly 20-success progression."""
    return wenxian.apply_dungeon_success(w, now)


def clone_item_metadata(rows: Sequence[Mapping[str, Any]], name: str) -> dict[str, Any] | None:
    return next((dict(row) for row in rows
                 if str(row.get("name") or "") == str(name)), None)


def _roll_wenxian_dungeon_clue(w: dict[str, Any], now: float, rng: Any,
                               *, eligible: bool,
                               chance_multiplier: int = 1,
                               candidates: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Original once-per-day 1% clue roll with 30-success pity."""
    if not eligible:
        return {"attempted": False, "reason": "ineligible"}
    if w.get("active"):
        return {"attempted": False, "reason": "unlocked"}
    if w.get("clue"):
        return {"attempted": False, "reason": "known"}
    today = _date_key(now)
    if str(w.get("lastDungeonClueDate", w.get("last_dungeon_clue_day", "")) or "") == today:
        return {"attempted": False, "reason": "daily-limit"}
    w["lastDungeonClueDate"] = today
    attempts = min(WENXIAN_DUNGEON_CLUE_PITY,
                   max(0, int(w.get("dungeonClueAttempts",
                                    w.get("dungeon_clue_attempts", 0)) or 0)) + 1)
    w["dungeonClueAttempts"] = attempts
    found = (attempts >= WENXIAN_DUNGEON_CLUE_PITY
             or rng.random() < min(1.0, WENXIAN_DUNGEON_CLUE_CHANCE
                                   * max(1, int(chance_multiplier or 1))))
    if not found:
        return {"attempted": True, "found": False, "attempts": attempts}
    location = rng.choice(tuple(candidates)) if candidates else None
    if location is None:
        return {"attempted": True, "found": False, "attempts": attempts}
    w["clue"] = {"source": "副本保底" if attempts >= WENXIAN_DUNGEON_CLUE_PITY else "副本残痕",
                 "acquiredAt": int(float(now) * 1000),
                 "plane": str(location.get("plane") or "凡间"),
                 "location": str(location.get("location") or "断崖古字"),
                 "coordinate": dict(location.get("coordinate") or {"x": 0, "y": 0})}
    w["step"] = 0
    return {"attempted": True, "found": True, "attempts": attempts, "clue": w["clue"]}


def roll_original_dungeon_pet_food(doc: Any, rows: Sequence[Mapping[str, Any]],
                                   rng: Any, *, random_roll: float | None = None,
                                   buff_state: Mapping[str, Any] | None = None
                                   ) -> tuple[dict[str, int], str]:
    """Original named-dungeon food drop: 0.5% plus active 仙缘 pill bonus.

    The source reads its boosted threshold before decrementing the use count;
    preserve that boundary, including its final-use behavior.
    """
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return {}, ""
    buffs = ext.get("buffs")
    if not isinstance(buffs, dict):
        buffs = {}
    live_ped = buffs.get("ped")
    ped_source = buff_state.get("ped") if isinstance(buff_state, Mapping) else live_ped
    ped = dict(ped_source) if isinstance(ped_source, Mapping) else {}
    try:
        bonus = max(0.0, float(ped.get("bonus", 0) or 0))
    except (TypeError, ValueError, OverflowError):
        bonus = 0.0
    threshold = 0.995 - bonus
    try:
        uses = max(0, int(float(ped.get("times", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        uses = 0
    if not isinstance(buff_state, Mapping):
        if uses > 0:
            ped["times"] = uses - 1
        else:
            ped["bonus"], ped["times"] = 0.0, 0
        if ped:
            buffs["ped"] = ped
    roll = float(random_roll) if random_roll is not None else float(rng.random())
    if roll <= threshold or not rows:
        return {}, ""
    candidates = [row for row in rows if isinstance(row, Mapping) and row.get("name")]
    if not candidates:
        return {}, ""
    item = rng.choice(candidates)
    name = str(item["name"])
    return {name: 1}, f"七彩流光落入仙谷，发现仙宠口粮【{name}】×1。"


def prepare_original_dungeon_pet_food(doc: Any) -> dict[str, Any]:
    """Snapshot the source pet-food threshold; only a winning clear consumes it."""
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return {"ped": {"bonus": 0.0, "times": 0}}
    buffs = ext.get("buffs")
    buffs = buffs if isinstance(buffs, dict) else {}
    raw = buffs.get("ped")
    ped = dict(raw) if isinstance(raw, Mapping) else {"bonus": 0.0, "times": 0}
    try:
        uses = max(0, int(float(ped.get("times", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        uses = 0
    return {"ped": {**dict(raw or {}), "times": uses}}


def consume_original_dungeon_pet_food(doc: Any) -> None:
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        return
    buffs = ext.get("buffs")
    if not isinstance(buffs, dict):
        return
    ped = buffs.get("ped")
    if not isinstance(ped, dict):
        return
    try:
        uses = max(0, int(float(ped.get("times", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        uses = 0
    if uses > 0:
        ped["times"] = uses - 1
    else:
        ped["bonus"], ped["times"] = 0.0, 0
    buffs["ped"] = ped
    ext["buffs"] = buffs


def original_memory_law_rewards(
        doc: Any, row: Mapping[str, Any], base_items: Mapping[str, int],
        settlement_id: str, *,
        source: str = "dungeon",
        item_lookup: Callable[[str], Mapping[str, Any] | None] | None = None
        ) -> tuple[dict[str, int], list[str]]:
    """Original named-place law guarantee, independent of ordinary loot multipliers."""
    from . import memory, shengxu

    tier_count = memory.memory_factor_tier(doc, "律法")
    effects = memory.effects(doc)
    multiplier = max(1, int(effects.get("item_mult", 1) or 1))
    flat_bonus = max(0, int(effects.get("loot_bonus", 0) or 0))
    awarded = {str(name) for name, count in base_items.items() if int(count or 0) > 0}
    drops: dict[str, int] = {}
    notes: list[str] = []
    for tier in ("one", "two", "three")[:tier_count]:
        pool = []
        for item in row.get(tier) or ():
            if not isinstance(item, Mapping) or not item.get("name"):
                continue
            definition = item_lookup(str(item["name"])) if item_lookup else None
            if not shengxu._permanently_nontradeable(definition or item):
                pool.append(item)
        if not pool or any(str(item["name"]) in awarded for item in pool):
            continue
        seed = 0
        token = f"memory-law:fashan:{settlement_id}:{row.get('name', '')}:{tier}" \
            if source == "fashan" else \
            f"memory-law:dungeon:{settlement_id}:{row.get('name', '')}:{tier}"
        for char in token:
            seed = (seed * 31 + ord(char)) & 0xFFFFFFFF
        name = str(pool[seed % len(pool)]["name"])
        amount = multiplier + flat_bonus
        drops[name] = drops.get(name, 0) + amount
        notes.append(f"律法因子保底获得【{name}】×{amount}（{tier}档）。")
    return drops, notes


def apply_original_dungeon_victory(doc: Any, place: str, settlement_id: str,
                                   now: float,
                                   innate_state: Mapping[str, Any] | None = None,
                                   *, location_clear: bool = True,
                                   has_item_drop: bool = True,
                                   loot_multiplier_state: Mapping[str, Any] | None = None,
                                   tier_jyh_consumed: bool = False) -> dict[str, Any]:
    """Apply success bookkeeping and reward multipliers once per clear receipt."""
    from . import wenxian

    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        ext = {}
        doc.ext = ext
    receipt = str(settlement_id or "")
    receipts = [str(value) for value in (ext.get("original_dungeon_victory_receipts") or ())]
    receipt_key = receipt[:-8] if receipt.endswith(":success") else receipt
    if receipt_key and receipt_key in receipts:
        return {"applied": False, "bonuses": None,
                "daily_progress": 0, "daily_reward_exp": 0, "notes": []}

    if ext.get("last_original_dungeon_daily_date") != _date_key(now):
        ext["last_original_dungeon_daily_date"] = _date_key(now)
        ext["original_dungeon_coordinate_attempted"] = False
        ext["original_dungeon_event_attempted"] = False
    if location_clear:
        ext["副本通关次数"] = max(0, int(ext.get("副本通关次数", 0) or 0)) + 1
        ext["last_dungeon_clear"] = {"settlement_id": receipt, "at": float(now),
                                     "place": str(place)}
    wx = wenxian.system_of(doc)
    task = (_record_wenxian_dungeon_clear(wx, now) if location_clear else
            {"daily_progress": 0, "daily_reward_exp": 0})
    ext["wenxian"] = wx

    bonuses = dict(loot_multiplier_state or secret.original_dungeon_loot_multiplier(
        doc, now, innate_state, has_item_drop=has_item_drop, consume_jyh=False,
        tier_jyh_consumed=tier_jyh_consumed))
    if receipt_key and receipt_key not in receipts:
        receipts.append(receipt_key)
        ext["original_dungeon_victory_receipts"] = receipts[-64:]
    notes = ([f"副本通关次数：{ext.get('副本通关次数', 0)}。"] if location_clear
             else ["法身代行成功；真身副本通关统计不变。"])
    notes.append(f"问仙副本进度 {int(task.get('daily_progress', 0) or 0)}/3，周任务 {int(task.get('weekly_progress', 0) or 0)}/20。")
    if task.get("daily_reward_exp"):
        notes.append(f"问仙每日副本历练完成，问仙令经验 +{task['daily_reward_exp']}。")
    if int(bonuses.get("fortune_multiplier", 1) or 1) > 1:
        notes.append("红尘历练签生效：本次副本物品、修为与血气收益翻倍。")
    return {"applied": True, "bonuses": bonuses,
            "item_multiplier": int(bonuses.get("item_multiplier", 1) or 1),
            "seeking_multiplier": int(bonuses.get("seeking_multiplier", 1) or 1),
            "resource_multiplier": int(bonuses.get("resource_multiplier", 1) or 1),
            "consume_pangu": bool(bonuses.get("consume_pangu")),
            "jyh_remaining": int(bonuses.get("jyh_remaining", 0) or 0),
            "daily_progress": int(task.get("daily_progress", 0) or 0),
            "daily_reward_exp": int(task.get("daily_reward_exp", 0) or 0),
            "notes": notes}

def original_dungeon_loss_multiplier(doc: Any, now: float,
                                     innate_state: Mapping[str, Any] | None = None,
                                     *, has_item_drop: bool = False
                                     ) -> int:
    """Original reward multiplier prepared before battle; consume the pending Pangu flag."""
    return int(prepare_original_dungeon_rewards(
        doc, now, innate_state, has_item_drop=has_item_drop)["resource_multiplier"])


def prepare_original_dungeon_rewards(doc: Any, now: float,
                                      innate_state: Mapping[str, Any] | None = None,
                                      *, has_item_drop: bool = True,
                                      tier_jyh_consumed: bool = False) -> dict[str, Any]:
    """Snapshot and consume the common per-round source multipliers once."""
    from . import secret as secret_mod, faction

    bonus = secret_mod.original_dungeon_loot_multiplier(
        doc, now, innate_state, has_item_drop=has_item_drop,
        consume_jyh=not tier_jyh_consumed,
        tier_jyh_consumed=tier_jyh_consumed)
    consume_original_dungeon_pangu(doc, now, bonus)
    return bonus


def consume_original_dungeon_pangu(doc: Any, now: float, multiplier_state: Mapping[str, Any]) -> None:
    if not bool(multiplier_state.get("consume_pangu")):
        return
    from . import xtzb
    state = xtzb.state_of(doc, now)
    state.setdefault("flags", {}).pop("盘古开天待用", None)
    xtzb.save(doc, state)


def original_dungeon_tier_items(doc: Any, loot: Mapping[str, Any] | None,
                                multiplier_state: Mapping[str, Any],
                                inventory: Mapping[str, Any] | None = None,
                                item_lookup: Callable[[str], Mapping[str, Any] | None] | None = None,
                                *, success_branch: bool = True
                                ) -> dict[str, int]:
    """Apply the source item multiplier/Memory flat bonus to only the chosen tier."""
    if not isinstance(loot, Mapping) or not loot.get("name") \
            or str(loot.get("tier") or "none") == "none":
        return {}
    name = str(loot["name"])
    quantity = max(0, int(loot.get("quantity", 1) or 1))
    from . import memory, shengxu
    definition = item_lookup(name) if item_lookup else loot
    if shengxu._permanently_nontradeable(definition or {}):
        return {name: min(quantity, max(0, 1 - int((inventory or {}).get(name, 0) or 0)))}
    quantity *= (max(1, int(multiplier_state.get("item_multiplier", 1) or 1))
                 if success_branch else max(1, int(multiplier_state.get("jyh_multiplier", 1) or 1)))
    quantity += max(0, int(memory.effects(doc).get("loot_bonus", 0) or 0))
    return {name: quantity} if quantity > 0 else {}


def _merge_story_side_rewards(result: dict[str, Any], item_deltas: Mapping[str, int],
                              notes: Sequence[str]) -> None:
    extras = result.get("items") if isinstance(result.get("items"), Mapping) else {}
    combined = {str(name): int(amount or 0) for name, amount in extras.items()}
    for name, amount in item_deltas.items():
        combined[str(name)] = combined.get(str(name), 0) + int(amount or 0)
    result["items"] = combined
    result.setdefault("notes", []).extend(str(note) for note in notes if note)


def collect_original_dungeon_rewards(doc: Any, place: str, settlement_id: str,
                                     now: float, rng: Any, *,
                                     innate_state: Mapping[str, Any] | None = None,
                                     daily_coordinate: Mapping[str, Any] | None = None,
                                     pet_food_rows: Sequence[Mapping[str, Any]] = (),
                                     fas_han_proxy: bool = False,
                                     fas_han_single: bool = False,
                                     has_item_drop: bool = True,
                                     location_clear: bool = True,
                                     item_row: Mapping[str, Any] | None = None,
                                     sect_addiction: bool = False,
                                     base_items: Mapping[str, int] | None = None,
                                     reward_row: Mapping[str, Any] | None = None,
                                     item_lookup: Callable[[str], Mapping[str, Any] | None] | None = None,
                                     pupil_callback=None,
                                     pet_food_state: Mapping[str, Any] | None = None,
                                     loot_multiplier_state: Mapping[str, Any] | None = None,
                                     tier_jyh_consumed: bool = False
                                     ) -> dict[str, Any]:
    """Apply one source success on a caller-staged player/world.

    Auto Fashan (fas_han_single) only records its own receipt and the original
    unique remnant. Explicit Fashan (fas_han_proxy) is a real combat clear and
    runs the public success hooks. The returned source_item_multiplier excludes
    Suiyun, Memory and JYH; item_multiplier is the full legacy multiplier for
    true-body/addiction callers. No inventory or world store is written here.
    """
    from . import memory, plane as plane_mod, secret as secret_mod, suiyun

    receipt = str(settlement_id or "")
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        ext = {}
        doc.ext = ext
    base_result = {"applied": True, "notes": [], "items": {},
                   "item_multiplier": 1, "source_item_multiplier": 1,
                   "jyh_multiplier": 1, "resource_multiplier": 1,
                   "resource_base": {"exp": 0, "xueqi": 0},
                   "event_text": "", "receipt": receipt}
    receipts = ext.get("original_dungeon_victory_receipts")
    receipts = receipts if isinstance(receipts, list) else []
    if receipt and receipt in receipts:
        return {**base_result, "applied": False}

    automatic = bool(fas_han_single)
    explicit_fashan = bool(fas_han_proxy and not automatic)
    notes: list[str] = []
    items: dict[str, int] = {}
    event_text = ""
    source_item_multiplier = 1
    item_multiplier = 1
    jyh_multiplier = 1
    resource_multiplier = 1

    if automatic:
        # Source handleFashanSecretPlace skips generic counters, WX, coordinates,
        # event spawns, innate multipliers, proficiency, and memory simulation.
        if isinstance(reward_row, Mapping):
            law_items, law_notes = original_memory_law_rewards(
                doc, reward_row, base_items or {}, receipt, source="fashan",
                item_lookup=item_lookup)
            for name, quantity in law_items.items():
                items[name] = items.get(name, 0) + int(quantity)
            notes.extend(law_notes)
        if place == "往世星海":
            daily = daily_coordinate if isinstance(daily_coordinate, Mapping) else {}
            world = daily.get("calamity")
            if not isinstance(world, dict):
                world = innate_state if isinstance(innate_state, dict) else None
            if isinstance(world, dict):
                registry = suiyun.registry_of(world)
                remnant, note = suiyun.roll_dungeon_remnant(
                    doc, place, daily.get("inventory") or {}, registry, rng)
                if remnant:
                    world["suiyun_registry"] = registry
                    items.update({str(name): int(qty) for name, qty in remnant.items()})
                if note:
                    notes.append(note)
        # The outer round owner commits the victory receipt after all hooks succeed.
        return {**base_result, "items": items, "notes": notes}

    loot_state = (dict(loot_multiplier_state) if loot_multiplier_state is not None else
                  secret_mod.original_dungeon_loot_multiplier(
                      doc, now, innate_state, has_item_drop=has_item_drop,
                      consume_jyh=False, tier_jyh_consumed=tier_jyh_consumed))
    source_bonus = secret_mod.original_dungeon_bonus_state(doc, now, innate_state)
    progress = apply_original_dungeon_victory(
        doc, place, receipt, now, innate_state=innate_state,
        location_clear=(location_clear and not sect_addiction),
        has_item_drop=has_item_drop, loot_multiplier_state=loot_state,
        tier_jyh_consumed=tier_jyh_consumed)
    if not progress.get("applied"):
        return {**base_result, "applied": False}
    bonuses = progress.get("bonuses")
    bonuses = bonuses if isinstance(bonuses, Mapping) else {}
    notes.extend(str(value) for value in (progress.get("notes") or ()) if value)

    source_item_multiplier = max(1, int(bonuses.get("source_item_multiplier", 1) or 1)) \
        if has_item_drop else 1
    jyh_multiplier = max(1, int(bonuses.get("jyh_multiplier", 1) or 1))
    resource_multiplier = max(1, int(bonuses.get("resource_multiplier", 1) or 1))
    item_multiplier = max(1, int(bonuses.get("item_multiplier", 1) or 1))
    item_multiplier = max(1, int(item_multiplier or 1))
    if item_multiplier > 1:
        notes.append(f"副本物品收益倍率 ×{item_multiplier}。")
    # Law guarantee is generated after the ordinary location reward and before
    # Zhetian inheritance/pupil follow-up; it uses Memory-only quantity scaling.
    if isinstance(reward_row, Mapping):
        law_items, law_notes = original_memory_law_rewards(
            doc, reward_row, base_items or {}, receipt, item_lookup=item_lookup)
        for name, count in law_items.items():
            items[name] = items.get(name, 0) + count
        notes.extend(law_notes)
    sim_gain = memory.add_sim(doc)
    if sim_gain:
        notes.append(f"【记忆命途】副本模拟值 +{sim_gain}%。")

    daily = daily_coordinate if isinstance(daily_coordinate, Mapping) else {}
    seeking_multiplier = max(1, int(bonuses.get("seeking_multiplier", 1) or 1))
    today = day_key(now)
    # Original named-place order: tier/Law/Zhetian, the special pupil battle,
    # then NPC encounters and the remaining post-clear discoveries.
    if place == "火域":
        learned = [str(x) for x in (doc.ext.get("gongfa") or [])]
        inv = daily.get("inventory") or {}
        if "恒宇经·四极卷" not in learned and int(inv.get("七彩火晶", 0) or 0) > 0:
            state = doc.ext.get("extra_cultivation")
            state = state if isinstance(state, dict) else {}
            attempts = int(state.get("huoyu_four_pole_attempts", 0) or 0) + 1
            state["huoyu_four_pole_attempts"] = attempts
            doc.ext["extra_cultivation"] = state
            if attempts >= 10 or rng.random() < .1:
                items["七彩火晶"] = -1
                doc.ext["gongfa"] = learned + ["恒宇经·四极卷"]
                notes.append("【火域悟经】七彩火晶引动混沌火，你悟得《恒宇经·四极卷》！")
            else:
                notes.append(f"【火域参悟】本次未能贯通四极，保底进度 {attempts}/10。")
    if place in {"姬家祖地", "姜家祖地"}:
        learned = set(str(x) for x in (doc.ext.get("gongfa") or []))
        if place != "姜家祖地" or learned.intersection({"恒宇经·四极卷", "恒宇经"}):
            state = doc.ext.get("zhetian_inheritance")
            state = state if isinstance(state, dict) else {}
            key = "void" if place == "姬家祖地" else "hengyu"
            full_name = "虚空经" if key == "void" else "恒宇经"
            route = state.get(key) if isinstance(state.get(key), dict) else {}
            if full_name not in learned and route.get("last_day") != today:
                route["last_day"] = today
                route["progress"] = min(5, int(route.get("progress", 0) or 0) + 1)
                if route["progress"] >= 5:
                    doc.ext["gongfa"] = list(doc.ext.get("gongfa") or []) + [full_name]
                    route["completed"] = True
                    notes.append(f"【祖地终试】完整《{full_name}》烙入识海！")
                else:
                    notes.append(f"【祖地传承】传承进度 {route['progress']}/5（每日首次胜利计一次）。")
                state[key] = route
                doc.ext["zhetian_inheritance"] = state
    from . import supreme as supreme_mod
    if place == "大荒峡谷" and not explicit_fashan and callable(pupil_callback) \
            and supreme_mod.stage_of(doc) >= 1:
        pupil = pupil_callback(doc, place, base_items or {}, dict(items), rng)
        if isinstance(pupil, Mapping):
            for name, amount in (pupil.get("items") or {}).items():
                items[str(name)] = items.get(str(name), 0) + int(amount or 0)
            notes.extend(str(value) for value in (pupil.get("notes") or ()) if value)
    encounter_items, encounter_notes = _dungeon_story_encounter(
        doc, place, now, rng, item_lookup=item_lookup,
        inventory=daily.get("inventory") or {})
    for name, count in encounter_items.items():
        items[name] = items.get(name, 0) + int(count)
    notes.extend(encounter_notes)

    # Unique registry rolls follow the named NPC encounters in the maintained source.
    if place == "往世星海":
        world = daily.get("calamity")
        if isinstance(world, dict):
            registry = suiyun.registry_of(world)
            remnant, note = suiyun.roll_dungeon_remnant(
                doc, place, daily.get("inventory") or {}, registry, rng)
            if remnant:
                world["suiyun_registry"] = registry
                items.update({str(name): int(qty) for name, qty in remnant.items()})
            if note:
                notes.append(note)

    shengfa_items, shengfa_notes = _dungeon_shengfa_encounter(
        doc, rng, daily.get("inventory") or {}, item_lookup)
    for name, count in shengfa_items.items():
        items[name] = items.get(name, 0) + count
    notes.extend(shengfa_notes)

    event_state = daily.get("calamity")
    event_chance = max(0.0, float(daily.get("event_chance", 0.002) or 0.0))
    event_chance *= max(1, int(source_bonus.get("event_multiplier", 1) or 1))
    if source_bonus.get("event_multiplier", 1) > 1:
        current_plane = plane_mod.current(plane_mod.state_of(doc))
        if place != "荧惑古星" or current_plane in plane_mod.PLANES:
            daily = {**daily, "preferred_plane": current_plane}
    if ext.get("dungeon_coordinate_date") != today:
        unknown = list(daily.get("unknown", ()))
        if unknown:
            ext["dungeon_coordinate_date"] = today
            chance = max(0.0, float(daily.get("coordinate_chance", 0.1) or 0.0))
            signed = max(0.0, float(daily.get("mingge_seeking_bonus", 0.0) or 0.0))
            if rng.random() < min(1.0, chance * seeking_multiplier * (1.0 + signed)):
                target = str(unknown[rng.randrange(len(unknown))])
                plane_mod.remember(doc, target)
                notes.append(f"你在副本残卷中拼出一条星路，记住「{target}」的位面坐标。")

    if realm_event_eligible(doc):
        wx = wenxian.system_of(doc)
        candidates = []
        plane_data = daily.get("plane_data", {})
        for target_plane in plane_data:
            if target_plane not in plane_mod.SQUARE_MAP_PLANES:
                continue
            for site in plane_mod.sites_of(plane_data, str(target_plane)):
                candidates.append({"plane": str(target_plane),
                                   "location": str(site.get("name") or "无名之地"),
                                   "coordinate": plane_mod.random_coord(site, rng)})
        clue = _roll_wenxian_dungeon_clue(
            wx, now, rng, eligible=True, chance_multiplier=seeking_multiplier,
            candidates=candidates)
        if clue.get("found"):
            notes.append("你从副本深处寻得一道问仙残痕，问仙试炼已经开启！发送 #问仙令 查看详情。")
        if clue.get("attempted"):
            doc.ext["wenxian"] = wx

    if event_chance and isinstance(event_state, dict):
        from . import realm_event as event_mod
        years = int(daily.get("world_year", 0) or 0)
        events, _ = event_mod.event_state(event_state, years)
        event_text, changed = event_mod.maybe_spawn(
            events, years, int(daily.get("era_index", 0) or 0), now,
            random.Random(f"dungeon-event:{receipt}"), daily.get("plane_data") or {},
            force=False, ignore_cooldown=True, trigger_chance=event_chance,
            preferred_plane=daily.get("preferred_plane"),
            unavailable_planes=tuple(daily.get("dead_planes") or ()),
            treasure_names=tuple(daily.get("treasure_names") or ()),
            tianjiao_list=tuple(daily.get("tianjiao_rows") or ()),
            merchant_gongfa=tuple(daily.get("merchant_gongfa") or ()),
            prodigy_candidates=tuple(daily.get("prodigy_candidates") or ()),
            tianmo_eligible=bool(daily.get("tianmo_eligible")),
            tianmo_eligible_count=int(daily.get("tianmo_eligible_count", 0) or 0),
            discoverer_name=str(daily.get("discoverer_name") or ""),
            player_candidates=tuple(daily.get("player_candidates") or ()),
            source="dungeon",
            discovered_by={"uid": str(getattr(doc, "uid", "")),
                           "name": str(getattr(doc, "name", "")),
                           "dungeon": place})
        if changed:
            active_event = (events.get("active") or [{}])[-1]
            pending = events.setdefault("pending_broadcasts", [])
            pending.append({
                "id": str(active_event.get("id") or ""),
                "text": event_text,
                "created_at": float(now),
                "expires_at": float(active_event.get("expires_at") or now),
                "attempts": 0,
                "next_attempt_at": float(now),
            })
            events["pending_broadcasts"] = pending[-32:]
            event_mod.commit(event_state, events, event_mod.pass_state(event_state)[0])

    # The source applies hostile retaliation after regular drops and discoveries.
    # Memory-route discovery is disabled upstream, so the final source rolls are
    # the shared altar/root roll and its pet-food threshold.
    story_items, story_notes, shared_roll = _dungeon_root_story_encounter(doc, place, rng)
    for name, count in story_items.items():
        items[name] = items.get(name, 0) + count
    notes.extend(story_notes)
    pet_food, pet_food_note = roll_original_dungeon_pet_food(
        doc, pet_food_rows, rng, random_roll=shared_roll,
        buff_state=(pet_food_state if isinstance(pet_food_state, Mapping) else None))
    for name, count in pet_food.items():
        items[name] = items.get(name, 0) + int(count)
    if pet_food_note:
        notes.append(pet_food_note)

    return {"applied": True, "notes": notes, "items": items,
            "item_multiplier": item_multiplier,
            "source_item_multiplier": source_item_multiplier,
            "jyh_multiplier": jyh_multiplier,
            "resource_multiplier": resource_multiplier,
            "resource_base": {"exp": 0, "xueqi": 0},
            "event_text": event_text, "receipt": receipt,
            "special_items": dict(items), "base_items_multiplier": item_multiplier}


def _dungeon_story_encounter(doc: Any, place: str, now: float, rng: Any, *, item_lookup=None,
                             inventory: Mapping[str, int] | None = None
                             ) -> tuple[dict[str, int], list[str]]:
    """Port the original noncombat named-dungeon encounter rewards that have local state models."""
    from . import story_npc

    inventory = inventory if isinstance(inventory, Mapping) else {}
    items: dict[str, int] = {}
    notes: list[str] = []
    current_plane = str((doc.ext.get("plane") or {}).get("current") or "")
    # Source black-emperor encounter runs before the plane-story encounter.
    if rng.random() < .03:
        people = story_npc.state_of(doc)
        characters = people.setdefault("chars", {})
        character = characters.get("黑皇")
        if not isinstance(character, dict) or not character.get("met"):
            story_npc._unlock(people, "黑皇", now, 5, f"{place}初遇")
            notes.append("副本深处偶遇黑皇；黑皇记住了你，好感度 +5。")
        else:
            gain = 3 + int(rng.random() * 4)
            character["favor"] = max(0, int(character.get("favor", 0) or 0)) + gain
            story_npc._event(character, f"{place}再遇，好感度+{gain}")
            notes.append(f"副本中再次撞见黑皇，好感度 +{gain}。")
        doc.ext["story"] = people

    if current_plane in {"遮天位面", "九天十地"}:
        people = story_npc.state_of(doc)
        if rng.random() < .02:
            name = "盖九幽" if current_plane == "遮天位面" else "孟天正"
            characters = people.setdefault("chars", {})
            character = characters.get(name)
            if not isinstance(character, dict) or not character.get("met"):
                story_npc._unlock(people, name, now, 10, f"{place}初遇")
                notes.append(f"副本中偶遇{name}，得到提点；好感度 +10。")
            else:
                gain = 3 + int(rng.random() * 4)
                character["favor"] = max(0, int(character.get("favor", 0) or 0)) + gain
                story_npc._event(character, f"{place}再遇，好感度+{gain}")
                notes.append(f"副本中再次遇见{name}，好感度 +{gain}。")
            doc.ext["story"] = people

    if current_plane == "遮天位面" and rng.random() < 0.001:
        items["欺天石"] = items.get("欺天石", 0) + 1
        notes.append("雷霆劈开坟丘，盗墓道人段德遗落【欺天石】×1。")

    return items, [line for line in notes if line]


def _dungeon_root_story_encounter(doc: Any, place: str, rng: Any
                                  ) -> tuple[dict[str, int], list[str], float]:
    """Original post-event altar and mutually-exclusive special-root encounter."""
    ext = doc.ext if isinstance(getattr(doc, "ext", None), dict) else {}
    root = ext.get("linggen") if isinstance(ext.get("linggen"), Mapping) else {}
    treasure = ext.get("daotreasure") if isinstance(ext.get("daotreasure"), Mapping) else {}
    root_name = str(root.get("name") or treasure.get("aptitude") or "")
    special_roots = {"九转轮回体", "九重魔功", "命运神道体", "极道天魔", "终焉神魔体"}
    special_roll = rng.random()
    items: dict[str, int] = {}
    notes: list[str] = []
    if place == "荧惑古星" and not ext.get("wuse_altar") and special_roll < .1:
        ext["wuse_altar"] = True
        notes.append("你在荧惑古星找到一处五色祭坛，已可用于跨界传送。")
    if special_roll < 0.1 and root_name in special_roots:
        items["旧神印章"] = 1
        notes.append("时空漩涡裂开，初入旧神界的叶箫留下【旧神印章】×1。")
    elif 0.1 <= special_roll < 0.15 and root_name in special_roots:
        items["仙王残魂"] = 1
        notes.append("时光长河中拳印扫过追杀者，留下【仙王残魂】×1。")
    elif 0.16 <= special_roll < 0.2 and root_name in special_roots:
        items["轮回印"] = 1
        notes.append("仙古旧梦倏忽而逝，手中多出【轮回印】×1。")
    return items, notes, special_roll


def _dungeon_shengfa_encounter(doc: Any, rng: Any, inventory: Mapping[str, int], item_lookup
                               ) -> tuple[dict[str, int], list[str]]:
    aptitude = doc.ext.get("aptitude")
    aptitude_name = (str(aptitude.get("name") or "") if isinstance(aptitude, Mapping)
                     else str(aptitude or ""))
    treasure = doc.ext.get("daotreasure") if isinstance(doc.ext.get("daotreasure"), Mapping) else {}
    legacy = doc.ext.get("legacy_source") if isinstance(doc.ext.get("legacy_source"), Mapping) else {}
    aptitude_name = (str(treasure.get("aptitude") or "") or aptitude_name
                     or str(doc.ext.get("天资等级") or legacy.get("天资等级") or ""))
    root = doc.ext.get("linggen") if isinstance(doc.ext.get("linggen"), Mapping) else {}
    superdim = doc.ext.get("superdim") if isinstance(doc.ext.get("superdim"), Mapping) else {}
    source_claim = legacy.get("圣法碎片") if isinstance(legacy.get("圣法碎片"), Mapping) else {}
    has_shengfa = (bool(superdim.get("owned") or superdim.get("refining"))
                   or bool(doc.ext.get("shenhui")) or bool(root.get("超维之光"))
                   or source_claim.get("状态") in {"炼化中", "已炼化"})
    if (aptitude_name == "无化如是" and not has_shengfa
            and int(inventory.get("圣法碎片", 0) or 0) <= 0
            and not doc.ext.get("圣法碎片机缘已得", legacy.get("圣法碎片机缘已得"))
            and rng.random() < 0.000001 and item_lookup and item_lookup("圣法碎片")):
        doc.ext["圣法碎片机缘已得"] = True
        return {"圣法碎片": 1}, ["误入超维空间，莫晓羽将【圣法碎片】×1交予了你。"]
    return {}, []


def settle_original_expedition_action(doc: Any, now: float, rng: Any, *,
                                      battle_runner=None, victory_callback=None,
                                      defeat_callback=None, post_round_callback=None,
                                      innate_state=None,
                                      daily_coordinate=None, pet_food_rows=(),
                                      loot_rates=None,
                                      inventory: Mapping[str, int] | None = None,
                                      item_lookup: Callable[[str], Mapping[str, Any] | None] | None = None
                                      ) -> tuple[bool, str, dict[str, int], dict[str, Any]]:
    """Full staged true-body settlement; callers commit doc/items/world in one transaction."""
    settled, text, gains, result = settle_original_expedition(
        doc, now, rng, battle_runner=battle_runner, victory_callback=victory_callback,
        defeat_callback=defeat_callback, post_round_callback=post_round_callback,
        innate_state=innate_state,
        daily_coordinate=daily_coordinate, pet_food_rows=pet_food_rows,
        loot_rates=loot_rates,
        inventory=inventory, item_lookup=item_lookup)
    return settled, text, gains, result


def merge_original_dungeon_gains(base: Mapping[str, int], extra: Mapping[str, int],
                                 item_multiplier: int) -> dict[str, int]:
    """Multiply source base drops only; keep victory-hook special rewards unscaled."""
    multiplier = max(1, int(item_multiplier or 1))
    merged = {str(name): int(qty) * multiplier
              for name, qty in (base or {}).items() if int(qty or 0) > 0}
    for name, qty in (extra or {}).items():
        key = str(name)
        merged[key] = merged.get(key, 0) + int(qty or 0)
    return {name: qty for name, qty in merged.items() if qty}


def original_palace_map(rng: random.Random) -> dict[str, Any]:
    """抽原版 #探索仙府 两张地图，并保留冲水堂 10% 假图分支。"""
    place = rng.choice(("无欲天仙", "仙遗之地"))
    return {"place": place, "fake_map": rng.random() > 0.9,
            "map_cost": 50_000}


def original_find(name: str, content: Callable[[str], Any]) -> tuple[dict, str] | None:
    """按原版一次性历练地点名精确查表，返回 (地点, 路线类型)。"""
    target = (name or "").strip()
    if not target:
        return None
    for kind, path in ORIGINAL_TABLES.items():
        for row in (content(path) or []):
            if isinstance(row, Mapping) and str(row.get("name") or "") == target:
                return dict(row), kind
    return None


def current_plane_name(doc: Any) -> str:
    """Return the player's canonical plane, including legacy numeric locations."""
    from . import plane as plane_mod

    ext = getattr(doc, "ext", {})
    ext = ext if isinstance(ext, Mapping) else {}
    state = ext.get("plane")
    current = state.get("current") if isinstance(state, Mapping) else None
    if current in (None, ""):
        legacy = ext.get("legacy_source")
        legacy = legacy if isinstance(legacy, Mapping) else {}
        current = legacy.get("power_place", plane_mod.DEFAULT_PLANE)
    return plane_mod.original_name(current) or plane_mod.DEFAULT_PLANE


def original_entry_quote(
    doc: Any, row: Mapping, kind: str, plane: str | None = None,
    *, free_entry: bool = False, pass_available: bool = False,
    coupon_available: bool = False, partner_intimacy: int | None = None,
    xiangu_max: int | None = None, entry_discount: float = 1.0,
    experience_discount: float = 1.0,
    destroyed_planes: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """核对原版定时历练所需的境界、当前位面与费用，不扣款/写档。

    境界 ID 是原版 1-based，所以接口统一比较 `realm_index + 1`。
    上苍之上的独立多类资源账单由 Shangcang 模块负责；此处仅返回其路线与基础时长。
    """
    rule = ORIGINAL_ROUTE_RULES.get(str(kind))
    if not rule or not row:
        return {"ok": False, "reason": "地点配置不存在。"}
    realm_id = max(1, int(getattr(doc, "realm_index", 0) or 0) + 1)
    body_id = max(1, int(getattr(doc, "physique_index", 0) or 0) + 1)
    place_name = str(row.get("name") or "")
    minimum = int(rule.get("min_level", 1) or 1)
    place_gate = ORIGINAL_PLACE_LEVELS.get(place_name)
    if kind == "禁地":
        minimum = max(minimum, 22)
        if place_name == "始源·混沌初开之地":
            minimum = 64
        elif place_name == "诸神黄昏·旧神界":
            minimum = 46
    if kind == "仙境" and place_name in ("杀神崖", "神域星宫", "往世星海"):
        minimum = max(minimum, 50 if place_name == "杀神崖" else 55)
    if kind == "遮天位面" and place_name == "诸神黄昏·旧神界":
        minimum = max(minimum, 46)
    if kind == "秘境" and place_gate is not None and place_name in ("永恒海", "永恒海尽头"):
        minimum = max(minimum, place_gate)
    if kind == "界海" and place_gate is not None and place_name in ("接引古殿", "终极古地"):
        minimum = max(minimum, place_gate)
    if minimum > 1 and realm_id < minimum:
        return {"ok": False, "reason": f"「{place_name}」需练气境界达到第 {minimum} 境。",
                "minimum_level": minimum}
    if place_name in ("鲲鹏巢", "百断山脉"):
        xiangu_level = (extra_cultivation.level_of(doc, "xiangu") if xiangu_max is None
                        else max(0, int(xiangu_max)))
        max_xiangu = 4 if place_name == "鲲鹏巢" else 3
        if xiangu_level > max_xiangu:
            return {"ok": False, "reason": f"「{place_name}」仅开放给仙古第 {max_xiangu} 境及以下修士。"}
    if kind == "禁地" and str(row.get("Grade") or "") == "黑暗禁区":
        return {"ok": False, "reason": "黑暗禁区需通过当前位面大事件路线参与，不能从普通秘境入口进入。"}
    expected_plane = str(rule.get("plane") or "")
    if expected_plane and plane and expected_plane != plane:
        return {"ok": False, "reason": f"请先穿梭到「{expected_plane}」再进入「{place_name}」。",
                "expected_plane": expected_plane}
    if plane and isinstance(destroyed_planes, Mapping) and plane in destroyed_planes:
        return {"ok": False, "reason": f"位面「{plane}」已毁灭，恢复之前无法进入副本。",
                "destroyed_plane": plane}
    if kind == "上苍之上":
        return {"ok": True, "kind": kind, "place": place_name,
                "route": dict(rule), "minutes": int(rule["minutes"])}

    current = max(0, int(getattr(doc, "stones", 0) or 0))
    price = int(rule.get("fixed_price", row.get("Price", 0)) or 0)
    entry_discount = min(1.0, max(0.0, float(entry_discount)))
    price = math.ceil(price * entry_discount)
    if kind == "仙境" and place_name == "杀神崖":
        # 原版杀神崖通行证免票；通用仙境优惠券在其余地点减半。
        price = 0 if pass_available else (price // 2 if coupon_available else price)
    elif kind == "仙境" and coupon_available:
        price //= 2
    if free_entry:
        price = 0
    elif kind == "仙府" and pass_available:
        price = 0
    experience = int(rule.get("experience_cost", row.get("experience", 0)) or 0)
    experience = math.ceil(experience * entry_discount
                           * min(1.0, max(0.0, float(experience_discount))))
    xueqi = (experience if kind in ("下界八域", "九天十地")
             or (kind in ("禁地", "遮天位面")
                 and str(row.get("Grade") or "") == "生命禁区") else 0)
    lifespan = math.ceil(int(row.get("shouyuan", 0) or 0) * entry_discount) if kind in {
        "秘境", "禁地", "仙境", "下界八域", "九天十地"} else 0
    if free_entry:
        price = experience = xueqi = lifespan = 0
    # 位面天骄独占专属零费用位面等规则由上层依据完整装备/体系状态判断。
    shortages = []
    if current < price:
        shortages.append(f"灵石不足：需 {_format_game_number(price)}，当前 {_format_game_number(current)}。")
    if max(0, int(getattr(doc, "exp", 0) or 0)) < experience:
        shortages.append(f"修为不足：需 {_format_game_number(experience)}。")
    blood = int((getattr(doc, "ext", {}) or {}).get("xueqi", 0) or 0)
    if blood < xueqi:
        shortages.append(f"血气不足：需 {_format_game_number(xueqi)}。")
    ext = getattr(doc, "ext", {}) or {}
    current_lifespan = int(ext.get("shouyuan", (int(getattr(doc, "realm_index", 0) or 0) + 1) * 500)
                            or 0) if isinstance(ext, Mapping) else 0
    if current_lifespan < lifespan:
        shortages.append(f"寿元不足：需 {_format_game_number(lifespan)}。")
    if shortages:
        return {"ok": False, "reason": "\n".join(shortages), "price": price,
                "experience": experience, "xueqi": xueqi, "shouyuan": lifespan}
    if kind == "秘境" and place_name == "桃花岛":
        if partner_intimacy is None:
            return {"ok": False, "reason": "桃花岛仅接纳已结为道侣且亲密度达到 550 的修士。"}
        if int(partner_intimacy) < 550:
            return {"ok": False, "reason": f"桃花岛需要道侣亲密度至少 550（当前 {int(partner_intimacy)}）。"}
    # 原版 #仙境 的专属门槛。
    if kind == "仙境" and place_name in ("诸天", "真魔殿", "光阴之外"):
        root = (getattr(doc, "ext", {}) or {}).get("linggen") or {}
        legacy = (getattr(doc, "ext", {}) or {}).get("legacy_source") or {}
        root = root if isinstance(root, Mapping) else {}
        legacy = legacy if isinstance(legacy, Mapping) else {}
        root_type = str(root.get("type") or legacy.get("灵根", {}).get("type") or "")
        root_name = str(root.get("name") or legacy.get("灵根", {}).get("name") or "")
        is_exempt = (root_name in ("九转轮回体", "命运神道体") or root_type == "神魔体"
                     if place_name == "诸天" else
                     root_name in ("九重魔功", "极道天魔") or root_type == "神魔体"
                     if place_name == "真魔殿" else root_type in ("命运", "天魔", "神魔体"))
        if not is_exempt:
            return {"ok": False, "reason": f"「{place_name}」仅接纳对应的特殊灵根传承。"}
    if kind == "仙境" and place_name == "往世星海" and realm_id <= 54:
        return {"ok": False, "reason": "万界道祖方可踏入往世星海，当前境界不足。"}
    if kind == "仙境" and place_name == "神域星宫" and realm_id <= 54:
        return {"ok": False, "reason": "只有万界道祖级强者才能前往神域星宫。"}
    return {"ok": True, "kind": kind, "place": place_name, "price": price,
            "experience": experience, "xueqi": xueqi, "shouyuan": lifespan,
            "route": dict(rule), "minutes": int(rule["minutes"])}


def find(name: str, content: Callable[[str], Any]) -> tuple[dict, str] | None:
    """按副本名在五张表里查找，返回 (条目, 类别)。"""
    target = (name or "").strip()
    if not target:
        return None
    for kind, path in TABLES.items():
        for row in (content(path) or []):
            if isinstance(row, Mapping) and str(row.get("name")) == target:
                return dict(row), kind
    return None


def gate_of(price: int) -> int:
    price = max(0, int(price))
    for limit, gate in GATE_TIERS:
        if price < limit:
            return gate
    return GATE_TIERS[-1][1]


def fee_of(price: int) -> int:
    return max(FEE_MIN, int(int(price) * FEE_RATE))


def factor_of(price: int) -> float:
    price = max(1, int(price))
    raw = 0.6 + 0.7 * math.log10(price / 50_000)
    return round(min(3.2, max(0.6, raw)), 2)


def pool_of(row: Mapping) -> list[dict]:
    """合并 one/two/three 掉落池，补齐稀有度供 secret.roll_drop 过滤。"""
    pool: list[dict] = []
    seen: set[str] = set()
    for tier in ("one", "two", "three"):
        for item in (row.get(tier) or []):
            if not isinstance(item, Mapping):
                continue
            name = str(item.get("name") or "")
            if not name or name in seen:
                continue
            seen.add(name)
            try:
                rarity = int(item.get("稀有度") or 0)
            except (TypeError, ValueError):
                rarity = 0
            pool.append({
                "name": name,
                "class": item.get("class") or "道具",
                "稀有度": rarity or RARITY_BY_TIER[tier],
            })
    return pool


def rewards_of(row: Mapping, floor: int) -> tuple[int, int]:
    """撤离结算的额外修为/寿元：按「探明层数/10」折算（最多全额）。"""
    ratio = min(1.0, max(0.0, int(floor) / 10))
    exp = int(float(row.get("experience") or 0) * ratio)
    shou = int(float(row.get("shouyuan") or 0) * ratio)
    return exp, shou


def brief(row: Mapping) -> str:
    return (f"{row.get('name')}（{row.get('Grade') or '副本'}）｜"
            f"门票 {_format_game_number(fee_of(row.get('Price', 0)))} 灵石｜门槛第 {gate_of(row.get('Price', 0)) + 1} 境")
