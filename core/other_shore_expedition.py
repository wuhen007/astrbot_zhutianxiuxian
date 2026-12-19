"""彼岸区域远征（原版 model/otherShoreExpedition.js 主链移植，每玩家会话制）。

原版要点：
- 三条战役链（前置串联）：玄阙神炉(1,-1) → 先秦归航(4,-4) → 母锚归一(0,-4)，
  每条 5 阶段（观测/清剿/修复/读取/镇压 boss），boss 独立血量；
  首通掉落钥匙物（纪元之力/先秦归航碑拓/裂界母锚坐标核）。
- 前线营地 L0-L3（建设 0/10/30/60，仓储 0/20/60/200，韧性 0/6/12/20）；
  行囊随身+营地封存两栏；强制撤离损失 30%；遗失行囊 30 分钟回收。
- 踏足大星后才能开始远征；前置战役个人首通解锁下一条。

移植口径（差异已标注）：
- 原版为全服共享战役（Redis 会话 + web 网关）；本移植以 SQLite 共享 world 为战役权威、ext["tw_expedition"] 保存玩家行囊。
- 禁宝司围城结果投影到每位玩家的营地档案，并以事件/路线收据防重；攻势先扣防御储备，
  溢出才形成压力，压力达到营地韧性后禁用。
- 战败进入濒危；同星救援不恢复气血。强撤只折损未封存普通物资，钥匙/唯一物品进入
  30 分钟回收缓存，并只能通过追回专用远征找回。
- 阶段战斗走真实 run_1v1（handler 回调）；观测/读取/修复类阶段直接成功。
- 战果领取：材料入 other_shore_forge 材料袋，纪元之力解锁时走 fashan.add_era。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import copy
import math
import time
from collections.abc import Mapping
from typing import Any

EXT_KEY = "tw_expedition"
FORCED_LOSS_RATE = 0.30
CAMP_CONTRIBUTION_CAP = 10
LOST_CACHE_TTL_SECONDS = 30 * 60
BATTLE_COOLDOWN_SECONDS = 2 * 60
BATTLE_LEASE_SECONDS = 60 * 60
RUN_STATUSES = {"active", "waiting_boss", "evac_ready", "stabilized", "downed", "evacuated"}


def normalize_loot(rows: Any) -> list[dict[str, Any]]:
    """Normalize original campaign items into the player's local bag schema."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, Mapping):
            continue
        name = str(row.get("name") or row.get("名称") or "").strip()
        qty = max(0, int(row.get("qty", row.get("quantity", row.get("数量", 1))) or 0))
        if not name or qty <= 0:
            continue
        mid = str(row.get("mid") or row.get("id") or name)
        kind = str(row.get("kind") or ("key" if mid.startswith("key:") else "common"))
        if kind not in {"common", "key", "unique"}:
            raise ValueError(f"未知战利品类型：{kind}")
        key = (mid, kind)
        if key not in merged:
            merged[key] = {"name": name, "mid": mid, "kind": kind, "qty": qty}
        else:
            merged[key]["qty"] += qty
    return list(merged.values())


def merge_loot(target: list[dict[str, Any]], rows: Any) -> None:
    target[:] = normalize_loot([*target, *(rows or [])])


def record_operation(world: dict[str, Any], operation_id: str, uid: str,
                     action: str, message: str, now: float, **extra: Any) -> dict[str, Any]:
    state = ensure_shared_state(world)
    receipt = {"action": str(action), "player_id": str(uid), "message": str(message),
               "at": float(now), **extra}
    state.setdefault("receipts", {})[str(operation_id)] = receipt
    return receipt


def _record(world: dict[str, Any], operation_id: str, uid: str,
            action: str, message: str, now: float, **extra: Any) -> dict[str, Any]:
    return record_operation(world, operation_id, uid, action, message, now, **extra)


def operation_receipt(world: Mapping[str, Any], operation_id: str, uid: str) -> dict[str, Any] | None:
    receipt = (((world.get("expedition") or {}).get("receipts") or {}).get(str(operation_id)))
    if not isinstance(receipt, Mapping):
        return None
    if str(receipt.get("player_id") or "") != str(uid):
        raise ValueError("operationId 已用于其他彼岸远征行动")
    return dict(receipt)

CAMPAIGNS: tuple[dict[str, Any], ...] = (
    {"star": "1,-1", "id": "xuanque-divine-furnace", "name": "玄阙神炉", "order": 0,
     "prerequisite": None,
     "first_clear": {"id": "key:era-power", "name": "纪元之力", "era": 3},
     "boss": {"id": "xuanque-calamity-core", "name": "玄阙灾核", "hp": 600_000_000_000_000},
     "stages": (
         {"id": "observe-scar", "name": "观测灾痕", "kind": "explore",
          "loot": [{"id": "common:other-shore-star-sand", "name": "彼岸星砂",
                    "kind": "common", "qty": 3}]},
         {"id": "clear-variants", "name": "清剿同源变异体", "kind": "battle",
          "loot": [{"id": "common:reincarnation-soul-crystal", "name": "轮回魂晶",
                    "kind": "common", "qty": 1}]},
         {"id": "repair-star-eye", "name": "修复古星阵眼", "kind": "operation",
          "loot": [{"id": "common:other-shore-star-sand", "name": "彼岸星砂",
                    "kind": "common", "qty": 5}]},
         {"id": "read-qin-inscription", "name": "读取先秦炉铭", "kind": "lore",
          "loot": [{"id": "key:primordial-spirit-forging-page", "name": "太初锻神录残页",
                    "kind": "key", "qty": 1}]},
         {"id": "suppress-calamity-core", "name": "镇压神炉灾核", "kind": "boss"},
     )},
    {"star": "4,-4", "id": "qin-homeward-voyage", "name": "先秦归航", "order": 1,
     "prerequisite": "1,-1",
     "first_clear": {"id": "key:qin-homeward-stele-rubbing", "name": "先秦归航碑拓", "era": 5},
     "boss": {"id": "rift-voyage-devourer", "name": "裂隙噬航者", "hp": 900_000_000_000_000},
     "stages": (
         {"id": "trace-qin-route", "name": "追溯先秦航痕", "kind": "lore",
          "loot": [{"id": "key:qin-star-route-fragment", "name": "先秦星路残图",
                    "kind": "key", "qty": 1}]},
         {"id": "cross-spirit-rift", "name": "穿行灵界裂隙", "kind": "explore",
          "loot": [{"id": "common:spirit-rift-crystal", "name": "灵界裂隙结晶",
                    "kind": "common", "qty": 3}]},
         {"id": "restore-ferry-stele", "name": "复原彼岸渡碑", "kind": "operation",
          "loot": [{"id": "common:dimensional-anchor-crystal", "name": "维度锚晶",
                    "kind": "common", "qty": 2}]},
         {"id": "repel-rift-demons", "name": "击退裂隙邪魔", "kind": "battle",
          "loot": [{"id": "common:rift-demon-marrow", "name": "裂魔道髓",
                    "kind": "common", "qty": 1}]},
         {"id": "defeat-voyage-devourer", "name": "斩灭噬航者", "kind": "boss"},
     )},
    {"star": "0,-4", "id": "rift-mother-anchor-unification", "name": "母锚归一", "order": 2,
     "prerequisite": "4,-4",
     "first_clear": {"id": "key:rift-mother-anchor-core", "name": "裂界母锚坐标核", "era": 8},
     "boss": {"id": "world-devouring-anchor-emperor", "name": "噬界锚皇", "hp": 1_200_000_000_000_000},
     "stages": (
         {"id": "decode-rift-genealogy", "name": "解读裂隙源谱", "kind": "lore",
          "loot": [{"id": "key:rift-genealogy-fragment", "name": "裂界源谱残卷",
                    "kind": "key", "qty": 1}]},
         {"id": "stabilize-anchor-veins", "name": "校准母锚维脉", "kind": "operation",
          "loot": [{"id": "common:dimensional-anchor-crystal", "name": "维度锚晶",
                    "kind": "common", "qty": 3}]},
         {"id": "recover-qin-dojo", "name": "复原先秦道场坐标", "kind": "explore",
          "loot": [{"id": "key:qin-dojo-beacon", "name": "先秦道场界标",
                    "kind": "key", "qty": 1}]},
         {"id": "clear-anchor-corruption", "name": "清剿母锚侵蚀体", "kind": "battle",
          "loot": [{"id": "common:mother-anchor-corruption-core", "name": "母锚侵蚀核",
                    "kind": "common", "qty": 2}]},
         {"id": "suppress-anchor-emperor", "name": "镇压噬界锚皇", "kind": "boss"},
     )},
)
CAMPAIGN_BY_STAR = {c["star"]: c for c in CAMPAIGNS}

# 原版 OtherShoreWorld.js EXPEDITION_BOSS_PROFILES：共享首领在玩家派生数值上
# 乘各星攻防速档位，并带 3 条能力标记（原版无战斗引擎消费者，仅作 boss 旗标）。
EXPEDITION_BOSS_PROFILES: dict[str, dict[str, Any]] = {
    "1,-1": {"attack": 1.35, "defense": 1.35, "speed": 1.2,
             "abilities": ("神炉灾焰", "同源映照", "纪元炉心")},
    "4,-4": {"attack": 1.55, "defense": 1.5, "speed": 1.35,
             "abilities": ("裂界断航", "灵界反照", "古航吞噬")},
    "0,-4": {"attack": 1.85, "defense": 1.75, "speed": 1.55,
             "abilities": ("母锚封维", "先秦道痕抹除", "噬界皇域")},
}
DEFAULT_BOSS_PROFILE = EXPEDITION_BOSS_PROFILES["1,-1"]


def boss_profile(star: Any) -> dict[str, Any]:
    return EXPEDITION_BOSS_PROFILES.get(str(star or "").strip(), DEFAULT_BOSS_PROFILE)

CAMP_LEVELS: tuple[dict[str, int], ...] = (
    {"level": 0, "build": 0, "storage": 0, "resilience": 0},
    {"level": 1, "build": 10, "storage": 20, "resilience": 6},
    {"level": 2, "build": 30, "storage": 60, "resilience": 12},
    {"level": 3, "build": 60, "storage": 200, "resilience": 20},
)


def state_of(doc: Any) -> dict[str, Any]:
    ext = getattr(doc, "ext", None)
    raw = ext.get(EXT_KEY) if isinstance(ext, dict) else None
    st = {
        "runs": {},          # star -> run（每星一次远征的进度档案）
        "camps": {},         # star -> {"build": n, "level": n}
        "first_clears": [],  # 已首通战役 star 列表
        "pending_rewards": [],
        "camp_action_receipts": {},
        "claimed_settlements": [],
    }
    if isinstance(raw, Mapping):
        st.update({k: v for k, v in raw.items() if k in st})
        st.setdefault("runs", {})
        st.setdefault("camps", {})
        st.setdefault("first_clears", [])
        st.setdefault("pending_rewards", [])
        st.setdefault("camp_action_receipts", {})
        st.setdefault("claimed_settlements", [])
    return st


def save(doc: Any, st: Mapping[str, Any]) -> None:
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        ext = {}
        doc.ext = ext
    ext[EXT_KEY] = dict(st)


def campaign_unlocked(st: Mapping, campaign: Mapping,
                      world: Mapping[str, Any] | None = None,
                      player_id: str = "") -> tuple[bool, str]:
    if not campaign.get("prerequisite"):
        return True, ""
    shared_clears = (((world or {}).get("expedition") or {}).get("campaigns") or {})
    if world and not shared_clears:
        shared_clears = world.get("campaigns") or {}
    participant = (shared_clears.get(campaign["prerequisite"]) or {}).get("participants") or {}
    if (int((participant.get(str(player_id)) or {}).get("clears", 0) or 0) > 0
            or (not world and campaign["prerequisite"] in (st.get("first_clears") or []))):
        return True, ""
    pre = CAMPAIGN_BY_STAR[campaign["prerequisite"]]
    return False, f"需先完成前置战役【{pre['name']}】个人首通"


def start_run(doc: Any, star: str, world: Mapping[str, Any] | None = None, *,
              operation_id: str | None = None, now: float | None = None) -> tuple[bool, str]:
    """#进入区域远征：需已观测/踏足该大星坐标 + 前置首通 + 无进行中远征。"""
    st = state_of(doc)
    at = float(time.time() if now is None else now)
    if isinstance(world, Mapping):
        session = getattr(doc, "ext", {}).get("other_shore_session")
        residents = world.get("residents")
        resident = residents.get(str(getattr(doc, "uid", ""))) if isinstance(residents, Mapping) else None
        plane_state = getattr(doc, "ext", {}).get("plane")
        session_id = str(session.get("session_id") or "") if isinstance(session, Mapping) else ""
        if (not isinstance(session, Mapping) or not session.get("active")
                or session.get("world_id") != "canglan-prime-v1"
                or not isinstance(resident, Mapping)
                or not session_id
                or str(resident.get("session_id") or "") != session_id
                or not isinstance(plane_state, Mapping)
                or plane_state.get("current") != "彼岸世界"):
            return False, "你尚未进入彼岸世界。"
    campaign = CAMPAIGN_BY_STAR.get(str(star or "").strip())
    if not campaign:
        names = "、".join(f"{c['name']}({c['star']})" for c in CAMPAIGNS)
        return False, f"没有该大星的战役。可选：{names}"
    star_id = f"{campaign['star']}"
    if isinstance(world, Mapping):
        current_star = _player_star_id(doc)
        if current_star != star_id:
            return False, f"需先抵达战役大星 {star_id}。"
        world_state = (world.get("states") or {}).get(star_id) or {}
        if world_state.get("phase") not in {"anchored", "cleared"}:
            return False, "需先完成全服探索并建立稳定星锚，才能开启区域战役。"
        if isinstance(doc.ext.get("other_shore_position"), str) and doc.ext.get("other_shore_active"):
            current_position = str(doc.ext.get("other_shore_position") or "")
            if current_position and current_position != star_id:
                return False, f"需先抵达彼岸大星 {star_id}。"
    else:
        from . import other_shore_true_world as tw_mod
        tw_st = tw_mod.state_of(doc)
        sector = (tw_st.get("sectors") or {}).get(star_id)
        if not tw_st.get("active") or not isinstance(sector, Mapping):
            return False, f"踏足该大星后才能开始远征（先 #观测真世界 {campaign['star']}）。"
    if not isinstance(world, Mapping) and not sector.get("explored"):
        return False, f"踏足该大星后才能开始远征（先 #观测真世界 {campaign['star']}）。"
    uid = str(getattr(doc, "uid", "") or "")
    operation = str(operation_id or f"start:{uid}:{campaign['star']}:{int(at * 1000)}")
    if isinstance(world, dict):
        replay = operation_receipt(world, operation, uid)
        if replay:
            return True, str(replay.get("message") or "远征已开启。")
    recovery = any(cache.get("owner_id") == uid and cache.get("star_id") == campaign["star"]
                   and cache.get("status") == "available"
                   and at < float(cache.get("expires_at", 0) or 0)
                   for cache in (ensure_shared_state(world).get("lost_caches", {}).values()
                                 if isinstance(world, dict) else ()))
    ok, why = campaign_unlocked(st, campaign, world, uid)
    if not recovery and not ok:
        return False, why
    shared = ((world or {}).get("expedition") or {}).get("runs") or {}
    if any(isinstance(run, Mapping) and run.get("status") in {
            "active", "waiting_boss", "evac_ready", "downed", "stabilized"} for run in
            ([shared.get(uid)] if shared.get(uid) else st["runs"].values())):
        return False, "当前修士已有进行中的彼岸远征。"
    if st.get("pending_rewards"):
        return False, "尚有上一轮远征战果待领取，请先发送 #领取彼岸远征战果。"
    if isinstance(world, dict) and any(
            row.get("state") == "pending" and str(row.get("player_id")) == uid
            for row in ensure_shared_state(world)["settlements"].values()):
        return False, "尚有上一轮远征战果待领取，请先发送 #领取彼岸远征战果。"
    campaign_states = (((world or {}).get("expedition") or {}).get("campaigns") or {})
    if isinstance(world, Mapping) and not campaign_states:
        campaign_states = world.get("campaigns") or {}
    participant = (campaign_states.get(campaign["star"], {})
                   .get("participants", {}).get(uid, {}))
    if isinstance(world, dict) and any(
            cache.get("owner_id") == uid and cache.get("star_id") == campaign["star"]
            and cache.get("status") == "available"
            and at < float(cache.get("expires_at", 0) or 0)
            for cache in ensure_shared_state(world)["lost_caches"].values()) and not recovery:
        return False, "本人遗失行囊仍在回收期内，请前往原星点开启追回专用远征。"
    if ((int(participant.get("clears", 0) or 0) > 0
         or campaign["star"] in (st.get("first_clears") or [])) and not recovery):
        return False, f"当前修士已经完成{campaign['name']}首通。"
    run_id = f"canglan-expedition:{uid}:{campaign['star']}:{int(at * 1000)}"
    started_run = {
        "status": "active", "stage_index": len(campaign["stages"]) if recovery else 0,
        "mode": "recovery" if recovery else "campaign",
        "carried": [], "stored": [],
        "camp_build": int((shared_camp_state(world, campaign["star"])
                            if isinstance(world, dict)
                            else (st["camps"].get(campaign["star"]) or {})).get("build", 0) or 0),
        "started_at": at,
        "run_id": run_id,
    }
    st["runs"][campaign["star"]] = started_run
    if isinstance(world, dict):
        campaign_state = _campaign_state(world, campaign["star"])
        row = campaign_state.setdefault("participants", {}).setdefault(uid, {
            "name": str(doc.name or uid), "starts": 0, "clears": 0, "highest_stage": 0})
        row["name"] = str(doc.name or uid)
        row["starts"] = int(row.get("starts", 0) or 0) + 1
        _save_shared_run(world, doc, campaign["star"], started_run, float(started_run["started_at"]))
    stage = campaign["stages"][0]
    save(doc, st)
    message = (f"【彼岸区域战役·{campaign['name']}】远征开始（阶段 1/{len(campaign['stages'])}："
               f"{stage['name']}）。#推进彼岸战役 执行当前阶段；#彼岸行囊 查看携带。")
    if recovery:
        message = "【遗失行囊追回】追回专用远征已开启，抵达遗失行囊所在星点后发送 #追回彼岸行囊。"
    if isinstance(world, dict):
        _record(world, operation, uid, "start", message, started_run["started_at"],
                run_id=run_id)
    return True, message


def _player_star_id(doc: Any) -> str:
    ext = getattr(doc, "ext", {}) or {}
    from . import other_shore_true_world as tw_mod
    tw_st = tw_mod.state_of(doc)
    return f"{int(tw_st.get('q', 0) or 0)},{int(tw_st.get('r', 0) or 0)}"


def _run_of(st: dict) -> tuple[str, dict] | None:
    for star, run in (st.get("runs") or {}).items():
        if isinstance(run, Mapping) and run.get("status") in ("active", "waiting_boss"):
            return star, dict(run)
    return None


def _run_for_evacuation(st: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    return next(((str(star), dict(run)) for star, run in (st.get("runs") or {}).items()
                 if isinstance(run, Mapping)
                 and run.get("status") in RUN_STATUSES), None)


def _run_for_projection(st: Mapping[str, Any]) -> tuple[str, dict[str, Any]] | None:
    return next(((str(star), dict(run)) for star, run in (st.get("runs") or {}).items()
                 if isinstance(run, Mapping)
                 and run.get("status") in RUN_STATUSES),
                None)


def camp_level_of(build: int) -> int:
    level = 0
    for row in CAMP_LEVELS:
        if build >= row["build"]:
            level = row["level"]
    return level


def camp_of(st: dict, star: str) -> dict[str, Any]:
    camps = st.setdefault("camps", {})
    row = camps.setdefault(star, {"build": 0})
    row.setdefault("build", 0)
    row.setdefault("defense_reserve", 0)
    row.setdefault("siege_stress", 0)
    row.setdefault("siege_receipts", [])
    row.setdefault("siege_operations", {})
    row.setdefault("status", "unbuilt")
    return row


def ensure_shared_state(world: dict[str, Any]) -> dict[str, Any]:
    """Return the expedition aggregate stored in the shared Other Shore world."""
    state = world.setdefault("expedition", {})
    state["version"] = 5
    state.setdefault("camps", {})
    state.setdefault("runs", {})
    state.setdefault("campaigns", {})
    state.setdefault("receipts", {})
    state.setdefault("camp_action_receipts", {})
    state.setdefault("downed", {})
    state.setdefault("lost_caches", {})
    state.setdefault("settlements", {})
    state.setdefault("claims", {})
    state.setdefault("legacy_bags_pending", {})
    legacy_campaigns = world.pop("campaigns", {})
    for campaign in CAMPAIGNS:
        star = campaign["star"]
        campaign_state = state.setdefault("campaigns", {}).setdefault(star, {
            "campaign_id": campaign["id"], "star_id": star, "status": "active",
            "stage_clears": [0] * len(campaign["stages"]), "clear_count": 0,
            "participants": {}, "completions": {},
            "boss": {"hp": campaign["boss"]["hp"], "hp_max": campaign["boss"]["hp"],
                     "defeated": False, "contributions": {}},
        })
        campaign_state.setdefault("participants", {})
        campaign_state.setdefault("boss", {
            "hp": campaign["boss"]["hp"], "hp_max": campaign["boss"]["hp"],
            "defeated": False, "contributions": {}})
        campaign_state.setdefault("stage_clears", [0] * len(campaign["stages"]))
        campaign_state.setdefault("completions", {})
        campaign_state.setdefault("clear_count", 0)
        old_boss = (legacy_campaigns.get(star) or {}).get("boss")
        if isinstance(old_boss, Mapping):
            boss = campaign_state["boss"]
            if old_boss.get("defeated") or int(old_boss.get("hp", campaign["boss"]["hp"]) or 0) < int(boss["hp"]):
                boss.update({k: v for k, v in old_boss.items()
                             if k in {"hp", "hp_max", "defeated", "defeated_at", "contributions"}})
            if boss.get("defeated"):
                campaign_state["status"] = "completed"
    legacy_runs = world.pop("runs", {})
    legacy_bags = state.setdefault("legacy_bags_pending", {})
    for uid in set(legacy_runs) | set(state.get("runs") or {}):
        old = legacy_runs.get(uid)
        current = (state.get("runs") or {}).get(uid)
        candidates = [row for row in (old, current) if isinstance(row, Mapping)]
        if not candidates:
            state.setdefault("runs", {}).pop(str(uid), None)
            continue
        newest = max(candidates, key=lambda row: max(
            float(row.get("updated_at", 0) or 0), float(row.get("updatedAt", 0) or 0),
            float(row.get("started_at", 0) or 0), float(row.get("startedAt", 0) or 0)))
        state["runs"][str(uid)] = newest if isinstance(newest, dict) else dict(newest)
    for uid, run in list(state["runs"].items()):
        if not isinstance(run, Mapping):
            state["runs"].pop(str(uid), None)
            continue
        migrated = run if isinstance(run, dict) else dict(run)
        migrated.setdefault("player_id", str(uid))
        star = str(migrated.get("star_id") or migrated.get("starId")
                   or migrated.get("star") or "")
        if not star:
            star = next((key for key, campaign in CAMPAIGN_BY_STAR.items()
                         if campaign["id"] == (migrated.get("campaign_id") or migrated.get("campaignId"))), "")
        if star in CAMPAIGN_BY_STAR:
            migrated["star_id"] = star
            migrated["campaign_id"] = CAMPAIGN_BY_STAR[star]["id"]
            migrated["run_id"] = str(migrated.get("run_id") or migrated.get("runId")
                                      or f"legacy:{uid}:{star}:{int(float(migrated.get('started_at', migrated.get('startedAt', 0)) or 0))}")
            migrated["stage_index"] = int(migrated.get("stage_index", migrated.get("stageIndex", 0)) or 0)
            migrated["started_at"] = float(migrated.get("started_at", migrated.get("startedAt", 0)) or 0)
            legacy_bag = migrated.pop("bag", None)
            if isinstance(legacy_bag, Mapping):
                legacy_bags.setdefault(str(uid), dict(legacy_bag))
            legacy_carried = migrated.pop("carried", None)
            legacy_stored = migrated.pop("stored", None)
            if legacy_carried or legacy_stored:
                bag = legacy_bags.setdefault(str(uid), {})
                bag.setdefault("carried", legacy_carried or [])
                bag.setdefault("stored", legacy_stored or [])
            migrated.pop("runId", None)
            migrated.pop("campaignId", None)
            migrated.pop("starId", None)
            migrated.pop("stageIndex", None)
            migrated.pop("startedAt", None)
            migrated["status"] = str(migrated.get("status") or "active").replace(
                "ready_to_evac", "evac_ready")
            if migrated.get("status") == "ready_to_evac":
                migrated["status"] = "evac_ready"
            state["runs"][str(uid)] = migrated
            if isinstance(migrated.get("downed"), Mapping):
                downed = dict(migrated["downed"])
                downed["resume_status"] = str(downed.get("resume_status")
                                              or downed.pop("resumeStatus", "active")).replace(
                                                  "ready_to_evac", "evac_ready")
                migrated["downed"] = downed
            if migrated.get("status") == "downed" and migrated.get("downed"):
                state["downed"].setdefault(star, {})[str(uid)] = {
                    "run_id": migrated["run_id"], "player_id": str(uid),
                    "player_name": str(migrated.get("player_name") or uid),
                    "star_id": star, "downed_at": float(migrated["downed"].get("at", 0) or 0),
                    "reason": str(migrated["downed"].get("reason") or "战斗失利")}
    return state


def shared_run_of(world: Mapping[str, Any], player_id: str) -> dict[str, Any] | None:
    value = (((world.get("expedition") or {}).get("runs") or {}).get(str(player_id))
             or (world.get("runs") or {}).get(str(player_id)))
    return dict(value) if isinstance(value, Mapping) else None


def _legacy_pending_settlement(row: Mapping[str, Any], uid: str,
                              run: Mapping[str, Any], now: float,
                              settlement_id: str,
                              fallback_items: Any = ()) -> dict[str, Any]:
    items = normalize_loot(row.get("items") or fallback_items)
    materials = {str(mid): max(0, int(amount or 0))
                 for mid, amount in (row.get("materials") or {}).items()}
    for mid, amount in (row.get("items_materials") or {}).items():
        materials[str(mid)] = max(materials.get(str(mid), 0), max(0, int(amount or 0)))
    inventory = {str(name): max(0, int(amount or 0))
                 for name, amount in (row.get("inventory") or {}).items()}
    key_counts: dict[str, int] = {}
    for name in row.get("keys") or ():
        if name:
            key_counts[str(name)] = key_counts.get(str(name), 0) + 1
    projected_keys: dict[str, int] = {}
    projected_materials: dict[str, int] = {}
    projected_key_ids: set[str] = set()
    for name in row.get("item_keys") or ():
        if name:
            projected_keys[str(name)] = projected_keys.get(str(name), 0) + 1
    for item in items:
        if item["kind"] in {"key", "unique"} or item["mid"].startswith("key:"):
            projected_keys[item["name"]] = projected_keys.get(item["name"], 0) + item["qty"]
            projected_key_ids.add(item["mid"])
        else:
            projected_materials[item["mid"]] = projected_materials.get(item["mid"], 0) + item["qty"]
    for mid, amount in projected_materials.items():
        materials[mid] = max(materials.get(mid, 0), amount)
    for name, amount in projected_keys.items():
        key_counts[name] = max(key_counts.get(name, 0), amount)
    first = row.get("first_clear_item")
    if isinstance(first, Mapping) and first.get("name"):
        name = str(first["name"])
        amount = max(0, int(first.get("qty", first.get("quantity", 1)) or 0))
        first_mid = str(first.get("mid") or first.get("id") or "")
        if first_mid not in projected_key_ids:
            key_counts[name] = max(key_counts.get(name, 0), amount)
    return {
        "settlement_id": settlement_id,
        "run_id": str(row.get("run_id") or run.get("run_id") or ""),
        "player_id": uid,
        "star_id": str(row.get("star") or run.get("star_id") or ""),
        "state": "pending",
        "items": [],
        "inventory": inventory,
        "materials": materials,
        "keys": [name for name, amount in key_counts.items() for _ in range(amount)],
        "era": max(0, int(row.get("era", 0) or 0)),
        "first_clear_item": None,
        "mode": str(row.get("mode") or "normal"),
        "created_at": float(row.get("at", run.get("evacuated_at", now)) or now),
        "legacy": True,
    }


def _backfill_legacy_completion_key(world: dict[str, Any], settlement: dict[str, Any],
                                   completion: Mapping[str, Any], star: str) -> None:
    campaign = CAMPAIGN_BY_STAR.get(str(star))
    if not campaign:
        return
    first = completion.get("first_clear_item")
    item = (dict(first) if isinstance(first, Mapping)
            else {**campaign["first_clear"], "kind": "key", "qty": 1})
    name, mid = str(item.get("name") or ""), str(item.get("mid") or item.get("id") or "")
    if not name:
        return
    lost_cache = (ensure_shared_state(world).get("lost_caches") or {}).get(
        str(settlement.get("lost_cache_id") or "")) or {}
    if any(str(row.get("mid") or "") == mid for row in lost_cache.get("items") or []):
        return
    present: dict[str, int] = {}
    item_ids: set[str] = set()
    for loot in normalize_loot(settlement.get("items") or []):
        item_ids.add(loot["mid"])
        if loot["kind"] in {"key", "unique"} or loot["mid"].startswith("key:"):
            present[loot["name"]] = present.get(loot["name"], 0) + loot["qty"]
    for key_name in settlement.get("keys") or []:
        present[str(key_name)] = present.get(str(key_name), 0) + 1
    inventory = settlement.setdefault("inventory", {})
    for key_name, amount in inventory.items():
        present[str(key_name)] = present.get(str(key_name), 0) + max(0, int(amount or 0))
    projected: dict[str, int] = {}
    for key_name in completion.get("keys") or []:
        if key_name:
            projected[str(key_name)] = projected.get(str(key_name), 0) + 1
    if mid not in item_ids:
        projected[name] = max(projected.get(name, 0), max(1, int(item.get("qty", 1) or 0)))
    for key_name, amount in projected.items():
        missing = max(0, amount - present.get(key_name, 0))
        if missing:
            settlement.setdefault("keys", []).extend([key_name] * missing)


def recover_shared_state(world: dict[str, Any], player_rows: list[dict[str, Any]],
                         now: float) -> list[dict[str, Any]]:
    """Restore source Downed, settlement, and lost-cache state during start-up."""
    from .player import PlayerDoc
    state = ensure_shared_state(world)
    rows = {str(row.get("uid") or ""): row for row in player_rows
            if isinstance(row, Mapping) and row.get("uid")}
    changed = []
    for uid, raw in rows.items():
        try:
            doc = PlayerDoc(**raw)
        except (TypeError, ValueError):
            continue
        before = doc.model_dump()
        personal = state_of(doc)
        run = state["runs"].get(uid) or {}
        pending = personal.setdefault("pending_rewards", [])
        sid = str(run.get("settlement_id") or "")
        if run.get("status") == "evacuated" and sid and not any(
                str(row.get("settlement_id") or "") == sid for row in pending):
            pending.append({"settlement_id": sid})
        for index, row in enumerate(pending):
            if not isinstance(row, dict):
                continue
            settlement_id = str(row.get("settlement_id") or
                                f"legacy-expedition:{uid}:{index}:{row.get('at', 0)}")
            row["settlement_id"] = settlement_id
            if settlement_id in personal.get("claimed_settlements", []):
                continue
            existing = state["settlements"].get(settlement_id)
            if existing and not existing.get("legacy"):
                continue
            star = str(row.get("star") or run.get("star_id") or "")
            local = (personal.get("runs") or {}).get(star) or {}
            legacy_bag = state["legacy_bags_pending"].get(uid) or {}
            # Old reward bundles already flattened their bag into materials/keys.
            # Only a receipt-only bundle needs its private evacuated bag restored.
            flattened = any(row.get(key) for key in ("materials", "keys", "items",
                                                      "items_materials", "item_keys", "inventory"))
            bag = [] if flattened else [*(local.get("stored") or legacy_bag.get("stored") or []),
                                          *(local.get("carried") or legacy_bag.get("carried") or [])]
            source = {**(existing or {}), **row}
            migrated = _legacy_pending_settlement(
                source, uid, {**run, "star_id": star,
                           "run_id": row.get("run_id") or run.get("run_id") or local.get("run_id")},
                now, settlement_id, bag)
            if existing:
                migrated["inventory"] = dict(migrated["inventory"]) | dict(
                    existing.get("inventory") or {})
                migrated["materials"] = dict(migrated["materials"]) | dict(
                    existing.get("materials") or {})
                migrated["keys"] = list(dict.fromkeys([
                    *migrated["keys"], *existing.get("keys", [])]))
                migrated["era"] = max(
                    migrated["era"], int(existing.get("era", 0) or 0))
            state["settlements"][settlement_id] = migrated
            if not flattened and isinstance(local, dict):
                local["carried"], local["stored"] = [], []
            if legacy_bag and not flattened:
                state["legacy_bags_pending"].pop(uid, None)
        save(doc, personal)
        sync_player_shared_run(world, doc, now)
        if doc.model_dump() != before:
            changed.append(doc.model_dump())
    return changed


def _projection_key(uid: str, run_id: str, status: str, stage: int,
                    pending_settlement: bool) -> str:
    return f"run-sync:{uid}:{run_id}:{status}:{stage}:{int(pending_settlement)}"


def sync_shared_run(world: dict[str, Any], doc: Any, now: float,
                    operation_id: str | None = None, *, remove: bool = False
                    ) -> dict[str, Any] | None:
    """Import a legacy PlayerDoc run once; thereafter the world owns its lifecycle."""
    state = ensure_shared_state(world)
    uid = str(getattr(doc, "uid", "") or "")
    if not uid:
        raise ValueError("共享远征状态缺少玩家编号")
    personal = state_of(doc)
    existing = shared_run_of(world, uid)
    projection_run = _run_of(personal) or _run_for_projection(personal)
    star, run = projection_run if projection_run else ("", None)
    previous_projection = shared_run_of(world, uid)
    run_id = str((run or {}).get("run_id") or
                 (f"legacy:{uid}:{star}:{int(float((run or {}).get('started_at', 0) or 0))}"
                  if run else (previous_projection or {}).get("run_id") or ""))
    status = str((run or {}).get("status") or "removed")
    if existing and not run and personal.get("pending_rewards"):
        status = "evacuated"
    stage_index = max(0, int((run or {}).get("stage_index", 0) or 0))
    pending_settlement = bool(personal.get("pending_rewards"))
    op = str(operation_id or _projection_key(
        uid, run_id, status, stage_index, pending_settlement)).strip()
    if remove:
        op += ":remove"
    if not op:
        raise ValueError("共享远征同步操作缺少编号")
    receipts = state.setdefault("receipts", {})
    if op in receipts:
        if str(receipts[op].get("player_id") or "") != uid:
            raise ValueError("共享远征操作编号已被其他玩家使用")
        return shared_run_of(world, uid)
    if remove:
        state.setdefault("runs", {}).pop(uid, None)
        projection = None
    elif existing:
        # Legacy status fields in PlayerDoc are a cache; they must not roll back
        # a newer stage or settlement in the shared aggregate. Only a strictly
        # forward status transition may be imported.
        projection = existing
        forward = {"active": 0, "waiting_boss": 1, "evac_ready": 2, "evacuated": 3}
        if (status in forward and existing.get("status") in forward
                and forward[status] > forward[str(existing["status"])]):
            projection = dict(existing)
            projection["status"] = status
            projection["pending_settlement"] = bool(
                existing.get("pending_settlement")) or pending_settlement
            projection["updated_at"] = float(now)
            state["runs"][uid] = projection
    elif run is None or (status == "evacuated" and not pending_settlement):
        state.setdefault("runs", {}).pop(uid, None)
        projection = None
    else:
        campaign = CAMPAIGN_BY_STAR.get(star)
        projection = {**{k: v for k, v in run.items() if k not in {"carried", "stored", "bag"}},
                      "player_id": uid, "player_name": str(doc.name or uid),
                      "star_id": star, "campaign_id": str((campaign or {}).get("id") or ""),
                      "run_id": run_id, "status": status, "stage_index": stage_index,
                      "started_at": float(run.get("started_at", now) or now),
                      "updated_at": float(now),
                      "pending_settlement": pending_settlement}
        state.setdefault("runs", {})[uid] = projection
        if campaign:
            campaign_state = state.setdefault("campaigns", {}).setdefault(star, {})
            participant = campaign_state.setdefault("participants", {}).setdefault(uid, {
                "name": projection["player_name"], "starts": 1, "clears": 0,
                "highest_stage": 0})
            participant["name"] = projection["player_name"]
            participant["highest_stage"] = max(int(participant.get("highest_stage", 0) or 0),
                                                stage_index)
            if star in (personal.get("first_clears") or []):
                participant["clears"] = max(1, int(participant.get("clears", 0) or 0))
    receipts[op] = {"action": "run_sync", "player_id": uid, "run_id": run_id or None,
                    "star_id": star or None, "status": status,
                    "stage_index": stage_index if run else None, "at": float(now)}
    if len(receipts) > 2000:
        for stale in list(receipts)[:-2000]:
            receipts.pop(stale, None)
    return dict(projection) if projection else None


def sync_run_projection_for_all(world: dict[str, Any], player_rows: list[dict[str, Any]],
                                now: float) -> list[dict[str, Any]]:
    """Import legacy runs, recover offline boss completions, and restore player entitlements."""
    migrate_legacy_runs(world, player_rows, now)
    from .player import PlayerDoc
    state = ensure_shared_state(world)
    for campaign in CAMPAIGNS:
        campaign_state = state["campaigns"][campaign["star"]]
        if not campaign_state.get("boss", {}).get("defeated"):
            continue
        for uid, current in list(state["runs"].items()):
            downed_at_boss = current.get("status") == "downed" and (current.get("downed") or {}).get("resume_status") == "waiting_boss"
            if (str(current.get("campaign_id") or "") != campaign["id"]
                    or (current.get("status") != "waiting_boss" and not downed_at_boss)):
                continue
            completed_run = dict(current)
            legacy_bag = state["legacy_bags_pending"].get(str(uid)) or {}
            completed_run["carried"] = list(legacy_bag.get("carried") or [])
            completed_run["stored"] = list(legacy_bag.get("stored") or [])
            _complete_shared_run(world, None, campaign["star"], completed_run, now)
    changed = []
    rows_by_uid = {str(row.get("uid") or ""): row for row in player_rows
                   if isinstance(row, Mapping) and row.get("uid")}
    for raw in player_rows:
        try:
            doc = PlayerDoc(**raw)
        except (TypeError, ValueError):
            continue
        if sync_player_shared_run(world, doc, now):
            changed.append(doc.model_dump())
    for campaign in CAMPAIGNS:
        state = ensure_shared_state(world)
        campaign_state = state["campaigns"][campaign["star"]]
        if not campaign_state.get("boss", {}).get("defeated"):
            continue
        for uid, current in list(state["runs"].items()):
            downed_boss = (current.get("status") == "downed"
                           and (current.get("downed") or {}).get("resume_status") == "waiting_boss")
            if (str(current.get("campaign_id") or "") != campaign["id"]
                    or (current.get("status") != "waiting_boss" and not downed_boss)):
                continue
            raw = rows_by_uid.get(str(uid))
            shared = dict(current)
            if raw:
                try:
                    doc = PlayerDoc(**raw)
                except (TypeError, ValueError):
                    continue
                local = (state_of(doc).get("runs") or {}).get(campaign["star"]) or {}
                shared["carried"] = list(local.get("carried") or [])
                shared["stored"] = list(local.get("stored") or [])
                _complete_shared_run(world, doc, campaign["star"], shared, now)
                sync_player_shared_run(world, doc, now)
                changed.append(doc.model_dump())
            else:
                legacy_bag = state["legacy_bags_pending"].get(str(uid)) or {}
                shared["carried"] = list(legacy_bag.get("carried") or [])
                shared["stored"] = list(legacy_bag.get("stored") or [])
                _complete_shared_run(world, None, campaign["star"], shared, now)
    latest = {str(row.get("uid")): row for row in player_rows if isinstance(row, Mapping)}
    latest.update({str(row["uid"]): row for row in changed})
    changed.extend(recover_shared_state(world, list(latest.values()), now))
    return list({str(row["uid"]): row for row in changed}.values())


def shared_run_view(world: Mapping[str, Any], doc: Any) -> tuple[str, dict[str, Any]] | None:
    """Join canonical shared lifecycle state with the player's private loot bag."""
    uid = str(getattr(doc, "uid", "") or "")
    shared = shared_run_of(world, uid)
    if not shared:
        return _run_for_projection(state_of(doc))
    if isinstance(world, dict):
        sync_player_shared_run(world, doc, float(shared.get("updated_at", 0) or 0))
    personal = state_of(doc)
    local = (personal.get("runs") or {}).get(str(shared.get("star_id")))
    run = dict(shared)
    if isinstance(local, Mapping) and (
            str(local.get("run_id") or "") == str(shared.get("run_id") or "")
            or not local.get("run_id")):
        run["carried"] = list(local.get("carried") or [])
        run["stored"] = list(local.get("stored") or [])
        if local.get("pending_reward"):
            run["pending_reward"] = local["pending_reward"]
        if "hp_after" in local:
            run["hp_after"] = local["hp_after"]
    else:
        run["carried"], run["stored"] = [], []
    return str(shared.get("star_id") or ""), run


def _mirror_run_local(doc: Any, star: str, run: Mapping[str, Any]) -> None:
    """Mirror canonical lifecycle fields without replacing the owner's private bag."""
    personal = state_of(doc)
    local = dict((personal.get("runs") or {}).get(str(star)) or {})
    if local.get("run_id") and str(local.get("run_id")) != str(run.get("run_id")):
        return
    for key in ("run_id", "status", "stage_index", "mode", "started_at", "updated_at",
                "pending_settlement", "pending_reward", "first_clear_item",
                "first_clear_awarded", "campaign_key_entitlement_run_id",
                "settlement_id", "evacuated_at",
                "shared_boss_completed", "downed", "rescue", "ended_at",
                "history", "battle_cooldowns", "hp_after"):
        if key in run:
            local[key] = copy.deepcopy(run[key])
    local.setdefault("carried", [])
    local.setdefault("stored", [])
    personal.setdefault("runs", {})[str(star)] = local
    save(doc, personal)


def _save_shared_run(world: dict[str, Any], doc: Any, star: str,
                     run: Mapping[str, Any], now: float) -> None:
    """Persist lifecycle fields globally and only the bag in the personal archive."""
    state = ensure_shared_state(world)
    uid = str(doc.uid)
    shared_run = {k: v for k, v in run.items() if k not in {"carried", "stored", "bag"}}
    shared_run.update({"player_id": uid, "player_name": str(doc.name or uid),
                       "star_id": str(star),
                       "campaign_id": str(CAMPAIGN_BY_STAR.get(str(star), {}).get("id") or ""),
                       "updated_at": float(now)})
    state.setdefault("runs", {})[uid] = shared_run
    personal = state_of(doc)
    local_run = dict((personal.get("runs") or {}).get(str(star)) or {})
    local_run.update({k: copy.deepcopy(v) for k, v in shared_run.items()
                      if k in {"run_id", "status", "stage_index", "mode", "started_at", "pending_settlement",
                               "pending_reward", "first_clear_item", "first_clear_awarded",
                               "campaign_key_entitlement_run_id", "settlement_id", "evacuated_at", "shared_boss_completed",
                               "downed", "rescue", "ended_at", "history", "battle_cooldowns", "hp_after"}})
    if "carried" in run:
        local_run["carried"] = list(run.get("carried") or [])
    if "stored" in run:
        local_run["stored"] = list(run.get("stored") or [])
    local_run.setdefault("carried", [])
    local_run.setdefault("stored", [])
    personal.setdefault("runs", {})[str(star)] = local_run
    save(doc, personal)


def sync_player_shared_run(world: dict[str, Any], doc: Any, now: float) -> bool:
    """Restore the shared run's first-clear entitlement into its owner's bag once."""
    uid = str(getattr(doc, "uid", "") or "")
    shared = shared_run_of(world, uid)
    if not shared:
        return False
    star = str(shared.get("star_id") or "")
    if star not in CAMPAIGN_BY_STAR:
        return False
    before = copy.deepcopy(doc.ext.get(EXT_KEY))
    personal = state_of(doc)
    local = dict((personal.get("runs") or {}).get(star) or {})
    if shared.get("status") == "evacuated" and shared.get("settlement_id"):
        sid = str(shared["settlement_id"])
        settlement = (ensure_shared_state(world).get("settlements") or {}).get(sid)
        if settlement is None and isinstance(shared.get("pending_reward"), Mapping):
            reward = shared["pending_reward"]
            settlement = {
                "settlement_id": sid, "run_id": shared.get("run_id"),
                "player_id": uid, "star_id": star, "state": "pending",
                "items": [], "inventory": {}, "materials": dict(reward.get("materials") or {}),
                "keys": list(reward.get("keys") or []),
                "era": max(0, int(reward.get("era", 0) or 0)),
                "first_clear_item": copy.deepcopy(reward.get("first_clear_item")),
                "mode": str(shared.get("evacuation_mode") or "normal"),
                "created_at": float(shared.get("evacuated_at", now) or now),
                "legacy": True,
            }
            ensure_shared_state(world)["settlements"][sid] = settlement
        pending = personal.setdefault("pending_rewards", [])
        if settlement and settlement.get("state") == "pending" and not any(
                str(row.get("settlement_id") or "") == sid for row in pending):
            pending.append({"settlement_id": sid, "run_id": settlement.get("run_id"),
                "star": settlement.get("star_id"), "items": copy.deepcopy(settlement.get("items") or []),
                "materials": dict(settlement.get("materials") or {}),
                "keys": list(settlement.get("keys") or []), "era": int(settlement.get("era", 0) or 0),
                "first_clear_item": copy.deepcopy(settlement.get("first_clear_item")),
                "mode": settlement.get("mode", "normal"), "at": settlement.get("created_at", now)})
        if sid in personal.get("claimed_settlements", []):
            return False
    local_run_id = str(local.get("run_id") or "")
    shared_run_id = str(shared.get("run_id") or "")
    if local_run_id and local_run_id != shared_run_id:
        return False
    local["run_id"] = shared_run_id
    for key in ("status", "stage_index", "mode", "started_at", "pending_settlement",
                "pending_reward", "first_clear_item", "first_clear_awarded",
                "campaign_key_entitlement_run_id", "settlement_id", "evacuated_at", "shared_boss_completed",
                "downed", "rescue", "history", "battle_cooldowns", "hp_after"):
        if key in shared:
            local[key] = copy.deepcopy(shared[key])
    local["carried"] = list(local.get("carried") or [])
    local["stored"] = list(local.get("stored") or [])
    legacy_bag = ensure_shared_state(world).setdefault("legacy_bags_pending", {}).get(uid)
    if isinstance(legacy_bag, Mapping):
        bag = legacy_bag
        carried = bag.get("carried") or bag.get("items") or []
        stored = bag.get("stored") or []
        if not local["carried"]:
            local["carried"] = [dict(row) for row in carried if isinstance(row, Mapping)]
        if not local["stored"]:
            local["stored"] = [dict(row) for row in stored if isinstance(row, Mapping)]
        legacy_bags = ensure_shared_state(world)["legacy_bags_pending"]
        legacy_bags.pop(uid, None)
    item = shared.get("first_clear_item")
    if (shared.get("status") in {"active", "waiting_boss", "evac_ready", "downed"}
            and isinstance(item, Mapping)):
        entitlement_run = str(shared.get("run_id") or "")
        if str(local.get("campaign_key_entitlement_run_id") or "") != entitlement_run:
            bag_has_key = any(str(row.get("mid") or "") == str(item.get("mid") or "")
                              for row in local["carried"] + local["stored"])
            if not bag_has_key:
                merge_loot(local["carried"], [item])
            local["campaign_key_entitlement_run_id"] = entitlement_run
    # Only actual first clears unlock later campaigns. The source key item is
    # a per-run completion reward, regardless of whether this is the player's
    # first lifetime clear.
    participant = ((_campaign_state(world, star).get("participants") or {}).get(uid) or {})
    if int(participant.get("clears", 0) or 0) > 0 and star not in personal.setdefault("first_clears", []):
        personal["first_clears"].append(star)
    personal.setdefault("runs", {})[star] = local
    save(doc, personal)
    return before != doc.ext.get(EXT_KEY)


def _campaign_state(world: dict[str, Any], star: str) -> dict[str, Any]:
    return ensure_shared_state(world).setdefault("campaigns", {})[str(star)]


def _complete_shared_run(world: dict[str, Any], doc: Any | None, star: str,
                         run: dict[str, Any], now: float) -> bool:
    campaign = CAMPAIGN_BY_STAR[star]
    campaign_state = _campaign_state(world, star)
    run_id = str(run.get("run_id") or "")
    completions = campaign_state.setdefault("completions", {})
    uid = str(getattr(doc, "uid", "") or run.get("player_id") or "")
    name = str(getattr(doc, "name", "") or run.get("player_name") or uid)
    if not run_id:
        return False
    existing_completion = completions.get(run_id)
    if existing_completion:
        was_downed = run.get("status") == "downed"
        if doc is not None:
            item = existing_completion.get("first_clear_item")
            if isinstance(item, Mapping):
                bag_has_key = any(str(row.get("mid") or "") == str(item.get("mid") or "")
                                  for row in (run.get("carried") or []) + (run.get("stored") or []))
                if not bag_has_key:
                    merge_loot(run.setdefault("carried", []), [item])
                run["campaign_key_entitlement_run_id"] = run_id
        run.update({"status": "downed" if was_downed else "evac_ready", "stage_index": len(campaign["stages"]),
                    "shared_boss_completed": True,
                    "pending_reward": dict(existing_completion.get("pending_reward") or {}),
                    "first_clear_item": existing_completion.get("first_clear_item"),
                    "first_clear_awarded": bool(existing_completion.get("first_clear_awarded"))})
        if was_downed:
            run.setdefault("downed", {})["resume_status"] = "evac_ready"
        current = ensure_shared_state(world).setdefault("runs", {}).setdefault(uid, {})
        current.update({k: v for k, v in run.items() if k not in {"carried", "stored", "bag"}})
        if doc is not None:
            sync_player_shared_run(world, doc, now)
        return False
    if run.get("shared_boss_completed"):
        return False
    participant = campaign_state.setdefault("participants", {}).setdefault(uid, {
        "name": name, "starts": 1, "clears": 0, "highest_stage": 0})
    legacy_first_clear = bool(doc is not None
                              and star in (state_of(doc).get("first_clears") or []))
    if not participant.get("clears") and legacy_first_clear:
        participant["clears"] = 1
    first = int(participant.get("clears", 0) or 0) == 0
    reward = {"run_id": run_id, "at": float(now)}
    key_item = {"name": campaign["first_clear"]["name"],
                "mid": campaign["first_clear"]["id"], "kind": "key", "qty": 1}
    reward["first_clear_item"] = key_item
    if first:
        reward["era"] = int(campaign["first_clear"].get("era", 0) or 0)
    # completeRun adds the campaign key to every completed run bag; era is first-clear only.
    first_clear_item = key_item
    was_downed = run.get("status") == "downed"
    downed = copy.deepcopy(run.get("downed")) if was_downed else None
    if doc is not None:
        merge_loot(run.setdefault("carried", []), [key_item])
        run["campaign_key_entitlement_run_id"] = run_id
    run.update({"status": "evac_ready", "stage_index": len(campaign["stages"]),
                "cleared_at": float(now), "shared_boss_completed": True,
                "pending_settlement": False, "pending_reward": reward,
                "first_clear_item": first_clear_item,
                "first_clear_awarded": bool(first)})
    if was_downed:
        run["status"] = "downed"
        downed = downed if isinstance(downed, dict) else {}
        downed["resume_status"] = "evac_ready"
        run["downed"] = downed
    participant["clears"] = int(participant.get("clears", 0) or 0) + 1
    participant["highest_stage"] = len(campaign["stages"])
    participant["name"] = name
    completions[run_id] = {"campaign_id": campaign["id"], "player_id": uid,
                           "first_clear_awarded": bool(first),
                           "first_clear_item": first_clear_item,
                           "pending_reward": reward, "at": float(now)}
    if doc is not None:
        _save_shared_run(world, doc, star, run, now)
        sync_player_shared_run(world, doc, now)
    else:
        run.update({"player_id": uid, "player_name": name, "star_id": star,
                    "campaign_id": campaign["id"], "updated_at": float(now)})
        ensure_shared_state(world).setdefault("runs", {})[uid] = run
    return True


def migrate_legacy_runs(world: dict[str, Any], player_rows: list[dict[str, Any]],
                        now: float) -> None:
    """Import existing progress once, never overwrite a canonical shared run."""
    from .player import PlayerDoc
    for raw in player_rows:
        try:
            doc = PlayerDoc(**raw)
        except (TypeError, ValueError):
            continue
        personal = state_of(doc)
        for star in personal.get("first_clears") or []:
            if star not in CAMPAIGN_BY_STAR:
                continue
            participant = _campaign_state(world, str(star)).setdefault("participants", {}).setdefault(
                str(doc.uid), {"name": str(doc.name or doc.uid), "starts": 1,
                               "highest_stage": len(CAMPAIGN_BY_STAR[star]["stages"])})
            participant["clears"] = max(1, int(participant.get("clears", 0) or 0))
        has_run = any(isinstance(run, Mapping) and run.get("status") in {
            "active", "waiting_boss", "evac_ready", "downed", "stabilized", "evacuated"}
            for run in (personal.get("runs") or {}).values())
        if has_run or personal.get("pending_rewards"):
            if not shared_run_of(world, doc.uid):
                sync_shared_run(world, doc, now)


def can_leave_shared_world(world: Mapping[str, Any], doc: Any) -> tuple[bool, str]:
    from . import other_shore_true_world as tw_mod
    session = getattr(doc, "ext", {}).get("other_shore_session")
    resident = ((world.get("residents") or {}).get(str(doc.uid))
                if isinstance(world.get("residents"), Mapping) else None)
    plane_state = getattr(doc, "ext", {}).get("plane")
    session_id = str(session.get("session_id") or "") if isinstance(session, Mapping) else ""
    if (not isinstance(session, Mapping) or not session.get("active")
            or str(session.get("world_id") or "") != "canglan-prime-v1"
            or not isinstance(resident, Mapping)
            or not session_id
            or str(resident.get("session_id") or "") != session_id
            or not isinstance(plane_state, Mapping)
            or plane_state.get("current") != "彼岸世界"):
        return False, "你尚未进入彼岸世界。"
    run = ((world.get("expedition") or {}).get("runs") or {}).get(str(doc.uid))
    personal = state_of(doc)
    active_statuses = {"active", "waiting_boss", "evac_ready", "downed", "stabilized"}
    local_active = any(
        isinstance(row, Mapping) and row.get("status") in active_statuses
        and not (run and str(row.get("run_id") or "") == str(run.get("run_id") or ""))
        for row in (personal.get("runs") or {}).values())
    if local_active or (run and run.get("status") in active_statuses):
        return False, "区域远征仍在进行，请先在当前大星完成正常撤离或强制撤离。"
    shared_pending = any(row.get("state") == "pending"
                         and str(row.get("player_id")) == str(doc.uid)
                         for row in ((world.get("expedition") or {}).get("settlements") or {}).values())
    if (run and run.get("pending_settlement")) or state_of(doc).get("pending_rewards") or shared_pending:
        return False, "尚有彼岸远征战果待领取，请先发送 #领取彼岸远征战果。"
    if tw_mod.state_of(doc).get("active"):
        return False, "你正在真世界远征，请先发送 #返回沧澜界，再沿稳定星锚离开彼岸。"
    star = str((run or {}).get("star_id") or _player_star_id(doc))
    phase = ((world.get("states") or {}).get(star) or {}).get("phase")
    if phase not in {"anchored", "cleared"}:
        return False, "当前大星尚未锚定，裂界回路无法闭合。请沿星路返回已锚定大星后再离开。"
    return True, ""


def leave_other_shore(world: dict[str, Any], doc: Any, now: float
                      ) -> tuple[bool, str, dict[str, Any] | None]:
    """Check source leave gates, then record player departure summary and run removal."""
    allowed, message = can_leave_shared_world(world, doc)
    if not allowed:
        return False, message, None
    from . import other_shore_true_world as tw_mod
    tw = tw_mod.state_of(doc)
    star = _player_star_id(doc)
    departure = {
        "position": star,
        "left_at": float(now),
        "mind_remainder": float(tw.get("mind_remainder", 0) or 0),
        "mind_tier": str(tw.get("mind_tier") or ""),
    }
    doc.ext["other_shore_departure"] = departure
    session = doc.ext.get("other_shore_session")
    if isinstance(session, dict):
        session["active"] = False
        session["left_at"] = float(now)
    tw["active"] = False
    tw["enemy"] = None
    tw_mod.save(doc, tw)
    from . import plane as plane_mod
    plane_state = plane_mod.state_of(doc)
    # The original writes power_place=PLACE_LOCATION_MAP.太初星墟;
    # the Python plane model stores the equivalent plane name.
    plane_state["current"] = "太初星墟"
    doc.ext["plane"] = plane_state
    shared_run = shared_run_of(world, doc.uid)
    if shared_run and shared_run.get("status") not in {"evacuated", "claimed", "removed"}:
        sync_shared_run(world, doc, now,
                        operation_id=f"leave:{doc.uid}:{int(now)}:{star}", remove=True)
    return True, "裂界在身后合拢，你已携沧澜星图回到太初星墟。", departure


def shared_camp_state(world: dict[str, Any], star: str) -> dict[str, Any]:
    state = ensure_shared_state(world)
    raw = (state.get("camps") or {}).get(str(star))
    camp = dict(raw) if isinstance(raw, Mapping) else {"build": 0}
    camp.setdefault("defense_reserve", 0)
    camp.setdefault("siege_stress", 0)
    camp["level"] = camp_level_of(int(camp.get("build", 0) or 0))
    camp["status"] = camp_status(
        camp, "besieged" if camp.get("status") == "besieged" else "active")
    return camp


def migrate_legacy_camps(world: dict[str, Any], player_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge old per-player camp snapshots into the source-compatible shared world store.

    At every star, preserve that star's strongest old snapshot independently
    (highest build, then best reserve/stress) and merge each
    player's highest recorded construction contribution and idempotency receipts.
    This avoids summing independently created old camps into a free higher tier.
    """
    shared = ensure_shared_state(world)
    changed: list[dict[str, Any]] = []
    for row in player_rows:
        ext = row.get("ext") if isinstance(row, Mapping) else None
        legacy = ext.get(EXT_KEY) if isinstance(ext, Mapping) else None
        if not isinstance(legacy, dict):
            continue
        camps = legacy.get("camps")
        receipts = legacy.get("camp_action_receipts")
        if not isinstance(camps, Mapping):
            camps = {}
        if not camps and not receipts and "campaign_camp_receipts" not in legacy:
            continue
        for star, old in camps.items():
            if not isinstance(old, Mapping):
                continue
            target = camp_of(shared, str(star))
            candidate = dict(old)
            candidate["build"] = max(0, min(60, int(candidate.get("build", 0) or 0)))
            candidate["level"] = camp_level_of(candidate["build"])
            for key, default in (("defense_reserve", 0), ("siege_stress", 0),
                                 ("status", "unbuilt"), ("contributors", {}),
                                 ("siege_operations", {}), ("siege_receipts", []),
                                 ("reinforce_operations", {})):
                candidate.setdefault(key, default)
            current_build = int(target.get("build", 0) or 0)
            current_level = camp_level_of(current_build)
            current_score = (current_level, current_build,
                             int(target.get("defense_reserve", 0) or 0)
                             - int(target.get("siege_stress", 0) or 0))
            candidate_score = (candidate["level"], candidate["build"],
                               int(candidate.get("defense_reserve", 0) or 0)
                               - int(candidate.get("siege_stress", 0) or 0))
            keep_candidate = candidate_score > current_score
            keep = candidate if keep_candidate else dict(target)
            merged_contributors = dict(target.get("contributors") or {})
            for uid, amount in (candidate.get("contributors") or {}).items():
                if isinstance(amount, Mapping):
                    amount = amount.get("amount", 0)
                previous = merged_contributors.get(str(uid), 0)
                if isinstance(previous, Mapping):
                    previous = previous.get("amount", 0)
                merged_contributors[str(uid)] = max(int(previous or 0), int(amount or 0))
            keep["contributors"] = merged_contributors
            operations = dict(target.get("siege_operations") or {})
            candidate_operations = dict(candidate.get("siege_operations") or {})
            if keep_candidate:
                operations.update(candidate_operations)
            else:
                for operation, receipt in candidate_operations.items():
                    operations.setdefault(operation, receipt)
            keep["siege_operations"] = operations
            keep["siege_receipts"] = list(dict.fromkeys(
                list(target.get("siege_receipts") or [])
                + list(candidate.get("siege_receipts") or [])))[-200:]
            reinforces = dict(target.get("reinforce_operations") or {})
            candidate_reinforces = dict(candidate.get("reinforce_operations") or {})
            if keep_candidate:
                reinforces.update(candidate_reinforces)
            else:
                for operation, receipt in candidate_reinforces.items():
                    reinforces.setdefault(operation, receipt)
            keep["reinforce_operations"] = reinforces
            action_receipts = dict(shared.get("camp_action_receipts") or {})
            for op, receipt in (receipts or {}).items():
                action_receipts.setdefault(str(op), receipt)
            shared["camp_action_receipts"] = action_receipts
            keep["level"] = camp_level_of(int(keep.get("build", 0) or 0))
            keep["status"] = camp_status(keep)
            shared["camps"][str(star)] = keep
        legacy.pop("camps", None)
        legacy.pop("camp_action_receipts", None)
        legacy.pop("campaign_camp_receipts", None)
        ext[EXT_KEY] = legacy
        changed.append(row)
    shared["legacy_personal_camps_migrated"] = True
    return changed


def camp_status(camp: Mapping[str, Any], fallback: str = "active") -> str:
    level = camp_level_of(int(camp.get("build", 0) or 0))
    if level <= 0:
        return "unbuilt"
    if int(camp.get("siege_stress", 0) or 0) >= CAMP_LEVELS[level]["resilience"]:
        return "disabled"
    return fallback


def camp_state(doc: Any, star: str) -> dict[str, Any]:
    """Return the mutable per-player camp record, normalizing legacy records."""
    st = state_of(doc)
    camp = camp_of(st, str(star))
    camp["level"] = camp_level_of(int(camp.get("build", 0) or 0))
    camp["status"] = camp_status(camp, "besieged" if camp.get("status") == "besieged" else "active")
    save(doc, st)
    return camp


def camp_state_shared(world: dict[str, Any], star: str) -> dict[str, Any]:
    """Read the source-compatible shared world camp without creating personal copies."""
    return shared_camp_state(world, str(star))


def _state_target(value: Any) -> tuple[dict[str, Any], Any | None]:
    """Accept an expedition state or legacy PlayerDoc for pure-API compatibility."""
    if isinstance(value, dict) and "expedition" in value:
        return ensure_shared_state(value), None
    if isinstance(value, dict) and ("runs" in value or "camps" in value):
        return value, None
    return state_of(value), value


def _save_target(state: dict[str, Any], doc: Any | None) -> None:
    if doc is not None:
        save(doc, state)


def reinforce_camp(state_or_doc: Any, star: str, amount: int = 5,
                   operation_id: str = "", now: float | None = None) -> tuple[bool, dict[str, Any]]:
    """Repair siege stress first, then replenish defensive reserve (original order)."""
    st, doc = _state_target(state_or_doc)
    camp = camp_of(st, str(star))
    level = camp_level_of(int(camp.get("build", 0) or 0))
    if level <= 0:
        return False, {"error": "营地尚未建成"}
    operation = str(operation_id or "").strip()
    if not operation:
        return False, {"error": "营地加固缺少操作编号"}
    receipts = camp.setdefault("reinforce_operations", {})
    previous = receipts.get(operation)
    if previous:
        return True, dict(previous)
    supplied = int(amount)
    if supplied <= 0:
        raise ValueError("营地抗压贡献必须大于 0")
    profile = CAMP_LEVELS[level]
    stress = max(0, int(camp.get("siege_stress", 0) or 0))
    reserve = min(profile["resilience"], max(0, int(camp.get("defense_reserve", 0) or 0)))
    repaired = min(stress, supplied)
    reserve_added = min(profile["resilience"] - reserve, supplied - repaired)
    camp["siege_stress"] = stress - repaired
    camp["defense_reserve"] = reserve + reserve_added
    camp["status"] = camp_status(camp, "active")
    camp["last_reinforce"] = {"repaired": repaired, "reserve_added": reserve_added,
                              "at": float(time.time() if now is None else now)}
    result = {"star_id": str(star), "repaired": repaired, "reserve_added": reserve_added,
              "stress": camp["siege_stress"], "defense_reserve": camp["defense_reserve"],
              "status": camp["status"]}
    receipts[operation] = dict(result)
    if len(receipts) > 200:
        for old in list(receipts)[:-200]:
            receipts.pop(old, None)
    st["camps"][str(star)] = camp
    _save_target(st, doc)
    return True, result


def camp_action(state_or_doc: Any, star: str, player_id: str, operation_id: str,
                now: float, player_state: dict[str, Any] | None = None
                ) -> tuple[bool, str, dict[str, Any]]:
    """Original #camp_build: reinforce damage first, otherwise contribute 10."""
    st, doc = _state_target(state_or_doc)
    if player_state is None and doc is not None:
        player_state = st
    star = str(star)
    operation = str(operation_id or "").strip()
    if not operation:
        return False, "营地操作缺少操作编号。", {}
    receipts = st.setdefault("camp_action_receipts", {})
    previous = receipts.get(operation)
    if previous:
        return bool(previous["ok"]), str(previous["message"]), dict(previous["result"])
    camp = camp_of(st, star)
    player_id = str(player_id or "")
    if camp.get("contributed_today") and player_id not in camp.get("contributors", {}):
        # Migrate the old one-contribution flag without granting another ten.
        camp.setdefault("contributors", {})[player_id] = CAMP_CONTRIBUTION_CAP
    legacy_contributors = camp.get("contributors", {})
    if isinstance(legacy_contributors, Mapping) and isinstance(legacy_contributors.get(player_id), Mapping):
        legacy_contributors[player_id] = int(legacy_contributors[player_id].get("amount", 0) or 0)
    level = camp_level_of(int(camp.get("build", 0) or 0))
    resilience = CAMP_LEVELS[level]["resilience"]
    reserve = min(resilience, max(0, int(camp.get("defense_reserve", 0) or 0)))
    stress = max(0, int(camp.get("siege_stress", 0) or 0))
    if level >= 3 and stress <= 0 and reserve >= resilience:
        return False, "当前前线营地已满级且防备充足。", {}

    if stress > 0 or (level >= 3 and reserve < resilience):
        ok, result = reinforce_camp(st, star, 5, f"{operation}:reinforce", now)
        if not ok:
            return False, str(result.get("error") or "营地加固失败。"), result
        message = (f"【前线营地·加固】修复压力 {result['repaired']}，"
                   f"补充防御储备 {result['reserve_added']}，当前压力 {result['stress']}，"
                   f"防御储备 {result['defense_reserve']}/{resilience}。")
        result = {"action": "reinforce", **result}
    else:
        player = str(player_id or "")
        contributors = camp.setdefault("contributors", {})
        contribution = int(contributors.get(player, 0) or 0)
        granted = min(CAMP_CONTRIBUTION_CAP - contribution, 60 - int(camp.get("build", 0) or 0))
        if granted <= 0:
            return False, "你对这座前线营地的建设贡献已达 10 点上限，需等待其他修士接续。", {}
        old_level = level
        camp["build"] = int(camp.get("build", 0) or 0) + granted
        camp["level"] = camp_level_of(camp["build"])
        camp["status"] = camp_status(camp)
        contributors[player] = contribution + granted
        camp.pop("contributed_today", None)
        row = CAMP_LEVELS[camp["level"]]
        result = {"action": "build", "star_id": star, "granted": granted,
                  "build": camp["build"], "level": camp["level"],
                  "leveled_up": camp["level"] > old_level,
                  "status": camp["status"]}
        message = (f"【前线营地·共建】贡献 {granted} 点，建设进度 {camp['build']}/60，"
                   f"营地升至 L{camp['level']}；防御储备 {camp.get('defense_reserve', 0)}/"
                   f"{row['resilience']}。")
        run = ((player_state or {}).get("runs") or {}).get(star)
        if isinstance(run, dict) and run.get("status") in ("active", "waiting_boss"):
            run["camp_build"] = camp["build"]
    receipts[operation] = {"ok": True, "message": message, "result": dict(result), "at": float(now)}
    if len(receipts) > 200:
        for old in list(receipts)[:-200]:
            receipts.pop(old, None)
    st["camps"][star] = camp
    _save_target(st, doc)
    return True, message, result


def apply_camp_siege(state_or_doc: Any, star: str, siege: Mapping[str, Any],
                     operation_id: str, now: float) -> dict[str, Any]:
    """Apply one original-style禁宝司 siege to a player's camp exactly once.

    `siege` is the projection from the shared threat route: `pressure`,
    `defense`, `defenseRequirement` and `occupied`. Pass the shared world to keep
    the camp global; callers persist it in the route/ACK transaction.
    """
    st, doc = _state_target(state_or_doc)
    camp = camp_of(st, str(star))
    operation = str(operation_id or "").strip()
    if not operation:
        raise ValueError("营地围城缺少操作编号")
    receipts = camp.setdefault("siege_operations", {})
    previous = receipts.get(operation)
    if previous:
        return dict(previous)

    requirement = max(1, int(siege.get("defenseRequirement", 1) or 1))
    global_defense = min(requirement, max(0, int(siege.get("defense", 0) or 0)))
    raw_attack = max(0, int(siege.get("pressure", 0) or 0)) + (4 if siege.get("occupied") is True else 0)
    attack = math.ceil(raw_attack * (1 - global_defense / requirement))
    level = camp_level_of(int(camp.get("build", 0) or 0))
    profile = CAMP_LEVELS[level]
    reserve = min(profile["resilience"], max(0, int(camp.get("defense_reserve", 0) or 0)))
    absorbed = min(reserve, attack)
    stress_gained = max(0, attack - absorbed) if level else 0
    camp["defense_reserve"] = reserve - absorbed
    camp["siege_stress"] = max(0, int(camp.get("siege_stress", 0) or 0)) + stress_gained
    camp["level"] = level
    camp["status"] = camp_status(camp, "besieged" if attack > 0 else "active")
    camp["last_siege"] = {"operation_id": operation, "raw_attack": raw_attack,
                          "attack": attack, "global_defense": global_defense,
                          "absorbed": absorbed, "stress_gained": stress_gained,
                          "occupied": siege.get("occupied") is True, "at": float(now)}
    result = {"operation_id": operation, "star_id": str(star), "raw_attack": raw_attack,
              "attack": attack, "absorbed": absorbed, "stress_gained": stress_gained,
              "defense_reserve": camp["defense_reserve"], "stress": camp["siege_stress"],
              "status": camp["status"]}
    receipts[operation] = dict(result)
    camp["siege_receipts"] = list(camp.get("siege_receipts") or []) + [operation]
    camp["siege_receipts"] = camp["siege_receipts"][-200:]
    if len(receipts) > 200:
        for old in list(receipts)[:-200]:
            receipts.pop(old, None)
    st["camps"][str(star)] = camp
    _save_target(st, doc)
    return result


def build_camp(doc: Any, star: str | None, world: dict[str, Any] | None = None,
               operation_id: str = "", now: float | None = None,
               player_position: str = "") -> tuple[bool, str]:
    """Compatibility handler for #建设前线营地; delegates to original camp action."""
    player_state = state_of(doc)
    run = (shared_run_view(world, doc) if isinstance(world, dict)
           else _run_for_evacuation(player_state))
    if run and run[1].get("status") == "downed":
        return False, "道躯正处于濒危状态，需先获救或强制撤离。"
    shared = ensure_shared_state(world) if isinstance(world, dict) else None
    st = shared if shared is not None else player_state
    star = str(star or "").strip()
    from . import other_shore_true_world as tw_mod
    true_world = tw_mod.state_of(doc)
    position = str(player_position or _player_star_id(doc))
    if not star and isinstance(world, dict):
        if run and position != run[0]:
            return False, f"请先返回当前远征大星 {run[0]} 建设前线营地。"
        star = position
    elif not star and run:
        star = run[0]
    elif not star:
        if true_world.get("active"):
            star = position
        else:
            return False, "请先进入真世界，在已踏足的大星建设营地。"
    if isinstance(world, dict):
        if position != star:
            return False, f"需在当前大星 {star} 亲自建设前线营地。"
        world_star = next((row for row in world.get("stars", [])
                           if str(row.get("id")) == star), None)
        world_state = (world.get("states") or {}).get(star)
        if not world_star:
            return False, "当前坐标不属于沧澜界星图。"
        if not isinstance(world_state, Mapping) or world_state.get("phase") not in {
                "visited", "anchored", "cleared"}:
            return False, "需先踏足该大星，才能建设前线营地。"
    else:
        sector = (true_world.get("sectors") or {}).get(star)
        if (true_world.get("active") or player_position) and (
                not isinstance(sector, Mapping) or not sector.get("explored")):
            return False, "需先探明当前大星，才能建设前线营地。"
        if not true_world.get("active") and not run:
            return False, "请先进入真世界，在已踏足的大星建设营地。"
    camp = camp_of(st, star)
    player_id = str(getattr(doc, "uid", "") or "")
    sequence = max(0, int(camp.get("action_sequence", 0) or 0)) + 1
    operation = str(operation_id or f"camp:{player_id}:{star}:{sequence}")
    ok, message, _result = camp_action(st, star, player_id, operation,
                                       time.time() if now is None else now,
                                       player_state=player_state)
    camp["action_sequence"] = sequence
    if shared is None:
        save(doc, st)
    elif doc is not None:
        save(doc, player_state)
    return ok, message


def bag_summary(run: Mapping, level: int | None = None) -> str:
    carried = run.get("carried") or []
    stored = run.get("stored") or []
    level = (camp_level_of(int(run.get("camp_build", 0) or 0))
             if level is None else min(3, max(0, int(level))))
    cap = CAMP_LEVELS[level]["storage"]
    def _fmt(items):
        return "、".join(f"{i['name']}×{i['qty']}" for i in items) or "无"
    return (f"随身 {sum(i['qty'] for i in carried)} 份（{_fmt(carried)}）｜"
            f"营地封存 {sum(i['qty'] for i in stored)} 份/{cap}（{_fmt(stored)}）")


def advance(doc: Any, now: float, rng: Any, battle_cb: Any = None,
            world: dict[str, Any] | None = None,
            operation_id: str | None = None,
            expected_stage_index: int | None = None,
            reservation_token: str | None = None,
            battle_cooldown_until: float | None = None) -> tuple[bool, str]:
    """#推进彼岸战役：非战斗阶段直接成功；battle/boss 阶段回调真实战斗。"""
    st = state_of(doc)
    found = shared_run_view(world, doc) if isinstance(world, dict) else _run_of(st)
    if not found:
        return False, "没有进行中的彼岸远征（先 #进入区域远征）。"
    star, run = found
    campaign = CAMPAIGN_BY_STAR[star]
    idx = int(run.get("stage_index", 0) or 0)
    op = str(operation_id or f"stage:{run.get('run_id')}:{idx}:{int(float(now) * 1000)}").strip()
    receipts = run.setdefault("receipts", {})
    if op in receipts:
        return bool(receipts[op].get("ok", True)), str(receipts[op].get("message") or "该阶段操作已结算。")
    if run.get("status") != "active":
        return False, "当前远征状态不允许推进，请先处理首领、濒危或撤离。"
    if run.get("mode") == "recovery":
        return False, "追回专用远征不可推进战役阶段，请 #追回彼岸行囊 后撤离。"
    lease = run.get("battle_reservation")
    owns_reservation = bool(reservation_token and isinstance(lease, Mapping)
                            and str(lease.get("token") or "") == str(reservation_token)
                            and float(lease.get("expires_at", 0) or 0) > float(now))
    if reservation_token and not owns_reservation:
        return False, "区域战斗预留已失效，请重新发起。"
    if lease and float(lease.get("expires_at", 0) or 0) > float(now) and not owns_reservation:
        return False, "区域战斗正在进行，请稍后再试。"
    if isinstance(world, dict) and _player_star_id(doc) != star:
        return False, f"需返回远征大星 {star}。"
    if expected_stage_index is not None and idx != int(expected_stage_index):
        return False, "当前战役阶段已经变化，请重新查看彼岸状态后再推进。"
    stages = campaign["stages"]
    if idx >= len(stages):
        return False, "本轮远征战役已经完成，#彼岸撤离 撤回。"
    stage = stages[idx]
    stage_key = f"{idx}:{doc.uid}"
    cooldown_until = float((run.get("battle_cooldowns") or {}).get(stage_key, 0) or 0)
    if cooldown_until > float(now) and not owns_reservation:
        return False, f"区域战斗尚在调息，还需 {math.ceil((cooldown_until - float(now)) / 60)} 分钟。"
    if stage["kind"] in ("battle", "boss"):
        if stage["kind"] == "boss":
            return False, (f"最终阶段需挑战区域首领【{campaign['boss']['name']}】："
                           f"#推进彼岸战役 将触发决战（请确保状态最佳）。")
        if battle_cb is None:
            return False, "战斗暂不可用，请稍后重试。"
        if not reservation_token:
            return False, "区域战斗尚未取得跨进程预留，请重试。"
        tier_idx = min(3, campaign["order"] + 1)
        from . import other_shore_true_world as tw_mod
        tier = tw_mod.ENEMY_TIERS[tier_idx]
        won, hp_after = battle_cb(tier)
        if reservation_token:
            current = shared_run_of(world or {}, doc.uid) or {}
            owned_lease = current.get("battle_reservation") or {}
            if str(owned_lease.get("token") or "") != str(reservation_token):
                return False, "区域战斗预留已失效，战斗结果未结算。"
        doc.ext["hp"] = max(0, int(hp_after))
        run["hp_after"] = doc.ext["hp"]
        if battle_cooldown_until is not None:
            stage_key = str((run.get("battle_reservation") or {}).get(
                "stage", f"{idx}:{doc.uid}"))
            run.setdefault("battle_cooldowns", {})[stage_key] = float(battle_cooldown_until)
        if not won:
            message = f"【{stage['name']}】作战失利，道躯进入濒危；等待同星救援或 #彼岸强撤。"
            receipts[op] = {"ok": True, "message": message, "at": float(now)}
            if len(receipts) > 200:
                for old in list(receipts)[:-200]:
                    receipts.pop(old, None)
            if isinstance(world, dict):
                mark_downed(world, doc, now, f"{stage['name']}作战失利", f"{op}:downed")
                shared = shared_run_of(world, doc.uid) or run
                if battle_cooldown_until is not None:
                    stage_key = str((run.get("battle_reservation") or {}).get(
                        "stage", f"{idx}:{doc.uid}"))
                    shared.setdefault("battle_cooldowns", {})[stage_key] = float(battle_cooldown_until)
                shared.setdefault("receipts", {})[op] = {
                    "ok": True, "message": message, "at": float(now)}
                _save_shared_run(world, doc, star, shared, now)
                record_operation(world, op, str(doc.uid), "stage_advance", message, now)
            else:
                run["status"] = "downed"
                run["downed"] = {"at": float(now), "reason": f"{stage['name']}作战失利",
                                 "resume_status": "active"}
                st["runs"][star] = run
                save(doc, st)
            return True, message
        run["hp_after"] = int(doc.ext.get("hp", hp_after) or 0)
    loot = _stage_loot(campaign["order"], idx, rng)
    for item in loot:
        run.setdefault("carried", []).append(item)
    run["stage_index"] = idx + 1
    run["updated_at"] = float(now)
    lines = [f"【{stage['name']}】完成（阶段 {idx + 1}/{len(stages)}）。"]
    if loot:
        lines.append("缴获：" + "、".join(f"{i['name']}×{i['qty']}" for i in loot))
    if run["stage_index"] == len(stages) - 1:
        run["status"] = "waiting_boss"
        lines.append(f"下一阶段为决战：#推进彼岸战役 挑战区域首领【{campaign['boss']['name']}】"
                     f"（血量 {_format_game_number(campaign['boss']['hp'])}）。")
    message = "\n".join(lines)
    receipts[op] = {"ok": True, "message": message, "at": float(now)}
    if len(receipts) > 200:
        for old in list(receipts)[:-200]:
            receipts.pop(old, None)
    if isinstance(world, dict):
        campaign_state = _campaign_state(world, star)
        counts = campaign_state.setdefault("stage_clears", [0] * len(stages))
        while len(counts) < len(stages):
            counts.append(0)
        counts[idx] = int(counts[idx] or 0) + 1
        participant = campaign_state.setdefault("participants", {}).setdefault(str(doc.uid), {
            "name": str(doc.name or doc.uid), "starts": 1, "clears": 0, "highest_stage": 0})
        participant["highest_stage"] = max(int(participant.get("highest_stage", 0) or 0),
                                            int(run["stage_index"]))
        campaign_state["updated_at"] = float(now)
        if (run.get("status") == "waiting_boss"
                and campaign_state.get("boss", {}).get("defeated")):
            _complete_shared_run(world, doc, star, run, now)
            message += "\n该区域首领此前已被镇压，你已取得个人首通凭证，可 #彼岸撤离。"
        else:
            if battle_cooldown_until is not None:
                stage_key = str((run.get("battle_reservation") or {}).get(
                    "stage", f"{idx}:{doc.uid}"))
                run.setdefault("battle_cooldowns", {})[stage_key] = float(battle_cooldown_until)
            _save_shared_run(world, doc, star, run, now)
    else:
        st["runs"][star] = run
        save(doc, st)
    return True, message


def _stage_loot(order: int, idx: int, rng: Any) -> list[dict[str, Any]]:
    """阶段战利：真界源晶为主，随战役进度微增（简化自原版 loot 注入）。"""
    base = 2 + order * 2 + idx // 2
    stage = CAMPAIGNS[order]["stages"][idx]
    if stage.get("loot"):
        return [dict(item) for item in stage["loot"]]
    return [{"name": "真界源晶", "mid": "true-world-source-crystal", "qty": base,
             "kind": "common"}]


def boss_fight(doc: Any, now: float, battle_cb: Any) -> tuple[bool, str]:
    """最终阶段决战：胜 → 首通钥匙 + 材料包 + 纪元（first_clear.era）入 pending。"""
    st = state_of(doc)
    found = _run_of(st)
    if not found:
        return False, "没有进行中的彼岸远征。"
    star, run = found
    campaign = CAMPAIGN_BY_STAR[star]
    if run.get("status") != "waiting_boss":
        return False, "当前阶段不是区域首领决战（先 #推进彼岸战役 完成前序阶段）。"
    if battle_cb is None:
        return False, "战斗暂不可用，请稍后重试。"
    boss = campaign["boss"]
    won, hp_after = battle_cb(boss)
    if not won:
        return True, (f"【{boss['name']}】决战失利——气血降至 1，整备后再战"
                      f"（首领血量独立记录，重试 #推进彼岸战役 即可再战）。")
    first = star not in (st.get("first_clears") or [])
    run["status"] = "evac_ready"
    run["cleared_at"] = float(now)
    st["runs"][star] = run
    pending = st.setdefault("pending_rewards", [])
    bundle = {"star": star, "campaign": campaign["name"],
              "materials": {"true-world-source-crystal": 12 + campaign["order"] * 6,
                            "dao-rule-origin": 6 + campaign["order"] * 3,
                            "dimension-anchor-crystal": 3 + campaign["order"]},
              "era": int(campaign["first_clear"]["era"]) if first else 0,
              "keys": [campaign["first_clear"]["name"]] if first else [],
              "at": float(now)}
    pending.append(bundle)
    if first:
        st.setdefault("first_clears", []).append(star)
    save(doc, st)
    lines = [f"【区域首领伏诛】{boss['name']}轰然崩解——{campaign['name']}战役完成！"]
    if first:
        lines.append(f"首通掉落钥匙物：【{campaign['first_clear']['name']}】"
                     + (f"（含纪元 +{campaign['first_clear']['era']}，领取时入账）"
                        if campaign["first_clear"].get("era") else ""))
    lines.append("#彼岸撤离 返航（或 #存放彼岸战利品 先行封存）。")
    return True, "\n".join(lines)


def shared_boss_result(world: Mapping[str, Any], star: str,
                       operation_id: str) -> tuple[bool, str, int, bool, list[str]] | None:
    campaign_state = (((world.get("expedition") or {}).get("campaigns") or {}).get(str(star)) or {})
    previous = (campaign_state.get("boss_receipts") or {}).get(str(operation_id))
    if not isinstance(previous, Mapping):
        return None
    return (bool(previous.get("ok", True)), str(previous.get("message") or "区域首领操作已结算。"),
            int(previous.get("damage", 0) or 0), bool(previous.get("defeated")),
            list(previous.get("completed_ids") or []))


def shared_operation_result(world: Mapping[str, Any], player_id: str,
                            operation_id: str) -> tuple[bool, str, int, bool, list[str]] | None:
    shared_receipt = operation_receipt(world, operation_id, str(player_id))
    if shared_receipt is not None:
        return (bool(shared_receipt.get("ok", True)), str(shared_receipt.get("message") or "该远征操作已结算。"),
                int(shared_receipt.get("damage", 0) or 0), bool(shared_receipt.get("defeated")),
                list(shared_receipt.get("completed_ids") or []))
    run = shared_run_of(world, player_id)
    receipt = ((run or {}).get("receipts") or {}).get(str(operation_id))
    if isinstance(receipt, Mapping):
        return bool(receipt.get("ok", True)), str(receipt.get("message") or "该远征操作已结算。"), 0, False, []
    for campaign in CAMPAIGNS:
        previous = shared_boss_result(world, campaign["star"], operation_id)
        if previous is not None:
            return previous
    return None


def reserve_battle(world: dict[str, Any], doc: Any, now: float,
                   reservation_token: str | None = None) -> tuple[bool, str]:
    state = ensure_shared_state(world)
    run = state["runs"].get(str(doc.uid))
    if not isinstance(run, Mapping) or run.get("status") not in {"active", "waiting_boss"}:
        return False, "道躯正处于濒危或远征状态不允许战斗，请先等待救援或强制撤离。"
    star = str(run.get("star_id") or "")
    if not star:
        return False, "远征星点状态缺失，不能开始战斗。"
    if int((getattr(doc, "ext", {}) or {}).get("hp", 0) or 0) <= 0:
        return False, "当前气血枯竭，只能等待同星修士救援或强制撤离。"
    if _player_star_id(doc) != str(run.get("star_id")):
        return False, f"需返回远征大星 {run.get('star_id')}。"
    key = f"{run.get('stage_index', 0)}:{doc.uid}"
    cooldowns = run.setdefault("battle_cooldowns", {})
    until = float(cooldowns.get(key, 0) or 0)
    lease = run.get("battle_reservation")
    owns_reservation = bool(reservation_token and isinstance(lease, Mapping)
                            and str(lease.get("token") or "") == str(reservation_token))
    if isinstance(lease, Mapping) and reservation_token and not owns_reservation:
        return False, "区域战斗预留已失效，请重新发起。"
    if lease and float(lease.get("expires_at", 0) or 0) > float(now) and not owns_reservation:
        return False, "区域战斗正在进行，请稍后再试。"
    if until > now and not owns_reservation:
        return False, f"区域战斗尚在调息，还需 {math.ceil((until - now) / 60)} 分钟。"
    if reservation_token:
        cooldowns[key] = float(now) + min(180.0, BATTLE_COOLDOWN_SECONDS)
        run["battle_reservation"] = {
            "stage": key, "token": str(reservation_token),
            "expires_at": float(now) + BATTLE_LEASE_SECONDS}
        _save_shared_run(world, doc, star, run, now)
        return True, ""
    cooldowns[key] = float(now) + BATTLE_COOLDOWN_SECONDS
    return True, ""


def finalize_battle_reservation(world: dict[str, Any], doc: Any, now: float,
                                token: str, *, settled: bool) -> bool:
    """Set/clear only the source stage lease owned by this battle operation."""
    found = shared_run_view(world, doc)
    if not found:
        return False
    star, run = found
    lease = run.get("battle_reservation")
    if not isinstance(lease, Mapping) or str(lease.get("token") or "") != str(token):
        return False
    if float(lease.get("expires_at", 0) or 0) <= float(now):
        return False
    stage = str(lease.get("stage") or run.get("stage_index", 0))
    run.pop("battle_reservation", None)
    if settled:
        run.setdefault("battle_cooldowns", {})[stage] = float(now) + BATTLE_COOLDOWN_SECONDS
    else:
        run.setdefault("battle_cooldowns", {}).pop(stage, None)
    _save_shared_run(world, doc, star, run, now)
    return True


def apply_shared_boss_hit(world: dict[str, Any], doc: Any, now: float,
                          damage: int, won: bool,
                          waiting_docs: list[Any] | None = None,
                          operation_id: str | None = None,
                          reservation_token: str | None = None,
                          ) -> tuple[bool, str, int, bool, list[str]]:
    """Apply one shared boss battle and publish lifecycle and player entitlements."""
    ensure_shared_state(world)
    if not shared_run_of(world, doc.uid):
        sync_shared_run(world, doc, now)
    for candidate in waiting_docs or []:
        if not shared_run_of(world, candidate.uid):
            sync_shared_run(world, candidate, now)
    found = shared_run_view(world, doc)
    if not found:
        return False, "没有进行中的彼岸远征。", 0, False, []
    star, run = found
    campaign = CAMPAIGN_BY_STAR[star]
    campaign_state = _campaign_state(world, star)
    operation = str(operation_id or f"boss:{run.get('run_id')}:{int(float(now) * 1000)}")
    previous = operation_receipt(world, operation, doc.uid)
    if previous is not None:
        return (bool(previous.get("ok", True)), str(previous.get("message") or "已结算。"),
                int(previous.get("damage", 0) or 0), bool(previous.get("defeated")),
                list(previous.get("completed_ids") or []))
    if run.get("mode") == "recovery":
        return False, "追回专用远征不可挑战战役首领。", 0, False, []
    if run.get("status") != "waiting_boss":
        return False, "当前阶段不是区域首领决战。", 0, False, []
    if _player_star_id(doc) != star:
        return False, f"需返回远征大星 {star}。", 0, False, []
    lease = run.get("battle_reservation")
    owns_lease = bool(isinstance(lease, Mapping) and reservation_token
                      and str(lease.get("token") or "") == str(reservation_token))
    cooldown_key = f"{len(campaign['stages']) - 1}:{doc.uid}"
    cooldown_until = float((run.get("battle_cooldowns") or {}).get(cooldown_key, 0) or 0)
    # reserve_battle already charges this cooldown for the same stage; the holder
    # of the live lease must not be blocked by the reservation it just took.
    if cooldown_until > float(now) and not owns_lease:
        return False, f"区域首领尚在调息，还需 {math.ceil((cooldown_until - float(now)) / 60)} 分钟。", 0, False, []
    if not isinstance(lease, Mapping):
        return False, "区域首领战斗尚未取得预约，请重新发起。", 0, False, []
    if float(lease.get("expires_at", 0) or 0) <= float(now):
        return False, "区域首领战斗预约已过期，战果未结算，请重新发起。", 0, False, []
    if not owns_lease:
        return False, "区域首领正在交战，请稍后再试。", 0, False, []
    boss = campaign_state.setdefault("boss", {})
    already_defeated = bool(boss.get("defeated") or int(boss.get("hp", 0) or 0) <= 0)
    dealt = 0 if already_defeated else min(int(boss["hp"]), max(0, int(damage or 0)))
    if dealt:
        boss["hp"] -= dealt
        contributions = boss.setdefault("contributions", {})
        row = contributions.setdefault(str(doc.uid), {"name": str(doc.name or doc.uid), "damage": 0})
        row["name"] = str(doc.name or doc.uid)
        row["damage"] = int(row.get("damage", 0) or 0) + dealt

    defeated = already_defeated or int(boss["hp"]) <= 0
    if not won:
        _, downed_message = mark_downed(
            world, doc, now, f"{campaign['boss']['name']}重创道躯", f"{operation}:downed")
        message = (f"【共享首领交锋】交锋失利，有效伤害 {_format_game_number(dealt)}，"
                   f"{campaign['boss']['name']}气血 {_format_game_number(boss['hp'])}/{_format_game_number(boss['hp_max'])}。"
                   f"\n{downed_message}")
        record_operation(world, operation, str(doc.uid), "boss_battle", message, now,
                         star_id=star, damage=dealt, defeated=False, completed_ids=[])
        return True, message, dealt, False, []
    if defeated:
        boss["hp"] = 0
        boss["defeated"] = True
        boss.setdefault("defeated_at", float(now))
        campaign_state["status"] = "completed"
        if not already_defeated:
            campaign_state["clear_count"] = int(campaign_state.get("clear_count", 0) or 0) + 1
        stages = campaign["stages"]
        stage_clears = campaign_state.setdefault("stage_clears", [0] * len(stages))
        while len(stage_clears) < len(stages):
            stage_clears.append(0)
        if not already_defeated:
            stage_clears[-1] = int(stage_clears[-1] or 0) + 1
        if any(str(row.get("id")) == star for row in world.get("stars", [])):
            from . import other_shore_world as world_mod
            cleared = world_mod.clear_other_shore_campaign_star(world, star)
            world["states"] = cleared["states"]
    if not defeated:
        _save_shared_run(world, doc, star, run, now)
        message = (f"【共享首领交锋】{'战斗获胜' if won else '交锋失利'}，有效伤害 {_format_game_number(dealt)}，"
                   f"{campaign['boss']['name']}气血 {_format_game_number(boss['hp'])}/{_format_game_number(boss['hp_max'])}。")
        record_operation(world, operation, str(doc.uid), "boss_battle", message, now,
                         star_id=star, damage=dealt, defeated=False, completed_ids=[])
        return True, message, dealt, False, []

    recipients = {str(row.uid): row for row in [doc, *(waiting_docs or [])]
                  if getattr(row, "uid", None)}
    completed_ids: list[str] = []
    for uid, shared_run in list(ensure_shared_state(world).get("runs", {}).items()):
        downed_boss = (shared_run.get("status") == "downed"
                       and (shared_run.get("downed") or {}).get("resume_status") == "waiting_boss")
        if str(shared_run.get("star_id") or "") != star or (
                shared_run.get("status") != "waiting_boss" and not downed_boss):
            continue
        recipient = recipients.get(str(uid))
        recipient_run = dict(shared_run)
        if recipient is not None:
            recipient_st = state_of(recipient)
            local_run = (recipient_st.get("runs") or {}).get(star)
            if isinstance(local_run, Mapping) and local_run.get("run_id") == shared_run.get("run_id"):
                recipient_run["carried"] = list(local_run.get("carried") or [])
                recipient_run["stored"] = list(local_run.get("stored") or [])
            else:
                recipient_run["carried"], recipient_run["stored"] = [], []
        if _complete_shared_run(world, recipient, star, recipient_run, now):
            completed_ids.append(str(uid))
    message = (f"【区域首领伏诛】{campaign['boss']['name']}被全服修士镇压，"
               f"有效伤害 {_format_game_number(dealt)}，{len(completed_ids)} 名等待远征的修士已完成战役；"
               f"各自战果待领取，#彼岸撤离 返航。")
    record_operation(world, operation, str(doc.uid), "boss_battle", message, now,
                     star_id=star, damage=dealt, defeated=True,
                     completed_ids=list(completed_ids))
    return True, message, dealt, True, completed_ids


def mark_downed(world: dict[str, Any], doc: Any, now: float,
                reason: str, operation_id: str) -> tuple[bool, str]:
    state = ensure_shared_state(world)
    replay = operation_receipt(world, operation_id, str(doc.uid))
    if replay is not None:
        return True, str(replay.get("message") or "濒危状态已记录。")
    found = shared_run_view(world, doc)
    if not found or found[1].get("status") not in {"active", "waiting_boss", "evac_ready"}:
        return False, "当前远征状态不能进入濒危。"
    star, run = found
    resume = str(run.get("status"))
    if resume == "downed":
        resume = str((run.get("downed") or {}).get("resume_status") or "active")
    at = float(now)
    run["downed"] = {"at": at, "reason": str(reason or "战斗失利"),
                      "resume_status": resume}
    run["status"] = "downed"
    run.setdefault("history", []).append({"type": "downed", "at": at,
                                           "reason": str(reason or "战斗失利")})
    state["downed"].setdefault(star, {})[str(doc.uid)] = {
        "run_id": run["run_id"], "player_id": str(doc.uid),
        "player_name": str(doc.name or doc.uid), "star_id": star,
        "downed_at": at, "reason": str(reason or "战斗失利")}
    _save_shared_run(world, doc, star, run, now)
    message = "【区域战斗失利】道躯进入濒危；同星修士可救援，也可 #彼岸强撤。"
    _record(world, operation_id, doc.uid, "expedition_downed", message, now)
    return True, message


def _clear_downed(state: dict[str, Any], run: Mapping[str, Any]) -> None:
    star, uid = str(run.get("star_id") or ""), str(run.get("player_id") or "")
    entries = state.setdefault("downed", {}).get(star) or {}
    indexed = entries.get(uid)
    if indexed and str(indexed.get("run_id") or "") == str(run.get("run_id") or ""):
        entries.pop(uid, None)
    if not entries:
        state["downed"].pop(star, None)


def rescue(world: dict[str, Any], rescuer: Any, target: Any, now: float,
           operation_id: str) -> tuple[bool, str]:
    state = ensure_shared_state(world)
    replay = operation_receipt(world, operation_id, str(rescuer.uid))
    if replay:
        return True, str(replay.get("message") or "该救援已结算。")
    rescuer_found = shared_run_view(world, rescuer)
    target_found = shared_run_view(world, target)
    if not rescuer_found or rescuer_found[1].get("status") not in {
            "active", "waiting_boss", "evac_ready", "stabilized"}:
        return False, "当前远征状态不允许救援。"
    if str(rescuer.uid) == str(target.uid):
        return False, "濒危修士需要由其他修士救援。"
    if not target_found or target_found[1].get("status") != "downed":
        return False, "同星求援信号已经消散。"
    rescuer_star, rescuer_run = rescuer_found
    target_star, target_run = target_found
    if (rescuer_star != target_star or _player_star_id(rescuer) != target_star
            or _player_star_id(target) != target_star):
        return False, "只有位于同一大星的修士可以救援。"
    indexed = ((state.get("downed") or {}).get(target_star) or {}).get(str(target.uid))
    if not indexed or indexed.get("run_id") != target_run.get("run_id"):
        return False, "该濒危目标已经失效。"
    resume = (target_run.get("downed") or {}).get("resume_status")
    target_run["status"] = resume if resume in {"active", "waiting_boss", "evac_ready"} else "active"
    target_run.pop("downed", None)
    target_run["rescue"] = {"rescuer_id": str(rescuer.uid),
                            "rescuer_name": str(rescuer.name or rescuer.uid), "at": float(now)}
    target_run.setdefault("history", []).append({"type": "rescued", "rescuer_id": str(rescuer.uid), "at": float(now)})
    rescuer_run.setdefault("history", []).append({"type": "rescue", "target_id": str(target.uid), "at": float(now)})
    _save_shared_run(world, target, target_star, target_run, now)
    if str(rescuer.uid) != str(target.uid):
        _save_shared_run(world, rescuer, rescuer_star, rescuer_run, now)
    # _save_shared_run re-runs ensure_shared_state, which rebuilds the downed
    # index from any still-downed canonical run; clear only after the save.
    _clear_downed(state, target_run)
    message = f"【同星救援】{target.name}的道躯已稳定，可继续远征；本次救援不恢复气血。"
    _record(world, operation_id, rescuer.uid, "expedition_rescue", message, now)
    return True, message


def recover_lost_cache(world: dict[str, Any], doc: Any, now: float,
                       operation_id: str, cache_id: str = "") -> tuple[bool, str]:
    state = ensure_shared_state(world)
    replay = operation_receipt(world, operation_id, str(doc.uid))
    if replay:
        return True, str(replay.get("message") or "该遗失行囊已追回。")
    found = shared_run_view(world, doc)
    if not found or found[1].get("status") != "active":
        return False, "请先开启同星区域远征，再追回遗失行囊。"
    star, run = found
    if run.get("mode") != "recovery":
        return False, "请使用追回专用远征追回遗失行囊。"
    if _player_star_id(doc) != star:
        return False, f"需抵达遗失行囊所在大星 {star}。"
    for cache in state["lost_caches"].values():
        if (cache.get("owner_id") == str(doc.uid) and cache.get("star_id") == star
                and cache.get("status") == "available"
                and float(now) >= float(cache.get("expires_at", 0) or 0)):
            cache["status"] = "expired"
    available = [(cid, row) for cid, row in state["lost_caches"].items()
                 if row.get("owner_id") == str(doc.uid) and row.get("star_id") == star
                 and row.get("status") == "available"]
    cid = str(cache_id or (available[0][0] if available else ""))
    cache = state["lost_caches"].get(cid)
    if not cache or cache.get("status") != "available":
        return False, "遗失行囊已经失效。"
    if cache.get("owner_id") != str(doc.uid):
        return False, "该遗失行囊不属于当前修士。"
    if cache.get("star_id") != star:
        return False, "必须抵达遗失行囊所在大星。"
    if float(now) >= float(cache.get("expires_at", 0) or 0):
        cache["status"] = "expired"
        return False, "遗失行囊已经消散。"
    merge_loot(run.setdefault("carried", []), cache.get("items") or [])
    cache.update({"status": "recovered", "recovered_at": float(now),
                  "recovered_by_run_id": run["run_id"]})
    run.setdefault("history", []).append({"type": "lost_cache_recovered", "cache_id": cid, "at": float(now)})
    _save_shared_run(world, doc, star, run, now)
    message = f"【遗失行囊追回】{sum(int(row.get('qty', 0) or 0) for row in cache['items'])} 份关键物资归入临时行囊，请及时封存。"
    _record(world, operation_id, doc.uid, "lost_cache_recover", message, now, cache_id=cid)
    return True, message


def boss_hp_of(st: Mapping, star: str) -> dict[str, Any] | None:
    """当前等待决战的区域首领（供 handler 构造 Fighter）。"""
    run = (st.get("runs") or {}).get(star)
    if not isinstance(run, Mapping) or run.get("status") != "waiting_boss":
        return None
    return CAMPAIGN_BY_STAR[star]["boss"]


def battle_tier_of(st: Mapping, star: str) -> dict[str, Any] | None:
    """当前 battle 阶段的敌群档（供 handler 构造 Fighter）。"""
    run = (st.get("runs") or {}).get(star)
    if not isinstance(run, Mapping) or run.get("status") != "active":
        return None
    campaign = CAMPAIGN_BY_STAR[star]
    idx = int(run.get("stage_index", 0) or 0)
    if idx >= len(campaign["stages"]) or campaign["stages"][idx]["kind"] != "battle":
        return None
    from . import other_shore_true_world as tw_mod
    return tw_mod.ENEMY_TIERS[min(3, campaign["order"] + 1)]


def deposit(doc: Any, world: Mapping[str, Any] | None = None, *,
            now: float | None = None, operation_id: str | None = None) -> tuple[bool, str]:
    """#存放彼岸战利品：随身物资 → 营地封存（需营地 L1+）。"""
    st = state_of(doc)
    at = float(time.time() if now is None else now)
    if isinstance(world, dict) and operation_id:
        previous = operation_receipt(world, operation_id, doc.uid)
        if previous:
            return True, str(previous.get("message") or "物资已封存。")
    found = shared_run_view(world, doc) if isinstance(world, dict) else None
    found = found or _run_of(st)
    if not found:
        return False, "没有进行中的彼岸远征。"
    star, run = found
    if run.get("status") not in {"active", "waiting_boss", "evac_ready", "stabilized"}:
        return False, "当前远征状态不能封存物资，请先获救或处理待领结算。"
    if isinstance(world, dict) and _player_star_id(doc) != star:
        return False, f"需返回远征大星 {star}。"
    camp = (shared_camp_state(world, star) if isinstance(world, dict)
            else camp_state(doc, star))
    level = camp_level_of(int(camp.get("build", 0) or 0))
    if level < 1:
        return False, "当前大星营地不可用（先 #建设前线营地 升至 L1）。"
    if camp.get("status") == "disabled":
        return False, "前线营地已被禁宝司攻势摧毁，无法封存物资；请 #彼岸强撤 或加固营地。"
    cap = CAMP_LEVELS[level]["storage"]
    stored = run.setdefault("stored", [])
    used = sum(i["qty"] for i in stored)
    remain = []
    for item in normalize_loot(run.get("carried") or []):
        space = max(0, cap - used)
        take = min(int(item["qty"]), space)
        if take > 0:
            merge_loot(stored, [{**item, "qty": take}])
            used += take
        if int(item["qty"]) - take > 0:
            remain.append({**item, "qty": int(item["qty"]) - take})
    run["carried"] = remain
    run["stored"] = stored
    if isinstance(world, dict):
        _save_shared_run(world, doc, star, run, at)
    else:
        st["runs"][star] = run
        save(doc, st)
    message = f"【营地封存】已存入 {len(stored)} 类物资（仓储 {used}/{cap}）。行囊：{bag_summary(run)}"
    if isinstance(world, dict) and operation_id:
        record_operation(world, operation_id, doc.uid, "loot_deposit", message, at)
    return True, message


def evacuate(doc: Any, forced: bool = False,
             world: dict[str, Any] | None = None,
             now: float | None = None, *, operation_id: str | None = None) -> tuple[bool, str]:
    """#彼岸撤离（营地韧性保护）/ #彼岸强撤（损失 30%）。"""
    if isinstance(world, dict):
        at = float(time.time() if now is None else now)
        if not shared_run_of(world, doc.uid):
            sync_shared_run(world, doc, at)
        return _evacuate_shared(doc, forced, world, at,
                                str(operation_id or f"evacuate:{doc.uid}:{int(at * 1000)}"))
    st = state_of(doc)
    found = shared_run_view(world, doc) if isinstance(world, dict) else None
    found = found or _run_for_evacuation(st)
    if not found:
        return False, "没有进行中的彼岸远征。"
    star, run = found
    campaign = CAMPAIGN_BY_STAR[star]
    camp = (shared_camp_state(world, star) if isinstance(world, dict)
            else camp_state(doc, star))
    level = camp_level_of(int(camp.get("build", 0) or 0))
    resilience = CAMP_LEVELS[level]["resilience"]
    if not forced and camp.get("status") == "disabled":
        return False, "前线营地已被禁宝司攻势摧毁，普通撤离路线中断；请使用 #彼岸强撤。"
    loss = FORCED_LOSS_RATE if forced else 0.0
    if forced and resilience >= 12 and not forced:
        loss = 0.0
    pending = st.setdefault("pending_rewards", [])
    all_items = (run.get("carried") or []) + (run.get("stored") or [])
    if run.get("status") == "evacuated":
        return False, "本轮远征已经撤离，请领取待结算战果。"
    if not all_items and not run.get("pending_reward"):
        return False, "行囊空空，无战果可撤离。"
    settled_at = float(time.time() if now is None else now)
    bundle = {"star": star, "campaign": campaign["name"], "materials": {}, "era": 0,
              "keys": [], "at": settled_at,
              "settlement_id": f"{run.get('run_id')}:evacuation"}
    completion_reward = run.get("pending_reward")
    first_clear_item = run.get("first_clear_item")
    if isinstance(first_clear_item, Mapping):
        bundle["first_clear_item"] = dict(first_clear_item)
    for item in all_items:
        qty = int(item["qty"])
        if forced and loss:
            qty = max(1, int(qty * (1 - loss)))
        if item.get("mid"):
            if str(item["mid"]).startswith("key:"):
                bundle["keys"].extend([str(item.get("name") or item["mid"])] * qty)
            else:
                bundle["materials"][item["mid"]] = bundle["materials"].get(item["mid"], 0) + qty
    if isinstance(completion_reward, Mapping):
        for mid, qty in (completion_reward.get("materials") or {}).items():
            bundle["materials"][mid] = bundle["materials"].get(mid, 0) + int(qty)
        bundle["era"] = int(completion_reward.get("era", 0) or 0)
        bundle["keys"].extend(list(completion_reward.get("keys") or []))
    if isinstance(first_clear_item, Mapping) and not any(
            str(row.get("mid") or "") == str(first_clear_item.get("mid") or "") for row in all_items):
        # Keep legacy annotation for migration, but the key's only live source is
        # the run bag/completion reward. Claim merge deduplicates this annotation.
        bundle["first_clear_item"] = dict(first_clear_item)
    bundle["keys"] = list(dict.fromkeys(bundle["keys"]))
    settlement_id = f"{run.get('run_id')}:evacuation"
    if (all_items or completion_reward or run.get("first_clear_item")) and not any(
            str(row.get("settlement_id") or "") == settlement_id for row in pending):
        bundle["settlement_id"] = settlement_id
        pending.append(bundle)
    if isinstance(world, dict) and completion_reward:
        shared = ensure_shared_state(world)
        source_sid = str(completion_reward.get("settlement_id") or
                         f"{run.get('run_id')}:completion")
        source_settlement = shared["settlements"].get(source_sid)
        if source_sid != settlement_id:
            shared["settlements"].pop(source_sid, None)
            shared["claims"].pop(source_sid, None)
    run["status"] = "evacuated"
    run["carried"], run["stored"] = [], []
    run["settlement_id"] = settlement_id
    run["evacuated_at"] = settled_at
    run.pop("pending_reward", None)
    run.pop("first_clear_item", None)
    run.pop("first_clear_awarded", None)
    st["runs"][star] = run
    if forced:
        note = f"（强制撤离，物资损失 {int(loss * 100)}%）"
    else:
        note = f"（营地韧性 {resilience} 护航，物资无损）"
    save(doc, st)
    if isinstance(world, dict):
        run["pending_settlement"] = bool(st.get("pending_rewards"))
        _save_shared_run(world, doc, star, run, settled_at)
    return True, (f"【{'彼岸强撤' if forced else '彼岸撤离'}】{campaign['name']}远征返航{note}。"
                  "#领取彼岸远征战果 结算入纳戒/材料袋。")


def _evacuate_shared(doc: Any, forced: bool, world: dict[str, Any], now: float,
                     operation_id: str) -> tuple[bool, str]:
    """Persist source-style shared evacuation and preserve recoverable loot."""
    uid = str(doc.uid)
    previous = operation_receipt(world, operation_id, uid)
    if previous:
        return True, str(previous.get("message") or "该撤离已经结算。")
    found = shared_run_view(world, doc)
    if not found:
        return False, "没有进行中的彼岸远征。"
    star, run = found
    campaign = CAMPAIGN_BY_STAR[star]
    status = str(run.get("status") or "")
    if status not in {"active", "waiting_boss", "evac_ready", "stabilized", "downed"}:
        return False, "当前远征状态不能撤离。"
    camp = shared_camp_state(world, star)
    level = camp_level_of(int(camp.get("build", 0) or 0))
    resilience = CAMP_LEVELS[level]["resilience"]
    if not forced:
        if status == "downed":
            return False, "濒危状态需先获救或强制撤离。"
        if level <= 0 or camp.get("status") == "disabled":
            return False, "当前大星营地不可用，需强制撤离。"

    carried = normalize_loot(run.get("carried") or [])
    stored = normalize_loot(run.get("stored") or [])
    completion = run.get("pending_reward") if isinstance(run.get("pending_reward"), Mapping) else {}
    first_clear = run.get("first_clear_item")
    if not (carried or stored or completion or first_clear):
        return False, "行囊空空，无战果可撤离。"

    safe_items = list(stored)
    lost_common: list[dict[str, Any]] = []
    cache_items: list[dict[str, Any]] = []
    if forced:
        for item in carried:
            if item["kind"] != "common":
                cache_items.append(item)
                continue
            lost = int(item["qty"] * FORCED_LOSS_RATE)
            remaining = int(item["qty"]) - lost
            if lost:
                lost_common.append({**item, "qty": lost})
            if remaining:
                safe_items.append({**item, "qty": remaining})
    else:
        safe_items.extend(carried)

    cache_id = ""
    if cache_items:
        cache_id = f"other-shore-lost-{run.get('run_id')}-{int(float(now) * 1000)}"
        shared = ensure_shared_state(world)
        shared["lost_caches"][cache_id] = {
            "version": 1, "cache_id": cache_id, "owner_id": uid,
            "run_id": str(run.get("run_id") or ""), "star_id": star,
            "status": "available", "items": cache_items,
            "created_at": float(now), "expires_at": float(now) + LOST_CACHE_TTL_SECONDS,
            "recovered_at": None,
        }

    settlement_id = f"{run.get('run_id')}:evacuation"
    shared = ensure_shared_state(world)
    for cache in shared["lost_caches"].values():
        if (cache.get("owner_id") == uid and cache.get("star_id") == star
                and cache.get("status") == "available"
                and float(now) >= float(cache.get("expires_at", 0) or 0)):
            cache["status"] = "expired"
    if settlement_id in shared["settlements"]:
        return False, "本轮远征已经撤离，请领取待结算战果。"
    materials = {str(name): max(0, int(amount or 0))
                 for name, amount in (completion.get("materials") or {}).items()}
    keys = [str(name) for name in (completion.get("keys") or ()) if name]
    first_clear_missing = (dict(first_clear) if isinstance(first_clear, Mapping)
                           and first_clear.get("name")
                           and not any(str(item.get("mid") or "") == str(first_clear.get("mid") or "")
                                       for item in [*safe_items, *cache_items]) else None)
    settlement = {
        "settlement_id": settlement_id, "run_id": str(run.get("run_id") or ""),
        "player_id": uid, "star_id": star, "state": "pending",
        "items": safe_items, "lost_common": lost_common, "lost_cache_id": cache_id or None,
        "materials": materials, "keys": keys,
        "era": max(0, int(completion.get("era", 0) or 0)),
        "first_clear_item": first_clear_missing, "mode": "forced" if forced else "normal",
        "created_at": float(now),
    }
    shared["settlements"][settlement_id] = settlement
    personal = state_of(doc)
    pending = personal.setdefault("pending_rewards", [])
    if not any(str(row.get("settlement_id") or "") == settlement_id for row in pending):
        pending.append({"settlement_id": settlement_id, "run_id": settlement["run_id"],
                        "star": star, "items": safe_items, "materials": materials,
                        "keys": keys, "era": settlement["era"], "mode": settlement["mode"],
                        "at": float(now)})
    run.update({"status": "evacuated", "carried": [], "stored": [],
                "settlement_id": settlement_id, "evacuated_at": float(now),
                "pending_settlement": True})
    run.pop("pending_reward", None)
    run.pop("first_clear_item", None)
    run.pop("first_clear_awarded", None)
    _save_shared_run(world, doc, star, run, now)
    loss_note = (f"（强制撤离，普通物资损失 {sum(int(row['qty']) for row in lost_common)} 份；"
                 f"{len(cache_items)} 类关键物资转入 30 分钟遗失行囊）") if forced else (
                 f"（营地韧性 {resilience} 护航，物资无损）")
    message = (f"【{'彼岸强撤' if forced else '彼岸撤离'}】{campaign['name']}远征返航{loss_note}。"
               "#领取彼岸远征战果 结算入纳戒/材料袋。")
    record_operation(world, operation_id, uid, "evacuate", message, now,
                     settlement_id=settlement_id, forced=bool(forced))
    return True, message


def allocate_claim_rewards(world: dict[str, Any], doc: Any, now: float,
                           operation_id: str) -> dict[str, Any] | None:
    """Stage source settlements and payouts; caller commits world/player/inventory together."""
    state = ensure_shared_state(world)
    uid = str(doc.uid)
    previous = operation_receipt(world, operation_id, uid)
    if previous:
        return {"replayed": True, "message": str(previous.get("message") or "该领取操作已结算。"),
                "items": {}, "inventory": {}, "era": 0, "keys": []}

    # Convert older flattened receipts once, keeping the item projections from
    # being paid again when a pending row is replayed or restored at startup.
    personal = state_of(doc)
    for index, row in enumerate(personal.get("pending_rewards") or ()):
        if not isinstance(row, dict):
            continue
        sid = str(row.get("settlement_id") or
                  f"legacy-expedition:{uid}:{index}:{row.get('at', 0)}")
        row["settlement_id"] = sid
        if sid in personal.get("claimed_settlements", []):
            continue
        existing = state["settlements"].get(sid)
        if existing and not existing.get("legacy"):
            continue
        run = shared_run_of(world, uid) or {}
        source = {**(existing or {}), **row}
        migrated = _legacy_pending_settlement(source, uid, run, now, sid)
        if existing:
            migrated["inventory"] = dict(migrated["inventory"]) | dict(
                existing.get("inventory") or {})
            migrated["materials"] = dict(migrated["materials"]) | dict(
                existing.get("materials") or {})
            migrated["keys"] = list(dict.fromkeys([
                *migrated["keys"], *existing.get("keys", [])]))
            migrated["era"] = max(migrated["era"], int(existing.get("era", 0) or 0))
        state["settlements"][sid] = migrated
    latest = shared_run_of(world, uid) or {}
    completion = latest.get("pending_reward") if isinstance(latest.get("pending_reward"), Mapping) else {}
    has_legacy_completion_payout = bool(completion and (
        completion.get("materials") or completion.get("keys") or completion.get("era")
        or completion.get("first_clear_item")))
    sid = str(latest.get("settlement_id") or
              (completion.get("settlement_id") if completion else "") or "")
    if latest.get("status") == "evacuated" and has_legacy_completion_payout:
        if not sid:
            sid = f"{latest.get('run_id')}:evacuation"
        settlement = state["settlements"].setdefault(sid, {
            "settlement_id": sid, "run_id": latest.get("run_id"), "player_id": uid,
            "star_id": latest.get("star_id"), "state": "pending", "items": [],
            "lost_common": [], "mode": "normal", "created_at": float(now),
        })
        if "legacy" not in settlement:
            settlement["legacy"] = True
        settlement["materials"] = dict(settlement.get("materials") or {}) | dict(
            completion.get("materials") or {})
        _backfill_legacy_completion_key(world, settlement, completion,
                                        str(latest.get("star_id") or ""))
        settlement["era"] = max(int(settlement.get("era", 0) or 0),
                                int(completion.get("era", 0) or 0))
        settlement["first_clear_item"] = None
        if not any(str(row.get("settlement_id") or "") == sid
                   for row in personal["pending_rewards"]):
            personal["pending_rewards"].append({"settlement_id": sid,
                "run_id": latest.get("run_id"), "star": settlement.get("star_id"),
                "materials": dict(settlement["materials"]), "keys": list(settlement["keys"]),
                "era": settlement["era"], "mode": settlement.get("mode", "normal"),
                "at": float(settlement.get("created_at", now) or now)})

    pending = [row for row in state["settlements"].values()
               if isinstance(row, dict) and row.get("state") == "pending"
               and str(row.get("player_id")) == uid
               and str(row.get("settlement_id")) not in state["claims"]]
    if not pending:
        return None

    from . import other_shore_forge as forge, fashan as fashan_mod
    materials: dict[str, int] = {}
    inventory: dict[str, int] = {}
    keys: list[str] = []
    era = prestige = fragments = 0
    for settlement in pending:
        for mid, amount in (settlement.get("materials") or {}).items():
            value = max(0, int(amount or 0))
            materials[str(mid)] = materials.get(str(mid), 0) + value
        local_inventory: dict[str, int] = {}
        key_names = set()
        for item in normalize_loot(settlement.get("items") or []):
            local_inventory[item["name"]] = local_inventory.get(item["name"], 0) + item["qty"]
            if item["kind"] in {"key", "unique"}:
                keys.extend([item["name"]] * item["qty"])
                key_names.add(item["name"])
        for row in normalize_loot(settlement.get("lost_common") or []):
            # The loss ledger is informational and never contributes to a payout.
            if row.get("qty", 0) < 0:
                raise ValueError("远征遗失物资数量无效")
        for name in settlement.get("keys") or []:
            if name:
                name = str(name)
                local_inventory[name] = local_inventory.get(name, 0) + 1
                keys.append(name)
                key_names.add(name)
        first = settlement.get("first_clear_item")
        if isinstance(first, Mapping):
            name = str(first.get("name") or "")
            amount = max(0, int(first.get("qty", first.get("quantity", 1)) or 0))
            # Legacy completion annotations only fill a missing run key; they do
            # not duplicate the current source run-bag key.
            present = local_inventory.get(name, 0)
            missing = max(0, amount - present) if name else 0
            if missing:
                local_inventory[name] = local_inventory.get(name, 0) + missing
                keys.extend([name] * missing)
                key_names.add(name)
        for name, amount in (settlement.get("inventory") or {}).items():
            local_inventory[str(name)] = max(
                local_inventory.get(str(name), 0), max(0, int(amount or 0)))
        for name, amount in local_inventory.items():
            inventory[str(name)] = inventory.get(str(name), 0) + amount
        era += max(0, int(settlement.get("era", 0) or 0))
        prestige += 3 if settlement.get("mode") == "forced" else 8
        fragments += int(bool(key_names))

    forge.add_materials(forge.ensure(doc), materials)
    era_gained = fashan_mod.add_era(doc, era) if era else 0
    doc.ext["other_shore_prestige"] = int(doc.ext.get("other_shore_prestige", 0) or 0) + prestige
    doc.ext["other_shore_fragments"] = int(doc.ext.get("other_shore_fragments", 0) or 0) + fragments
    personal = state_of(doc)
    claimed_ids = {str(row["settlement_id"]) for row in pending}
    personal["pending_rewards"] = [row for row in personal["pending_rewards"]
                                   if str(row.get("settlement_id") or "") not in claimed_ids]
    personal["claimed_settlements"] = list(dict.fromkeys(
        [*personal["claimed_settlements"], *sorted(claimed_ids)]))
    for star, run in list(personal["runs"].items()):
        if run.get("status") == "evacuated" and str(run.get("settlement_id") or "") in claimed_ids:
            personal["runs"].pop(star, None)
    save(doc, personal)
    claimed_rows = [settlement for settlement in state["settlements"].values()
                    if settlement.get("state") == "pending"
                    and str(settlement.get("player_id")) == uid
                    and str(settlement.get("settlement_id")) in claimed_ids]
    for settlement in claimed_rows:
        sid = str(settlement["settlement_id"])
        settlement.update({"state": "claimed", "claimed_at": float(now)})
        state["claims"][sid] = {"player_id": uid, "run_id": settlement.get("run_id"),
                                 "state": "claimed", "at": float(now),
                                 "operation_id": str(operation_id)}
    run = state["runs"].get(uid) or {}
    if run.get("status") == "evacuated" and str(run.get("settlement_id") or "") in claimed_ids:
        state["runs"].pop(uid, None)
    message = f"【彼岸远征战果领取】已结算 {len(claimed_rows)} 份战果。"
    if inventory:
        message += "\n纳戒：" + "、".join(f"{name}×{amount}" for name, amount in inventory.items())
    if materials:
        message += "\n旧档材料袋：" + "、".join(
            f"{forge.MATERIAL_NAMES.get(name, name)}×{amount}" for name, amount in materials.items())
    if era_gained:
        message += f"\n旧档纪元积累 +{era_gained}。"
    message += f"\n彼岸威望 +{prestige}、彼岸古史残章 +{fragments}。"
    record_operation(world, operation_id, uid, "expedition_claim", message, now,
                     settlements=sorted(claimed_ids))
    return {"replayed": False, "message": message, "items": materials,
            "inventory": inventory, "era": era_gained, "keys": keys}


def claim_source(doc: Any, world: dict[str, Any], now: float,
                 operation_id: str) -> tuple[bool, str, dict[str, int], int, list[str]]:
    plan = allocate_claim_rewards(world, doc, now, operation_id)
    if plan is None:
        return False, "没有待领取的远征战果。", {}, 0, []
    return (not plan["replayed"], plan["message"], plan["items"], plan["era"], plan["keys"])


def claim(doc: Any, world: dict[str, Any] | None = None,
          now: float | None = None, *, operation_id: str | None = None
          ) -> tuple[bool, str, dict[str, int], int, list[str]]:
    """Compatibility adapter; real handlers apply the full staged payout plan."""
    at = float(time.time() if now is None else now)
    target = world if isinstance(world, dict) else {}
    return claim_source(doc, target, at,
                        str(operation_id or f"claim:{doc.uid}:{int(at * 1000)}"))


def panel(doc: Any, world: Mapping[str, Any] | None = None) -> str:
    st = state_of(doc)
    world_expedition = ensure_shared_state(world) if isinstance(world, dict) else {}
    camps = (world_expedition.get("camps") or {}
             if isinstance(world, Mapping) else st.get("camps") or {})
    lines = ["--- 彼岸区域战役 ---"]
    shared_run = shared_run_of(world, str(doc.uid)) if isinstance(world, Mapping) else None
    for star_id in sorted(set(camps) | set((st.get("runs") or {}))
                          | ({str(shared_run.get("star_id"))} if shared_run else set())):
        camp = camps.get(star_id) or {"build": 0}
        if not isinstance(camp, Mapping) or int(camp.get("build", 0) or 0) <= 0:
            continue
        level = camp_level_of(int(camp.get("build", 0) or 0))
        profile = CAMP_LEVELS[level]
        normalized = dict(camp)
        normalized["level"] = level
        normalized["status"] = camp_status(camp, str(camp.get("status") or "active"))
        lines.append(f"前线营地 {star_id}：L{level}｜{normalized['status']}｜"
                     f"压力 {normalized.get('siege_stress', 0)}/{profile['resilience']}｜"
                     f"防御储备 {normalized.get('defense_reserve', 0)}/{profile['resilience']}")
    found = shared_run_view(world, doc) if isinstance(world, dict) else None
    found = found or _run_for_projection(st)
    if not found:
        lines.append("当前没有进行中的个人远征。")
        cleared = st.get("first_clears") or []
        if cleared:
            lines.append("已首通：" + "、".join(CAMPAIGN_BY_STAR[s]["name"] for s in cleared))
        lines.append("在真世界踏足战役大星后 #进入区域远征 星坐标 开启。")
        return "\n".join(lines)
    star, run = found
    campaign = CAMPAIGN_BY_STAR[star]
    idx = int(run.get("stage_index", 0) or 0)
    stages = campaign["stages"]
    chain_items = []
    for entry in CAMPAIGNS:
        participant = ((world_expedition.get("campaigns") or {}).get(entry["star"], {})
                       .get("participants", {}).get(str(doc.uid), {}))
        cleared = int(participant.get("clears", 0) or 0) > 0 or entry["star"] in (st.get("first_clears") or [])
        unlocked = campaign_unlocked(st, entry, world, str(doc.uid))[0]
        chain_items.append(f"{'已通' if cleared else '可战' if unlocked else '锁定'}·{entry['name']}")
    chain = " → ".join(chain_items)
    lines.append(f"【彼岸区域战役·{campaign['name']}】（{campaign['star']}）")
    if run.get("status") == "downed":
        lines.append("阶段：濒危，等待同星修士救援或 #彼岸强撤；营地不能治疗。")
    elif run.get("status") == "waiting_boss":
        boss = campaign["boss"]
        shared_boss = (((world_expedition.get("campaigns") or {}).get(star) or {})
                       .get("boss") or {}) if isinstance(world, Mapping) else {}
        current_hp = int(shared_boss.get("hp", boss["hp"]) or 0)
        max_hp = int(shared_boss.get("hp_max", boss["hp"]) or boss["hp"])
        lines.append(f"阶段：决战待发——区域首领【{boss['name']}】"
                     f"（血量 {_format_game_number(current_hp)}/{_format_game_number(max_hp)}）")
    elif idx >= len(stages) or run.get("status") in {"evac_ready", "evacuated"}:
        lines.append("阶段：战役已完成，等待撤离。" if run.get("status") == "evac_ready"
                     else "阶段：已撤离，等待领取战果。")
    else:
        lines.append(f"阶段：{idx + 1}/{len(stages)} {stages[idx]['name']}")
    camp = (shared_camp_state(world, star) if isinstance(world, dict)
            else camp_state(doc, star))
    level = camp_level_of(int(camp.get("build", 0) or 0))
    run["camp_build"] = int(camp.get("build", 0) or 0)
    reserve_cap = CAMP_LEVELS[level]["resilience"]
    lines.append(f"前线营地：L{level}｜建设 {run.get('camp_build', 0)}/60｜"
                 f"状态 {camp['status']}｜压力 {camp.get('siege_stress', 0)}/ {reserve_cap}｜"
                 f"防御储备 {camp.get('defense_reserve', 0)}/{reserve_cap}")
    lines.append("行囊：" + bag_summary(run, level))
    lines.append(f"沧澜主线：{chain}")
    lines.append("动作：#推进彼岸战役｜#建设前线营地｜#存放彼岸战利品｜"
                 "#救援彼岸修士 @道友｜#追回彼岸行囊｜#彼岸撤离｜#彼岸强撤｜#领取彼岸远征战果")
    return "\n".join(lines)
