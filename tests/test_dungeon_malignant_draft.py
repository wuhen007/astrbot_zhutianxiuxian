"""Maintained-original malignant event settlement examples; intentionally unrun."""

import unittest

from core import dungeon_malignant as malignant, extra_cultivation, lifespan, worldline, zhengdao
from core.player import PlayerDoc


class SequenceRng:
    def __init__(self, *values):
        self.values = list(values)
        self.calls = 0

    def random(self):
        self.calls += 1
        return self.values.pop(0) if self.values else 0.0


def eligible_doc(**ext):
    return PlayerDoc(uid="dungeon", name="历练者", realm_index=10, physique_index=10,
                     exp=1_000, ext={"xueqi": 1_000, "hp": 1_000, **ext})


def item_lookup(name):
    categories = {"灵丹": "丹药", "法器": "道具", "遗盒": "盒子", "口粮": "仙宠口粮",
                 "秘法": "功法", "灵草": "草药", "矿材": "材料"}
    return {"name": name, "class": categories.get(name, "材料")}


class DungeonMalignantDraftTests(unittest.TestCase):
    def test_immunity_for_each_original_route_threshold_skips_rng(self):
        for track, gate in (("mijing", 12), ("xiangu", 11), ("huafen", 11)):
            doc = eligible_doc()
            extra_cultivation.set_level(doc, track, gate)
            rng = SequenceRng(0.0)
            self.assertEqual(malignant.apply_dungeon_malignant(
                doc, "圣崖", 100.0, rng, {}), ({}, []))
            self.assertEqual(rng.calls, 0)
        for track, below in (("mijing", 11), ("xiangu", 10), ("huafen", 10)):
            doc = eligible_doc()
            extra_cultivation.set_level(doc, track, below)
            self.assertFalse(malignant.is_immune(doc))

    def test_location_filter_then_exact_40_percent_trigger_boundary(self):
        doc = eligible_doc()
        rng = SequenceRng(0.0)
        self.assertEqual(malignant.apply_dungeon_malignant(
            doc, "未知秘境", 100.0, rng, {}), ({}, []))
        self.assertEqual(rng.calls, 0)
        self.assertEqual(malignant.apply_dungeon_malignant(
            doc, "圣崖", 100.0, SequenceRng(0.4), {}), ({}, []))
        self.assertEqual(malignant._randint(SequenceRng(0.999999), 1, 4), 4)

    def test_fixed_location_effects_and_lifespan_source_formula(self):
        purple = eligible_doc()
        delta, _notes = malignant.apply_dungeon_malignant(
            purple, "北斗星紫山", 100.0, SequenceRng(0.0), {})
        self.assertEqual(delta, {})
        self.assertEqual(purple.ext["hp"], 500)
        self.assertEqual(purple.exp, 700)
        # 原版北斗星紫山只削修为 30% 与道伤+2，不动血气。
        self.assertEqual(purple.ext["xueqi"], 1_000)
        self.assertEqual(zhengdao.peek(purple), 2)

        forbidden = eligible_doc()
        old_life = lifespan.shouyuan_of(forbidden)
        old_realm = forbidden.realm_index
        malignant.apply_dungeon_malignant(
            forbidden, "荒古禁地", 100.0, SequenceRng(0.0, 0.0), {})
        self.assertEqual(forbidden.ext["shouyuan"], old_life)
        self.assertEqual(forbidden.realm_index, old_realm - 1)

    def test_stone_and_xiling_positive_material_deltas(self):
        stone = eligible_doc()
        delta_stone, _ = malignant.apply_dungeon_malignant(
            stone, "石国皇都", 100.0, SequenceRng(0.0, 0.0), {})
        self.assertEqual(delta_stone, {"万灵图残骨一": 1})

        xiling = eligible_doc()
        delta_xiling, _ = malignant.apply_dungeon_malignant(
            xiling, "西陵界", 100.0, SequenceRng(0.0, 0.0), {})
        self.assertEqual(delta_xiling, {"万灵图残骨三": 1})
        self.assertEqual(xiling.ext["hp"], 600)

    def test_taichu_mine_loss_is_negative_and_does_not_mutate_inventory(self):
        doc = eligible_doc()
        inventory = {"灵丹": 10}
        snapshot = dict(inventory)
        delta, _ = malignant.apply_dungeon_malignant(
            doc, "太初古矿", 100.0,
            SequenceRng(0.0, 0.0, 0.0, 0.0, 0.0, 0.0), inventory, item_lookup)
        self.assertLessEqual(delta.get("灵丹", 0), 0)
        self.assertGreaterEqual(delta.get("灵丹", 0), -5)
        self.assertEqual(inventory, snapshot)

    def test_saint_cliff_lowering_and_breakking_revoke_only_passed_receipts(self):
        doc = eligible_doc(legacy_source={"道伤": 1})
        for track in extra_cultivation.TRACKS:
            extra_cultivation.set_level(doc, track, 4)
        doc.realm_index = doc.physique_index = 3
        worldline.state_of(doc)["tribulations"] = {
            "mijing": {"status": "passed"}, "xiangu": {"status": "failed"}}
        delta, notes = malignant.apply_dungeon_malignant(
            doc, "圣崖", 100.0,
            SequenceRng(*([0.0] * 40)),
            {"灵丹": 10}, item_lookup)
        self.assertEqual(doc.exp, 700)
        self.assertEqual(doc.ext["xueqi"], 700)
        self.assertEqual(doc.realm_index, 2)
        self.assertEqual(doc.physique_index, 2)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 3)
        self.assertEqual(extra_cultivation.level_of(doc, "xiangu"), 3)
        self.assertNotIn("mijing", worldline.state_of(doc)["tribulations"])
        self.assertEqual(worldline.state_of(doc)["tribulations"]["xiangu"]["status"], "failed")
        self.assertEqual(delta.get("灵丹"), -1)
        self.assertTrue(any("道基崩解" in note for note in notes))

    def test_saint_cliff_already_wounded_uses_random_one_to_three_levels(self):
        doc = eligible_doc(legacy_source={"道伤": 2})
        for track in extra_cultivation.TRACKS:
            extra_cultivation.set_level(doc, track, 5)
        doc.realm_index = doc.physique_index = 4
        # 道伤>1 时原版对 练气/炼体/秘境/仙古 四项各自随机扣 1-3 级（下限 1）。
        rng = SequenceRng(0.0, *([0.999] * 40))
        malignant.apply_dungeon_malignant(doc, "圣崖", 100.0, rng, {}, item_lookup)
        self.assertEqual(doc.realm_index, 1)
        self.assertEqual(doc.physique_index, 1)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 2)
        self.assertEqual(extra_cultivation.level_of(doc, "xiangu"), 2)

    def test_empty_inventory_does_not_create_negative_item_delta(self):
        doc = eligible_doc()
        delta, _notes = malignant.apply_dungeon_malignant(
            doc, "太初古矿", 100.0,
            SequenceRng(0.0, 0.0, 0.0, 0.0), {}, item_lookup)
        self.assertEqual(delta, {})

    def test_fall_reason_does_not_touch_breakking_credential_when_track_unchanged(self):
        doc = eligible_doc(legacy_source={"道伤": 0})
        extra_cultivation.set_level(doc, "mijing", 1)
        extra_cultivation.set_level(doc, "xiangu", 2)
        worldline.state_of(doc)["tribulations"] = {"mijing": {"status": "passed"}}
        malformed_but_source_safe = {"灵丹": 1}
        delta, _notes = malignant.apply_dungeon_malignant(
            doc, "圣崖", 100.0,
            SequenceRng(0.0, *([0.0] * 30)), malformed_but_source_safe, item_lookup)
        self.assertEqual(delta, {"灵丹": -1})
        self.assertIn("mijing", worldline.state_of(doc)["tribulations"])


if __name__ == "__main__":
    unittest.main()
