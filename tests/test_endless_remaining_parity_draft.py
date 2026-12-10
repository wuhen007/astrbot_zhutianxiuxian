"""Unrun source-parity drafts for the final single-player Endless sweep gaps."""

import random

from core import endless, memory
from core.player import PlayerDoc


def test_single_player_sweep_records_two_memory_simulation_points_per_ticket():
    doc = PlayerDoc(uid="sweep-memory", ext={
        "linggen": {"name": "金血之体"},
        "memory": {"sim": 0, "factors": {}},
    })

    assert endless.record_sweep_memory(doc, 3) == 6
    assert memory.state_of(doc)["sim"] == 6


def test_endless_entry_records_memory_once_on_clear_or_real_defeat():
    doc = PlayerDoc(uid="endless-entry-memory", ext={
        "linggen": {"name": "金血之体"},
        "memory": {"sim": 0, "factors": {}},
    })
    state = {"active": False}

    assert endless.record_memory_entry(doc, state, {"clear": True}) == 2
    assert endless.record_memory_entry(doc, state, {"clear": True}) == 0
    assert memory.state_of(doc)["sim"] == 2

    defeated = {"active": False, "run_id": "failed-run"}
    assert endless.record_memory_entry(
        doc, defeated, {"battle": True, "win": False},
    ) == 2
    assert memory.state_of(doc)["sim"] == 4


def test_sweep_memory_simulation_still_obeys_the_original_cap():
    doc = PlayerDoc(uid="sweep-memory-cap", ext={
        "linggen": {"name": "金血之体"},
        "memory": {"sim": 98, "factors": {}},
    })

    assert endless.record_sweep_memory(doc, 3) == 2
    assert memory.state_of(doc)["sim"] == memory.SIM_MAX


def test_sweep_applies_negative_source_stone_fate_bonus():
    doc = PlayerDoc(uid="sweep-negative-fate", ext={
        "mingge": {"effects": {"源石收益": -0.2}},
    })
    st = endless.state_of(doc)
    baseline = endless.aggregate_sweep_rewards(doc, 1, 1, random.Random(3))

    ok, _message, _state, rewards = endless.sweep(
        st, 1, doc, 1, random.Random(3),
    )

    assert ok
    assert rewards["source_stone"] == int(baseline["source_stone"] * 0.8)


def test_mingge_source_bonus_rounds_once_after_summing_per_layer_source_rewards():
    doc = PlayerDoc(uid="sweep-source-floor", ext={
        "mingge": {"effects": {"源石收益": 0.5}},
    })
    per_ticket = endless.aggregate_sweep_rewards(doc, 10, 1, random.Random(5))
    ok, _message, _state, rewards = endless.sweep(
        endless.state_of(doc), 10, doc, 1, random.Random(5),
    )

    assert ok
    assert rewards["source_stone"] == int(per_ticket["source_stone"] * 1.5)
