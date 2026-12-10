"""Unrun regression drafts for the 2026-12-08 Sect residual pass."""

from core import faction
from core.player import PlayerDoc


def draft_vaults_require_distinct_identity_and_shared_daily_claim():
    import random

    sea = PlayerDoc(uid="sea", ext={"势力": "剑云海"})
    palace = PlayerDoc(uid="palace", ext={"势力": "岁云剑宫", "势力职位": "宫主"})
    wrong = PlayerDoc(uid="wrong", ext={"势力": "剑云海", "势力职位": "传人"})
    assert faction.jian_vault_claim(wrong, "vault", 1_000_000, random.Random(1))[0] is False
    secret = faction.jian_vault_claim(sea, "secret", 1_000_000, random.Random(2))
    assert secret[0] is True and secret[3] == 30_000_000
    assert sea.ext["faction_daily_claims"]["shared"] == faction.daily_claim_key(1_000_000).replace("-", "")
    assert faction.jian_vault_claim(sea, "vault", 1_000_000, random.Random(3))[0] is False
    assert faction.jian_vault_claim(sea, "secret", 1_000_000, random.Random(3))[0] is False
    assert faction.original_salary_claimed_today(sea, 1_000_001)
    assert faction.jian_vault_claim(palace, "vault", 1_000_000, random.Random(4))[0] is True


def draft_join_and_promotion_use_source_gates_and_currency():
    state = faction.ensure({})
    player = PlayerDoc(uid="new", name="new", ext={"aptitude": "平庸之资", "sex": "1"})
    ok, _message, rewards = faction.join_player(
        state, player, "瑶池", place="遮天位面", realm_level=2, aptitude="平庸之资",
        sex="1", now=100, rng=__import__("random").Random(2))
    assert ok and player.ext["势力职位"] == "记名女弟子"
    assert rewards["西皇经·轮海卷"] == 1
    denied_state = faction.ensure({})
    denied = PlayerDoc(uid="denied", name="denied", ext={"aptitude": "平庸之资", "sex": "1"})
    assert not faction.join_player(
        denied_state, denied, "瑶池", place="遮天位面", realm_level=2,
        aptitude="平庸之资", sex="1", now=100,
        rng=__import__("random").Random(1))[0]
    info = faction.promotion_info("瑶池", "记名女弟子")
    assert info["cost"] == 500_000 and info["realm"] == 2
    assert faction.original_daily_salary_by_position("瑶池", "记名女弟子") == 100_000


def draft_yaoguang_exam_uses_original_probability_and_failure_fee():
    passed = faction.check_promotion(
        "摇光圣地", "记名弟子", 2, "超凡资质", 300_000, exam_roll=0.0)
    failed = faction.check_promotion(
        "摇光圣地", "记名弟子", 2, "超凡资质", 300_000, exam_roll=0.999)
    assert passed["ok"] and passed["position"] == "外门弟子"
    assert failed["reason"] == "exam_failed"
    assert failed["exam_pass_rate"] == 0.7
    assert failed["failure_fee"] == 30_000


def draft_exchange_rechecks_member_rank_and_full_quantity_cost():
    rows = [{"name": "仙丹", "出售价": 25, "要求": ["真传女弟子"]}]
    allowed = faction.shop_buy(rows, "真传女弟子", "瑶池圣地", "仙丹", 3, 100,
                               elite=False)
    denied = faction.shop_buy(rows, "记名女弟子", "瑶池圣地", "仙丹", 3, 100,
                              elite=False)
    short = faction.shop_buy(rows, "真传女弟子", "瑶池圣地", "仙丹", 3, 74,
                             elite=False)
    assert allowed == (True, "兑换「仙丹」×3成功，扣除源石 75。", {"仙丹": 3})
    assert denied[0] is False and short[0] is False


def draft_leave_confirmation_is_uid_faction_position_expiry_and_button_bound():
    record = {"uid": "u1", "token": "one-time", "faction": "瑶池圣地",
              "position": "正式女弟子", "expires_at": 200}
    valid = lambda **kw: faction.leave_confirmation_valid(
        record, kw.get("uid", "u1"), kw.get("faction", "瑶池圣地"),
        kw.get("position", "正式女弟子"), kw.get("now", 199), kw.get("token", ""))
    assert valid()  # Text confirmation retains the same live UID-bound request.
    assert valid(token="one-time")
    assert not valid(token="stale-button-token")
    assert not valid(uid="u2")
    assert not valid(faction="摇光圣地")
    assert not valid(position="圣女")
    assert not valid(now=200)


def draft_salary_and_vault_share_beijing_daily_claim_key():
    assert faction.daily_claim_key(0) == faction.daily_claim_key(60 * 60)
    assert faction.daily_claim_key(0) != faction.daily_claim_key(16 * 60 * 60)
    player = PlayerDoc(uid="daily", ext={})
    faction.record_original_salary_claim(player, 1_000_000)
    assert faction.original_salary_claimed_today(player, 1_000_001)
    assert faction.jian_vault_claim(player, "secret", 1_000_000, __import__("random").Random(1))[0] is False
