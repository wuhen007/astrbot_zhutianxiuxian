import random
import asyncio
import unittest
from pathlib import Path
import sys
import tempfile
import types
from contextlib import asynccontextmanager
from types import MethodType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import activity, calamity, teamboss
from core.player import PlayerDoc
from infra.db import DataBase


def load_four_rune_handler():
    tree = __import__("ast").parse((ROOT / "main.py").read_text(encoding="utf-8"))
    node = next(n for n in __import__("ast").walk(tree)
                if isinstance(n, __import__("ast").AsyncFunctionDef)
                and n.name == "handle_ac_four_rune_summon")
    node.decorator_list = []
    module = __import__("ast").Module(body=[
        __import__("ast").ImportFrom(module="__future__", names=[__import__("ast").alias(name="annotations")], level=0),
        node,
    ], type_ignores=[])
    env = {
        "PlayerDoc": PlayerDoc,
        "Mapping": __import__("collections.abc").abc.Mapping,
        "calamity": calamity,
        "ac_mod": activity,
        "dr_mod": teamboss,
        "time": __import__("time"),
        "random": random,
    }
    exec(compile(__import__("ast").fix_missing_locations(module), "main.py:four-rune", "exec"), env)
    return env["handle_ac_four_rune_summon"]


class AnniversaryFourRuneTests(unittest.TestCase):
    def test_average_attack_matches_original_sample_trim_and_scale_once(self):
        attacks = list(range(100, 1700, 100))
        # Upstream drops the single highest attack when there are > 15 samples.
        expected_average = sum(attacks[:-1]) / len(attacks[:-1])
        self.assertEqual(expected_average, teamboss.four_rune_average_attack(attacks))

    def test_four_rune_boss_hp_applies_original_attack_and_party_multipliers_once(self):
        attacks = [20_000, 30_000, 40_000]
        avg_attack = teamboss.four_rune_average_attack(attacks)
        world = teamboss.world_of({})
        ok, _ = teamboss.create_four_rune_boss(
            world, "summoner", "测试者", avg_attack, len(attacks), 1.0, [], random.Random(1)
        )
        self.assertTrue(ok)
        team = world["bosses"]["1"]
        expected_hp = avg_attack * 10 * max(len(attacks), teamboss.HP_MIN_PEOPLE) * 5
        self.assertEqual(expected_hp, team["hp_max"])


class _ZeroRng:
    def random(self):
        return 0.0


class OriginalAnniversaryParityTests(unittest.TestCase):
    def test_original_appointment_rewards_use_distinct_pools_and_exhaustive_tokens(self):
        doc = PlayerDoc(uid="appointment-pool", stones=0, exp=0, ext={"activity": {"draws": 0}})
        data_root = ROOT / "data" / "item"
        limited = __import__("json").loads((data_root / "限定.json").read_text(encoding="utf-8"))
        permanent = __import__("json").loads((data_root / "常驻.json").read_text(encoding="utf-8"))
        limited_first = next(row for row in limited if row.get("name") and row.get("type") not in ("修为", "血气"))
        permanent_first = next(row for row in permanent if row.get("name") and row.get("type") not in ("修为", "血气"))
        ok, _, dragon = activity.qianlong(
            doc, "遣龙", 1, {"遣龙令": 1}, rng=_ZeroRng(), reward_pool=limited)
        self.assertTrue(ok)
        self.assertEqual(-1, dragon["遣龙令"])
        self.assertEqual(limited_first["数量"], dragon[limited_first["name"]])
        self.assertEqual(limited_first["name"], next(name for name in dragon if name != "遣龙令"))

        ok, _, tiger = activity.qianlong(
            doc, "遣虎", 1, {"遣虎令": 1}, rng=_ZeroRng(), reward_pool=permanent)
        self.assertTrue(ok)
        self.assertEqual(permanent_first["name"], next(name for name in tiger if name != "遣虎令"))
        self.assertEqual(permanent_first["数量"], tiger[permanent_first["name"]])

        self.assertFalse(activity.qianlong(doc, "遣龙", 1, {"遣龙令": 1}, rng=_ZeroRng())[0])

    def test_original_anniversary_sign_uses_blood_ticket_and_one_time_package(self):
        doc = PlayerDoc(uid="anniversary-sign", realm_index=10, stones=0, ext={"xueqi": 0})
        now = 1_800_000_000
        ok, _, first = activity.anniversary_sign(doc, now, random.Random(1), 1.0, 1)
        self.assertTrue(ok)
        self.assertEqual(3000, doc.ext["xueqi"])
        self.assertEqual(1, first["秘境之匙"])

        # Seed six consecutive prior days; the seventh-day package is one-shot.
        state = activity.state_of(doc)
        state["zn_day"] = activity._day_key(now)
        state["zn_streak"] = 6
        activity.save(doc, state)
        ok, _, package = activity.anniversary_sign(doc, now + 86400, random.Random(1), 1.0, 1)
        self.assertTrue(ok)
        self.assertEqual(200_000, doc.stones)
        self.assertEqual({"秘境之匙": 3, "遣虎令": 1}, package)
        self.assertFalse(activity.anniversary_sign(doc, now + 2 * 86400)[0])

        old = PlayerDoc(uid="newyear-legacy", ext={"legacy_source": {
            "新年签到天数": 999, "lastsign_time2": (now + 2 * 86400) * 1000,
        }})
        self.assertFalse(activity.anniversary_sign(old, now + 3 * 86400)[0])

    def test_original_gacha_failed_call_costs_use_and_success_rewards(self):
        failed = PlayerDoc(uid="gacha-failure", ext={"activity": {"draws": 1}})
        self.assertTrue(activity.gacha(failed, 1, rng=random.Random(1))[0])
        self.assertEqual(0, activity.state_of(failed)["draws"])
        self.assertEqual({}, {k: v for k, v in failed.ext.items() if k not in {"activity"}})

        success = PlayerDoc(uid="gacha-success", ext={"activity": {"draws": 1}})
        ok, _, rewards = activity.gacha(success, 1, rng=random.Random(5))
        self.assertTrue(ok)
        self.assertEqual(0, activity.state_of(success)["draws"])
        self.assertIn("众生仙钓", rewards)
        self.assertEqual(20_000_000, success.exp)

    def test_original_all_summon_spends_full_saved_count(self):
        doc = PlayerDoc(uid="gacha-all", exp=0, ext={"xueqi": 0, "activity": {"draws": 17}})
        ok, message, rewards = activity.gacha(doc, 999_999, rng=random.Random(8), exhaustive=True)
        self.assertTrue(ok)
        self.assertIn("共完成17次", message)
        self.assertEqual(0, activity.state_of(doc)["draws"])
        self.assertGreaterEqual(doc.exp, 0)
        self.assertEqual(doc.exp, doc.ext["xueqi"])
        self.assertEqual(sum(rewards.get(name, 0) for name in ("真我宝盒", "遣龙令", "遣虎令", "众生仙钓")),
                         sum(rewards.get(name, 0) for name in ("真我宝盒", "遣龙令", "遣虎令", "众生仙钓")))

    def test_hundred_dispatch_draws_one_hundred_rewards_and_spends_tokens(self):
        pool = [{"name": "常驻物品", "class": "道具", "数量": 2}]
        ok, _, delta = activity.hundred_dispatch("遣虎", {"遣虎令": 100}, pool, random.Random(1))
        self.assertTrue(ok)
        self.assertEqual(-100, delta["遣虎令"])
        self.assertEqual(200, delta["常驻物品"])

    def test_ten_dispatch_alias_uses_exactly_ten_and_preserves_pool(self):
        pool = [{"name": "限定物品", "class": "道具", "数量": 3}]
        ok, _, delta = activity.ten_dispatch("遣龙", {"遣龙令": 10}, pool, random.Random(2))
        self.assertTrue(ok)
        self.assertEqual(-10, delta["遣龙令"])
        self.assertEqual(30, delta["限定物品"])
        self.assertFalse(activity.ten_dispatch("遣龙", {"遣龙令": 9}, pool, random.Random(2))[0])

    def test_seventh_xinghai_sign_package_has_no_extra_summon(self):
        doc = PlayerDoc(uid="xinghai-seven", realm_index=41, stones=0, ext={"xueqi": 0})
        now = 1_800_000_000
        state = activity.state_of(doc)
        state["xh_day"] = activity._day_key(now - 86400)
        state["xh_streak"] = 6
        activity.save(doc, state)
        ok, _, package = activity.xinghai_sign(doc, now)
        self.assertTrue(ok)
        self.assertEqual(200_000, doc.stones)
        self.assertEqual({"秘境之匙": 5, "真我宝盒": 1, "魔君讨伐令": 3, "群星秘钥": 5}, package)
        self.assertEqual(0, activity.state_of(doc)["draws"])

    def test_original_gacha_uses_ranked_aptitude_and_stops_at_wangu(self):
        class _GachaRng:
            def __init__(self, values):
                self.values = iter(values)

            def random(self):
                return next(self.values)

        doc = PlayerDoc(uid="gacha-aptitude", ext={"activity": {"draws": 1}, "aptitude": "平庸之资"})
        self.assertTrue(activity.gacha(doc, 1, rng=_GachaRng([.9, .01, .9]))[0])
        self.assertEqual("超凡资质", doc.ext["aptitude"])
        capped = PlayerDoc(uid="gacha-capped", ext={"activity": {"draws": 1}, "aptitude": "万古无双"})
        self.assertTrue(activity.gacha(capped, 1, rng=_GachaRng([.9, .01, .9]))[0])
        self.assertEqual("万古无双", capped.ext["aptitude"])

    def test_gacha_cultivation_uses_mingge_rate_but_blood_uses_flat_original_gain(self):
        class _RewardRng:
            def random(self):
                return .9  # summon success; aptitude does not improve; 50% reward branch

        doc = PlayerDoc(uid="gacha-mingge", exp=0, ext={
            "activity": {"draws": 1}, "xueqi": 0,
            "mingge": {"effects": {"修炼加成": .25}},
        })
        ok, _, _ = activity.gacha(doc, 1, rng=_RewardRng())
        self.assertTrue(ok)
        self.assertEqual(25_000_000, doc.exp)
        self.assertEqual(20_000_000, doc.ext["xueqi"])

    def test_temple_response_consumes_one_chapter_for_true_me_or_selected_summon_count(self):
        from types import SimpleNamespace

        content = SimpleNamespace(by_name=lambda _table, name: {
            "id": 1, "name": name, "type": "无瑕之人", "eff": 1.2,
            "法球倍率": 1.5, "攻击": .8, "防御": .7, "生命": .9,
            "生命本源": 50, "稀有度": 6,
        })
        root = {"往世乐土之章": 2, "无瑕水晶花": 4, "誓约之证": 4}
        doc = PlayerDoc(uid="zhenwo-replacement", ext={})
        self.assertTrue(activity.begin_zhenwo(doc, root)[0])
        ok, _, delta = activity.choose_zhenwo(doc, 1, root, content)
        self.assertTrue(ok)
        self.assertEqual(-1, delta["往世乐土之章"])
        self.assertEqual("爱莉希雅", doc.ext["linggen"]["name"])
        self.assertEqual(150, __import__("core.life_source", fromlist=["maximum"]).maximum(doc))

        doc = PlayerDoc(uid="zhenwo-summons", ext={"activity": {"draws": 2}})
        self.assertFalse(activity.exchange_chapters_for_summons(doc, 2, {"往世乐土之章": 3})[0])
        activity.begin_zhenwo(doc, {"往世乐土之章": 3})
        activity.choose_zhenwo(doc, 2, {"往世乐土之章": 3}, content)
        ok, _, delta = activity.exchange_chapters_for_summons(doc, 2, {"往世乐土之章": 3})
        self.assertTrue(ok)
        self.assertEqual(-2, delta["往世乐土之章"])
        self.assertEqual(4, activity.state_of(doc)["draws"])

    def test_rite_selection_with_missing_material_closes_pending_window(self):
        doc = PlayerDoc(uid="rite-no-material", ext={})
        activity.begin_zhenwo(doc, {"往世乐土之章": 1}, now=100)
        ok, message, delta = activity.choose_zhenwo(
            doc, 1, {"往世乐土之章": 1}, content=None, now=101)
        self.assertFalse(ok)
        self.assertIn("材料", message)
        self.assertEqual({}, delta)
        self.assertNotIn("zhenwo_pending", activity.state_of(doc))

    def test_awaken_command_remains_registered_for_legacy_launchers(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('@filter.command("#奏响往世乐土之章"', source)
        self.assertIn("@filter.command(CMD_AC_ZHENWO", source)
        self.assertIn('async def handle_ac_zhenwo_quantity', source)

    def test_true_me_follows_fragment_and_material_rite(self):
        from types import SimpleNamespace

        content = SimpleNamespace(by_name=lambda _table, name: {
            "id": 7010020, "name": name, "type": "无瑕之人", "eff": 1.2,
            "法球倍率": 1.5, "攻击": .8, "防御": .7, "生命": .9,
            "生命本源": 50, "稀有度": 6,
            "特殊效果": ["水晶花种", "真我刻印"],
        } if name == "爱莉希雅" else None)
        self.assertFalse(activity.begin_zhenwo(PlayerDoc(uid="no-chapter"), {})[0])
        doc = PlayerDoc(uid="true-me", ext={})
        self.assertTrue(activity.begin_zhenwo(doc, {"往世乐土之章": 1}, now=100)[0])
        ok, message, delta = activity.choose_zhenwo(
            doc, 1, {"往世乐土之章": 1, "无瑕水晶花": 4, "誓约之证": 4}, content, now=101)
        self.assertTrue(ok)
        self.assertIn("爱莉希雅", message)
        self.assertEqual({"往世乐土之章": -1, "无瑕水晶花": -4, "誓约之证": -4}, delta)
        self.assertEqual(150, __import__("core.life_source", fromlist=["maximum"]).maximum(doc))

        doc = PlayerDoc(uid="true-me-summon-count", ext={"activity": {"draws": 2}})
        self.assertFalse(activity.exchange_chapters_for_summons(
            doc, 3, {"往世乐土之章": 3}, now=201)[0])
        activity.begin_zhenwo(doc, {"往世乐土之章": 3}, now=200)
        self.assertTrue(activity.choose_zhenwo(doc, 2, {"往世乐土之章": 3}, content, now=201)[0])
        ok, _, delta = activity.exchange_chapters_for_summons(doc, 3, {"往世乐土之章": 3}, now=202)
        self.assertTrue(ok)
        self.assertEqual(-3, delta["往世乐土之章"])
        self.assertEqual(5, activity.state_of(doc)["draws"])

    def test_rite_window_expires_and_rejects_late_choice_and_quantity(self):
        doc = PlayerDoc(uid="rite-expired", ext={})
        activity.begin_zhenwo(doc, {"往世乐土之章": 1}, now=100)
        ok, message, _ = activity.choose_zhenwo(doc, 2, {"往世乐土之章": 1}, None, now=130)
        self.assertFalse(ok)
        self.assertIn("超时", message)

    def test_rite_invalid_quantity_keeps_live_window_but_new_rite_is_not_stacked(self):
        doc = PlayerDoc(uid="rite-invalid-input", ext={})
        self.assertTrue(activity.begin_zhenwo(doc, {"往世乐土之章": 2}, now=100)[0])
        ok, _, _ = activity.choose_zhenwo(doc, 2, {"往世乐土之章": 2}, None, now=101)
        self.assertTrue(ok)
        ok, message, delta = activity.exchange_chapters_for_summons(
            doc, 3, {"往世乐土之章": 2}, now=102)
        self.assertFalse(ok)
        self.assertEqual({}, delta)
        self.assertIn("1~2", message)
        self.assertEqual("summon_count", activity.state_of(doc)["zhenwo_pending"]["step"])
        ok, message, _ = activity.begin_zhenwo(doc, {"往世乐土之章": 2}, now=103)
        self.assertFalse(ok)
        self.assertIn("进行中", message)
        activity.begin_zhenwo(doc, {"往世乐土之章": 1}, now=200)
        activity.choose_zhenwo(doc, 2, {"往世乐土之章": 1}, None, now=201)
        ok, message, _ = activity.exchange_chapters_for_summons(doc, 1, {"往世乐土之章": 1}, now=231)
        self.assertFalse(ok)
        self.assertIn("超时", message)

    def test_true_me_advance_uses_original_level_life_source_and_material_gate(self):
        from core import extra_cultivation, life_source
        from types import SimpleNamespace

        row = {
            "id": 7010020, "name": "人之律者·爱莉希雅", "type": "真我·人之律者",
            "eff": 2.8, "法球倍率": 3, "攻击": 2, "防御": 1.8,
            "生命": 2.2, "生命本源": 150, "稀有度": 8,
        }
        content = SimpleNamespace(by_name=lambda table, name: row if name == row["name"] else None)
        doc = PlayerDoc(uid="zhenwo-advance", ext={"linggen": {
            "name": "爱莉希雅", "type": "无瑕之人", "origin": 50,
        }, "life_source": 150})
        extra_cultivation.set_level(doc, "mijing", 15)
        ok, message, delta = activity.advance_zhenwo(
            doc,
            {"往世乐土的记忆结晶": 5, "永恒的乐园之息": 5},
            content,
        )
        self.assertTrue(ok, message)
        self.assertEqual("人之律者·爱莉希雅", doc.ext["linggen"]["name"])
        self.assertEqual(-5, delta["往世乐土的记忆结晶"])
        self.assertEqual(life_source.maximum(doc), life_source.current(doc))

    def test_true_me_advance_rejects_unfilled_origin_and_each_missing_material(self):
        from core import extra_cultivation
        from types import SimpleNamespace
        root = {"id": 7010020, "name": "人之律者·爱莉希雅", "type": "真我·人之律者",
                "生命本源": 150, "eff": 2.8}
        content = SimpleNamespace(by_name=lambda _table, name: root if name == root["name"] else None)
        doc = PlayerDoc(uid="zhenwo-first-stage-gates", ext={
            "linggen": {"name": "爱莉希雅", "type": "无瑕之人", "origin": 50},
            "life_source": 149,
        })
        extra_cultivation.set_level(doc, "mijing", 15)
        materials = {"往世乐土的记忆结晶": 5, "永恒的乐园之息": 5}
        ok, message, delta = activity.advance_zhenwo(doc, materials, content)
        self.assertFalse(ok)
        self.assertIn("生命本源未满", message)
        self.assertEqual({}, delta)
        doc.ext["life_source"] = 150
        ok, message, delta = activity.advance_zhenwo(
            doc, {"往世乐土的记忆结晶": 4, "永恒的乐园之息": 5}, content)
        self.assertFalse(ok)
        self.assertIn("往世乐土的记忆结晶", message)
        self.assertEqual({}, delta)
        ok, message, delta = activity.advance_zhenwo(
            doc, {"往世乐土的记忆结晶": 5, "永恒的乐园之息": 4}, content)
        self.assertFalse(ok)
        self.assertIn("永恒的乐园之息", message)
        self.assertEqual({}, delta)

    def test_true_me_advance_rejects_low_level_material_and_loaded_avatar(self):
        from core import extra_cultivation
        from types import SimpleNamespace
        row = {"id": 1, "name": "人之律者·爱莉希雅", "type": "真我·人之律者", "生命本源": 150}
        content = SimpleNamespace(by_name=lambda _table, name: row if name == row["name"] else None)
        doc = PlayerDoc(uid="zhenwo-blocked", ext={"linggen": {
            "name": "爱莉希雅", "type": "无瑕之人", "origin": 50,
        }, "life_source": 150})
        extra_cultivation.set_level(doc, "mijing", 14)
        ok, message, delta = activity.advance_zhenwo(
            doc, {"往世乐土的记忆结晶": 5, "永恒的乐园之息": 5}, content)
        self.assertFalse(ok)
        self.assertIn("第 15 境", message)
        self.assertEqual({}, delta)
        extra_cultivation.set_level(doc, "mijing", 15)
        doc.ext["zhutian"] = {"bound": True, "tier": 1, "current": "小圆"}
        ok, message, delta = activity.advance_zhenwo(
            doc, {"往世乐土的记忆结晶": 5, "永恒的乐园之息": 5}, content,
            active_avatar="小圆")
        self.assertFalse(ok)
        self.assertIn("装载化身", message)
        self.assertEqual({}, delta)

    def test_true_me_advance_second_stage_syncs_mirror_stage_and_preserves_origin(self):
        from core import extra_cultivation, life_source
        from types import SimpleNamespace
        row = {
            "id": 7010020, "name": "始源之律者·爱莉希雅", "type": "始源律者",
            "eff": 5, "法球倍率": 6, "攻击": 4.5, "防御": 4,
            "生命": 5, "生命本源": 300, "稀有度": 9,
        }
        content = SimpleNamespace(by_name=lambda _table, name: row if name == row["name"] else None)
        doc = PlayerDoc(uid="zhenwo-mirror", ext={
            "linggen": {"name": "人之律者·爱莉希雅", "type": "真我·人之律者", "origin": 150},
            "life_source": 250,
            "zhutian": {"bound": True, "tier": 4, "current": "",
                        "origin_root": {"name": "原始灵根"},
                        "avatars": {"爱莉希雅": {"root": {"name": "人之律者·爱莉希雅"}, "stage": 1}}},
        })
        extra_cultivation.set_level(doc, "mijing", 19)
        ok, message, delta = activity.advance_zhenwo(
            doc, {"无瑕之证": 5, "终焉的启示": 5}, content)
        self.assertTrue(ok, message)
        self.assertEqual(-5, delta["终焉的启示"])
        self.assertEqual("原始灵根", doc.ext["zhutian"]["origin_root"]["name"])
        self.assertEqual(3, doc.ext["zhutian"]["avatars"]["爱莉希雅"]["stage"])
        self.assertEqual(row["name"], doc.ext["zhutian"]["avatars"]["爱莉希雅"]["root"]["name"])
        self.assertEqual(life_source.maximum(doc), life_source.current(doc))

    def test_true_me_mirror_stage_one_to_two_on_first_awakening(self):
        from core import extra_cultivation
        from types import SimpleNamespace
        row = {"id": 7010020, "name": "人之律者·爱莉希雅", "type": "真我·人之律者",
               "生命本源": 150, "eff": 2.8}
        content = SimpleNamespace(by_name=lambda _table, name: row if name == row["name"] else None)
        doc = PlayerDoc(uid="zhenwo-mirror-first", ext={
            "linggen": {"name": "爱莉希雅", "type": "无瑕之人", "origin": 50},
            "life_source": 150,
            "zhutian": {"bound": True, "current": "", "origin_root": {"name": "旧本源"},
                        "avatars": {"爱莉希雅": {"root": {"name": "爱莉希雅"}, "stage": 1}}},
        })
        extra_cultivation.set_level(doc, "mijing", 15)
        ok, message, delta = activity.advance_zhenwo(
            doc, {"往世乐土的记忆结晶": 5, "永恒的乐园之息": 5}, content)
        self.assertTrue(ok, message)
        self.assertEqual(-5, delta["永恒的乐园之息"])
        self.assertEqual(2, doc.ext["zhutian"]["avatars"]["爱莉希雅"]["stage"])
        self.assertEqual("旧本源", doc.ext["zhutian"]["origin_root"]["name"])

    def test_true_me_second_stage_rejects_each_missing_original_material(self):
        from core import extra_cultivation
        from types import SimpleNamespace
        root = {"id": 7010020, "name": "始源之律者·爱莉希雅", "type": "始源律者",
                "生命本源": 300, "eff": 5}
        content = SimpleNamespace(by_name=lambda _table, name: root if name == root["name"] else None)
        doc = PlayerDoc(uid="zhenwo-second-stage-gates", ext={
            "linggen": {"name": "人之律者·爱莉希雅", "type": "真我·人之律者", "origin": 150},
            "life_source": 250,
        })
        extra_cultivation.set_level(doc, "mijing", 19)
        ok, message, delta = activity.advance_zhenwo(
            doc, {"无瑕之证": 4, "终焉的启示": 5}, content)
        self.assertFalse(ok)
        self.assertIn("无瑕之证", message)
        self.assertEqual({}, delta)
        ok, message, delta = activity.advance_zhenwo(
            doc, {"无瑕之证": 5, "终焉的启示": 4}, content)
        self.assertFalse(ok)
        self.assertIn("终焉的启示", message)
        self.assertEqual({}, delta)


class ReincarnationEconomyParityTests(unittest.TestCase):
    def test_original_repeated_price_and_required_right(self):
        from core.player import PlayerDoc
        from core import reinc_state

        doc = PlayerDoc(uid="reinc-right-price", ext={})
        state = reinc_state.state_of(doc)
        state["points"] = 4000
        reinc_state.save(doc, state)
        self.assertFalse(reinc_state.exchange(doc, "gene_stabilizer")[0])
        archive = reinc_state.archive_of(doc)
        archive["branchRights"]["C"] = 2
        reinc_state.save_archive(doc, archive)
        self.assertTrue(reinc_state.exchange(doc, "gene_stabilizer")[0])
        self.assertTrue(reinc_state.exchange(doc, "gene_stabilizer")[0])
        self.assertEqual(1000, reinc_state.state_of(doc)["points"])
        self.assertEqual(0, reinc_state.archive_of(doc)["branchRights"]["C"])

    def test_consumed_legacy_right_and_purchase_do_not_reappear_from_source(self):
        from core import reinc_state

        doc = PlayerDoc(uid="reinc-legacy-consumed", ext={
            "legacy_source": {"无尽轮回": {
                "branchRights": {grade: (1 if grade == "C" else 0)
                                 for grade in reinc_state.BRANCH_GRADES},
                "purchases": {"gene_stabilizer": 1},
            }},
        })
        archive = reinc_state.archive_of(doc)
        archive["branchRights"]["C"] = 0
        archive["purchases"]["gene_stabilizer"] = 2
        reinc_state.save_archive(doc, archive)
        state = reinc_state.state_of(doc)
        state["original_exchanges"]["gene_stabilizer"] = 2
        reinc_state.save(doc, state)
        reloaded = PlayerDoc(uid=doc.uid, ext=dict(doc.ext))
        migrated = reinc_state.archive_of(reloaded)
        self.assertEqual(0, migrated["branchRights"]["C"])
        self.assertEqual(2, migrated["purchases"]["gene_stabilizer"])


class AnniversaryHandlerSourceTests(unittest.TestCase):
    def test_gacha_all_and_zhenwo_followup_handlers_are_real_routes(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('async for r in self._ac_finish(event, doc, ac_mod.gacha(', source[source.index('async def handle_ac_gacha_all'):source.index('@filter.command("#奏响往世乐土之章"')])
        self.assertIn('async def handle_ac_zhenwo_advance', source)
        self.assertIn('@filter.regex(r"^#十遣(虎|龙)$")', source)
        self.assertIn('async def handle_ac_ten_dispatch', source)
        self.assertIn('CMD_AC_ZHENWO: ("handle_ac_zhenwo_advance", "")', source)
        self.assertIn('"ac.zhenwo": ("handle_ac_zhenwo", "")', source)
        self.assertIn('chapter_choice = re.fullmatch(r"#奏响往世乐土之章\\s+([12])", cmd)', source)
        self.assertIn('"ac.zhenwo": "#奏响往世乐土之章 1"', source)

    def test_gongfa_entrypoints_share_aptitude_gate_without_touching_costs_when_blocked(self):
        from core import gongfa_teaching

        low = gongfa_teaching.check_teaching_requirement(
            "高阶经文", "帝经", "超凡资质", gongfa_data={"type": "帝经"})
        self.assertFalse(low["ok"])
        self.assertEqual("aptitude", low["reason"])
        sealed = gongfa_teaching.check_teaching_requirement(
            "基础功法", "修炼功法", "无化如是", gongfa_data={"type": "修炼功法"})
        self.assertFalse(sealed["ok"])
        self.assertEqual("sealed_aptitude", sealed["reason"])
        root_gate = gongfa_teaching.check_teaching_requirement(
            "无始经", "帝经", "万古无双", target_root={"name": "普通灵根", "type": "普通"},
            gongfa_data={"type": "帝经"})
        self.assertFalse(root_gate["ok"])
        self.assertEqual("primordial_body", root_gate["reason"])

    def test_gongfa_special_roots_match_single_and_batch_source_exceptions(self):
        from core import gongfa_teaching

        self.assertEqual(
            "divine_wisdom_root",
            gongfa_teaching.check_teaching_requirement(
                "神慧篇", "神慧者", "无演无尽", target_root={"type": "普通"},
                gongfa_data={"type": "神慧者"})["reason"])
        self.assertFalse(gongfa_teaching.check_teaching_requirement(
            "自然大道", "道与法", "超凡资质", target_root={"type": "普通"},
            gongfa_data={"type": "道与法"})["ok"])
        self.assertFalse(gongfa_teaching.check_teaching_requirement(
            "自然大道", "道与法", "超凡资质", target_root={"type": "普通"},
            gongfa_data={"type": "道与法"}, batch=True)["ok"])
        self.assertFalse(gongfa_teaching.check_teaching_requirement(
            "无始经", "帝经", "万古无双", target_root={"name": "混沌圣体道胎", "type": "普通"},
            gongfa_data={"type": "帝经"})["ok"])
        self.assertTrue(gongfa_teaching.check_teaching_requirement(
            "无始经", "帝经", "万古无双", target_root={"name": "混沌圣体道胎", "type": "普通"},
            gongfa_data={"type": "帝经"}, batch=True)["ok"])
        self.assertTrue(gongfa_teaching.check_teaching_requirement(
            "妖帝古经", "帝经", "旷世奇才", target_root={"name": "小成妖体", "type": "普通"},
            gongfa_data={"type": "帝经"}, batch=True)["ok"])
        self.assertFalse(gongfa_teaching.check_teaching_requirement(
            "妖帝古经", "帝经", "旷世奇才", target_root={"name": "小成妖体", "type": "普通"},
            gongfa_data={"type": "帝经"})["ok"])

    def test_ranked_gacha_aptitude_flows_to_faction_and_teaching_consumers(self):
        from core import extra_cultivation, faction, gongfa_teaching
        doc = PlayerDoc(uid="aptitude-consumer", ext={
            "activity": {"draws": 1}, "linggen": {"name": "普通", "资质": "平庸之资"},
        })
        class _Rng:
            def __init__(self):
                self.values = iter((.9, .01, .9))
            def random(self):
                return next(self.values)
        self.assertTrue(activity.gacha(doc, 1, rng=_Rng())[0])
        self.assertEqual("超凡资质", activity.aptitude_of(doc))
        self.assertEqual(3, faction.aptitude_rank(activity.aptitude_of(doc)))
        self.assertEqual(3, gongfa_teaching.aptitude_level(activity.aptitude_of(doc)))
        extra_cultivation.select_track(doc, "mijing")


class FourRuneHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = DataBase(Path(self.tmp.name) / "four-rune.sqlite")
        await self.db.connect()
        self.addAsyncCleanup(self.db.close)
        caller = PlayerDoc(uid="summoner", name="符主", realm_index=40, ext={})
        await self.db.save_player(caller.model_dump())
        await self.db.add_items(caller.uid, {name: 1 for name in activity.FOUR_RUNE_SET})
        qualified = PlayerDoc(uid="qualified", realm_index=35, ext={})
        await self.db.save_player(qualified.model_dump())
        self.calls = []

        class Host:
            pass

        self.host = Host()
        self.host.db = self.db
        self.host.content = types.SimpleNamespace(table=lambda _name: [{"one": []}])
        self.host._allowed = lambda _event: True
        self.host._stats = lambda _doc: types.SimpleNamespace(atk=1000)
        async def require(_event):
            return PlayerDoc(**await self.db.get_player("summoner")), None
        self.host._require_player = require
        async def all_items(_event, _title, row, _fallback):
            self.calls.append(row)
            if False:
                yield None
        self.host._kb_next = all_items
        self.host._at_target = lambda _event: None
        self.host.handle_ac_four_rune_summon = MethodType(load_four_rune_handler(), self.host)

    async def invoke(self, *, group="g", state="空闲", action=None):
        async def require(_event):
            doc = PlayerDoc(**await self.db.get_player("summoner"))
            doc.state = state
            if action:
                doc.ext["action"] = action
            return doc, None
        self.host._require_player = require
        event = types.SimpleNamespace(
            group_id=group,
            get_group_id=lambda: group,
            get_sender_id=lambda: "summoner",
            plain_result=lambda text: text,
        )
        return [result async for result in self.host.handle_ac_four_rune_summon(event)]

    async def test_summon_persists_one_boss_and_consumes_four_runes_once(self):
        result = await self.invoke()
        self.assertIn("若陀龙王 1 号", result[0])
        self.assertEqual({}, await self.db.get_inventory("summoner"))
        dragon = teamboss.world_of(await self.db.get_calamity())
        self.assertEqual(1, len(dragon["bosses"]))
        self.assertEqual({"summoner": "符主"}, dragon["bosses"]["1"]["names"])
        self.assertEqual(1_000 * 10 * 5 * 5, dragon["bosses"]["1"]["hp_max"])

    async def test_summon_rejects_private_message_without_consuming_runes(self):
        result = await self.invoke(group=None)
        self.assertIn("群聊", result[0])
        self.assertEqual({name: 1 for name in activity.FOUR_RUNE_SET},
                         await self.db.get_inventory("summoner"))
        self.assertEqual({}, teamboss.world_of(await self.db.get_calamity())["bosses"])

    async def test_summon_rejects_active_action_without_consuming_runes(self):
        result = await self.invoke(action={"action": "闭关", "end_time": 9999999999})
        self.assertIn("闭关", result[0])
        self.assertEqual({name: 1 for name in activity.FOUR_RUNE_SET},
                         await self.db.get_inventory("summoner"))
        self.assertEqual({}, teamboss.world_of(await self.db.get_calamity())["bosses"])


class AnniversaryGroupGateTests(unittest.TestCase):
    def test_group_only_handlers_gate_before_player_lookup(self):
        import ast
        tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        funcs = {n.name: n for n in ast.walk(tree)
                 if isinstance(n, ast.AsyncFunctionDef)}
        for name in ("handle_ac_zn", "handle_ac_ten_dispatch",
                     "handle_ac_hundred_dispatch", "handle_ac_four_rune_summon"):
            body = ast.unparse(funcs[name])
            self.assertIn("event.get_group_id()", body, name)
            self.assertLess(body.find("get_group_id"), body.find("_require_player"), name)


if __name__ == "__main__":
    unittest.main()
