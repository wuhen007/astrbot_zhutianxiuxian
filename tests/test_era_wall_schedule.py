from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import era_schedule


BEIJING = timezone(timedelta(hours=8))


def ts(value: str) -> float:
    """Return a fixed Beijing wall-clock timestamp for a test case."""
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BEIJING).timestamp()


def wall_slot(now: float, span: int) -> int:
    """The durable slot identifier used by the wall-clock scheduler."""
    return int((now + 8 * 3600) // span)


class EraWallScheduleTests(unittest.TestCase):
    def test_initialize_anchors_wall_slot_and_discards_legacy_pending(self) -> None:
        state = {
            "years_total": 123_000,
            "last_tick": ts("2026-12-28 06:00:00"),
            "push_state": {
                "pending": [{"text": "old era message"}],
                "pushed_years": 122_000,
            },
            "active_remainder": 987.5,
        }
        now = ts("2026-12-28 09:37:12")

        result = era_schedule.initialize(state, now, tick_seconds=3600)

        self.assertEqual(result["years_total"], 123_000)
        self.assertEqual(result["push_state"]["pending"], [])
        schedule = result["wall_schedule"]
        self.assertEqual(schedule["last_slot"], wall_slot(now, 3600))
        self.assertEqual(schedule["span"], 3600)
        self.assertIn("version", schedule)
        self.assertNotIn("active_remainder", result)

    def test_first_claim_only_initializes_missing_anchor_without_catchup(self) -> None:
        state = {"years_total": 5_000, "push_state": {"pending": ["stale"]}}

        result, info = era_schedule.claim(
            state, ts("2026-12-28 12:34:56"), tick_seconds=3600, years_per_tick=1_000
        )

        self.assertEqual(result["years_total"], 5_000)
        self.assertEqual(info["ticks"], 0)
        self.assertEqual(info["years"], 0)
        self.assertFalse(info["changed"])
        self.assertEqual(result["push_state"]["pending"], [])
        self.assertIn("wall_schedule", result)

    def test_same_slot_is_idempotent_and_next_boundary_advances_once(self) -> None:
        state = era_schedule.initialize({"years_total": 0}, ts("2026-12-28 09:00:00"))

        same_slot, first_info = era_schedule.claim(
            state, ts("2026-12-28 09:59:59"), years_per_tick=1_000
        )
        self.assertEqual(first_info["ticks"], 0)
        self.assertFalse(first_info["changed"])
        self.assertEqual(same_slot["years_total"], 0)

        next_slot, tick_info = era_schedule.claim(
            same_slot, ts("2026-12-28 10:00:00"), years_per_tick=1_000
        )
        self.assertEqual(tick_info["ticks"], 1)
        self.assertEqual(tick_info["years"], 1_000)
        self.assertEqual(tick_info["old"]["years_total"], 0)
        self.assertEqual(tick_info["new"]["years_total"], 1_000)
        self.assertTrue(tick_info["changed"])

        duplicate, duplicate_info = era_schedule.claim(
            next_slot, ts("2026-12-28 10:00:45"), years_per_tick=1_000
        )
        self.assertEqual(duplicate_info["ticks"], 0)
        self.assertFalse(duplicate_info["changed"])
        self.assertEqual(duplicate["years_total"], 1_000)

    def test_missed_hours_do_not_catch_up_but_current_boundary_ticks_once(self) -> None:
        state = era_schedule.initialize({"years_total": 0}, ts("2026-12-28 09:00:00"))

        # The process was offline for several hours; only the 13:00 slot can be
        # claimed, and it is still inside that slot's one-minute delivery window.
        result, info = era_schedule.claim(
            state, ts("2026-12-28 13:00:30"), years_per_tick=1_000
        )

        self.assertEqual(info["ticks"], 1)
        self.assertEqual(info["years"], 1_000)
        self.assertEqual(result["years_total"], 1_000)
        self.assertEqual(info["slot_id"], result["wall_schedule"]["last_slot"])

    def test_late_wakeup_skips_slot_without_late_replay(self) -> None:
        state = era_schedule.initialize({"years_total": 0}, ts("2026-12-28 09:00:00"))

        late, late_info = era_schedule.claim(
            state, ts("2026-12-28 10:01:01"), years_per_tick=1_000
        )
        self.assertEqual(late_info["ticks"], 0)
        self.assertEqual(late_info["years"], 0)
        self.assertFalse(late_info["changed"])
        self.assertEqual(late["years_total"], 0)

        # The skipped 10:00 slot must not be replayed on a later call.
        current, current_info = era_schedule.claim(
            late, ts("2026-12-28 11:00:00"), years_per_tick=1_000
        )
        self.assertEqual(current_info["ticks"], 1)
        self.assertEqual(current["years_total"], 1_000)

    def test_two_hour_schedule_uses_even_hour_boundaries(self) -> None:
        state = era_schedule.initialize(
            {"years_total": 0}, ts("2026-12-28 09:12:00"), tick_seconds=7_200
        )
        self.assertEqual(
            state["wall_schedule"]["last_slot"],
            wall_slot(ts("2026-12-28 09:12:00"), 7_200),
        )
        self.assertEqual(state["wall_schedule"]["span"], 7_200)

        before, before_info = era_schedule.claim(
            state, ts("2026-12-28 09:59:59"), tick_seconds=7_200
        )
        self.assertEqual(before_info["ticks"], 0)

        at_boundary, boundary_info = era_schedule.claim(
            before, ts("2026-12-28 10:00:00"), tick_seconds=7_200
        )
        self.assertEqual(boundary_info["ticks"], 1)
        self.assertEqual(at_boundary["years_total"], 1_000)

    def test_quiet_hours_consume_slots_without_advancement_and_resume_at_eight(self) -> None:
        state = era_schedule.initialize({"years_total": 0}, ts("2026-12-27 23:00:00"))

        quiet, quiet_info = era_schedule.claim(
            state,
            ts("2026-12-28 00:00:30"),
            quiet_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=8,
            years_per_tick=1_000,
        )
        self.assertEqual(quiet_info["ticks"], 0)
        self.assertEqual(quiet["years_total"], 0)

        resumed, resumed_info = era_schedule.claim(
            quiet,
            ts("2026-12-28 08:00:30"),
            quiet_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=8,
            years_per_tick=1_000,
        )
        self.assertEqual(resumed_info["ticks"], 1)
        self.assertEqual(resumed_info["years"], 1_000)
        self.assertEqual(resumed["years_total"], 1_000)

        duplicate, duplicate_info = era_schedule.claim(
            resumed,
            ts("2026-12-28 08:00:59"),
            quiet_enabled=True,
            quiet_start_hour=0,
            quiet_end_hour=8,
            years_per_tick=1_000,
        )
        self.assertEqual(duplicate_info["ticks"], 0)
        self.assertEqual(duplicate["years_total"], 1_000)

    def test_interval_change_reanchors_without_immediate_advance(self) -> None:
        state = era_schedule.initialize({"years_total": 0}, ts("2026-12-28 09:00:00"), 3600)

        reanchored, info = era_schedule.claim(
            state, ts("2026-12-28 10:00:00"), tick_seconds=7200, years_per_tick=1_000
        )
        self.assertEqual(info["ticks"], 0)
        self.assertFalse(info["changed"])
        self.assertEqual(reanchored["years_total"], 0)
        self.assertEqual(reanchored["wall_schedule"]["span"], 7200)

        at_next_two_hour_boundary, next_info = era_schedule.claim(
            reanchored,
            ts("2026-12-28 12:00:00"),
            tick_seconds=7200,
            years_per_tick=1_000,
        )
        self.assertEqual(next_info["ticks"], 1)
        self.assertEqual(at_next_two_hour_boundary["years_total"], 1_000)

    def test_next_wakeup_returns_next_beijing_wall_boundary(self) -> None:
        now = ts("2026-12-28 09:15:42")
        self.assertEqual(
            era_schedule.next_wakeup(now, tick_seconds=3_600),
            ts("2026-12-28 10:00:00"),
        )
        self.assertEqual(
            era_schedule.next_wakeup(now, tick_seconds=7_200),
            ts("2026-12-28 10:00:00"),
        )
        self.assertEqual(
            era_schedule.next_wakeup(ts("2026-12-28 10:00:00"), tick_seconds=3_600),
            ts("2026-12-28 11:00:00"),
        )

    def test_old_active_clock_and_pending_messages_are_not_replayed(self) -> None:
        state = {
            "years_total": 77_000,
            "last_tick": ts("2026-12-20 01:00:00"),
            "active_seconds": 99_999,
            "active_remainder": 999.0,
            "push_state": {"pending": [{"text": "old"}], "pushed_years": 76_000},
        }
        result, info = era_schedule.claim(
            state, ts("2026-12-28 14:00:45"), tick_seconds=3600, years_per_tick=1_000
        )

        self.assertEqual(result["years_total"], 77_000)
        self.assertEqual(info["ticks"], 0)
        self.assertEqual(info["years"], 0)
        self.assertFalse(info["changed"])
        self.assertEqual(result["push_state"]["pending"], [])
        self.assertIn("wall_schedule", result)


if __name__ == "__main__":
    unittest.main()
