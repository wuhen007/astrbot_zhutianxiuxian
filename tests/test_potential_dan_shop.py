from __future__ import annotations

import json
import unittest
from pathlib import Path

from core import auto_task, items
from core.player import PlayerDoc


ROOT = Path(__file__).resolve().parents[1]


class PotentialDanShopTests(unittest.TestCase):
    def test_starter_redeem_contains_ten_potential_pills(self):
        rows = json.loads((ROOT / "data/item/兑换码.json").read_text(encoding="utf-8-sig"))
        starter = next(row for row in rows if row.get("code") == "新手礼包")

        self.assertEqual(starter["items"].get("潜力丹"), 10)

        player = PlayerDoc(uid="starter-redeem", stones=0)
        ok, _message, rewards, _stones = auto_task.redeem(
            player, rows, "新手礼包", 1_700_000_000)
        self.assertTrue(ok)
        self.assertEqual(rewards["潜力丹"], 10)

    def test_market_sells_potential_pill_for_exactly_ten_thousand(self):
        rows = json.loads(
            (ROOT / "data/item/商店/商品列表.json").read_text(encoding="utf-8-sig"))
        pill = next(row for row in rows if row.get("name") == "潜力丹")

        self.assertEqual(items.item_buy_price(pill, markup=9.0), 10_000)
        self.assertEqual(pill.get("每周限购"), 10)
        page, pages, _current = items.shop_page(rows, 1, 48, 1.2)
        self.assertEqual(len(page), len(rows))
        self.assertEqual(pages, 1)

    def test_weekly_limit_is_per_player_and_resets_on_beijing_monday(self):
        player = PlayerDoc(uid="weekly-potential", stones=200_000)
        pill = {"name": "潜力丹", "坊市售价": 10_000}
        this_week = 1_700_000_000.0

        ok, message, player, inventory = items.buy(player, pill, 7, 1.2, this_week)
        self.assertTrue(ok)
        self.assertEqual(player.stones, 130_000)
        self.assertEqual(inventory, {"潜力丹": 7})
        self.assertIn("本周限购剩余 3/10", message)

        ok, message, unchanged, inventory = items.buy(player, pill, 4, 1.2, this_week)
        self.assertFalse(ok)
        self.assertEqual(unchanged.stones, 130_000)
        self.assertEqual(inventory, {})
        self.assertIn("本周还可购买 3 颗", message)

        ok, _message, player, inventory = items.buy(player, pill, 3, 1.2, this_week)
        self.assertTrue(ok)
        self.assertEqual(inventory, {"潜力丹": 3})

        ok, _message, unchanged, _inventory = items.buy(player, pill, 1, 1.2, this_week)
        self.assertFalse(ok)
        self.assertEqual(unchanged.stones, 100_000)

        next_week = this_week + 7 * 86400
        ok, _message, player, inventory = items.buy(player, pill, 10, 1.2, next_week)
        self.assertTrue(ok)
        self.assertEqual(inventory, {"潜力丹": 10})
        self.assertEqual(player.stones, 0)


if __name__ == "__main__":
    unittest.main()
