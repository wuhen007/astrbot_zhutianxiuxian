from __future__ import annotations

import asyncio
import copy
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import academy, calamity, realm_event
from plugin_test_support import load_plugin_entrypoint


class ImperialDB:
    def __init__(self, cal):
        self.cal = copy.deepcopy(cal)
        self.calamity_lock = asyncio.Lock()

    async def get_calamity(self):
        return copy.deepcopy(self.cal)

    async def save_calamity(self, state):
        self.cal = copy.deepcopy(state)

    async def qq_subscribers(self, _category):
        return [("test-platform", "test-group")]

    def transaction(self):
        class Tx:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *_args):
                return False
        return Tx()


class ImperialPassNotificationTests(unittest.IsolatedAsyncioTestCase):
    def test_refine_token_is_consumed_once(self):
        from core.player import PlayerDoc
        doc = PlayerDoc(uid="refine-once", ext={
            "calamity_refine": {"name": "残躯", "expires_at": time.time() + 300}
        })
        first = calamity.take_refine(doc, time.time())
        second = calamity.take_refine(doc, time.time())
        self.assertEqual(first["name"], "残躯")
        self.assertIsNone(second)
        self.assertNotIn("calamity_refine", doc.ext)

    def test_overlord_and_regular_refine_tokens_are_separate_one_time_claims(self):
        from core.player import PlayerDoc
        now = time.time()
        doc = PlayerDoc(uid="separate-refine", ext={})
        calamity.grant_refine(doc, {"id": "calamity-1", "name": "域外灾厄", "life_source": 20}, now)
        calamity.grant_overlord_refine(
            doc, {"id": "overlord-1", "name": "裂界魔主", "life_source": 50}, now)

        regular = calamity.take_refine(doc, now + 1)
        overlord = calamity.take_overlord_refine(doc, now + 1)

        self.assertEqual(regular["name"], "域外灾厄")
        self.assertEqual(overlord["name"], "裂界魔主")
        self.assertAlmostEqual(overlord["weight"], 0.5)
        self.assertIsNone(calamity.take_refine(doc, now + 1))
        self.assertIsNone(calamity.take_overlord_refine(doc, now + 1))

    def test_original_zhizun_reshape_cost_and_qualification(self):
        from core.player import PlayerDoc
        holy = PlayerDoc(uid="holy-root", ext={
            "potential": 15,
            "xiangu_zhizun_external_dao_flaw": True,
            "xiangu": {"academy": {"学院": "天神书院", "分院": "圣院"}},
        })
        ok, _message, cost = academy.resolve_zhizun_external_dao_flaw(holy, 15)
        self.assertTrue(ok)
        self.assertEqual(cost, 15)
        self.assertEqual(holy.ext["potential"], 0)
        self.assertFalse(holy.ext["xiangu_zhizun_external_dao_flaw"])

        by_seed = PlayerDoc(uid="seed-root", ext={
            "potential": 20, "xiangu_zhizun_external_dao_flaw": True,
            "xiangu_yishenweizhong": True,
        })
        ok, _message, cost = academy.resolve_zhizun_external_dao_flaw(by_seed, 15)
        self.assertTrue(ok)
        self.assertEqual(cost, 20)
        self.assertEqual(by_seed.ext["potential"], 0)

    async def test_background_tick_queues_and_delivers_breach_notice(self):
        loaded = load_plugin_entrypoint("imperial_notification_test")[0]
        ps = realm_event._default_pass()
        ps.update({
            "status": "active", "wave": 1,
            "active": {"phase": "army", "started_world_year": 0,
                        "deadline_world_year": 1, "total_kills": 0,
                        "kill_target": realm_event.KILL_TARGET,
                        "eligible": [], "participants": {}},
        })
        cal = {realm_event.PASS_KEY: ps}
        db = ImperialDB(cal)
        plugin = object.__new__(loaded.ZhutianPlugin)
        plugin.db = db
        plugin._xt_world_lock = asyncio.Lock()
        plugin._era_state = lambda: asyncio.sleep(0, result={"years_total": 2})
        plugin._rev_eligible = lambda: asyncio.sleep(0, result=([], False))
        delivered = []

        async def push_group(_platform_id, _group_id, category, text):
            delivered.append((category, text))
            return True

        plugin._push_to_group = push_group
        await plugin._border_guard_tick(time.time())

        self.assertTrue(delivered)
        self.assertEqual(delivered[0][0], "game")
        self.assertIn("帝关城破", delivered[0][1])
        persisted = db.cal[realm_event.PASS_KEY]
        self.assertEqual(persisted["status"], "ended")
        self.assertEqual(set(persisted.get("pending_broadcasts") or []), set())
        destroyed = db.cal.get("destroyed_planes") or {}
        self.assertEqual(set(destroyed), set(realm_event.TARGET_PLANES))


if __name__ == "__main__":
    unittest.main()
