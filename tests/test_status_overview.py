import unittest

from core.player import PlayerDoc
from core.status_overview import overview, text_lines


class StatusOverviewTests(unittest.TestCase):
    def test_inner_world_summary_is_visible_in_cards_and_text_without_mutating_save(self):
        doc = PlayerDoc(
            uid="status-overview",
            ext={
                "inner_world": {
                    "level": 2,
                    "items": {"灵草": 3, "丹药": 2},
                },
            },
        )
        before = doc.model_dump()

        cards = overview(doc, 1_800_000_000)

        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["key"], "inner_world")
        self.assertEqual(cards[0]["title"], "内景地")
        self.assertEqual(
            cards[0]["rows"],
            [
                {"label": "等级", "value": "2 级"},
                {"label": "储物", "value": "5 件物品"},
            ],
        )
        self.assertEqual(
            text_lines(cards),
            ["--- 其他玩法 ---", "内景地：等级: 2 级｜储物: 5 件物品"],
        )
        self.assertEqual(doc.model_dump(), before)


if __name__ == "__main__":
    unittest.main()
