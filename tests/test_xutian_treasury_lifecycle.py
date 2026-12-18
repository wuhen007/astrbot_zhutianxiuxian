"""Behavior regressions for virtual-treasury key acquisition and repeat clears."""

import unittest
from unittest.mock import patch

from core import yuanshen, xutian_treasury
from core.player import PlayerDoc


class _Roll:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value


class XutianTreasuryLifecycleDraft(unittest.TestCase):
    def _player(self, first_clear):
        place_id = 899
        player = PlayerDoc(uid="treasury", ext={
            "yuanshen": {"level": 0, "cur": 100, "max": 100,
                         "first_clear": [place_id] if first_clear else [],
                         "shenyou": {"place_id": place_id, "place_name": "测试位面",
                                     "layer": 1, "actions": 2, "pending": None,
                                     "max_layer": 1, "guanxiang": 2, "consumed": 0,
                                     "findings": []}},
        })
        place = {"id": place_id, "name": "测试位面", "depth": 1, "require": 0,
                 "layers": [{"name": "终层", "cost": 1}]}
        return player, place

    def _win(self, _doc, _place, _layer, rng=None):
        return {"won": True, "name": "守关残魂", "log": [], "lost": 0,
                "remaining": 100, "guardian_hp": 0}

    def test_first_clear_always_yields_key_and_repeat_clear_uses_original_five_percent(self):
        first, place = self._player(first_clear=False)
        with patch.object(yuanshen, "PLACES", [place]), \
                patch.object(yuanshen, "guardian_battle", self._win):
            ok, _message, items = yuanshen.deep(first, now=1.0, rng=_Roll(0.99))
        self.assertTrue(ok)
        self.assertEqual(items, {"虚天神钥": 1})

        repeat, place = self._player(first_clear=True)
        with patch.object(yuanshen, "PLACES", [place]), \
                patch.object(yuanshen, "guardian_battle", self._win):
            ok, _message, items = yuanshen.deep(repeat, now=1.0,
                                                rng=_Roll(xutian_treasury.REPEAT_CLEAR_KEY_CHANCE / 2))
        self.assertTrue(ok)
        self.assertEqual(items, {"虚天神钥": 1})

        repeat, place = self._player(first_clear=True)
        with patch.object(yuanshen, "PLACES", [place]), \
                patch.object(yuanshen, "guardian_battle", self._win):
            ok, _message, items = yuanshen.deep(repeat, now=1.0,
                                                rng=_Roll(xutian_treasury.REPEAT_CLEAR_KEY_CHANCE))
        self.assertTrue(ok)
        self.assertEqual(items, {})


if __name__ == "__main__":
    unittest.main()
