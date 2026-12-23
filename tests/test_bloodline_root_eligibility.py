from __future__ import annotations

import unittest

from core import bloodline, extra_cultivation, linggen
from core.player import PlayerDoc


class _PseudoRootRandom:
    def random(self) -> float:
        return 0.99


class BloodlineRootEligibilityTests(unittest.TestCase):
    def test_saint_training_binds_route_and_wash_clears_route_and_technique(self):
        doc = PlayerDoc(
            uid="bloodline-wash",
            exp=10_000_000,
            ext={
                "linggen": {"id": 1, "name": "荒古圣体", "type": "圣体", "eff": 1},
                "gongfa": ["圣体秘术", "其他功法"],
                "xueqi": 10_000_000,
            },
        )
        extra_cultivation.select_track(doc, "mijing")
        extra_cultivation.set_level(doc, "mijing", 9)

        ok, _message = bloodline.train_secret(doc, "轮海")

        self.assertTrue(ok)
        trained = bloodline.state_of(doc)
        self.assertEqual(trained["line"], "圣体")
        self.assertEqual(trained["secret"]["轮海"], 5)
        self.assertEqual(trained["attribute_bonus"], 2_250_000)

        entries = [{"id": 2, "name": "伪灵根", "type": "伪灵根", "eff": 0.1}]
        _old, _new, washed = linggen.refine(doc, entries, _PseudoRootRandom())

        reset = bloodline.state_of(washed)
        self.assertEqual(reset["line"], "")
        self.assertEqual(reset["secret"], {name: 0 for name in bloodline.SECRETS})
        self.assertEqual(reset["attribute_bonus"], 0)
        self.assertEqual(washed.ext["gongfa"], ["其他功法"])

    def test_legacy_progress_without_route_marker_is_cleared_after_root_change(self):
        doc = PlayerDoc(uid="legacy-bloodline", ext={
            "linggen": {"name": "凡体", "type": "伪灵根"},
            "bloodline": {
                "secret": {"轮海": 50, "道宫": 0, "四极": 0, "化龙": 0},
                "attribute_bonus": 12_000,
            },
            "gongfa": ["圣体秘术"],
        })

        reset = bloodline.state_of(doc)

        self.assertEqual(reset["secret"], {name: 0 for name in bloodline.SECRETS})
        self.assertEqual(reset["attribute_bonus"], 0)
        self.assertEqual(doc.ext["gongfa"], [])

    def test_saint_tao_body_status_does_not_offer_unreachable_awakenings(self):
        doc = PlayerDoc(uid="saint-tao", ext={
            "linggen": {"name": "先天圣体道胎", "type": "圣体道胎"},
        })

        text = bloodline.status_text(doc)

        self.assertIn("不再沿荒古圣体两阶觉醒线晋阶", text)
        self.assertIn("#修炼圣体秘术", text)
        self.assertNotIn("下一阶【", text)


if __name__ == "__main__":
    unittest.main()
