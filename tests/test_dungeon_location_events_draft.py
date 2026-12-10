"""Unrun source-parity draft for dungeon_location_events.apply_dungeon_location_events."""

import unittest

from core import dungeon_location_events as location, zhengdao
from core.player import PlayerDoc


class SequenceRng:
    def __init__(self, *values):
        self.values = list(values)
        self.calls = 0

    def random(self):
        self.calls += 1
        return self.values.pop(0) if self.values else 0.0


def make_doc(*, met_zhangwuye=False, **ext):
    ext = {"xueqi": 1_000, **ext}
    if met_zhangwuye:
        # 张五爷 1% 事件在遮天位面恒定先掷；无关用例里直接置为已遇。
        ext["story"] = {"chars": {"张五爷": {"met": True}}}
    return PlayerDoc(uid="location-draft", name="测试道友", realm_index=0,
                     physique_index=0, exp=1_000, ext=ext)


class DungeonLocationEventsDraftTests(unittest.TestCase):
    def test_pangu_gate_learns_technique_without_granting_inventory_item(self):
        doc = make_doc(met_zhangwuye=True, linggen={"name": "普通", "type": "体质"})
        world = {}
        result = location.apply_dungeon_location_events(
            doc, "太玄门", 100, SequenceRng(0.0), {"菩提子": 1},
            plane_name="遮天位面", world=world, raw_won=False)
        self.assertEqual(doc.ext["gongfa"], ["皆字秘"])
        self.assertEqual(result["items"], {})
        self.assertEqual(world["dungeon_location_unique_techniques"]["皆字秘"], doc.uid)

    def test_global_unique_claim_blocks_second_doc(self):
        world = {"dungeon_location_unique_techniques": {"皆字秘": "first"}}
        doc = make_doc(met_zhangwuye=True)
        result = location.apply_dungeon_location_events(
            doc, "太玄门", 100, SequenceRng(0.0), {"菩提子": 1},
            plane_name="遮天位面", world=world)
        self.assertEqual(doc.ext.get("gongfa", []), [])
        self.assertEqual(result["items"], {})
        self.assertTrue(any("参透" in note for note in result["notes"]))

    def test_daxia_consumes_fragment_only_when_success_roll_passes(self):
        doc = make_doc(met_zhangwuye=True)
        result = location.apply_dungeon_location_events(
            doc, "大夏祖庙", 100, SequenceRng(0.01), {"龙纹黑金残块": 1},
            plane_name="遮天位面", world={})
        self.assertEqual(doc.ext["gongfa"], ["太皇经·化龙卷"])
        self.assertEqual(result["items"], {"龙纹黑金残块": -1})

        failed = location.apply_dungeon_location_events(
            make_doc(met_zhangwuye=True), "大夏祖庙", 100, SequenceRng(.5),
            {"龙纹黑金残块": 1}, plane_name="遮天位面", world={})
        self.assertEqual(failed["items"], {})

    def test_zhang_wuye_requires_shatian_plane_and_is_one_time(self):
        doc = make_doc()
        no_event = location.apply_dungeon_location_events(
            doc, "荒古禁地", 100, SequenceRng(0.0), {}, plane_name="凡间", world={})
        self.assertEqual(no_event["items"], {})
        event = location.apply_dungeon_location_events(
            doc, "荒古禁地", 100, SequenceRng(0.0, .5), {},
            plane_name="遮天位面", world={})
        self.assertEqual(event["items"], {"源师转职凭证": 1})
        second = location.apply_dungeon_location_events(
            doc, "荒古禁地", 100, SequenceRng(0.0), {},
            plane_name="遮天位面", world={})
        self.assertEqual(second["items"], {})

    def test_dahuang_unique_treasures_require_source_body_type_and_roll_ranges(self):
        doc = make_doc(linggen={"name": "圣体", "type": "圣体"})
        result = location.apply_dungeon_location_events(
            doc, "荒古禁地", 100, SequenceRng(.001, .5), {}, world={})
        self.assertEqual(result["items"], {"三世铜棺": 1, "真龙之血": 1,
                                           "悟道古茶树幼苗": 1})
        wrong_root = location.apply_dungeon_location_events(
            make_doc(linggen={"name": "普通", "type": "体质"}),
            "荒古禁地", 100, SequenceRng(.001), {}, world={})
        self.assertEqual(wrong_root["items"], {})

    def test_saint_cliff_terminal_skills_are_learned_but_not_inventory_drops(self):
        doc = make_doc(
            met_zhangwuye=True,
            linggen={"name": "小成圣体", "type": "小成圣体"},
            火星圣体道痕=1,
        )
        result = location.apply_dungeon_location_events(
            doc, "圣崖", 100, SequenceRng(0.0, 0.0), {"菩提子": 1},
            plane_name="遮天位面", world={})
        self.assertEqual(set(doc.ext["gongfa"]), {"终极圣体秘术", "行字秘"})
        self.assertEqual(result["items"], {})

    def test_stone_village_is_post_malignant_and_reports_applied_exp_once(self):
        doc = make_doc(legacy_source={"极境": ["2"]})
        before = location.apply_dungeon_location_events(
            doc, "石村", 100, SequenceRng(), {}, phase=location.BEFORE_MALIGNANT)
        self.assertEqual(before["resource_delta"], {"exp": 0, "xueqi": 0})
        after = location.apply_dungeon_location_events(
            doc, "石村", 100, SequenceRng(), {}, phase=location.AFTER_MALIGNANT)
        self.assertEqual(after["resource_delta"]["exp"], 100)
        self.assertEqual(doc.exp, 1_100)
        self.assertTrue(doc.ext["story"]["chars"]["柳神"]["met"])

    def test_bati_ancestral_baptism_is_idempotent_and_clears_dao_wound(self):
        doc = make_doc(linggen={"name": "小成·苍天霸体", "type": "小成霸体"})
        zhengdao.add_wounds(doc, 2, "draft", 100)
        first = location.apply_dungeon_location_events(
            doc, "霸体祖星", 100, SequenceRng(), {}, world={})
        self.assertEqual(first["resource_delta"], {"exp": 50_000_000, "xueqi": 50_000_000})
        self.assertEqual(zhengdao.peek(doc), 0)
        second = location.apply_dungeon_location_events(
            doc, "霸体祖星", 100, SequenceRng(), {}, world={})
        self.assertEqual(second["resource_delta"], {"exp": 0, "xueqi": 0})


if __name__ == "__main__":
    unittest.main()
