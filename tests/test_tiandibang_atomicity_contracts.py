"""Tiandibang settlement behavior and source-locking contract checks.

String/order assertions document wiring requirements; they are not runtime
concurrency proofs.
"""

import unittest
from datetime import datetime
from pathlib import Path

from core import tiandibang
from core.admin import INIT_TABLES


MAIN_SOURCE = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")


class TiandibangAtomicityDraft(unittest.TestCase):
    def test_coordinator_reads_candidates_then_locks_sorted_players_before_recheck(self):
        start = MAIN_SOURCE.index("def _serialized_tiandibang_command(")
        end = MAIN_SOURCE.index("class _TDBMissingTicket", start)
        body = MAIN_SOURCE[start:end]
        candidate = body.index("expected = tdb_mod.settlement_plan(")
        player_locks = body.index("async with self._pl_locks_for(*uids):", candidate)
        recheck_lock = body.index("async with self.db.calamity_lock:", player_locks)
        recheck = body.index("current = tdb_mod.settlement_plan(", recheck_lock)
        retry = body.index("if current != expected:", recheck)
        invoke = body.index("async for result in fn(self, event, *args, **kwargs):", retry)
        self.assertLess(candidate, player_locks)
        self.assertLess(player_locks, recheck_lock)
        self.assertLess(recheck, retry)
        self.assertLess(retry, invoke)
        self.assertIn("continue", body[retry:invoke])
        self.assertIn("now = time.time()", body[recheck_lock:recheck])
        self.assertIn("_TDB_NOW.set(now)", body[retry:invoke])
        self.assertIn("_TDB_NOW.reset(token)", body[invoke:])
        tdb_open = MAIN_SOURCE.index("async def _tdb_open(")
        tdb_open_end = MAIN_SOURCE.index("@_serialized_tiandibang_command", tdb_open)
        self.assertIn("now = _TDB_NOW.get() or time.time()",
                      MAIN_SOURCE[tdb_open:tdb_open_end])
        forced_settle = MAIN_SOURCE.index("async def handle_tdb_settle(")
        forced_settle_end = MAIN_SOURCE.index("# ---- W8-F9", forced_settle)
        self.assertIn("_TDB_NOW.get() or time.time()",
                      MAIN_SOURCE[forced_settle:forced_settle_end])
        locks_start = MAIN_SOURCE.index("async def _pl_locks_for(")
        locks_end = MAIN_SOURCE.index("@filter.command", locks_start)
        locks_body = MAIN_SOURCE[locks_start:locks_end]
        self.assertIn("sorted({str(value) for value in uids if str(value)})", locks_body)

    def test_all_handlers_enter_candidate_lock_coordinator_before_open(self):
        for name in ("join", "pk", "board", "sync", "shop", "buy", "reset", "settle"):
            start = MAIN_SOURCE.index(f"async def handle_tdb_{name}(")
            preceding = MAIN_SOURCE[max(0, start - 240):start]
            body_end = MAIN_SOURCE.find("\n    @", start)
            body = MAIN_SOURCE[start:body_end if body_end >= 0 else len(MAIN_SOURCE)]
            self.assertIn("@_serialized_tiandibang_command", preceding)
            self.assertNotIn("@_serialized_player_command", preceding)
            self.assertNotIn("@_serialized_calamity_command", preceding)
            self.assertIn("await self._tdb_open(event)", body)

    def test_forced_settlement_enters_coordinator_with_winner_snapshot(self):
        start = MAIN_SOURCE.index("async def handle_tdb_settle(")
        preceding = MAIN_SOURCE[max(0, start - 260):start]
        self.assertIn("@_serialized_tiandibang_command(force_settle=True)", preceding)

    def test_settlement_plan_is_none_before_due_week_and_contains_ranked_awards_when_due(self):
        now = datetime(2026, 12, 7, 0, 1, tzinfo=tiandibang.TZ).timestamp()
        state = {
            "opened_week": tiandibang.week_key(now), "entries": [
                {"uid": "second", "name": "乙", "score": 10},
                {"uid": "first", "name": "甲", "score": 30},
            ], "weeks": {},
        }
        self.assertIsNone(tiandibang.settlement_plan({"tiandibang": state}, now))
        plan = tiandibang.settlement_plan({"tiandibang": state}, now, force=True)
        self.assertEqual(plan[0], tiandibang.settlement_key(now))
        self.assertEqual([award[0] for award in plan[1]], ["first", "second"])
        self.assertEqual([award[1] for award in plan[1]], [1, 2])

    def test_settlement_plan_changes_when_award_order_or_receipt_week_changes(self):
        first_now = datetime(2026, 12, 7, 0, 1, tzinfo=tiandibang.TZ).timestamp()
        second_now = datetime(2026, 12, 14, 0, 1, tzinfo=tiandibang.TZ).timestamp()
        state = {"opened_week": "2026-12-01", "entries": [
            {"uid": "a", "name": "甲", "score": 20},
            {"uid": "b", "name": "乙", "score": 10},
        ], "weeks": {}}
        first = tiandibang.settlement_plan({"tiandibang": state}, first_now)
        reordered_state = {**state, "entries": list(reversed(state["entries"]))}
        reordered = tiandibang.settlement_plan({"tiandibang": reordered_state}, first_now)
        higher_score_state = {**state, "entries": [state["entries"][0],
                                                   {**state["entries"][1], "score": 30}]}
        higher_score = tiandibang.settlement_plan({"tiandibang": higher_score_state}, first_now)
        later_week = tiandibang.settlement_plan({"tiandibang": state}, second_now)
        self.assertEqual(first, reordered)
        self.assertNotEqual(first, higher_score)
        self.assertNotEqual(first[0], later_week[0])

    def test_completed_week_has_no_settlement_plan_even_when_forced(self):
        now = datetime(2026, 12, 7, 0, 1, tzinfo=tiandibang.TZ).timestamp()
        state = {"opened_week": "2026-12-01", "entries": [
            {"uid": "winner", "name": "榜首", "score": 50},
        ], "weeks": {tiandibang.settlement_key(now): {"status": "completed"}}}
        self.assertIsNone(tiandibang.settlement_plan({"tiandibang": state}, now, force=True))

    def test_lazy_settlement_refreshes_actor_doc_before_mutating_handler_returns(self):
        start = MAIN_SOURCE.index("async def _tdb_open(")
        end = MAIN_SOURCE.index("@_serialized_tiandibang_command", start)
        body = MAIN_SOURCE[start:end]
        settled = body.index("if changed:")
        refresh = body.index("latest_player = await self.db.get_player(doc.uid)", settled)
        self.assertLess(settled, refresh)
        self.assertIn("doc = PlayerDoc(**latest_player)", body[refresh:])

    def test_week_receipt_and_all_player_awards_share_one_transaction(self):
        start = MAIN_SOURCE.index("async def _tdb_award(")
        end = MAIN_SOURCE.index("async def _tdb_flush(", start)
        body = MAIN_SOURCE[start:end]
        transaction = body.index("async with self.db.transaction(immediate=True):")
        self.assertLess(transaction, body.index("await self.db.save_player("))
        self.assertLess(transaction, body.index("await self.db.add_items("))
        self.assertLess(transaction, body.index("await self.db.save_calamity(cal)"))

    def test_award_reload_is_protected_by_coordinator_recipient_locks(self):
        start = MAIN_SOURCE.index("def _serialized_tiandibang_command(")
        end = MAIN_SOURCE.index("class _TDBMissingTicket", start)
        coordinator = MAIN_SOURCE[start:end]
        self.assertIn("uids.extend(row[0] for row in expected[1])", coordinator)
        award_start = MAIN_SOURCE.index("async def _tdb_award(")
        award_end = MAIN_SOURCE.index("async def _tdb_flush(", award_start)
        award = MAIN_SOURCE[award_start:award_end]
        self.assertIn('raw = await self.db.get_player(op["uid"])', award)
        self.assertIn("p = PlayerDoc(**raw)", award)
        self.assertIn("await self.db.save_player(p.model_dump())", award)

    def test_init_list_owns_core_dark_revolt_and_trial_tables(self):
        self.assertTrue({"dark_revolt_state", "dark_revolt_settlements",
                         "dark_revolt_schedule", "trial_players"}.issubset(INIT_TABLES))
        self.assertNotIn("db_info", INIT_TABLES)

    def test_settlement_receipt_prevents_second_award_for_same_week(self):
        state = {"entries": [
            {"uid": "winner", "name": "榜首", "score": 10, "chances": 1},
        ], "weeks": {}, "opened_week": "2026-12-01"}
        _message, awards, changed = tiandibang.maybe_settle(state, 1_796_140_800.0, force=True)
        self.assertTrue(changed)
        self.assertEqual([award["uid"] for award in awards], ["winner"])
        week = state["weeks"][awards and next(iter(state["weeks"]))]
        self.assertEqual(week["status"], "completed")
        _message, awards, changed = tiandibang.maybe_settle(state, 1_796_140_800.0, force=True)
        self.assertFalse(changed)
        self.assertEqual(awards, [])


if __name__ == "__main__":
    unittest.main()
