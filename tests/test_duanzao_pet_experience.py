import random

from core import duanzao
from core.player import PlayerDoc


NOW = 1_800_000.0
MATERIALS = {
    "星银": {"name": "星银", "type": "锻造", "攻": 1.0, "防": 0.8, "血": 0.6,
             "暴": 0.2, "金": 1, "木": 0, "土": 0, "水": 0, "火": 0},
}
TEMPLATES = [
    {"name": "赤马阔刀", "type": "武器", "atk": 0.02, "def": 0.01,
     "HP": 0.01, "稀有度": 1},
]


def _open_forge(active_pet):
    doc = PlayerDoc(uid="forge-pet", name="匠人", ext={"occupation": "炼器师"})
    if active_pet is not None:
        doc.ext["pet"] = active_pet
    ok, message, _ = duanzao.melt(doc, {"星银": 10}, "星银*1", MATERIALS.get)
    assert ok, message
    ok, message, _ = duanzao.start(doc, NOW)
    assert ok, message

    ok, message, _ = duanzao.open_forge(
        doc, "normal", {"星银": 10}, NOW + 2000,
        item_lookup=MATERIALS.get, templates=TEMPLATES, rng=random.Random(7),
    )
    assert ok, message
    return doc


def test_open_forge_applies_active_pet_forge_experience_bonus():
    baseline = _open_forge(None)
    with_pet = _open_forge({"type": "炼器", "加成": 0.2})

    assert baseline.ext["occupation_exp"] == 3560
    assert with_pet.ext["occupation_exp"] == 4272
