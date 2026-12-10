"""原版 apps/Garden/Garden.js 药园语义：等级作物表、共享成熟度、拔苗 30 分钟推进."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.player import PlayerDoc
from core import sect_extra


NOW = 1_700_000_000.0


def _member(uid: str = "m1") -> PlayerDoc:
    return PlayerDoc(uid=uid, name="弟子", ext={})


def test_new_garden_follows_sect_level_crop_table():
    state: dict = {}
    garden, changed = sect_extra.ensure_garden(state, 3, NOW, "m1")

    assert changed and garden["level"] == 3
    assert [c["name"] for c in garden["crops"]] == ["凝血草", "掣电树", "小吉祥草"]
    # 原版 new_Garden 写入 start_time=now、ts 为成熟天数
    assert [c["ts"] for c in garden["crops"]] == [1, 2, 3]
    assert all(c["start_time"] == NOW for c in garden["crops"])
    assert garden["crops"][1]["ready_at"] == NOW + 2 * 86400


def test_level_above_six_caps_at_six_crops():
    garden, _ = sect_extra.ensure_garden({}, 9, NOW, "m1")
    assert len(garden["crops"]) == 6
    assert garden["crops"][-1]["name"] == "龙火"


def test_legacy_garden_migrates_millisecond_start_time():
    legacy = {"药园等级": 4, "作物": [
        {"name": "凝血草", "start_time": 1_600_000_000_000, "ts": 1, "desc": "源档草",
         "who_plant": "old"},
        {"name": "大吉祥草", "start_time": 1_600_000_000_000, "ts": 7},
    ]}
    state = {"legacy_source": {"药园": legacy}}

    garden, changed = sect_extra.ensure_garden(state, 4, NOW, "m1")

    assert changed and garden["migrated_from_legacy"] is True
    first = garden["crops"][0]
    assert first["start_time"] == 1_600_000_000
    assert first["ready_at"] == 1_600_000_000 + 86400
    assert first["desc"] == "源档草"
    second = garden["crops"][1]
    assert second["ts"] == 7 and second["desc"] == "大吉祥草的护佑"
    assert state["legacy_source"]["药园"] is legacy      # 源档不被改写


def test_legacy_level_mismatch_regenerates_like_new_garden():
    state = {"legacy_source": {"药园": {"药园等级": 2, "作物": [
        {"name": "凝血草", "start_time": 1_600_000_000_000, "ts": 1},
    ]}}}

    garden, changed = sect_extra.ensure_garden(state, 4, NOW, "m1")

    assert changed
    assert "migrated_from_legacy" not in garden
    assert [c["name"] for c in garden["crops"]] == [
        "凝血草", "掣电树", "小吉祥草", "大吉祥草"]
    assert all(c["start_time"] == NOW for c in garden["crops"])


def test_uproot_nudges_thirty_minutes_then_shares_member_cd():
    state: dict = {}
    doc = _member()
    sect_extra.ensure_garden(state, 3, NOW, doc.uid)
    ready_before = state["herb_garden"]["crops"][0]["ready_at"]

    ok, msg, delta = sect_extra.uproot(doc, state, "凝血草", NOW, 3)

    assert ok and delta == {}
    assert "增加1800000成熟度" in msg
    assert state["herb_garden"]["crops"][0]["ready_at"] == ready_before - 1800
    assert doc.ext["sect_garden_at"] == NOW

    ok, msg, _ = sect_extra.uproot(doc, state, "凝血草", NOW + 60, 3)
    assert not ok and "cd:" in msg
    other = _member("m2")
    ok, msg, _ = sect_extra.uproot(other, state, "凝血草", NOW + 60, 3)
    assert ok and "增加1800000成熟度" in msg       # 成熟度宗门共享，CD 按人
    assert state["herb_garden"]["crops"][0]["ready_at"] == ready_before - 3600


def test_uproot_mature_harvests_one_and_restarts_growth():
    state: dict = {}
    doc = _member()
    sect_extra.ensure_garden(state, 3, NOW, doc.uid)
    crop = state["herb_garden"]["crops"][0]
    crop["ready_at"] = NOW

    ok, msg, delta = sect_extra.uproot(doc, state, "凝血草", NOW, 3)

    assert ok and delta == {"凝血草": 1}
    assert "摘取,放入纳戒了" in msg
    assert crop["start_time"] == NOW
    assert crop["ready_at"] == NOW + crop["ts"] * 86400
    assert crop["who_plant"] == doc.uid


def test_uproot_unknown_crop_uses_source_text_and_consumes_cd():
    state: dict = {}
    doc = _member()

    ok, msg, delta = sect_extra.uproot(doc, state, "不存在草", NOW, 3)

    assert ok and delta == {}
    assert msg == "您拔错了吧！掣电树chedianshu"
    assert doc.ext["sect_garden_at"] == NOW


def test_uproot_level_one_garden_is_refused():
    state: dict = {}
    doc = _member()

    ok, msg, delta = sect_extra.uproot(doc, state, "凝血草", NOW, 1)

    assert not ok and delta == {}
    assert "药园等级太低" in msg


def test_uproot_accepts_slot_index_for_port_compatibility():
    state: dict = {}
    doc = _member()
    sect_extra.ensure_garden(state, 3, NOW, doc.uid)
    state["herb_garden"]["crops"][1]["ready_at"] = NOW

    ok, _msg, delta = sect_extra.uproot(doc, state, "1", NOW, 3)

    assert ok and delta == {"掣电树": 1}


def test_garden_text_shows_remaining_and_hides_special_crops():
    state = {"legacy_source": {"药园": {"药园等级": 3, "作物": [
        {"name": "凝血草", "start_time": int((NOW - 3600) * 1000), "ts": 1},
        {"name": "天灵花", "start_time": int(NOW * 1000), "ts": 1},
    ]}}}

    text = sect_extra.garden_text(state, NOW, 3, "m1")

    assert "药园（3 级" in text
    assert "成长时间:0天23小时0分钟" in text
    assert "天灵花" not in text
    assert "#拔苗助长 作物名" in text


def test_garden_text_persists_migrated_state_for_flush():
    state = {"legacy_source": {"药园": {"药园等级": 2, "作物": [
        {"name": "凝血草", "start_time": int(NOW * 1000), "ts": 1},
    ]}}}
    assert "herb_garden" not in state

    sect_extra.garden_text(state, NOW, 2, "m1")

    assert state["herb_garden"]["migrated_from_legacy"] is True
    assert state["herb_garden"]["level"] == 2


def test_garden_is_regenerated_when_sect_level_changes():
    state: dict = {}
    garden, _ = sect_extra.ensure_garden(state, 2, NOW, "m1")
    garden["crops"][0]["ready_at"] = NOW - 999

    garden, changed = sect_extra.ensure_garden(state, 4, NOW + 10, "m1")

    assert changed and garden["level"] == 4
    assert len(garden["crops"]) == 4
    assert all(c["start_time"] == NOW + 10 for c in garden["crops"])
