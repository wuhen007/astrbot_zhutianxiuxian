import unittest

from core import bloodline, equipment, life_source
from core.player import PlayerDoc


LEVELS = [{"level_id": 0, "基础攻击": 100, "基础防御": 200,
           "基础血量": 300, "基础暴击": 0}]


def saint_doc(uid: str, *, exp: int = 2_000_000_000, xueqi: int = 2_000_000_000,
              ultimate=None, ultimate_bonus: int = 0, legacy_source=None,
              gongfa=None) -> PlayerDoc:
    ext = {
        "linggen": {"name": "大成荒古圣体", "type": "大成圣体", "origin": 0},
        "gongfa": list(gongfa if gongfa is not None else ["圣体秘术", "终极圣体秘术"]),
        "xueqi": xueqi,
        "bloodline": {
            "line": "圣体", "stage": 2,
            "secret": {name: 100 for name in bloodline.SECRETS},
            "attribute_bonus": 0,
            "ultimate_secret": dict(ultimate or {}),
            "ultimate_attribute_bonus": ultimate_bonus,
            "ultimate_legacy_migrated": True,
        },
    }
    if legacy_source is not None:
        ext["legacy_source"] = dict(legacy_source)
        ext["bloodline"].pop("ultimate_legacy_migrated")
    doc = PlayerDoc(uid=uid, exp=exp, ext=ext)
    life_source.set_current(doc, life_source.root_base(doc))
    return doc


class UltimateSaintBodyTests(unittest.TestCase):
    def test_batch_progress_cost_and_layer_multiplier(self):
        doc = saint_doc("ultimate-batch")
        doc.ext["hp"] = 100
        doc.ext["hp_max"] = 200

        ok, message = bloodline.train_ultimate_secret(doc, "5")

        self.assertTrue(ok)
        state = bloodline.state_of(doc)
        self.assertEqual(state["ultimate_secret"]["仙台一层天"], 20)
        self.assertEqual(sum(state["ultimate_secret"].values()), 20)
        self.assertEqual(state["ultimate_attribute_bonus"], 450_000_000)
        self.assertEqual(doc.exp, 2_000_000_000 - 253_333_333)
        self.assertEqual(doc.ext["xueqi"], 2_000_000_000 - 253_333_333)
        self.assertEqual(doc.ext["hp"], 450_000_100)
        self.assertEqual(doc.ext["hp_max"], 450_000_200)
        self.assertIn("【终极圣体秘术·仙台修炼】×5", message)

        next_layer = saint_doc("ultimate-second", ultimate={"仙台一层天": 100})
        ok, _ = bloodline.train_ultimate_secret(next_layer)
        self.assertTrue(ok)
        self.assertEqual(bloodline.state_of(next_layer)["ultimate_attribute_bonus"], 108_000_000)

    def test_completion_adds_half_layer_multiplier_and_five_attempt_cap(self):
        doc = saint_doc("ultimate-complete", ultimate={"仙台一层天": 96})

        ok, message = bloodline.train_ultimate_secret(doc, "1")

        self.assertTrue(ok)
        state = bloodline.state_of(doc)
        self.assertEqual(state["ultimate_secret"]["仙台一层天"], 100)
        self.assertEqual(state["ultimate_attribute_bonus"], 135_000_000)
        self.assertIn("圆满奖励 +45000000", message)

        capped = saint_doc("ultimate-cap")
        ok, cap_message = bloodline.train_ultimate_secret(capped, "8")
        self.assertTrue(ok)
        self.assertEqual(bloodline.state_of(capped)["ultimate_secret"]["仙台一层天"], 20)
        self.assertIn("已按上限结算", cap_message)

    def test_rejects_missing_great_saint_root_base_secret_and_life_source(self):
        wrong_root = saint_doc("ultimate-wrong-root")
        wrong_root.ext["linggen"]["type"] = "小成圣体"
        ok, _ = bloodline.train_ultimate_secret(wrong_root)
        self.assertFalse(ok)
        self.assertNotIn("终极圣体秘术", wrong_root.ext["gongfa"])

        no_skill = saint_doc("ultimate-no-skill", gongfa=["圣体秘术"])
        ok, _ = bloodline.train_ultimate_secret(no_skill)
        self.assertFalse(ok)

        unfinished = saint_doc("ultimate-unfinished")
        unfinished.ext["bloodline"]["secret"]["化龙"] = 96
        ok, message = bloodline.train_ultimate_secret(unfinished)
        self.assertFalse(ok)
        self.assertIn("四大秘境圆满", message)

        wounded = saint_doc("ultimate-wounded")
        life_source.set_current(wounded, 99)
        ok, message = bloodline.train_ultimate_secret(wounded)
        self.assertFalse(ok)
        self.assertIn("生命本源亏空", message)

    def test_legacy_progress_migrates_and_ineligible_root_is_cleared_lazily(self):
        migrated = saint_doc(
            "ultimate-legacy",
            legacy_source={
                "仙台秘境完成度": {"仙台一层天": 40, "仙台二层天": 100},
                "仙台秘境加成": 315_000_000,
            },
        )
        state = bloodline.state_of(migrated)
        self.assertEqual(state["ultimate_secret"]["仙台一层天"], 40)
        self.assertEqual(state["ultimate_secret"]["仙台二层天"], 100)
        self.assertEqual(state["ultimate_attribute_bonus"], 315_000_000)

        washed = saint_doc(
            "ultimate-washed", ultimate={"仙台一层天": 100},
            ultimate_bonus=135_000_000)
        washed.ext["linggen"]["type"] = "伪灵根"
        washed.ext["xueqi"] = 0
        stats = equipment.aggregate(washed, LEVELS, lambda _name: None)
        state = bloodline.state_of(washed)
        self.assertEqual((stats.atk, stats.defense, stats.hp), (100, 200, 300))
        self.assertEqual(state["ultimate_secret"], {name: 0 for name in bloodline.ULTIMATE_LAYERS})
        self.assertEqual(state["ultimate_attribute_bonus"], 0)
        self.assertNotIn("终极圣体秘术", washed.ext["gongfa"])

    def test_equipment_aggregate_applies_base_and_ultimate_bonuses_for_great_saint_only(self):
        doc = saint_doc("ultimate-aggregate", ultimate_bonus=135_000_000)
        doc.ext["bloodline"]["attribute_bonus"] = 12
        doc.ext["xueqi"] = 0

        stats = equipment.aggregate(doc, LEVELS, lambda _name: None)

        self.assertEqual((stats.atk, stats.defense, stats.hp),
                         (135_000_112, 135_000_212, 135_000_312))


if __name__ == "__main__":
    unittest.main()
