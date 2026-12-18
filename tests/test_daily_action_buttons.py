from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from core.player import PlayerDoc
from core.clock import day_key
from plugin_test_support import load_plugin_entrypoint


class _Event:
    def __init__(self, group_id: str):
        self.group_id = group_id

    def get_group_id(self):
        return self.group_id


class DailyActionButtonStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main, _metadata, _filter = load_plugin_entrypoint(
            "ci_daily_actions_plugin"
        )
        cls.plugin = cls.main.ZhutianPlugin.__new__(cls.main.ZhutianPlugin)

    def _eligible_player(self, now: float) -> PlayerDoc:
        return PlayerDoc(
            uid="daily-test", realm_index=45,
            ext={
                "daofaxianshu": 2,
                "daofaxianshu_endtime": (now + 86400) * 1000,
                "lottery_tickets": 2,
            },
        )

    def test_group_actions_show_only_available_daily_claims(self):
        now = 1_800_000_000.0
        doc = self._eligible_player(now)
        actual = self.plugin._daily_sign_rows(_Event("group-1"), doc, now=now)
        self.assertEqual(actual, [
            ("修仙签到", "#修仙签到"),
            ("天道赐福", "#天道赐福"),
            ("道法赐福", "#道法赐福"),
            ("垂纶", "#垂纶"),
            ("巡界签到", "#巡界签到"),
            ("星海签到", "#星海之缘签到"),
            ("每日抽奖", "#每日抽奖"),
        ])

    def test_private_context_omits_group_only_rift_sign(self):
        now = 1_800_000_000.0
        actions = self.plugin._daily_sign_rows(
            _Event(""), self._eligible_player(now), now=now
        )
        self.assertNotIn(("巡界签到", "#巡界签到"), actions)
        self.assertIn(("修仙签到", "#修仙签到"), actions)

    def test_current_action_and_already_claimed_actions_are_removed(self):
        now = 1_800_000_000.0
        today = day_key(now)
        doc = self._eligible_player(now)
        doc.ext.update({
            "last_sign_date": today,
            "tiandao_day": today,
            "daofa_day": today,
            "fishing": {"sign_day": today},
            "rift_sign": {"last_date": today},
            "activity": {"xh_day": today.replace("-", "")},
            "lottery_tickets": 0,
        })
        actions = self.plugin._daily_sign_rows(
            _Event("group-1"), doc, current_command="#修仙签到", now=now
        )
        self.assertEqual(actions, [])


if __name__ == "__main__":
    unittest.main()
