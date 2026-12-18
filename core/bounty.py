"""NPC 与玩家托管悬赏 / 江湖传闻（W24-F2）——纯规则接口。

- #悬赏目标：确定性生成 3 名悬赏对象（赏金随权柄），24h 刷新。
- #刺杀目标 名：需侠客 + 侠客令 ×1；成功获赏金，失败气血归一。
- #江湖传闻：每日随机 3 条（文案 flavor，无实际效果）。
- 玩家悬赏：发布者先托管，侠客讨伐后领取；失败时退回发布者。
- shortcut：赏金榜（全服排行）未搬；刺杀与讨恶共享冷却。
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import random
import time
from typing import Any, Mapping

from .player import PlayerDoc

BOUNTY_NAMES = ("血手人屠", "夺魄书生", "九幽妖僧", "碎骨狂魔", "千面贼王", "焚天老祖")
RUMORS = (
    "听说有人在雾海市看到了已经死去的宗主。",
    "灵市丹鼎阁的股价昨天翻了一倍——有人提前知道消息。",
    "上古战场又出宝物了，据说连大能都去凑热闹。",
    "有人在凡间捡到了一枚戒指，里面的老爷爷教他修炼。",
    "万宝楼掌柜失踪了三天，回来后什么都不说。",
    "天骄榜第一的金翅小鹏王又突破了，赏金翻了一倍。",
    "有一对道侣在世界树下双修，被巡界司罚款了。",
    "听说五色祭坛可以在不记坐标的情况下去遮天。",
    "有人在无尽劫境里遇见了上一世的自己。",
    "某宗门的护山神兽半夜偷偷去隔壁宗门偷菜。",
)

PLAYER_BOUNTY_MIN = 10_000_000


def player_bounty_rows(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = state.get("player_bounties") if isinstance(state.get("player_bounties"), list) else []
    return [dict(row) for row in rows if isinstance(row, Mapping)
            and row.get("status", "open") == "open"]


def post_player_bounty(doc: PlayerDoc, state: dict[str, Any], target_uid: str,
                       reward: int, now: float) -> tuple[bool, str]:
    """托管玩家悬赏；发布者不能悬赏自己，且需满足最低金额。"""
    target_uid, reward = str(target_uid or ""), int(reward or 0)
    if not target_uid or target_uid == str(doc.uid):
        return False, "不能悬赏自己。"
    if reward < PLAYER_BOUNTY_MIN:
        return False, f"玩家悬赏至少 {_format_game_number(PLAYER_BOUNTY_MIN)} 灵石。"
    if reward > int(doc.stones):
        return False, f"灵石不足：悬赏需 {_format_game_number(reward)}，当前 {_format_game_number(int(doc.stones))}。"
    rows = state.setdefault("player_bounties", [])
    if not isinstance(rows, list):
        rows = state["player_bounties"] = []
    doc.stones = int(doc.stones) - reward
    rows.append({"id": f"{int(now * 1000)}-{len(rows) + 1}", "issuer_uid": str(doc.uid),
                 "issuer_name": str(doc.name or doc.uid[:8]), "target_uid": target_uid,
                 "target_name": "", "reward": reward, "created_at": float(now), "status": "open"})
    return True, ""


def resolve_player_bounty(state: dict[str, Any], bounty_id: str, hunter_uid: str,
                          hunter_won: bool) -> tuple[bool, dict[str, Any] | None, str]:
    """移除已认领悬赏；由 handler 在同一事务中完成发奖或退款。"""
    rows = state.get("player_bounties") if isinstance(state.get("player_bounties"), list) else []
    index = next((i for i, row in enumerate(rows)
                  if isinstance(row, Mapping) and str(row.get("id")) == str(bounty_id)
                  and row.get("status", "open") == "open"), -1)
    if index < 0:
        return False, None, "这份悬赏已被处理或撤下。"
    row = dict(rows[index])
    if str(row.get("target_uid")) == str(hunter_uid):
        return False, None, "不能讨伐自己。"
    rows.pop(index)
    return True, row, ("hunter_won" if hunter_won else "refund")


def cancel_player_bounty(state: dict[str, Any], bounty_id: str) -> dict[str, Any] | None:
    """移除参与者档案失联的悬赏，供 handler 原子退款。"""
    rows = state.get("player_bounties") if isinstance(state.get("player_bounties"), list) else []
    index = next((i for i, row in enumerate(rows)
                  if isinstance(row, Mapping) and str(row.get("id")) == str(bounty_id)
                  and row.get("status", "open") == "open"), -1)
    if index < 0:
        return None
    return dict(rows.pop(index))


def bounty_pool(uid: str, day_key: str, auth: int) -> list[dict[str, Any]]:
    """确定性生成 3 名悬赏对象（赏金随权柄增长）。"""
    rng = random.Random(f"bounty:{uid}:{day_key}")
    names = rng.sample(list(BOUNTY_NAMES), min(3, len(BOUNTY_NAMES)))
    out = []
    for i, n in enumerate(names):
        power = max(1, auth - 2 + i + rng.randint(-1, 1))
        bounty = int(15_000 * (1.2 + 0.02 * auth) * (1 + 0.4 * i))
        out.append({"name": n, "power": power, "bounty": bounty})
    return out


def bounty_text(doc: PlayerDoc, day_key: str, slot: int) -> tuple[str, list[dict]]:
    auth = max(1, int(getattr(doc, "realm_index", 0) or 0))
    pool = bounty_pool(str(doc.uid), day_key, auth)
    lines = ["--- 悬赏榜（今日）---"]
    for v in pool:
        lines.append(f"· {v['name']}｜险度 {v['power']}｜赏金 {_format_game_number(v['bounty'])} 灵石")
    lines.append("刺杀：#刺杀目标 名字（侠客，侠客令×1）")
    return "\n".join(lines), pool


def assassinate(doc: PlayerDoc, inv: Mapping[str, int], name: str,
                day_key: str, slot: int, now: float, rng: random.Random,
                ) -> tuple[bool, str, dict[str, int]]:
    """#刺杀目标 名：侠客 + 侠客令，胜获赏金，败气血归一。"""
    if doc.ext.get("occupation") != "侠客":
        return False, "唯有侠客可刺杀（#转职 侠客）。", {}
    if int((inv or {}).get("侠客令", 0) or 0) < 1:
        return False, "刺杀需【侠客令】×1。", {}
    auth = max(1, int(getattr(doc, "realm_index", 0) or 0))
    pool = bounty_pool(str(doc.uid), day_key, auth)
    target = next((v for v in pool if v["name"] == (name or "").strip()), None)
    if target is None:
        return False, "今日悬赏榜上并无此人——#悬赏目标。", {}
    chance = max(0.15, min(0.95, 0.60 + (auth - target["power"]) * 0.05))
    if rng.random() >= chance:
        ext = getattr(doc, "ext", None)
        if isinstance(ext, dict):
            ext["hp"] = 1
        return True, (f"【刺杀失败 · {target['name']}】对方早有防备——气血归一！"
                      f"（成功率 {chance:.0%}）侠客令已耗。"), {"侠客令": -1}
    bounty = target["bounty"]
    doc.stones = int(getattr(doc, "stones", 0) or 0) + bounty
    return True, (f"【刺杀成功 · {target['name']}】暗影中的一刀终结了罪恶——\n"
                  f"灵石 +{_format_game_number(bounty)}（成功率 {chance:.0%}）。"), {"侠客令": -1}


def rumors_text(day_key: str, rng_seed: str = "") -> str:
    rng = random.Random(f"rumor:{day_key}:{rng_seed}")
    picks = rng.sample(list(RUMORS), min(3, len(RUMORS)))
    return "\n".join(["--- 江湖传闻 ---"] + [f"· {r}" for r in picks])
