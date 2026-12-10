import json
import tempfile
import unittest
from pathlib import Path

from core import daotreasure, gongfa_teaching, ownway
from core.legacy_import import import_report, preflight
from infra.db import DataBase


class GongfaRegistryTests(unittest.TestCase):
    def test_registry_merge_compacts_duplicates_and_keeps_first_definition(self):
        world = {gongfa_teaching.DYNAMIC_GONGFA_KEY: [
            {"name": "同名功法", "class": "功法", "type": "帝经", "修炼加成": 5},
            {"name": "同名功法", "class": "功法", "type": "终极功法", "修炼加成": 20},
        ]}

        added = gongfa_teaching.merge_dynamic_gongfa_registry(world, [
            {"name": "同名功法", "class": "功法", "type": "仙帝法"},
            {"name": "新功法", "class": "功法", "type": "终极功法"},
            {"name": "新功法", "class": "功法", "type": "仙王法"},
        ])

        self.assertEqual(added, 1)
        self.assertEqual(
            gongfa_teaching.dynamic_gongfa_index(world)["同名功法"]["修炼加成"], 5)
        self.assertEqual(set(gongfa_teaching.dynamic_gongfa_index(world)), {"同名功法", "新功法"})


class IntegratedLegacyImportTests(unittest.TestCase):
    def test_preflight_keeps_treasure_and_dynamic_gongfa_sources_together(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "xiuxian_player").mkdir()
            (root / "xiuxian_player" / "1.json").write_text(
                json.dumps({"id": "1", "名号": "旧档道友"}), encoding="utf-8")
            (root / "innate_treasure_state.json").write_text(
                json.dumps({"owners": {"混沌钟": {"uid": "1", "at": 1}}}),
                encoding="utf-8")
            (root / "dao_treasure_state.json").write_text(
                json.dumps({"treasure": {"name": "大道至宝甲", "ownerId": "1"}}),
                encoding="utf-8")
            (root / "玩家自创帝经.json").write_text(
                json.dumps([{"name": "旧帝经", "class": "功法", "创造者ID": "1"}]),
                encoding="utf-8")
            skill_dir = root / "技能列表"
            skill_dir.mkdir()
            (skill_dir / "技能列表2.json").write_text(
                json.dumps([{"name": "旧道法", "class": "功法", "创造者ID": "1"}]),
                encoding="utf-8")

            report = preflight(root)

        self.assertTrue(report["ready"], report["errors"])
        self.assertIn("混沌钟", report["innate_treasure_state"]["owners"])
        self.assertEqual(report["dao_treasure_state"]["treasure"]["name"], "大道至宝甲")
        self.assertEqual([row["name"] for row in report["dynamic_gongfa"]], ["旧帝经"])
        self.assertEqual(report["dynamic_battle_skills"], [{
            "list_type": 2,
            "skill": {"name": "旧道法", "class": "功法", "创造者ID": "1"},
        }])


class IntegratedLegacyImportRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = DataBase(Path(self.temp_dir.name) / "legacy.sqlite")
        await self.db.connect()

    async def asyncTearDown(self):
        await self.db.close()
        self.temp_dir.cleanup()

    async def test_imported_dao_treasure_and_catalogs_are_visible_to_runtime(self):
        root_row = {"name": "已有功法", "class": "功法", "type": "帝经"}
        await self.db.save_calamity({gongfa_teaching.DYNAMIC_GONGFA_KEY: [root_row]})
        report = {
            "ready": True,
            "players": [],
            "custom_equipment": None,
            "innate_treasure_state": None,
            "dao_treasure_state": {
                "project": None,
                "treasure": {"name": "文明炉", "owner_id": "dao-owner", "origin": 12},
                "invites": {},
                "history": [],
                "gongfa_registry": [{
                    "name": "至宝旧功法", "class": "功法", "type": "终极功法",
                }],
            },
            "dynamic_gongfa": [{
                "name": "全服导入功法", "class": "功法", "type": "帝经",
            }],
            "dynamic_battle_skills": [{
                "list_type": 2,
                "skill": {"name": "全服导入战技", "class": "功法"},
            }],
            "dao_treasure_state_source": "legacy/dao_treasure_state.json",
            "source_sha256": {},
        }

        result = await import_report(self.db, report)

        state = await self.db.get_calamity()
        runtime_world = daotreasure.world_of(state)
        self.assertEqual(runtime_world["treasure"]["name"], "文明炉")
        self.assertEqual(set(gongfa_teaching.dynamic_gongfa_index(runtime_world)), {
            "已有功法", "至宝旧功法", "全服导入功法",
        })
        self.assertIn("全服导入战技", ownway.dynamic_battle_skill_index(runtime_world, 2))
        self.assertEqual(result["dynamic_gongfa"], 1)
        self.assertEqual(state["dao_treasure_state"]["treasure"]["name"], "文明炉")


if __name__ == "__main__":
    unittest.main()
