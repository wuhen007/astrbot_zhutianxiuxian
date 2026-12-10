import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import bounty, occupation_extra, pet, social, fishing, secret
from core.player import PlayerDoc


class SourceFieldParityTests(unittest.TestCase):
    def setUp(self):
        self.doc = PlayerDoc(uid="source-user", name="源师", ext={
            "occupation": "源天师", "yuanshi": {"amount": 4_000_000, "day": {"date": "x"}},
        })

    def test_place_field_uses_shared_calamity_state_and_plane_name(self):
        world = {}
        ok, message = occupation_extra.place_field(self.doc, world, "", 100)
        self.assertFalse(ok)
        self.assertIn("用法", message)
        self.assertEqual(self.doc.ext["yuanshi"]["amount"], 4_000_000)
        self.assertEqual(world, {})

        ok, _ = occupation_extra.place_field(self.doc, world, "仙界", 100)
        self.assertTrue(ok)
        field = world["source_field"]
        self.assertEqual(field["plane"], "仙界")
        self.assertEqual(field["owner"], self.doc.uid)
        self.assertEqual(field["until"], 100 + occupation_extra.FIELD_HOURS * 3600)
        self.assertIn("仙界", occupation_extra.field_text(world, 101))

    def test_active_same_plane_field_rejects_replacement(self):
        world = {}
        ok, _ = occupation_extra.place_field(self.doc, world, "仙界", 100)
        self.assertTrue(ok)
        second = PlayerDoc(uid="source-other", name="另一位源师",
                           ext={"occupation": "源地师"})
        replaced, message = occupation_extra.place_field(second, world, "仙界", 101)
        self.assertFalse(replaced)
        self.assertIn("已有", message)
        self.assertEqual(world["source_field"]["owner"], self.doc.uid)

    def test_expired_same_plane_field_can_be_replaced(self):
        world = {"source_field": {"plane": "仙界", "owner": "old", "owner_name": "旧主",
                                  "job": "源天师", "until": 100}}
        ok, _ = occupation_extra.place_field(self.doc, world, "仙界", 100)
        self.assertTrue(ok)
        self.assertEqual(world["source_field"]["owner"], self.doc.uid)


class PlayerBountyEscrowTests(unittest.TestCase):
    def test_post_self_bounty_is_rejected_without_debit(self):
        issuer = PlayerDoc(uid="issuer", stones=20_000_000)
        state = {}
        ok, message = bounty.post_player_bounty(issuer, state, "issuer", 10_000_000, 100)
        self.assertFalse(ok)
        self.assertIn("自己", message)
        self.assertEqual(issuer.stones, 20_000_000)
        self.assertEqual(state, {})

    def test_post_escrows_minimum_and_win_or_loss_claims_once(self):
        issuer = PlayerDoc(uid="issuer", name="发布者", stones=25_000_000)
        state = {}
        ok, message = bounty.post_player_bounty(issuer, state, "target", 10_000_000, 123)
        self.assertTrue(ok, message)
        self.assertEqual(issuer.stones, 15_000_000)
        row = bounty.player_bounty_rows(state)[0]
        won, paid_row, status = bounty.resolve_player_bounty(state, row["id"], "hunter", True)
        self.assertTrue(won)
        self.assertEqual(paid_row["reward"], 10_000_000)
        self.assertEqual(status, "hunter_won")
        self.assertEqual(bounty.player_bounty_rows(state), [])
        won_again, _, error = bounty.resolve_player_bounty(state, row["id"], "hunter", True)
        self.assertFalse(won_again)
        self.assertIn("已被处理", error)

        state = {}
        ok, _ = bounty.post_player_bounty(issuer, state, "target", 10_000_000, 124)
        self.assertTrue(ok)
        row = bounty.player_bounty_rows(state)[0]
        lost, refund_row, status = bounty.resolve_player_bounty(state, row["id"], "hunter", False)
        self.assertTrue(lost)
        self.assertEqual(refund_row["issuer_uid"], issuer.uid)
        self.assertEqual(refund_row["reward"], 10_000_000)
        self.assertEqual(status, "refund")


@unittest.skip(
    "Blocked: inventory stores only (uid, item, qty); instance schema and the cross-domain write owner are undecided."
)
class PetInstanceParityTests(unittest.TestCase):
    def test_switch_preserves_pet_growth_and_returns_previous_instance(self):
        template = {"id": 2801, "name": "灵狐", "class": "仙宠", "type": "幸运", "品级": "仙仔",
                    "等级": 1, "等级上限": 40, "初始加成": 0.1, "每级增加": 0.02,
                    "加成": 0.1, "特性": ["勤勉"]}
        active = pet.active_instance({**template, "level": 12, "exp": 4})
        next_info = {**template, "name": "剑灵", "type": "战斗", "品级": "仙灵", "等级上限": 100}
        lookup = {"灵狐": template, "剑灵": next_info}.get
        ok, _, selected, roster, consume, instances = pet.switch_active_pet(
            active, [], {"剑灵": 1}, "剑灵", lookup)
        self.assertTrue(ok)
        self.assertEqual(consume, "剑灵")
        self.assertEqual(selected["name"], "剑灵")
        self.assertEqual(roster[0]["level"], 12)
        # 原版 computePetStoredBonus：每级增加 × 等级（初始加成不重复计入）。
        self.assertEqual(roster[0]["加成"], 0.24)
        self.assertEqual(roster[0]["特性"], ["勤勉"])

    def test_switch_keeps_duplicate_inventory_pet_instances_distinct(self):
        pet_a = {"name": "灵狐", "level": 7, "exp": 3, "type": "幸运",
                 "instance_data": {"class": "仙宠", "品级": "仙仔", "初始加成": 0.1,
                                   "每级增加": 0.02, "特性": ["勤勉"]}}
        pet_b = {"name": "灵狐", "level": 15, "exp": 2, "type": "修炼",
                 "instance_data": {"class": "仙宠", "品级": "仙仔", "初始加成": 0.1,
                                   "每级增加": 0.02, "特性": ["聪慧"]}}
        active = {"name": "剑灵", "level": 1, "type": "战斗"}
        ok, _, selected, roster, debit, instances = pet.switch_active_pet(
            active, [], {"灵狐": 2}, "1001", lambda _name: None, [pet_a, pet_b])
        self.assertTrue(ok)
        self.assertIsNone(debit)
        self.assertEqual(selected["level"], 7)
        self.assertEqual(len(instances), 1)
        self.assertEqual(instances[0]["level"], 15)
        self.assertEqual(roster[0]["name"], "剑灵")

    def test_switch_can_select_stored_inventory_instance_by_name(self):
        first = {"name": "灵狐", "level": 7, "exp": 3,
                 "instance_data": {"class": "仙宠", "品级": "仙仔", "特性": ["勤勉"]}}
        second = {"name": "灵狐", "level": 15, "exp": 2,
                  "instance_data": {"class": "仙宠", "品级": "仙仔", "特性": ["聪慧"]}}
        ok, _, selected, _roster, debit, instances = pet.switch_active_pet(
            None, [], {"灵狐": 2}, "灵狐", lambda _name: None, [first, second])
        self.assertTrue(ok)
        self.assertIsNone(debit)
        self.assertEqual(selected["level"], 7)
        self.assertEqual(selected["特性"], ["勤勉"])
        self.assertEqual(instances, [second])


class DivorceRequestTests(unittest.TestCase):
    def test_divorce_requires_partner_and_expires_after_thirty_seconds(self):
        requester = PlayerDoc(uid="lover-a", ext={"daolv": "lover-b"})
        ok, _, pending = social.begin_divorce(requester, 100)
        self.assertTrue(ok)
        self.assertEqual(pending["expires_at"], 100 + social.DIVORCE_TIMEOUT_SECONDS)
        wrong_user, message, _, _ = social.resolve_divorce(pending, "intruder", True, 101)
        self.assertFalse(wrong_user)
        self.assertIn("待处理", message)
        early, message, _, _ = social.resolve_divorce(pending, "lover-b", True, 129)
        self.assertTrue(early)
        self.assertIn("同意", message)
        expired, message, _, _ = social.resolve_divorce(pending, "lover-b", True, 130)
        self.assertFalse(expired)
        self.assertIn("过期", message)

    def test_divorce_rejection_keeps_relationship_but_clears_pending_fields(self):
        requester = PlayerDoc(uid="lover-a", ext={"daolv": "lover-b"})
        partner = PlayerDoc(uid="lover-b", ext={"daolv": "lover-a"})
        ok, _, pending = social.begin_divorce(requester, 100)
        self.assertTrue(ok)
        requester.ext["daolv_divorce_pending"] = pending
        partner.ext["daolv_divorce_request"] = pending
        accepted, message, _, _ = social.resolve_divorce(pending, "lover-b", False, 101)
        self.assertTrue(accepted)
        self.assertIn("拒绝", message)
        social.clear_divorce_pending(requester)
        social.clear_divorce_pending(partner)
        self.assertEqual(requester.ext["daolv"], "lover-b")
        self.assertEqual(partner.ext["daolv"], "lover-a")
        self.assertNotIn("daolv_divorce_pending", requester.ext)
        self.assertNotIn("daolv_divorce_request", partner.ext)


class PetSpecialtyConsumerTests(unittest.TestCase):
    def test_legacy_active_pet_abilities_include_inheritance_and_extras(self):
        active = {"type": "战斗", "加成": 0.2,
                  "炼妖继承能力": {"type": "炼丹", "加成": 0.1},
                  "附加能力": [{"type": "炼丹", "成长值": 0.2},
                             {"type": "制符", "加成": 0.3},
                             {"type": "修炼", "加成": 0.25}]}
        self.assertAlmostEqual(pet.ability_bonus(active, "炼丹"), 0.3)
        self.assertAlmostEqual(pet.ability_bonus(active, "制符"), 0.3)
        self.assertAlmostEqual(pet.ability_bonus(active, "修炼"), 0.25)
        self.assertEqual(pet.forge_experience(100, {"type": "炼器", "加成": 0.2}), 120)

    def test_active_lucky_pet_adds_chance_without_double_counting_legacy_baked_bonus(self):
        legacy = PlayerDoc(uid="lucky-legacy", ext={
            "luck": 0.6,
            "legacy_source": {"幸运": 0.6, "仙宠": {"type": "幸运", "加成": 0.4}},
            "pet": {"type": "幸运", "加成": 0.2},
        })
        self.assertAlmostEqual(pet.luck_chance(legacy), 0.4)
        new = PlayerDoc(uid="lucky-new", ext={"luck": 0.1,
                                               "pet": {"type": "幸运", "加成": 0.2}})
        self.assertAlmostEqual(pet.luck_chance(new), 0.3)

    def test_inherited_and_extra_pet_abilities_are_counted_once(self):
        doc = PlayerDoc(uid="lucky-inherited", ext={
            "luck": 0.1,
            "pet": {"type": "战斗", "加成": 0.2,
                    "炼妖继承能力": {"type": "幸运", "加成": 0.15},
                    "附加能力": [{"type": "幸运", "成长值": 0.25}]},
        })
        self.assertAlmostEqual(pet.luck_chance(doc), 0.5)

    def test_map_hunt_luck_doubles_all_reward_quantities(self):
        doc = PlayerDoc(uid="map-lucky", ext={"pet": {"type": "幸运", "加成": 0.5}})
        from core import treasure_hunt

        class FixedRandom:
            def random(self):
                return .49

        rewards, doubled = treasure_hunt.apply_pet_luck(doc, {"机缘": 2, "灵石": 100}, FixedRandom())
        self.assertTrue(doubled)
        self.assertEqual(rewards, {"机缘": 4, "灵石": 200})

    def test_fishing_base_pool_lucky_pet_rolls_double_reward_multiplier(self):
        class FixedRandom:
            def __init__(self):
                self.values = iter((0.0, 0.1))

            def random(self):
                return next(self.values)

        doc = PlayerDoc(uid="fishing-lucky", realm_index=1, physique_index=1,
                        ext={"pet": {"type": "幸运", "加成": 0.25}})
        _items, _exp, _blood, multiplier = fishing._basic_fishing_rewards(doc, FixedRandom())
        self.assertEqual(multiplier, 2)

    def test_fishing_pet_bonus_replaces_archived_active_pet_luck_after_switch(self):
        class FixedRandom:
            def __init__(self):
                self.values = iter((0.0, 0.5))

            def random(self):
                return next(self.values)

        doc = PlayerDoc(uid="fishing-legacy", realm_index=1, physique_index=1, ext={
            "luck": 0.4,
            "legacy_source": {"幸运": 0.4, "仙宠": {"type": "幸运", "加成": 0.3}},
            "pet": {"type": "战斗", "加成": 0.0},
        })
        _items, _exp, _blood, multiplier = fishing._basic_fishing_rewards(doc, FixedRandom())
        self.assertEqual(multiplier, 1)

    def test_secret_lucky_roll_doubles_one_drop_and_preserves_non_lucky_amount(self):
        row = {"name": "试炼秘境"}
        loot = {"name": "回气丹", "class": "丹药", "tier": "one", "quantity": 1}
        lucky = PlayerDoc(uid="dungeon-lucky", ext={"luck": 1.0})
        class FixedRandom:
            def random(self):
                return 0.0

        doubled = secret.apply_original_dungeon_post_location_modifiers(
            lucky, loot, row, FixedRandom())
        self.assertEqual(doubled["quantity"], 2)

        normal = PlayerDoc(uid="dungeon-normal")
        unchanged = secret.apply_original_dungeon_post_location_modifiers(
            normal, loot, row, FixedRandom())
        self.assertEqual(unchanged["quantity"], 1)

    def test_secret_drop_multiplier_combines_lucky_pet_with_fate_luck_once(self):
        row = {"name": "试炼秘境"}
        loot = {"name": "回气丹", "class": "丹药", "tier": "one", "quantity": 1}
        doc = PlayerDoc(uid="dungeon-pet-luck", ext={
            "luck": 0.1,
            "pet": {"type": "幸运", "加成": 0.2},
        })
        class FixedRandom:
            def random(self):
                return .25

        result = secret.apply_original_dungeon_post_location_modifiers(
            doc, loot, row, FixedRandom())
        self.assertEqual(result["quantity"], 2)

    def test_requester_cannot_self_accept_but_can_cancel_via_rejection_only_as_recipient(self):
        requester = PlayerDoc(uid="lover-a", ext={"daolv": "lover-b"})
        ok, _, pending = social.begin_divorce(requester, 100)
        self.assertTrue(ok)
        valid, message, from_uid, to_uid = social.resolve_divorce(pending, "lover-a", True, 101)
        self.assertFalse(valid)
        self.assertIn("等待对方", message)
        self.assertEqual((from_uid, to_uid), ("lover-a", "lover-b"))

    def test_expired_pending_is_removed_from_both_ext_documents(self):
        requester = PlayerDoc(uid="lover-a", ext={"daolv": "lover-b"})
        partner = PlayerDoc(uid="lover-b", ext={"daolv": "lover-a"})
        ok, _, pending = social.begin_divorce(requester, 100)
        self.assertTrue(ok)
        requester.ext["daolv_divorce_pending"] = pending
        partner.ext["daolv_divorce_request"] = pending
        valid, message, _, _ = social.resolve_divorce(pending, "lover-b", True, 131)
        self.assertFalse(valid)
        self.assertIn("过期", message)
        social.clear_divorce_pending(requester)
        social.clear_divorce_pending(partner)
        self.assertEqual(requester.ext["daolv"], partner.uid)
        self.assertEqual(partner.ext["daolv"], requester.uid)
        self.assertNotIn("daolv_divorce_pending", requester.ext)
        self.assertNotIn("daolv_divorce_request", partner.ext)


if __name__ == "__main__":
    unittest.main()
