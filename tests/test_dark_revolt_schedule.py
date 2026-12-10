import unittest
from datetime import datetime, timedelta, timezone

from core import dark_revolt_schedule as schedule


SHANGHAI = timezone(timedelta(hours=8))


def stamp(hour: int, minute: int = 0) -> float:
    return datetime(2026, 12, 3, hour, minute, tzinfo=SHANGHAI).timestamp()


class DarkRevoltScheduleTests(unittest.TestCase):
    def test_daily_trigger_catches_up_after_twenty_and_is_false_before(self):
        self.assertFalse(schedule.is_due(stamp(19, 59)))
        self.assertTrue(schedule.is_due(stamp(20, 0)))
        self.assertTrue(schedule.is_due(stamp(23, 59)))
        self.assertEqual(schedule.game_day_key(stamp(20, 5)), "2026-12-03")
        next_day = datetime(2026, 12, 4, 0, 1, tzinfo=SHANGHAI).timestamp()
        self.assertFalse(schedule.is_due_for_day(next_day, "2026-12-03"))
        self.assertTrue(schedule.is_due_for_day(stamp(22, 0), "2026-12-03"))

    def test_outbox_persists_snapshot_and_retries_only_pending_routes(self):
        record = schedule.outbox_record(
            "黑暗动乱已降临", [("qq", "g1"), ("onebot", "g2")], 1000, "event-1")
        record = schedule.update_delivery(record, "qq:g1", "sent")
        self.assertEqual(schedule.pending_routes(record), [("onebot:g2", "onebot", "g2")])
        self.assertTrue(schedule.is_retryable(record))
        record = schedule.update_delivery(record, "onebot:g2", "sent")
        self.assertEqual(record["notice_status"], "complete")
        self.assertFalse(schedule.is_retryable(record))

    def test_stale_outbox_update_does_not_reopen_a_terminal_delivery(self):
        record = schedule.outbox_record("公告", [("qq", "g1")], 1000, "event-1")
        sent = schedule.update_delivery(record, "qq:g1", "sent")
        stale = schedule.update_delivery(sent, "qq:g1", "pending")
        self.assertEqual(stale["delivery"]["qq:g1"]["status"], "sent")
        self.assertEqual(stale["notice_status"], "complete")

    def test_interrupted_send_becomes_uncertain_to_avoid_duplicate_proactive_delivery(self):
        record = schedule.outbox_record("公告", [("qq", "g1")], 1, "e1")
        record = schedule.update_delivery(record, "qq:g1", "sending")
        record["delivery"]["qq:g1"]["lease_until"] = 0
        recovered = schedule.recover_interrupted_delivery(record, now=1)
        self.assertEqual(recovered["delivery"]["qq:g1"]["status"], "uncertain")
        self.assertFalse(schedule.is_retryable(recovered))

    def test_unresolved_original_group_remains_in_outbox_until_route_is_known(self):
        record = schedule.outbox_record("公告", [], 1, "e1")
        record["unresolved_groups"] = ["group-openid"]
        record["notice_status"] = "pending"
        self.assertEqual(schedule.pending_routes(record),
                         [("unresolved:group-openid", "", "group-openid")])
        self.assertTrue(schedule.is_retryable(record))


if __name__ == "__main__":
    unittest.main()
