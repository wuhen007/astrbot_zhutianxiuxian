from __future__ import annotations

import unittest
from types import SimpleNamespace

from core import plane, shengxu
from core.player import PlayerDoc


def _eligible_player(uid: str, current_plane: str) -> tuple[PlayerDoc, dict]:
    doc = PlayerDoc(uid=uid, name=f"道友{uid}", ext={
        "flower": {
            "level": 11,
            "extremes": list(shengxu.JAR_EXTREMES),
            "risk": 0,
        },
    })
    plane.state_of(doc)["current"] = current_plane
    st = shengxu.state_of(doc)
    st["cleared"] = {dungeon["name"]: 1 for dungeon in shengxu.DUNGEONS[:6]}
    st["clue"] = shengxu.JAR_CLUE_REQUIRE
    return doc, st


class ShengxuJarParityTests(unittest.TestCase):
    def test_jar_claim_requires_one_of_the_shengxu_planes(self):
        doc, st = _eligible_player("jar-outside", "凡间")

        ok, message, items = shengxu.claim_jar(doc, st, {})

        self.assertFalse(ok)
        self.assertIn("只在圣墟位面可认主", message)
        self.assertEqual(items, {})
        self.assertFalse(st["jar_claimed"])

    def test_jar_claim_succeeds_in_a_shengxu_plane(self):
        doc, st = _eligible_player("jar-inside", "小阴间")

        ok, _message, items = shengxu.claim_jar(doc, st, {})

        self.assertTrue(ok)
        self.assertEqual(items, {shengxu.JAR: 1})
        self.assertTrue(st["jar_claimed"])

    def test_jar_status_shows_server_owner(self):
        doc, st = _eligible_player("jar-viewer", "阳间")

        message = shengxu.jar_text(
            doc, st, {}, owner_uid="jar-owner", owner_name="石罐主人")

        self.assertIn("全服归属：由石罐主人认主", message)
        self.assertIn("已由其他道友认主", message)

    def test_legacy_unique_markers_migrate_into_the_server_owner_ledger(self):
        import asyncio
        from tests.plugin_test_support import load_plugin_entrypoint

        main, _metadata, _filters = load_plugin_entrypoint("shengxu_owner_migration_plugin")

        class FakeDb:
            async def all_players(self):
                return [{"uid": "legacy-owner", "ext": {
                    "shengxu": {"jar_claimed": True},
                    "legacy_source": {"圣墟唯一机缘": {
                        "花粉路祖种": True, "石罐本体": True,
                    }},
                }}]

            async def get_inventory(self, _uid):
                return {}

        plugin = main.ZhutianPlugin.__new__(main.ZhutianPlugin)
        plugin.db = FakeDb()
        calamity_state = {}
        opportunities = {}

        changed = asyncio.run(plugin._migrate_flower_unique_opportunities(
            calamity_state, opportunities))

        self.assertTrue(changed)
        self.assertEqual(calamity_state["flower_unique_opportunities_version"], 2)
        self.assertEqual(opportunities[main.sx_mod.SEED]["uid"], "legacy-owner")
        self.assertEqual(opportunities[main.sx_mod.JAR]["uid"], "legacy-owner")


if __name__ == "__main__":
    unittest.main()
