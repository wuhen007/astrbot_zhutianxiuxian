"""Behavior regressions for generic recipe lookup, costs, and synthesis results."""

import unittest

from core.player import PlayerDoc
from core.recipe_synthesis import plan


class RecipeSynthesisTests(unittest.TestCase):
    def test_xutian_inheritance_gates_jieguang_and_preserves_inputs_on_failure(self):
        doc = PlayerDoc(uid="craft", ext={})
        recipe = {
            "name": "劫光令", "class": "道具", "amount": 1,
            "传承要求": "虚天之主传承",
            "materials": [{"name": "天外清风", "amount": 3},
                          {"name": "世界石", "amount": 1},
                          {"name": "符纸", "amount": 10}],
        }
        ok, message, original, debit, credit = plan(
            doc, recipe, {"天外清风": 3, "世界石": 1, "符纸": 10}, 1)
        self.assertFalse(ok)
        self.assertIn("虚天之主传承", message)
        self.assertEqual(debit, {})
        self.assertEqual(credit, {})
        self.assertNotIn("虚天之主传承", original.ext)

    def test_xutian_inheritance_unlocks_output_and_item_debits(self):
        doc = PlayerDoc(uid="craft", ext={"虚天之主传承": True})
        recipe = {
            "name": "劫光令", "class": "道具", "amount": 1,
            "传承要求": "虚天之主传承",
            "materials": [{"name": "天外清风", "amount": 3},
                          {"name": "世界石", "amount": 1},
                          {"name": "符纸", "amount": 10}],
        }
        ok, _message, _updated, debit, credit = plan(
            doc, recipe, {"天外清风": 6, "世界石": 2, "符纸": 20}, 2)
        self.assertTrue(ok)
        self.assertEqual(debit, {"天外清风": 6, "世界石": 2, "符纸": 20})
        self.assertEqual(credit, {"劫光令": 2})

    def test_costs_use_the_existing_source_stone_wallet_without_mutating_input(self):
        doc = PlayerDoc(uid="cost", ext={"yuanshi": {"amount": 99, "ledger": ["keep"]}})
        recipe = {"name": "测试物", "class": "道具", "amount": 1,
                  "materials": [], "costs": {"源石": 25}}
        ok, _message, updated, _debit, credit = plan(doc, recipe, {}, 2)
        self.assertTrue(ok)
        self.assertEqual(updated.ext["yuanshi"]["amount"], 49)
        self.assertEqual(updated.ext["yuanshi"]["ledger"], ["keep"])
        self.assertEqual(doc.ext["yuanshi"]["amount"], 99)
        self.assertEqual(credit, {"测试物": 2})


if __name__ == "__main__":
    unittest.main()
