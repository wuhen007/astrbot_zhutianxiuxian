"""Exercise start/charge handlers against real player persistence and route parsing."""

import asyncio
import copy
import importlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_addiction_auto_settlement import _load_plugin_main


PLUGIN = Path(__file__).resolve().parents[1]


class StartChargeRegressions(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = _load_plugin_main()

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addAsyncCleanup(self._cleanup)
        self.db = self.main.DataBase(Path(self.temp.name) / "start-charge.sqlite")
        await self.db.connect()
        self.plugin = self.main.ZhutianPlugin.__new__(self.main.ZhutianPlugin)
        self.plugin.db = self.db
        self.plugin._allowed = lambda _event: True
        self.plugin._profile_name_lock = asyncio.Lock()
        locks = {}
        self.plugin._pl_lock = lambda uid: locks.setdefault(uid, asyncio.Lock())
        self.plugin.linggen_table = json.loads(
            (PLUGIN / "data/item/灵根列表.json").read_text(encoding="utf-8-sig"))
        tables = {}
        for key in ("Level/练气境界", "item/命格词条"):
            tables[key] = json.loads(
                (PLUGIN / "data" / (key + ".json")).read_text(encoding="utf-8-sig"))
        self.plugin.content = SimpleNamespace(table=lambda key: tables.get(key, []))
        self.event = SimpleNamespace(
            get_sender_id=lambda: "fresh-start-regression",
            get_sender_name=lambda: "初来道友",
            plain_result=lambda text: text,
        )

    async def _cleanup(self):
        await self.db.close()
        self.temp.cleanup()

    async def _start(self):
        return [text async for text in self.plugin.handle_start(self.event)]

    async def _stored(self):
        return await self.db.get_player(self.event.get_sender_id())

    async def _save(self, **kwargs):
        doc = self.main.PlayerDoc(uid=self.event.get_sender_id(), name="初来道友", **kwargs)
        await self.db.save_player(doc.model_dump())
        return doc

    async def test_genuine_new_account_gets_real_initial_root_and_reply(self):
        replies = await self._start()
        stored = await self._stored()
        root = stored["ext"]["linggen"]
        self.assertTrue(root["name"])
        self.assertIn(root["name"], {row["name"] for row in self.plugin.linggen_table})
        self.assertEqual(root["awaken"], 0)
        self.assertIn(root["name"], "\n".join(replies))
        self.assertEqual(len(await self.db.all_player_uids()), 1)

    async def test_existing_missing_root_is_repaired_and_saved_once(self):
        before = await self._save(stones=731, exp=904, ext={"potential": 17})
        replies = await self._start()
        first = await self._stored()
        self.assertTrue(first["ext"]["linggen"]["name"])
        self.assertEqual(first["stones"], before.stones)
        self.assertEqual(first["exp"], before.exp)
        self.assertEqual(first["ext"]["potential"], 17)
        self.assertIn("补齐", "\n".join(replies))
        with patch.object(self.main.linggen, "roll", side_effect=AssertionError("must not reroll")):
            await self._start()
        self.assertEqual((await self._stored())["ext"]["linggen"], first["ext"]["linggen"])

    async def test_empty_root_table_refuses_to_create_rootless_account(self):
        self.plugin.linggen_table = []
        replies = await self._start()
        self.assertIsNone(await self._stored())
        self.assertIn("未创建", "\n".join(replies))

    async def test_nonempty_but_unusable_root_table_does_not_create_account(self):
        self.plugin.linggen_table = [{"id": 123}]
        await self._start()
        self.assertIsNone(await self._stored())

    async def test_existing_valid_root_is_preserved_including_awakening(self):
        root = self.main.linggen.snapshot(self.plugin.linggen_table[0])
        root["awaken"] = 3
        await self._save(ext={"linggen": copy.deepcopy(root)})
        with patch.object(self.main.linggen, "roll", side_effect=AssertionError("must not reroll")):
            await self._start()
        self.assertEqual((await self._stored())["ext"]["linggen"], root)

    async def test_original_legacy_root_is_not_rerolled(self):
        root = {"name": "原存档灵根", "type": "天灵根"}
        await self._save(ext={"legacy_source": {"灵根": root}})
        with patch.object(self.main.linggen, "roll", side_effect=AssertionError("must not reroll")):
            await self._start()
        self.assertEqual((await self._stored())["ext"]["legacy_source"]["灵根"], root)

    async def _charge_route(self, doc):
        routes = []

        async def require(_event):
            return doc, None

        async def xiangu(_event, actual):
            routes.append(("xiangu", actual.uid))
            yield "XIANGU_ROUTE"

        async def old_finish(_event, _doc, result, _title):
            routes.append(("old", _doc.uid))
            yield str(result)

        self.plugin._require_player = require
        self.plugin._xiangu_route_charge = xiangu
        self.plugin._dz_finish = old_finish
        with patch.object(self.main.dz_mod, "charge", return_value="OLD_ROUTE") as old_charge:
            replies = [text async for text in self.plugin.handle_dz_charge(self.event)]
        return routes, replies, old_charge.call_count

    async def test_explicit_xiangu_uses_independent_route_before_main_cap(self):
        doc = await self._save(realm_index=41, physique_index=41,
                               ext={"extra_track": "xiangu"})
        routes, replies, old_calls = await self._charge_route(doc)
        self.assertEqual(routes, [("xiangu", doc.uid)])
        self.assertEqual(replies, ["XIANGU_ROUTE"])
        self.assertEqual(old_calls, 0)

    async def test_capped_unselected_legacy_save_enters_xiangu_charge(self):
        doc = await self._save(realm_index=self.main.dz_mod.REALM_CAP, physique_index=41)
        routes, replies, old_calls = await self._charge_route(doc)
        self.assertEqual(routes, [("xiangu", doc.uid)])
        self.assertEqual(replies, ["XIANGU_ROUTE"])
        self.assertEqual(old_calls, 0)

    async def test_capped_other_selected_routes_are_not_overridden(self):
        for track in ("mijing", "huafen"):
            with self.subTest(track=track):
                doc = self.main.PlayerDoc(uid=self.event.get_sender_id(),
                    realm_index=self.main.dz_mod.REALM_CAP, ext={"extra_track": track})
                routes, replies, old_calls = await self._charge_route(doc)
                self.assertEqual(routes, [])
                self.assertEqual(old_calls, 0)
                self.assertTrue(replies)
                extra = importlib.import_module(self.main.__package__ + ".core.extra_cultivation")
                self.assertEqual(extra.selected_track(doc), track)

    async def test_pre_cap_unselected_player_keeps_main_route(self):
        doc = await self._save(realm_index=10)
        routes, replies, old_calls = await self._charge_route(doc)
        self.assertEqual(routes, [("old", doc.uid)])
        self.assertEqual(replies, ["OLD_ROUTE"])
        self.assertEqual(old_calls, 1)


if __name__ == "__main__":
    unittest.main()
