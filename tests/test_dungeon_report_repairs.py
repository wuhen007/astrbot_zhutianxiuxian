from __future__ import annotations

from core import dibing, items, physique
from core.player import PlayerDoc


class SequenceRandom:
    def __init__(self, values):
        self.values = iter(values)

    def random(self):
        return next(self.values)


def test_reported_reinforcement_items_apply_original_permanent_stat_values():
    player = PlayerDoc(uid="reinforcement", exp=20, ext={"xueqi": 30})
    item = {"name": "森罗万象", "class": "道具", "type": "强化攻击"}

    ok, message, changed, consumed = items.use_item(player, item, 1)

    assert ok and consumed == 1
    assert changed.ext["tribulation_bonus"]["atk"] == 1_000_000_000
    assert "永久属性强化 攻击 +1,000,000,000" in message
    assert "tribulation_bonus" not in player.ext


def test_reinforcement_cap_on_other_stat_does_not_block_this_item():
    player = PlayerDoc(uid="reinforcement-cap", ext={
        "tribulation_bonus": {"atk": 10_000_000_000_000, "defense": 0, "hp": 0}
    })
    item = {"name": "防御强化", "class": "道具", "type": "强化护具提供防御10万"}

    ok, _message, changed, consumed = items.use_item(player, item, 1)

    assert ok and consumed == 1
    assert changed.ext["tribulation_bonus"]["defense"] == 100_000


def test_root_pills_keep_their_distinct_original_meanings():
    player = PlayerDoc(uid="root-pills", ext={
        "linggen": {"name": "先天道胎", "type": "先天道胎", "eff": 2, "orb": 1}
    })
    root_pill = {"name": "补根丹", "class": "丹药", "type": "补根"}
    sky_pill = {"name": "补天丹", "class": "丹药", "type": "补天"}

    root_ok, _root_text, root_changed, root_consumed = items.use_item(player, root_pill, 1)
    sky_ok, _sky_text, sky_changed, sky_consumed = items.use_item(
        player, sky_pill, 1, linggen_table=[
            {"id": 70054, "name": "天五灵根", "type": "天灵根", "eff": 0.2,
             "法球倍率": 0.12, "稀有度": 4}
        ])

    assert root_ok and root_consumed == 1
    assert root_changed.ext["linggen"]["name"] == "垃圾五灵根"
    assert sky_ok and sky_consumed == 1
    assert sky_changed.ext["linggen"]["name"] == "天五灵根"


def test_alchemist_and_refiner_insights_require_the_matching_job():
    player = PlayerDoc(uid="profession-insight", ext={
        "occupation": "炼丹师", "occupation_level": 1, "occupation_exp": 0
    })
    item = {"name": "先秦炼丹心得", "class": "道具", "type": "炼丹感悟"}
    experience = [{"id": 1, "experience": 5000}, {"id": 2, "experience": 10000}]

    ok, _message, changed, consumed = items.use_item(
        player, item, 2, occupation_table=experience)
    wrong_ok, _wrong_message, _wrong_changed, wrong_consumed = items.use_item(
        PlayerDoc(uid="wrong-profession", ext={"occupation": "炼器师"}),
        item, 1, occupation_table=experience)

    assert ok and consumed == 2
    assert changed.ext["occupation_exp"] == 2000
    assert not wrong_ok and not wrong_consumed


def test_old_medicine_batch_uses_source_probability_branches():
    player = PlayerDoc(uid="old-medicine", exp=2_000_000, ext={"xueqi": 2_000_000})
    item = {"name": "炼气士留下的药液", "class": "道具", "type": "修为"}
    # jackpot 1.45m, normal +1m, spoiled -0.5m => +1.95m each aggregate.
    rng = SequenceRandom([0.99, 0.5, 0.5, 0.01])

    ok, _message, changed, consumed = items.use_item(player, item, 3, rng=rng)

    assert ok and consumed == 3
    assert changed.exp == 3_950_000
    assert changed.ext["xueqi"] == 3_950_000


def test_general_material_emperor_forge_is_not_the_nine_gold_singleton():
    ok, _message, delta = dibing.forge_from_material(
        {"name": "真龙骨粉", "class": "材料"}, "真龙骨粉长枪",
        ["神纹锤炼法"], author_name="道友")

    assert ok
    assert delta["consume"] == {"真龙骨粉": 1}
    assert delta["item"]["type"] == "帝兵"
    assert delta["item"]["潜力"] == 1.5  # Unlisted source material defaults to rarity 5.
    assert "真龙骨粉" not in dibing.GOLD_RARITY


def test_reincarnation_ward_protects_the_successful_turn_reset_only():
    # The original lunhui.js applies the flag after a successful roll. A failed
    # roll still incurs its jail/resource penalty and does not spend the ward.
    failed = PlayerDoc(uid="ward-fail", realm_index=41, exp=30_000_000,
                       stones=30_000_000, ext={
        "shouyuan": 1000, "xueqi": 30_000_000,
        "reincarnation_ward": True,
        "physique": {"samsara": 0, "points": 1},
    })
    ok, message, _delta = physique.reincarnate(failed, now=10, rng=SequenceRandom([0.0]))
    assert ok and "转失败" in message
    assert failed.ext["reincarnation_ward"] is True
    assert failed.ext["shouyuan"] == 1000
    assert failed.exp == 20_000_000
    assert failed.ext["xueqi"] == 31_141_919
    assert failed.stones == 20_000_000

    succeeded = PlayerDoc(uid="ward-success", realm_index=41, exp=30_000_000, ext={
        "shouyuan": 1000, "xueqi": 30_000_000, "reincarnation_ward": True,
        "physique": {"samsara": 0, "points": 1},
    })
    success, _success_message, _delta = physique.reincarnate(
        succeeded, now=11, rng=SequenceRandom([0.99]))
    assert success
    assert "reincarnation_ward" not in succeeded.ext
    assert succeeded.exp == 20_000_000
    assert succeeded.ext["xueqi"] == 20_000_000
