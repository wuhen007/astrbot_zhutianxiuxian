import random
import unittest

from core import xiaoshijie as xs


class _FixedRandom(random.Random):
    def __init__(self, value):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value


class CropYieldParityTests(unittest.TestCase):
    def test_no_field_level_yield_multiplier(self):
        crop = {"seed": "大夏神药种子", "浇灌记录": []}
        amount, _ = xs.crop_yield(1, crop, 1.0, 1.0, _FixedRandom(0.99))
        self.assertEqual(amount, 1)

    def test_watering_extra_yield_applies_once(self):
        crop = {"seed": "大夏神药种子", "浇灌记录": [
            {"道具": "草木精华露", "产量加成": 1, "返种加成": 10}]}
        amount, _ = xs.crop_yield(1, crop, 2.0, 1.0, _FixedRandom(0.99))
        self.assertEqual(amount, 4)

    def test_seed_return_chance_caps_at_ninety_before_memory_multiplier(self):
        crop = {"seed": "大夏神药种子", "浇灌记录": [
            {"道具": "掌天灵液", "产量加成": 3, "返种加成": 80},
            {"道具": "掌天灵液", "产量加成": 3, "返种加成": 80}]}
        # 基础 10 + 160 → 先封顶 90，再 ×1.0：roll 0.91 不返种，roll 0.89 返种
        _amount, returned = xs.crop_yield(1, crop, 1.0, 1.0, _FixedRandom(0.91))
        self.assertFalse(returned)
        _amount, returned = xs.crop_yield(1, crop, 1.0, 1.0, _FixedRandom(0.89))
        self.assertTrue(returned)

    def test_memory_multiplier_applies_after_cap_and_can_reach_full(self):
        crop = {"seed": "大夏神药种子", "浇灌记录": [
            {"道具": "掌天灵液", "产量加成": 3, "返种加成": 80}]}
        # 封顶 90 × 2.0 → 再次封顶 100：roll 0.999 仍返种
        _amount, returned = xs.crop_yield(1, crop, 1.0, 2.0, _FixedRandom(0.999))
        self.assertTrue(returned)

    def test_shanhe_treasure_doubles_smallworld_yield(self):
        from core.player import PlayerDoc
        doc = PlayerDoc(uid="shanhe", ext={"xtzb": {"current": "山河社稷图"}})
        self.assertEqual(xs.world_yield_multiplier(doc, "smallworld"), 2.0)

    def test_moon_palace_authority_does_not_boost_yield(self):
        from core import suiyun
        from core.player import PlayerDoc
        seals = {name: True for name, *_rest in suiyun.SEALS}
        doc = PlayerDoc(uid="yuegong", ext={
            "suiyun": {"awake": True, "stage": 5, "seals": seals},
            "equipment": {"至宝": {"name": suiyun.TREASURE}},
        })
        self.assertTrue(suiyun.has_moon_palace_authority(doc))
        # 原版月宫只加栖息位，产量倍率仍只看山河社稷图。
        self.assertEqual(xs.world_yield_multiplier(doc, "smallworld"), 1.0)


if __name__ == "__main__":
    unittest.main()
