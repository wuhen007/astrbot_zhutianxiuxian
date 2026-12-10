import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import duanzao, xtzb
from core.player import PlayerDoc

NOW = 1_800_000.0

MATERIALS = {
    "星银": {"name": "星银", "type": "锻造", "攻": 1.0, "防": 0.8, "血": 0.6,
             "暴": 0.2, "金": 1, "木": 0, "土": 0, "水": 0, "火": 0},
}
TEMPLATES = [
    {"name": "赤马阔刀", "type": "武器", "atk": 0.02, "def": 0.01, "HP": 0.01, "稀有度": 1},
    {"name": "玄龟盾", "type": "护具", "atk": 0.01, "def": 0.4, "HP": 0.3, "稀有度": 3},
    {"name": "混沌珠", "type": "法宝", "atk": 0.2, "def": 0.2, "HP": 0.2, "稀有度": 6},
]


def lookup(name):
    return MATERIALS.get(name)


def forge_doc(uid="myriad-forge"):
    return PlayerDoc(uid=uid, name="匠人", realm_index=25,
                     ext={"occupation": "炼器师", "occupation_level": 20})


def arm_furnace(doc, now, *, multiplier=2, bonus=0.5, kind="万道神炉"):
    st = xtzb.state_of(doc, now)
    st["current"] = kind
    st["furnace_pending"] = {"multiplier": multiplier, "furnace_bonus": bonus,
                             "expires_at": now + 3600}
    xtzb.save(doc, st)


def open_normal(doc):
    return duanzao.open_forge(doc, "normal", {"星银": 10}, NOW + 2000,
                              item_lookup=lookup, templates=TEMPLATES,
                              rng=random.Random(7))


class MyriadFurnaceForgeTests(unittest.TestCase):
    def test_forge_consumes_pending_and_adds_half_coefficient(self):
        doc = forge_doc()
        self.assertTrue(duanzao.melt(doc, {"星银": 10}, "星银*1", lookup)[0])
        self.assertTrue(duanzao.start(doc, NOW)[0])
        arm_furnace(doc, NOW)

        ok, msg, _delta = open_normal(doc)
        self.assertTrue(ok)
        self.assertIn("【万道开炉】", msg)
        self.assertIn("+0.50", msg)
        self.assertIsNone(xtzb.state_of(doc, NOW + 2000).get("furnace_pending"))

    def test_without_pending_forge_has_no_furnace_note(self):
        doc = forge_doc("myriad-forge-cold")
        self.assertTrue(duanzao.melt(doc, {"星银": 10}, "星银*1", lookup)[0])
        self.assertTrue(duanzao.start(doc, NOW)[0])

        ok, msg, _delta = open_normal(doc)
        self.assertTrue(ok)
        self.assertNotIn("万道开炉", msg)

    def test_expired_pending_is_dropped(self):
        doc = forge_doc("myriad-forge-old")
        self.assertTrue(duanzao.melt(doc, {"星银": 10}, "星银*1", lookup)[0])
        self.assertTrue(duanzao.start(doc, NOW)[0])
        arm_furnace(doc, NOW)
        doc.ext["xtzb"]["furnace_pending"]["expires_at"] = NOW - 1

        ok, msg, _delta = open_normal(doc)
        self.assertTrue(ok)
        self.assertNotIn("万道开炉", msg)
        self.assertIsNone(xtzb.state_of(doc, NOW + 2000).get("furnace_pending"))


class MyriadFurnaceAlchemyTests(unittest.TestCase):
    def test_alchemy_consumes_multiplier_when_holding_furnace(self):
        doc = forge_doc("myriad-alchemy")
        arm_furnace(doc, NOW, multiplier=3)
        value = xtzb.consume_furnace_pending(doc, "alchemy", NOW)
        self.assertEqual({"multiplier": 3}, value)
        self.assertIsNone(xtzb.state_of(doc, NOW).get("furnace_pending"))

    def test_alchemy_keeps_pending_for_other_treasure(self):
        doc = forge_doc("myriad-alchemy-other")
        arm_furnace(doc, NOW, multiplier=2, kind="盘古幡")
        self.assertIsNone(xtzb.consume_furnace_pending(doc, "alchemy", NOW))
        self.assertIsNotNone(xtzb.state_of(doc, NOW).get("furnace_pending"))


if __name__ == "__main__":
    unittest.main()
