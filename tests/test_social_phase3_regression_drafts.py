"""Behavior regressions drafted for Social handoff; intentionally not executed."""

from core import other_shore_expedition as expedition
from core.combat.engine import Fighter, _team_strike, _raid_strike
from core.player import PlayerDoc


def resident(uid="resident", session_id="s-1"):
    return PlayerDoc(uid=uid, name=uid, ext={
        "plane": {"current": "彼岸世界"},
        "other_shore_session": {
            "active": True, "world_id": "canglan-prime-v1", "session_id": session_id,
        },
        "tw_expedition": {"runs": {}, "pending_rewards": []},
        "true_world": {"active": False},
    })


def world_for(player, resident_session="s-1"):
    return {
        "residents": {str(player.uid): {"session_id": resident_session}},
        "states": {"0,0": {"phase": "anchored"}},
        "expedition": {},
    }


def test_nonresident_leave_never_relocates_plane_or_creates_departure():
    player = PlayerDoc(uid="outsider", ext={"plane": {"current": "仙界"}})
    world = {"states": {"0,0": {"phase": "anchored"}}, "expedition": {}}

    allowed, _message = expedition.can_leave_shared_world(world, player)

    assert not allowed
    assert player.ext["plane"]["current"] == "仙界"
    assert "other_shore_last_departure" not in player.ext


def test_leave_requires_matching_active_resident_session():
    player = resident()
    allowed, _message = expedition.can_leave_shared_world(world_for(player), player)
    assert allowed

    player.ext["other_shore_session"]["session_id"] = "stale-session"
    allowed, _message = expedition.can_leave_shared_world(world_for(player), player)
    assert not allowed


def test_start_run_rejects_missing_or_mismatched_world_resident_session():
    player = resident()
    world = world_for(player, "newer-session")

    ok, _message = expedition.start_run(player, "1,-1", world, now=1)

    assert not ok
    assert not (world.get("expedition") or {}).get("runs")


def test_start_run_rejects_matching_but_empty_session_ids():
    player = resident(session_id="")
    world = world_for(player, resident_session="")

    ok, _message = expedition.start_run(player, "1,-1", world, now=1)

    assert not ok
    assert not (world.get("expedition") or {}).get("runs")


def test_leave_rejects_matching_but_empty_session_ids():
    player = resident(session_id="")
    world = world_for(player, resident_session="")

    allowed, _message = expedition.can_leave_shared_world(world, player)

    assert not allowed


def test_claim_plan_preserves_unrelated_latest_player_fields():
    player = resident()
    player.ext["concurrent_social_note"] = "newer value"
    world = world_for(player)
    world["expedition"] = {
        "settlements": {
            "settlement-1": {
                "settlement_id": "settlement-1", "player_id": str(player.uid),
                "state": "pending", "items": [{"name": "彼岸星砂", "qty": 2}],
                "materials": {}, "keys": [], "lost_common": [],
            }
        },
        "claims": {}, "receipts": {}, "runs": {}, "campaigns": {},
    }

    plan = expedition.allocate_claim_rewards(world, player, 2, "claim-op")

    assert plan and not plan["replayed"]
    assert player.ext["concurrent_social_note"] == "newer value"
    assert world["expedition"]["claims"]


def test_attack_skill_pushback_changes_team_live_action_bar_without_control_flag():
    attacker = Fighter("attacker", 100, 10, 1000, 1000,
                       tags={"atk_skills": [{"name": "推条术", "pr": 1, "cnt": -1,
                                              "beilv": 1, "推条": 750}]})
    target = Fighter("target", 1, 1, 10000, 10000, speed=100,
                     tags={"key": "target"})
    hp = [1000, 10000]
    bars = [2000, 2000]
    log = []

    _team_strike(attacker, target, __import__("random").Random(2), 1, log, hp,
                 {id(attacker): 0, id(target): 1},
                 {id(attacker): 0, id(target): 0}, 0, bars)

    assert bars[1] == 1250
    assert any("target行动条后退 750" in line for line in log)


def test_attack_skill_pushback_changes_raid_live_action_bar():
    attacker = Fighter("attacker", 100, 10, 1000, 1000,
                       tags={"key": "attacker", "atk_skills": [
                           {"name": "推条术", "pr": 1, "cnt": -1, "beilv": 1, "推条": 750}]})
    target = Fighter("target", 1, 1, 10000, 10000, tags={"key": "boss"})
    hp = {"attacker": 1000, "boss": 10000}
    bars = {"attacker": 0, "boss": 2000}

    _raid_strike(attacker, target, hp, __import__("random").Random(2), [], 1, bars)

    assert bars["boss"] == 1250
