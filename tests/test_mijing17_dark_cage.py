"""17 境证道 · 剑云海黑暗牢笼消费者（原版 apps/User/Level.js:1403-1569）。"""
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import extra_cultivation as extra
from core import flower
from core import mijing_dark_cage as cage
from core.player import PlayerDoc


def _doc(*, level=17, exp=40_000_000, blood=40_000_000, **ext):
    doc = PlayerDoc(uid="cager", name="苦主", exp=exp, ext={"xueqi": blood, **ext})
    extra.set_level(doc, "mijing", level)
    return doc


def _rng(value):
    return types.SimpleNamespace(random=lambda: value)


def test_level17_cost_scales_with_era():
    assert cage.MIJING17_BASE_COST == 32_768_000
    assert cage.mijing17_cost(0.75) == 24_576_000
    assert cage.mijing17_cost(1.0) == 32_768_000
    assert cage.mijing17_cost(3.0) == 98_304_000


def test_success_advances_and_charges_both_pools():
    doc = _doc()
    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=_rng(0.1))
    assert result["kind"] == "success" and result["advance"] is True
    assert extra.level_of(doc, "mijing") == 18
    assert doc.exp == 40_000_000 - 32_768_000
    assert doc.ext["xueqi"] == 40_000_000 - 32_768_000
    text = "\n".join(result["messages"])
    assert "证道成功！当前时代：天命时代" in text
    assert "基础消耗：32,768,000" in text
    assert "证道体系境界：" + flower.LEVELS[17] in text
    assert "黑暗牢笼" not in doc.ext


def test_chance_boundary_uses_original_probability():
    # prob = 0.7 - 17/100，rand > prob 才失败。
    ok = cage.attempt_mijing17(_doc(), now=1.0, era_rate=1.0, era_name="天命时代",
                               rng=_rng(0.52))
    assert ok["kind"] == "success"
    bad = cage.attempt_mijing17(_doc(), now=1.0, era_rate=1.0, era_name="天命时代",
                                rng=_rng(0.54))
    assert bad["kind"] == "cage"


def test_failure_spends_one_sword_sea_ward():
    doc = _doc(剑云海庇护={"黑暗牢笼": 5, "副本奖励": 5})
    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=_rng(0.99))
    assert result["kind"] == "ward"
    assert result["ward_remaining"] == 4
    assert doc.ext["剑云海庇护"]["黑暗牢笼"] == 4
    assert doc.ext["剑云海庇护"]["副本奖励"] == 5
    assert extra.level_of(doc, "mijing") == 17
    assert doc.exp == 40_000_000
    assert "剩余庇护次数：4次" in result["messages"][-1]


def test_ideal_authority_wins_without_spending_ward():
    doc = _doc(剑云海庇护={"黑暗牢笼": 5, "副本奖励": 5},
               suiyun={"awake": True, "stage": 1, "seals": {"理想": {"at": 1}}})
    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=_rng(0.99), ideal_authority=True)
    assert result["kind"] == "ideal"
    assert doc.ext["剑云海庇护"]["黑暗牢笼"] == 5
    assert "免于囚禁" in result["messages"][-1]


def test_moxaoyu_protection_turns_failure_into_breakthrough():
    doc = _doc(莫晓羽庇护=1)
    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=_rng(0.99))
    assert result["kind"] == "moxaoyu" and result["advance"] is True
    assert extra.level_of(doc, "mijing") == 18
    assert doc.exp == 40_000_000 - 32_768_000
    assert "【天外来援】" in result["messages"][0]
    assert "证道成功" in result["messages"][-1]


def test_legacy_moxaoyu_flag_is_honoured():
    doc = _doc(legacy_source={"莫晓羽庇护": 1})
    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=_rng(0.99))
    assert result["kind"] == "moxaoyu" and extra.level_of(doc, "mijing") == 18


def test_unprotected_failure_enters_ninety_minute_cage_and_loses_70_percent():
    doc = _doc()
    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=_rng(0.99))
    assert result["kind"] == "cage" and result["advance"] is False
    assert result["cage_until"] == 1000.0 + 5400
    assert doc.ext["黑暗牢笼"]["until"] == 6400.0
    assert doc.state == "黑暗牢笼中" and doc.state_start == 1000.0
    assert doc.exp == int(40_000_000 * 0.3)
    assert doc.ext["xueqi"] == int(40_000_000 * 0.3)
    assert extra.level_of(doc, "mijing") == 17
    assert "元神被关入永无天日的黑暗牢笼" in result["messages"][-1]


def test_caged_player_cannot_attempt_and_sees_remaining_time():
    doc = _doc(黑暗牢笼={"until": 1000.0 + 125, "started_at": 900.0})
    doc.state, doc.state_start = "黑暗牢笼中", 900.0
    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=_rng(0.1))
    assert result["kind"] == "caged"
    assert "剩余刑期：2分5秒" in result["messages"][-1]
    assert "无法证道！" in result["messages"][-1]
    assert doc.exp == 40_000_000 and extra.level_of(doc, "mijing") == 17
    assert doc.ext["黑暗牢笼"]["until"] == 1125.0


def test_expired_cage_is_cleared_before_the_attempt():
    doc = _doc(黑暗牢笼={"until": 999.0, "started_at": 1.0})
    doc.state, doc.state_start = "黑暗牢笼中", 1.0
    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=_rng(0.1))
    assert result["kind"] == "success"
    assert result["messages"][0].startswith("【黑暗牢笼】")
    assert doc.state == "空闲" and doc.state_start == 0.0
    assert "黑暗牢笼" not in doc.ext
    assert doc.ext["黑暗牢笼刚挣脱"] is True


def test_insufficient_resources_short_circuits_before_cage_and_roll():
    doc = _doc(exp=1, blood=1, 黑暗牢笼={"until": 1000.0 + 60, "started_at": 900.0})

    class NoRoll:
        def random(self):
            raise AssertionError("resource gate must run before the roll")

    result = cage.attempt_mijing17(doc, now=1000.0, era_rate=1.0, era_name="天命时代",
                                   rng=NoRoll())
    assert result["kind"] == "insufficient"
    assert "证道失败！资源不足" in result["messages"][0]
    assert "修为差: 32,767,999" in result["messages"][0]
    assert doc.ext["黑暗牢笼"]["until"] == 1060.0
    assert doc.exp == 1


def test_clear_dark_cage_resets_only_cage_state():
    doc = _doc(黑暗牢笼={"until": 5.0})
    doc.state, doc.state_start = "黑暗牢笼中", 3.0
    assert cage.clear_dark_cage(doc) is True
    assert doc.state == "空闲" and doc.state_start == 0.0
    assert doc.ext["黑暗牢笼刚挣脱"] is True
    assert cage.clear_dark_cage(doc) is False
