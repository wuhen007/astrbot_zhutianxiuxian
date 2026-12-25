from unittest.mock import patch

from core import fashan
from core import dimension_guard
from core.player import create_player


def test_new_player_starts_with_source_opening_potential():
    player = create_player("new-player", "新道友", [])

    assert player.ext["potential"] == 300


def test_fashan_guard_requires_frontier_and_records_an_active_guard():
    player = create_player("guard-player", "镇守者", [])
    player.ext["fashan"] = {
        "owned": True,
        "plane": "时间长河",
        "state": "空闲",
    }

    with patch("core.extra_cultivation.realm_authority_level", return_value=21):
        ok, message = fashan.start_guard(player, 1000, "fashan")

    assert not ok
    assert "#法身穿梭 永恒未知之地" in message
    assert player.ext["guard"]["actors"] == {}

    player.ext["fashan"]["plane"] = "永恒未知之地"
    with patch("core.extra_cultivation.realm_authority_level", return_value=21):
        ok, _ = fashan.start_guard(player, 1000, "fashan")

    assert ok
    assert fashan.is_guarding(player)


def test_true_body_and_fashan_guard_independently_without_time_rewards():
    player = create_player("dual-guard-player", "双身镇守", [])
    player.ext["fashan"] = {
        "owned": True,
        "plane": "永恒未知之地",
        "state": "空闲",
    }
    from core import plane
    plane.state_of(player)["current"] = "永恒未知之地"

    with patch("core.extra_cultivation.realm_authority_level", return_value=21):
        body_ok, _ = fashan.start_guard(player, 1000, "body")
        fashan_ok, _ = fashan.start_guard(player, 1000, "fashan")

    assert body_ok and fashan_ok
    assert fashan.is_guarding(player, "body")
    assert fashan.is_guarding(player, "fashan")
    assert fashan.guard_tick(player, 10_000) == 0
    assert int(player.ext.get("era_points", 0) or 0) == 0

    body_stopped, _ = fashan.stop_guard(player, 10_000, "body")
    assert body_stopped
    assert not fashan.is_guarding(player, "body")
    assert fashan.is_guarding(player, "fashan")


def test_legacy_active_fashan_guard_survives_old_wrong_plane_state():
    player = create_player("legacy-guard-player", "旧镇守者", [])
    player.ext["fashan"] = {
        "owned": True,
        "plane": "时间长河",
        "state": "空闲",
    }
    player.ext["guard"] = {"actor": "fashan", "ended": False}

    assert fashan.is_guarding(player)

    stopped, _ = fashan.stop_guard(player, 1000, "fashan")
    assert stopped
    assert not fashan.is_guarding(player)


def test_dimension_guard_assaults_are_hourly_from_previous_transition():
    first = 1234.5
    activated, event = dimension_guard.advance_state(
        None, now=first, emperor_appeared=True, guarded=False,
        highland_destroyed=False,
    )

    assert event["type"] == "emperor-era-started"
    assert activated["next_assault_at"] == first + 3600

    defended, event = dimension_guard.advance_state(
        activated, now=first + 3600, emperor_appeared=True, guarded=True,
        highland_destroyed=False,
    )
    assert event["threat_type"] == dimension_guard.THREAT_HIGHLAND_TERROR
    assert defended["next_assault_at"] == first + 7200

    defended, event = dimension_guard.advance_state(
        defended, now=first + 7200, emperor_appeared=True, guarded=True,
        highland_destroyed=False,
    )
    assert event["threat_type"] == dimension_guard.THREAT_DIMENSION_CALAMITY
    assert defended["next_assault_at"] == first + 10_800
