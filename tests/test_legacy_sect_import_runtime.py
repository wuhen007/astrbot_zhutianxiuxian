import asyncio
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.legacy_import import import_report, normalize_association, normalize_player
from infra.db import DataBase


def sect_report():
    roles = {
        "宗主": "master", "副宗主": "deputy", "长老": "elder",
        "内门弟子": "inner", "外门弟子": "outer",
    }
    raw = {
        "宗门名称": "青云宗", "宗门等级": 3, "灵石池": 987_654,
        "创立时间": ["2023-11-14", 1_700_000_000_000],
        "所有成员": [f"qg_{uid}" for uid in roles.values()],
        "宗主": "qg_master", "维护时间": 1_700_000_010_000,
        "宗门驻地": "昆仑山", "宗门建设等级": 4,
        "大阵血量": 12_345, "最低加入境界": 12, "power": 1,
        "宗门神兽": "麒麟", "宗门弟子": [], "宗门弟子序号": 7,
        "宗门仓库": {"药材": 2, "丹药": 3, "法器": 4},
        "宗门声望": 21,
        "宗门运营": {"上次结算": 1_700_000_020_000, "连续运营": 3},
    }
    raw.update({role: [f"qg_{uid}"] for role, uid in roles.items() if role != "宗主"})
    mapped, error = normalize_association(raw, source_name="青云宗")
    if error:
        raise AssertionError(error)
    players = []
    for role, uid in roles.items():
        doc, warnings = normalize_player({
            "id": f"qg_{uid}", "名号": uid, "灵石": 100,
            "宗门": {"宗门名称": "青云宗", "职位": role,
                     "time": ["2023-11-14", 1_700_000_000_000]},
        }, uid)
        if warnings:
            raise AssertionError(warnings)
        players.append({"uid": uid, "doc": doc, "inventory": {"旧档丹药": 2}})
    return {"ready": True, "players": players, "sects": [mapped]}


class LegacySectImportRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = DataBase(Path(self.temp_dir.name) / "legacy-sect.sqlite")
        await self.db.connect()

    async def asyncTearDown(self):
        await self.db.close()
        self.temp_dir.cleanup()

    async def test_import_restores_sect_entity_roles_and_deep_state(self):
        await self.db.save_calamity({"marker": "keep", "sect_deep": {"另一宗": {"build": 9}}})
        report = sect_report()

        result = await import_report(self.db, report)

        self.assertEqual((result["imported"], result["skipped"]), (5, 0))
        row = await self.db.get_sect("青云宗")
        self.assertEqual(row, {
            "name": "青云宗", "master_uid": "master", "level": 3,
            "fund": 987_654, "created_at": 1_700_000_000, "score": 0,
        })
        for entry in report["players"]:
            self.assertEqual(await self.db.get_player(entry["uid"]), entry["doc"])
            self.assertEqual(await self.db.get_inventory(entry["uid"]), entry["inventory"])
        world = await self.db.get_calamity()
        self.assertEqual(world["marker"], "keep")
        self.assertEqual(world["sect_deep"]["另一宗"], {"build": 9})
        deep = world["sect_deep"]["青云宗"]
        self.assertEqual((deep["place"], deep["build"], deep["array_hp"], deep["gate"]),
                         ("昆仑山", 4, 12_345, 12))
        for key in ("upkeep_at", "power", "beast", "disciples", "disciple_seq", "store",
                    "reputation", "ops_at", "ops_streak", "legacy_source"):
            self.assertEqual(deep[key], report["sects"][0][key])

    async def test_repeat_import_preserves_live_players_roles_inventory_and_sect(self):
        report = sect_report()
        await import_report(self.db, report)
        live_player = await self.db.get_player("outer")
        live_player["name"] = "本地进度"
        live_player["stones"] = 555
        live_player["ext"]["sect_role"] = "长老"
        live_player["ext"]["local_progress"] = {"runs": 8}
        await self.db.save_player(live_player)
        await self.db.add_items("outer", {"本地丹药": 3})
        live_inventory = await self.db.get_inventory("outer")
        await self.db.update_sect("青云宗", 4, 123_456)
        live_sect = await self.db.get_sect("青云宗")
        live_world = await self.db.get_calamity()
        live_world["sect_deep"]["青云宗"]["build"] = 12
        live_world["sect_deep"]["青云宗"]["ops_log"] = ["本地运营"]
        await self.db.save_calamity(live_world)

        result = await import_report(self.db, report)

        self.assertEqual((result["imported"], result["skipped"]), (0, 5))
        self.assertEqual(await self.db.get_player("outer"), live_player)
        self.assertEqual(await self.db.get_inventory("outer"), live_inventory)
        self.assertEqual(await self.db.get_sect("青云宗"), live_sect)
        self.assertEqual(await self.db.get_calamity(), live_world)

    async def test_failure_after_deep_save_rolls_back_players_items_sect_and_world(self):
        report = sect_report()
        original_player = copy.deepcopy(report["players"][0]["doc"])
        original_player["name"] = "本地宗主"
        original_player["stones"] = 765
        await self.db.save_player(original_player)
        await self.db.add_items("master", {"本地物品": 9})
        await self.db.create_sect("另一宗", "local-master", 123)
        await self.db.update_sect("另一宗", 2, 456)
        original_sect = await self.db.get_sect("另一宗")
        original_world = {"marker": "before", "sect_deep": {"另一宗": {"build": 9}}}
        await self.db.save_calamity(original_world)
        save_calamity = self.db.save_calamity

        async def fail_after_save(world):
            await save_calamity(world)
            self.assertIn("青云宗", (await self.db.get_calamity())["sect_deep"])
            raise RuntimeError("injected after sect deep write")

        with patch.object(self.db, "save_calamity", side_effect=fail_after_save):
            with self.assertRaisesRegex(RuntimeError, "injected after sect deep write"):
                await import_report(self.db, report, overwrite=True)

        self.assertEqual(await self.db.get_player("master"), original_player)
        self.assertEqual(await self.db.get_inventory("master"), {"本地物品": 9})
        for uid in ("deputy", "elder", "inner", "outer"):
            self.assertIsNone(await self.db.get_player(uid))
            self.assertEqual(await self.db.get_inventory(uid), {})
        self.assertIsNone(await self.db.get_sect("青云宗"))
        self.assertEqual(await self.db.get_sect("另一宗"), original_sect)
        self.assertEqual(await self.db.get_calamity(), original_world)

    async def test_sect_only_report_waits_for_world_writer_and_keeps_its_changes(self):
        report = sect_report()
        await self.db.save_calamity({"marker": "before"})
        task = None
        try:
            async with self.db.calamity_lock:
                pending_world = await self.db.get_calamity()
                task = asyncio.create_task(import_report(self.db, report))
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(asyncio.shield(task), timeout=0.05)
                pending_world["marker"] = "other writer committed"
                await self.db.save_calamity(pending_world)
            await task
        finally:
            if task is not None:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        world = await self.db.get_calamity()
        self.assertEqual(world["marker"], "other writer committed")
        self.assertIn("青云宗", world["sect_deep"])


if __name__ == "__main__":
    unittest.main()
