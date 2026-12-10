import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import sect
from core.player import PlayerDoc


def test_sect_level_and_cost_match_original_contract():
    assert sect.MAX_LEVEL == 8
    assert [sect.member_limit(level) for level in range(1, 9)] == [6, 9, 12, 15, 18, 21, 24, 27]
    assert sect.member_limit(0) == 6
    assert sect.member_limit(9) == 27
    assert [sect.upgrade_cost(level) for level in range(1, 8)] == [
        300_000, 600_000, 900_000, 1_200_000, 1_500_000, 1_800_000, 2_100_000,
    ]
    for level in range(1, 8):
        assert sect.upgrade_fund_cost(level, 0) == level * 300_000
        assert sect.upgrade_fund_cost(level, 1) == level * 3_000_000


def test_sect_create_requires_original_realm_and_funds():
    below_gate = PlayerDoc(uid="below", realm_index=20, stones=10_000)
    at_gate = PlayerDoc(uid="eligible", realm_index=21, stones=10_000)
    short_funds = PlayerDoc(uid="short", realm_index=21, stones=9_999)
    existing = PlayerDoc(uid="existing", realm_index=21, stones=10_000,
                         ext={"sect": "青云宗"})
    assert not sect.can_create(below_gate)[0]
    assert sect.can_create(at_gate)[0]
    assert not sect.can_create(short_funds)[0]
    assert not sect.can_create(existing)[0]


class SectRolesAndDonationsTests(unittest.TestCase):
    def test_master_can_appoint_capped_roles_and_deputy_cannot_appoint_cadres(self):
        master = PlayerDoc(uid="master", ext={"sect": "青云宗"})
        deputy = PlayerDoc(uid="deputy", ext={"sect": "青云宗", "sect_role": "副宗主"})
        disciple = PlayerDoc(uid="disciple", ext={"sect": "青云宗", "sect_role": "外门弟子"})
        row = {"name": "青云宗", "master_uid": master.uid, "level": 1}
        members = [master, deputy, disciple]

        ok, _ = sect.can_manage_roles(master, disciple, row, members, "长老")
        self.assertTrue(ok)
        ok, message = sect.can_manage_roles(deputy, disciple, row, members, "长老")
        self.assertFalse(ok)
        self.assertIn("副宗主", message)
        elders = [PlayerDoc(uid=f"elder-{i}", ext={"sect": "青云宗", "sect_role": "长老"})
                  for i in range(1)]
        ok, message = sect.can_manage_roles(master, disciple, row, members + elders, "长老")
        self.assertFalse(ok)
        self.assertIn("上限", message)

    def test_cumulative_donations_are_separate_from_spendable_contribution(self):
        a = PlayerDoc(uid="a", name="甲", ext={
            "sect": "青云宗", "sect_contrib": 50, "sect_donated_totals": {"青云宗": 900}})
        b = PlayerDoc(uid="b", name="乙", ext={
            "sect": "青云宗", "sect_contrib": 500, "sect_donated_totals": {"青云宗": 700}})
        self.assertEqual(sect.donation_total(a, "青云宗", 100), 1000)
        self.assertEqual(sect.donation_rows([b, a], "青云宗"), [("乙", 700), ("甲", 900)])
        self.assertEqual(sect.donation_rows([a, b], "别宗"), [])

    def test_donation_fund_limit_and_legacy_rank_direction(self):
        self.assertEqual(sect.donation_fund_limit(1), 2_000_000)
        self.assertEqual(sect.donation_fund_limit(8), 30_000_000)
        high = PlayerDoc(uid="high", name="高额", ext={
            "sect": "青云宗", "sect_donated_totals": {"青云宗": 200}})
        low = PlayerDoc(uid="low", name="低额", ext={
            "sect": "青云宗", "sect_donated_totals": {"青云宗": 10}})
        self.assertEqual(sect.donation_rows([high, low], "青云宗"),
                         [("低额", 10), ("高额", 200)])

    def test_legacy_original_donations_seed_new_cumulative_total(self):
        legacy = PlayerDoc(uid="legacy", name="旧档修士", ext={
            "sect": "青云宗",
            "legacy_source": {"宗门": {"宗门名称": "青云宗", "lingshi_donate": 12_345}},
        })
        other_sect = PlayerDoc(uid="other", name="他宗修士", ext={
            "sect": "青云宗",
            "legacy_source": {"宗门": {"宗门名称": "瑶池圣地", "lingshi_donate": 99_999}},
        })

        self.assertEqual(sect.donation_total(legacy, "青云宗", 500), 12_845)
        self.assertEqual(sect.donation_total(other_sect, "青云宗", 500), 500)
        self.assertEqual(sect.donation_rows([legacy, other_sect], "青云宗"),
                         [("他宗修士", 0), ("旧档修士", 12_345)])

    def test_sect_salary_matches_original_half_formula_for_each_role(self):
        self.assertEqual(sect.salary_amount(3, "长老", 7), (3 * 1200 * 3 + 7 * 2000) // 2)
        self.assertEqual(sect.salary_amount(4, "副宗主", 5), (4 * 1200 * 4 + 5 * 2000) // 2)
        self.assertEqual(sect.salary_amount(5, "宗主", 2), (5 * 1200 * 5 + 2 * 2000) // 2)
        self.assertEqual(sect.salary_amount(5, "外门弟子", 9), 0)

    def test_sect_salary_odd_total_truncates_after_halving_whole_sum(self):
        self.assertEqual(sect.salary_amount(1, "长老", 2), 3_800)

    def test_salary_daily_gate_uses_shanghai_calendar_and_legacy_timestamp(self):
        # 2026-12-03 23:59:59 北京时间是当日最后一秒，下一秒进入新的游戏日。
        before_midnight = 1_796_313_599.0
        after_midnight = before_midnight + 1
        player = PlayerDoc(uid="salary-user", ext={"salary_day": sect.day_key(before_midnight)})
        self.assertTrue(sect.salary_claimed_today(player, before_midnight))
        self.assertFalse(sect.salary_claimed_today(player, after_midnight))

        legacy = PlayerDoc(uid="legacy-salary", ext={"salary_ts": before_midnight})
        self.assertTrue(sect.salary_claimed_today(legacy, before_midnight))
        self.assertFalse(sect.salary_claimed_today(legacy, after_midnight))
        self.assertFalse(sect.salary_claimed_today(legacy, after_midnight + 24 * 3600))


class SectFundAtomicityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import tempfile
        from pathlib import Path
        from infra.db import DataBase

        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = DataBase(Path(self.temp_dir.name) / "sect-fund.sqlite")
        await self.db.connect()
        await self.db.create_sect("青云宗", "master", 1)
        await self.db.update_sect("青云宗", 1, 100)

    async def asyncTearDown(self):
        await self.db.close()
        self.temp_dir.cleanup()

    async def test_fund_delta_changes_only_fund_and_respects_floor_cap_and_level(self):
        added = await self.db.adjust_sect_fund("青云宗", 25, cap=125)
        self.assertEqual((added["fund"], added["level"]), (125, 1))
        self.assertIsNone(await self.db.adjust_sect_fund("青云宗", 1, cap=125))
        spent = await self.db.adjust_sect_fund("青云宗", -25, level=2)
        self.assertEqual((spent["fund"], spent["level"]), (100, 2))
        self.assertIsNone(await self.db.adjust_sect_fund("青云宗", -101))
        floored = await self.db.adjust_sect_fund_floor("青云宗", -500)
        self.assertEqual(floored["fund"], 0)
        added = await self.db.adjust_sect_fund_floor("青云宗", 12)
        self.assertEqual(added["fund"], 12)
        unchanged = await self.db.get_sect("青云宗")
        self.assertEqual((unchanged["fund"], unchanged["level"]), (12, 2))

    async def test_fund_writes_preserve_level_when_reward_delta_is_applied(self):
        await self.db.update_sect("青云宗", 4, 100)
        updated = await self.db.adjust_sect_fund_floor("青云宗", 75)
        self.assertEqual((updated["level"], updated["fund"]), (4, 175))

    async def test_concurrent_fund_deltas_do_not_overwrite_each_other(self):
        import asyncio
        updates = await asyncio.gather(*(
            self.db.adjust_sect_fund("青云宗", 1, cap=200) for _ in range(20)))
        self.assertTrue(all(row is not None for row in updates))
        current = await self.db.get_sect("青云宗")
        self.assertEqual(current["fund"], 120)

    async def test_fund_cap_is_atomic_across_database_connections(self):
        import asyncio
        from infra.db import DataBase

        second = DataBase(self.db.db_path)
        await second.connect()
        try:
            outcomes = await asyncio.gather(*(
                db.adjust_sect_fund("青云宗", 1, cap=101) for db in (self.db, second)))
            self.assertEqual(sum(result is not None for result in outcomes), 1)
            self.assertEqual((await self.db.get_sect("青云宗"))["fund"], 101)
        finally:
            await second.close()

    async def test_fund_cap_is_enforced_under_concurrent_writers(self):
        await self.db.adjust_sect_fund("青云宗", 8, cap=108)
        import asyncio
        outcomes = await asyncio.gather(*(
            self.db.adjust_sect_fund("青云宗", 1, cap=108) for _ in range(5)))
        self.assertEqual(sum(result is not None for result in outcomes), 0)
        current = await self.db.get_sect("青云宗")
        self.assertEqual(current["fund"], 108)

    async def test_concurrent_capped_fund_delta_rejects_overflow_without_lost_update(self):
        async with self.db.transaction():
            await self.db.adjust_sect_fund("青云宗", 15, cap=115)
            overflow = await self.db.adjust_sect_fund("青云宗", 1, cap=115)
            self.assertIsNone(overflow)
        current = await self.db.get_sect("青云宗")
        self.assertEqual(current["fund"], 115)

    async def test_transaction_level_atomic_debit_rolls_back_with_player_and_items(self):
        from core.player import PlayerDoc
        await self.db.save_player(PlayerDoc(uid="member", name="弟子", stones=100,
                                            ext={"sect": "青云宗"}).model_dump())
        with self.assertRaises(RuntimeError):
            async with self.db.transaction():
                player = PlayerDoc(**(await self.db.get_player("member")))
                player.stones -= 20
                await self.db.save_player(player.model_dump())
                await self.db.add_items("member", {"灵石袋": 1})
                if await self.db.adjust_sect_fund("青云宗", -101) is None:
                    raise RuntimeError("宗门灵石池不足，回滚整笔扣款")
        player = await self.db.get_player("member")
        self.assertEqual(player["stones"], 100)
        self.assertEqual(await self.db.get_inventory("member"), {})
        self.assertEqual((await self.db.get_sect("青云宗"))["fund"], 100)


if __name__ == "__main__":
    unittest.main()
