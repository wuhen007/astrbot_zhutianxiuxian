"""Source-ordered named-place side events for original dungeon rounds.

This module only handles SecretPlaceplusTask.js:567-1330 and 1738-1815.
The malignant location blocks at 1331-1736 stay in dungeon_malignant.py; the
ordinary tier branch at 423-562 and winner-only discoveries in the victory
collector have separate owners.
"""

from __future__ import annotations

try:
    from ..infra.number_format import format_large_number as _format_game_number
except ImportError:
    from infra.number_format import format_large_number as _format_game_number
import math
from collections.abc import Mapping
from typing import Any

BEFORE_MALIGNANT = "before_malignant"
AFTER_MALIGNANT = "after_malignant"
UNIQUE_TECHNIQUES = frozenset({
    "皆字秘", "西皇经·道宫卷", "太皇经·化龙卷", "一气化三清",
    "万龙古经", "斗字秘", "天璇步法", "终极圣体秘术", "行字秘",
})
APTITUDES = (
    "无化如是", "生而愚痴", "天弃之人", "先天不足", "平庸之资",
    "超凡资质", "天纵之资", "旷世奇才", "绝世天骄", "万古无双", "无演无尽",
)
FORBIDDEN_TREASURE_TYPES = frozenset({
    "圆环之理", "圣体道胎", "圣体", "小成圣体", "大成圣体", "神慧者",
})


def _ext(doc: Any) -> dict[str, Any]:
    ext = getattr(doc, "ext", None)
    if not isinstance(ext, dict):
        ext = {}
        doc.ext = ext
    return ext


def _legacy(doc: Any) -> Mapping[str, Any]:
    value = _ext(doc).get("legacy_source")
    return value if isinstance(value, Mapping) else {}


def _original_extremes(doc: Any) -> list[str]:
    ext = _ext(doc)
    legacy = _legacy(doc)
    raw = ext.get("极境") if "极境" in ext else legacy.get("极境")
    if isinstance(raw, (list, tuple, set)):
        return [str(value) for value in raw]
    return []


def _has_source_extremes(doc: Any) -> bool:
    ext = _ext(doc)
    legacy = _legacy(doc)
    raw = ext.get("极境") if "极境" in ext else legacy.get("极境")
    return isinstance(raw, (list, tuple, set))


def _linggen(doc: Any) -> Mapping[str, Any]:
    ext = _ext(doc)
    root = ext.get("linggen")
    if isinstance(root, Mapping):
        return root
    old = _legacy(doc).get("灵根")
    return old if isinstance(old, Mapping) else {}


def _root_type(doc: Any) -> str:
    root = _linggen(doc)
    return str(root.get("type") or root.get("类型") or "")


def _root_name(doc: Any) -> str:
    root = _linggen(doc)
    return str(root.get("name") or root.get("名称") or "")


def _learned(doc: Any) -> list[str]:
    ext = _ext(doc)
    current = ext.get("gongfa")
    if isinstance(current, list):
        return current
    old = _legacy(doc).get("学习的功法")
    current = list(old) if isinstance(old, (tuple, set, list)) else []
    ext["gongfa"] = current
    return current


def _inventory_count(inventory: Mapping[str, Any], name: str) -> int:
    raw = inventory.get(name, 0)
    if isinstance(raw, Mapping):
        raw = raw.get("qty", raw.get("数量", raw.get("amount", raw.get("num", 0))))
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


SOURCE_NAJIE_CATEGORIES = (
    "丹药", "道具", "盒子", "仙宠口粮", "功法", "草药", "材料",
)


def _randint(rng: Any, low: int, high: int) -> int:
    if high <= low:
        return low
    return low + min(high - low, int(max(0.0, min(.999999999999, float(rng.random())))
                                 * (high - low + 1)))


def _sample(rng: Any, values: list[Any], count: int) -> list[Any]:
    """Injected-RNG sampling without replacement; source comparator shuffle is biased."""
    pool = list(values)
    limit = min(max(0, int(count)), len(pool))
    for index in range(limit):
        picked = index + _randint(rng, 0, len(pool) - index - 1)
        pool[index], pool[picked] = pool[picked], pool[index]
    return pool[:limit]


def _inventory_rows(inventory: Mapping[str, Any], item_lookup=None
                    ) -> list[tuple[str, int, str]]:
    """Read original category arrays or normalized name→quantity snapshots."""
    rows: list[tuple[str, int, str]] = []
    for key, raw in inventory.items():
        if isinstance(raw, (list, tuple)):
            for entry in raw:
                if not isinstance(entry, Mapping):
                    continue
                name = str(entry.get("name", entry.get("名称", "")) or "").strip()
                amount = _inventory_count({name: entry}, name)
                if name and amount > 0:
                    # Original Najie bucket is authoritative, including rare categories.
                    rows.append((name, amount, str(key)))
            continue
        name = str(key)
        if isinstance(raw, Mapping) and raw.get("name", raw.get("名称")):
            name = str(raw.get("name", raw.get("名称")) or name).strip()
        amount = _inventory_count({name: raw}, name)
        if amount <= 0:
            continue
        category = ""
        if isinstance(raw, Mapping):
            category = str(raw.get("class") or raw.get("category") or "")
        if not category and item_lookup is not None:
            getter = item_lookup.get if isinstance(item_lookup, Mapping) else item_lookup
            definition = getter(name) if callable(getter) else None
            if isinstance(definition, Mapping):
                category = str(definition.get("class") or "")
        rows.append((name, amount, category))
    return rows


def _mijing_level(doc: Any) -> int:
    """Current route level, preferring the migrated current value over import snapshot."""
    from . import extra_cultivation

    ext = _ext(doc)
    track = ext.get("extra_cultivation")
    selected = track.get("selected_track") if isinstance(track, Mapping) else None
    overrides = track.get("overrides") if isinstance(track, Mapping) else None
    overridden = selected == "mijing" or bool(
        isinstance(overrides, Mapping) and overrides.get("mijing"))
    legacy = _legacy(doc)
    if "mijinglevel_id" in legacy and not overridden:
        try:
            return max(1, int(float(legacy.get("mijinglevel_id") or 1)))
        except (TypeError, ValueError, OverflowError):
            pass
    return extra_cultivation.level_of(doc, "mijing")


def _source_player_flag(doc: Any, name: str) -> Any:
    ext = _ext(doc)
    legacy = _legacy(doc)
    return ext[name] if name in ext else legacy.get(name)


def _source_innate_extreme_proxy(doc: Any) -> bool:
    """Existing Supreme-route fallback when source innate-extreme data is absent."""
    from . import supreme
    return (int(getattr(doc, "realm_index", 0) or 0) >= supreme.NIRVANA_REALM
            and int(getattr(doc, "physique_index", 0) or 0) >= supreme.NIRVANA_PHYSIQUE)


def _has(inventory: Mapping[str, Any], name: str) -> bool:
    return _inventory_count(inventory, name) > 0


def _add_item(items: dict[str, int], name: str, amount: int = 1) -> None:
    if amount:
        items[name] = items.get(name, 0) + int(amount)
        if not items[name]:
            del items[name]


def _unique_claims(world: Any) -> dict[str, str]:
    if not isinstance(world, dict):
        return {}
    claims = world.get("dungeon_location_unique_techniques")
    if not isinstance(claims, dict):
        claims = {}
        world["dungeon_location_unique_techniques"] = claims
    return claims


def _has_technique(doc: Any, world: Any, name: str) -> bool:
    if name not in UNIQUE_TECHNIQUES:
        return name in _learned(doc)
    owner = _unique_claims(world).get(name)
    return name in _learned(doc) or bool(owner and owner != str(getattr(doc, "uid", "")))


def _learn_technique(doc: Any, world: Any, name: str,
                     items: dict[str, int], notes: list[str]) -> bool:
    learned = _learned(doc)
    claims = _unique_claims(world)
    owner = claims.get(name)
    if name in learned or (owner and owner != str(getattr(doc, "uid", ""))):
        if name in UNIQUE_TECHNIQUES:
            notes.append(f"【{name}】传承已有归属，未能再次习得。")
        return False
    if name not in learned:
        learned.append(name)
    if isinstance(world, dict) and name in UNIQUE_TECHNIQUES:
        claims[name] = str(getattr(doc, "uid", ""))
    notes.append(f"你参悟传承，习得《{name}》。")
    return True


def _set_story_character(doc: Any, name: str, now: float, favor: int,
                         event: str) -> dict[str, Any]:
    from . import story_npc

    state = story_npc.state_of(doc)
    character = story_npc._unlock(state, name, now, favor, event)
    doc.ext["story"] = state
    return character


def _import_story_character(doc: Any, name: str) -> dict[str, Any] | None:
    """Project a reachable imported source story record into the live model."""
    old = _legacy_character(doc, name)
    if not old:
        return None
    from . import story_npc

    state = story_npc.state_of(doc)
    character = story_npc._c(state, name)
    character["met"] = True
    character["favor"] = max(0, int(old.get("好感度", 0) or 0))
    character["unlock_ts"] = float(old.get("解锁时间", 0) or 0)
    events = old.get("事件记录")
    character["events"] = [str(event) for event in events][-12:] if isinstance(events, list) else []
    character["relation"] = story_npc.relation_of(name, character["favor"])
    doc.ext["story"] = state
    return character


def _has_met(doc: Any, name: str) -> bool:
    people = _ext(doc).get("story")
    characters = people.get("chars") if isinstance(people, Mapping) else None
    entry = characters.get(name) if isinstance(characters, Mapping) else None
    if isinstance(entry, Mapping) and entry.get("met"):
        return True
    return _import_story_character(doc, name) is not None


def _legacy_character(doc: Any, name: str) -> Mapping[str, Any] | None:
    entries = _legacy(doc).get("剧情人物")
    if not isinstance(entries, list):
        return None
    return next((entry for entry in entries
                 if isinstance(entry, Mapping) and (entry.get(name) or entry.get("名号") == name)), None)


def _madoka(doc: Any) -> bool:
    try:
        from . import suiyun
        return bool(suiyun.effects(doc).get("madoka"))
    except (AttributeError, TypeError, ValueError):
        return False


def _meet_liushen_again(doc: Any, rng: Any) -> list[str]:
    from . import story_npc

    state = story_npc.state_of(doc)
    character = state.setdefault("chars", {}).get("柳神")
    if not isinstance(character, dict):
        return []
    roll = float(rng.random())
    if roll < .3:
        text, gain = "柳神指点修行，极境非终点，大道仍在前方。", 5
    elif roll < .6:
        text, gain = "柳神讲述上古秘辛，界海曾有仙王喋血，天地崩裂。", 3
    else:
        return ["石村柳枝轻摇，生命精气滋养肉身。"]
    character["favor"] = max(0, int(character.get("favor", 0) or 0)) + gain
    story_npc._event(character, f"石村再遇，好感+{gain}")
    doc.ext["story"] = state
    return [f"{text}（好感度 +{gain}）"]


def _before_malignant(doc: Any, place: str, now: float, rng: Any,
                      inventory: Mapping[str, Any], items: dict[str, int],
                      notes: list[str], world: Any, plane_name: str | None,
                      item_lookup=None
                      ) -> dict[str, int]:
    """Source SecretPlaceplusTask.js:567-1330, including exact gates and order."""
    ext = _ext(doc)
    legacy = _legacy(doc)
    root_type = _root_type(doc)
    learned = _learned(doc)
    resources = {"exp": 0, "xueqi": 0}

    if place == "太玄门":
        roll = float(rng.random())
        if not _has(inventory, "菩提子"):
            notes.append("拙峰九秘道痕隐现，需持有菩提子方可参悟。")
        elif roll < .05:
            if _has_technique(doc, world, "皆字秘"):
                notes.append("拙峰道痕已被他人参透，皆字秘真义不再显化。")
            else:
                _learn_technique(doc, world, "皆字秘", items, notes)
        else:
            notes.append("菩提道韵勾动拙峰石壁，九秘真义未能显化。")

    if place == "瑶池旧址":
        roll = float(rng.random())
        if not _has(inventory, "菩提子"):
            notes.append("西皇母遗刻隐现，需持有菩提子方可参悟。")
        elif roll < .05:
            if _has_technique(doc, world, "西皇经·道宫卷"):
                notes.append("瑶池道宫卷传承已有归属，不可复得。")
            else:
                _learn_technique(doc, world, "西皇经·道宫卷", items, notes)
        else:
            notes.append("仙泪绿金映照万古道痕，西皇经真义未能显化。")

    if place == "大夏祖庙":
        roll = float(rng.random())
        if not _has(inventory, "龙纹黑金残块"):
            notes.append("太皇剑意蛰伏，需持有龙纹黑金残块方可引动。")
        elif roll < .05:
            if _has_technique(doc, world, "太皇经·化龙卷"):
                notes.append("太皇经·化龙卷传承已有归属。")
            else:
                _learn_technique(doc, world, "太皇经·化龙卷", items, notes)
            _add_item(items, "龙纹黑金残块", -1)
        else:
            notes.append("龙纹黑金引动太皇剑意，皇道经文拒绝传承。")

    settlement_plane = str(plane_name or "")

    if place == "紫薇星域" and _has(inventory, "道德经残页"):
        if _has_technique(doc, world, "一气化三清"):
            notes.append("八景宫传承已有归属，道德经残页化光而逝。")
        elif float(rng.random()) < .05:
            _learn_technique(doc, world, "一气化三清", items, notes)
        else:
            notes.append("道德经残页引动八景宫阵纹，阴阳逆乱，传承未成。")
        _add_item(items, "道德经残页", -1)
    elif place == "紫薇星域":
        notes.append("八景宫道痕拒绝未持道德经残页者入内。")

    if place == "万龙巢" and root_type == "妖体":
        roll = float(rng.random())
        if roll < .05:
            if _has_technique(doc, world, "万龙古经"):
                notes.append("万龙古经真义已择主，龙族道统未再显化。")
            else:
                _learn_technique(doc, world, "万龙古经", items, notes)
        elif roll < .3:
            _learn_technique(doc, world, "龙皇印", items, notes)
        else:
            notes.append("万龙巢龙气翻涌，妖血引来太古王族试炼。")
            if float(rng.random()) < .3:
                _add_item(items, "真龙精血")
                notes.append("获得【真龙精血】×1。")
    elif place == "万龙巢":
        notes.append("万龙巢龙威压境，非妖体难窥皇道传承。")

    if place == "瑞泽云海":
        roll = float(rng.random())
        if _has(inventory, "白毫"):
            if roll < .02:
                legacy_source = ext.get("legacy_source")
                player_pet = (legacy_source.get("仙宠")
                              if isinstance(legacy_source, Mapping) else None)
                if isinstance(player_pet, dict):
                    player_pet["制符成功率"] = max(
                        0.0, float(player_pet.get("制符成功率", 0) or 0)) + .02
                else:
                    # Active inventory pet structure is an imported legacy payload.
                    pet = ext.get("pet") if isinstance(ext.get("pet"), dict) else {}
                    if str(pet.get("type") or "") == "制符":
                        pet["制符成功率"] = max(
                            0.0, float(pet.get("制符成功率", 0) or 0)) + .02
                    else:
                        pet["制符成功率"] = max(
                            0.0, float(pet.get("制符成功率", 0) or 0)) + .02
                    # This is the source player field used by the pet switch/level
                    # routines; preserve it in the actor overlay for commit.
                    abilities = pet.get("附加能力")
                    abilities = list(abilities) if isinstance(abilities, list) else []
                    pet["附加能力"] = abilities
                    ext["pet"] = pet
                    ext["制符成功率"] = max(
                        0.0, float(ext.get("制符成功率", 0) or 0)) + .02
                notes.append("白泽祖灵赐福，制符成功率永久 +2%。")
        elif roll < .04:
            _add_item(items, "白毫")
            notes.append("瑞泽云海白泽现世，获得仙宠【白毫】×1。")
        elif roll < .08:
            notes.append("云海中白泽幼兽现身又隐去，道缘未至。")

    # Source 古地府劫 occurs after 瑞泽云海 and before 张五爷.
    has_underworld = bool(_source_player_flag(doc, "古地府"))
    if (plane_name == "遮天位面" and has_underworld and root_type == "圣体"
            and _mijing_level(doc) < 14
            and float(rng.random()) < .3):
        _ancient_underworld_penalty(doc, rng, inventory, items, notes, item_lookup)

    if settlement_plane == "遮天位面":
        roll = float(rng.random())
        if roll < .01 and not _has_met(doc, "张五爷"):
            _set_story_character(doc, "张五爷", now, 0, "荒古禁地初遇")
            _add_item(items, "源师转职凭证")
            notes.append("荒古禁地边缘遇见张五爷，获得【源师转职凭证】×1。")

    if place == "荒古禁地" and (root_type in FORBIDDEN_TREASURE_TYPES or _madoka(doc)):
        roll = float(rng.random())
        luck = _number(ext.get("luck", legacy.get("幸运", 0)))
        adjusted = roll * luck if roll < luck else roll
        if adjusted < .005:
            _add_item(items, "三世铜棺")
            _add_item(items, "真龙之血")
            notes.append("发现三世铜棺与【真龙之血】×1。")
        if adjusted < .015:
            _add_item(items, "悟道古茶树幼苗")
            notes.append("发现【悟道古茶树幼苗】×1。")
        if .02 <= adjusted < .025:
            _add_item(items, "圣山神果")
            notes.append("发现【圣山神果】×1。")
        if .03 <= adjusted < .035:
            _add_item(items, "不死神泉")
            notes.append("发现【不死神泉】×1。")

    if place == "北斗星紫山" and (root_type in FORBIDDEN_TREASURE_TYPES or _madoka(doc)):
        roll = float(rng.random())
        if roll < .05:
            _add_item(items, "源天书")
            notes.append("紫山禁制开启，获得【源天书】×1。")
            if _has_technique(doc, world, "斗字秘"):
                notes.append("神王姜太虚已将斗字秘传于他人。")
            else:
                _learn_technique(doc, world, "斗字秘", items, notes)

    if settlement_plane == "遮天位面":
        roll = float(rng.random())
        aptitude = _aptitude_name(doc)
        aptitude_index = APTITUDES.index(aptitude) if aptitude in APTITUDES else -1
        unique_step_known = _has_technique(doc, world, "天璇步法")
        if aptitude_index >= 6 and not unique_step_known:
            chance = .002 + (aptitude_index - 3) * .025
            if roll < chance:
                _learn_technique(doc, world, "天璇步法", items, notes)
            elif roll < .01:
                notes.append("感知到涉及时空的残缺道韵，需天纵之资以上方可参悟。")
        elif (aptitude_index < 6 or unique_step_known) and roll < .01:
            notes.append("感知到涉及时空的残缺道韵，需天纵之资以上方可参悟。")

    if (place == "荧惑古星"
            and not ext.get("火星圣体道痕", legacy.get("火星圣体道痕"))):
        if float(rng.random()) < .1:
            ext["火星圣体道痕"] = 1
            notes.append("荧惑古星五色祭坛苏醒，获得【火星圣体道痕】。")

    if place == "霸体祖星":
        baptized = bool(ext.get("霸体祖星洗礼", legacy.get("霸体祖星洗礼")))
        if root_type != "小成霸体":
            notes.append("霸体祖星法则拒绝非小成霸体血脉进入祖地。")
        elif baptized:
            notes.append("霸体祖星洗礼已完成。")
        else:
            ext["霸体祖星洗礼"] = 1
            bonuses = ext.setdefault("tribulation_bonus", {})
            if not isinstance(bonuses, dict):
                bonuses = {}
                ext["tribulation_bonus"] = bonuses
            for key in ("atk", "defense", "hp"):
                bonuses[key] = int(bonuses.get(key, 0) or 0) + 5_000_000_000
            doc.exp = max(0, int(getattr(doc, "exp", 0) or 0) + 50_000_000)
            ext["xueqi"] = max(0, int(ext.get("xueqi", 0) or 0) + 50_000_000)
            resources["exp"] += 50_000_000
            resources["xueqi"] += 50_000_000
            from . import zhengdao
            zhengdao.clear(doc, "霸体祖星洗礼", now)
            for name in ("苍穹霸印", "霸血焚天诀"):
                if name not in learned:
                    learned.append(name)
            notes.append("霸体祖星赐下古祖洗礼：攻防血各 +5,000,000,000，修为/血气各 +50,000,000，道伤归零。")

    if settlement_plane == "遮天位面" and place == "圣崖":
        _saint_cliff_techniques(doc, inventory, rng, world, items, notes)

    return resources


def _aptitude_name(doc: Any) -> str:
    ext = _ext(doc)
    raw = ext.get("aptitude")
    if isinstance(raw, Mapping):
        name = str(raw.get("name") or "")
    else:
        name = str(raw or ext.get("天资等级") or _legacy(doc).get("天资等级") or "")
    if not name:
        treasure = ext.get("daotreasure")
        if isinstance(treasure, Mapping):
            name = str(treasure.get("aptitude") or "")
    return "无演无尽" if name == "岁云" else name


def _has_saint_body(doc: Any) -> bool:
    return _root_type(doc) in {"小成圣体", "大成圣体"}


def _saint_cliff_techniques(doc: Any, inventory: Mapping[str, Any], rng: Any,
                            world: Any, items: dict[str, int], notes: list[str]) -> None:
    """Source Saint Cliff terminal inheritance gates, rolls and unique claims."""
    ext = _ext(doc)
    legacy = _legacy(doc)
    world = world if isinstance(world, Mapping) else {}
    if not _has_saint_body(doc):
        return
    aptitude = _aptitude_name(doc)
    if (ext.get("火星圣体道痕", legacy.get("火星圣体道痕"))
            and _has(inventory, "菩提子")
            and not _has_technique(doc, world, "终极圣体秘术")):
        if float(rng.random()) < .95:
            _learn_technique(doc, world, "终极圣体秘术", items, notes)
        else:
            notes.append("圣崖圣体传承显化，道缘未至。")
    elif not ext.get("火星圣体道痕", legacy.get("火星圣体道痕")):
        notes.append("圣崖大成圣体残尸显露奥秘，仍缺荧惑古星的火星圣体道痕。")
    elif not _has(inventory, "菩提子"):
        notes.append("圣血道痕隐现，需持有菩提子方可参悟终极圣体秘术。")
    elif _has_technique(doc, world, "终极圣体秘术"):
        notes.append("终极圣体秘术传承已有归属。")

    if _has(inventory, "菩提子"):
        aptitude_bonus = .05 if aptitude == "万古无双" else .03 if aptitude == "旷世奇才" else 0.0
        if float(rng.random()) < .02 + aptitude_bonus:
            claims = _unique_claims(world)
            if _has_technique(doc, world, "行字秘"):
                notes.append("行字秘道统已择主，圣崖时空道痕消散。")
            else:
                learned = _learned(doc)
                if "天璇步法" in learned:
                    learned[:] = [name for name in learned if name != "天璇步法"]
                    notes.append("天璇步法归于行字秘真义，旧残篇已移除。")
                if claims.get("天璇步法") == str(getattr(doc, "uid", "")):
                    claims.pop("天璇步法", None)
                _learn_technique(doc, world, "行字秘", items, notes)
        else:
            notes.append("菩提子映照圣血与光阴道痕，行字秘真义未能显化。")
    else:
        notes.append("圣崖时空奥义隐现，需持有菩提子方有机会参悟行字秘。")


def _after_malignant(doc: Any, now: float, rng: Any,
                     items: dict[str, int], notes: list[str]) -> dict[str, int]:
    """Source 石村 event at SecretPlaceplusTask.js:1738-1815."""
    from . import story_npc

    source_extremes = _has_source_extremes(doc)
    if source_extremes:
        has_blood_extreme = "2" in _original_extremes(doc)
    else:
        has_blood_extreme = _source_innate_extreme_proxy(doc)
    ext = _ext(doc)
    people = story_npc.state_of(doc)
    known = people.get("chars", {}).get("柳神")
    gained = {"exp": 0, "xueqi": 0}
    if not has_blood_extreme:
        notes.append("石村村口柳树桩沉寂；需达到搬血极境才能唤醒柳神。")
        return gained
    if not isinstance(known, Mapping) or not known.get("met"):
        old_character = _legacy_character(doc, "柳神")
        if old_character:
            state = story_npc.state_of(doc)
            character = story_npc._c(state, "柳神")
            character["met"] = True
            character["favor"] = max(0, int(old_character.get("好感度", 0) or 0))
            character["unlock_ts"] = float(old_character.get("解锁时间", now) or now)
            character["events"] = list(old_character.get("事件记录") or [])[-12:]
            doc.ext["story"] = state
            notes.append("石村柳神旧档关系已沿用。")
            if source_extremes:
                return gained
        if not known or not known.get("met"):
            character = _set_story_character(doc, "柳神", now, 0, "搬血极境得赏识")
            amount = max(0, int(math.floor(max(0, int(getattr(doc, "exp", 0) or 0)) * .1)))
            doc.exp = max(0, int(getattr(doc, "exp", 0) or 0) + amount)
            gained["exp"] = amount
            character["relation"] = 1
            notes.append(f"石村柳神初次赐福，修为 +{_format_game_number(amount)}，剧情人物关系已建立。")
            return gained
    notes.extend(_meet_liushen_again(doc, rng))
    return gained


def malignant_location_inventory(inventory: Mapping[str, Any], items: Mapping[str, int]
                                ) -> dict[str, int]:
    """Inventory view after already staged signed event deltas, for later loss rolls."""
    result = {str(name): _inventory_count(inventory, str(name)) for name in inventory}
    for name, amount in items.items():
        result[str(name)] = max(0, result.get(str(name), 0) + int(amount or 0))
    return result


def _ancient_underworld_penalty(doc: Any, rng: Any, inventory: Mapping[str, Any],
                                items: dict[str, int], notes: list[str],
                                item_lookup=None) -> None:
    """Source SecretPlaceplusTask.js:832-945; signed losses are staged with the player."""
    ext = _ext(doc)
    legacy = _legacy(doc)
    root_type = _root_type(doc)
    if not (_source_player_flag(doc, "古地府") and root_type == "圣体"
            and _mijing_level(doc) < 14):
        return
    ext["hp"] = 0
    rows = _inventory_rows(inventory, item_lookup)
    saint_names = [(name, quantity) for name, quantity, category in rows
                   if category == "材料"
                   and any(token in name for token in ("圣血", "金身", "圣骨"))]
    if saint_names:
        for name, amount in saint_names:
            _add_item(items, name, -amount)
        notes.append("古地府圣体劫：气血归零，优先收缴所有圣血/金身/圣骨材料。")
        return

    selected_categories = _sample(
        rng, list(SOURCE_NAJIE_CATEGORIES), _randint(rng, 2, 4))
    losses = 0
    for category in selected_categories:
        candidates = [(name, quantity) for name, quantity, item_category in rows
                      if item_category == category]
        if not candidates:
            continue
        for name, amount in _sample(rng, candidates, _randint(rng, 1, 3)):
            lost = min(amount, max(1, math.floor(amount * (.3 + rng.random() * .5))))
            _add_item(items, name, -lost)
            losses += lost
    notes.append(f"古地府圣体劫：气血归零，洗劫纳戒物品共 {losses} 件。")


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return float(default)
    return result if math.isfinite(result) else float(default)


def apply_dungeon_location_events(
    doc: Any,
    place: str,
    now: float,
    rng: Any,
    inventory: Mapping[str, Any],
    item_lookup=None,
    *,
    plane_name: str | None = None,
    loot: Mapping[str, Any] | None = None,
    raw_won: bool = False,
    world: Any = None,
    phase: str = BEFORE_MALIGNANT,
) -> dict[str, Any]:
    """Apply one source phase to staged state and return already-applied gains.

    Call once before and once after `dungeon_malignant.apply_dungeon_malignant`.
    Events are source pre-raw-A/B hooks: `raw_won` is accepted for the shared
    round callback contract, but the named-place events themselves run on both
    raw outcomes. `resource_delta` is audit metadata; doc.exp/xueqi are already
    changed and the caller must not add those values again.
    """
    del loot, raw_won
    location = str(place or "").strip()
    bag = inventory if isinstance(inventory, Mapping) else {}
    items: dict[str, int] = {}
    notes: list[str] = []
    if phase == BEFORE_MALIGNANT:
        resources = _before_malignant(
            doc, location, float(now), rng, bag, items, notes, world,
            plane_name, item_lookup)
    elif phase == AFTER_MALIGNANT:
        resources = (_after_malignant(doc, float(now), rng, items, notes)
                     if location == "石村" else {"exp": 0, "xueqi": 0})
    else:
        return {"applied": False, "items": {},
                "resource_delta": {"exp": 0, "xueqi": 0}, "notes": []}
    return {"applied": True, "items": items,
            "resource_delta": resources, "notes": notes}
