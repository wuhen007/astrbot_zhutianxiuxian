import unittest
from types import SimpleNamespace

from core import daolu, extra_cultivation, memory, ownway, selfdao, story_npc, wudao
from core.player import PlayerDoc


class _SequenceRng:
    def __init__(self, *values):
        self.values = iter(values)

    def random(self):
        return next(self.values)

    def uniform(self, start, end):
        return start + (end - start) * self.random()


class _FixedRandom(_SequenceRng):
    pass


def _xiangu_player(level: int, *, exp: int, xueqi: int, ext: dict | None = None) -> PlayerDoc:
    player_ext = {"xueqi": xueqi, "potential": 1_000, "shouyuan": 1_000_000_000}
    if ext:
        player_ext.update(ext)
    doc = PlayerDoc(uid=f"xiangu-{level}", exp=exp, ext=player_ext)
    extra_cultivation.select_track(doc, "xiangu")
    extra_cultivation.set_level(doc, "xiangu", level)
    return doc


class TribulationEffectsTests(unittest.TestCase):
    def _mijing_player(self, level: int = 10) -> PlayerDoc:
        doc = PlayerDoc(uid=f"mijing-daolu-{level}", realm_index=30,
                        exp=10_000_000,
                        ext={"xueqi": 10_000_000, "potential": 10})
        extra_cultivation.select_track(doc, "mijing")
        extra_cultivation.set_level(doc, "mijing", level)
        return doc

    def test_memory_time_revival_uses_original_tier_cost_once_per_attempt(self):
        doc = SimpleNamespace(ext={
            "linggen": {"name": memory.STAGES[1]["name"]},
            "memory": {"factors": {"时间": 2}},
            "life_source": 400,
            "hp": 1,
            "hp_max": 900,
        })
        state = memory.create_tribulation_state()
        memory.tick_tribulation_round(state)
        result = memory.try_time_tribulation_revival(doc, state, lethal=True)

        self.assertTrue(result["revived"])
        self.assertEqual(result["cost"], 400)
        self.assertEqual(doc.ext["life_source"], 0)
        self.assertEqual(doc.ext["hp"], 900)
        self.assertFalse(memory.try_time_tribulation_revival(doc, state, lethal=True)["revived"])

    def test_memory_time_revival_does_not_spend_origin_without_lethal_damage(self):
        doc = SimpleNamespace(ext={
            "linggen": {"name": memory.STAGES[0]["name"]},
            "memory": {"factors": {"时间": 1}},
            "life_source": 500,
            "hp": 400,
            "hp_max": 900,
        })
        result = memory.try_time_tribulation_revival(
            doc, memory.create_tribulation_state(), lethal=False)

        self.assertFalse(result["revived"])
        self.assertEqual(doc.ext["life_source"], 500)

    def test_帝路自动复活_applies_the_selected_skill_and_refunds_failure_loss(self):
        doc = PlayerDoc(uid="daolu-revive", realm_index=15, physique_index=0,
                        exp=2_000_000, ext={"xueqi": 2_000_000, "potential": 5,
                                           "hp": 900_000, "hp_max": 1_000_000,
                                           "life_source": 100, "gongfa": ["柳神法"]})
        ok, message, _ = daolu.run(doc, "斩道", {"qi_cost": 1.0}, now=1_800_000_000,
                                   rng=_SequenceRng(.99))
        self.assertFalse(ok)
        self.assertIn("复活功法", message)
        self.assertIn("柳神法", message)
        self.assertEqual(doc.exp, 2_000_000 - daolu.BASE_COST)
        self.assertEqual(doc.ext["xueqi"], int((2_000_000 - daolu.BASE_COST) * .75))
        self.assertEqual(doc.ext["life_source"], 50)
        self.assertGreater(doc.ext["hp"], 0)

    def test_mijing_雷劫成功推进独立路线等级(self):
        doc = self._mijing_player(10)
        ok, message, _ = daolu.run_mijing(
            doc, "斩道", now=1_800_000_000, rng=_SequenceRng(0.0, 0.0, 0.0))

        self.assertTrue(ok)
        self.assertIn("第 11 境·斩道王者", message)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 11)
        self.assertEqual(daolu.state_of(doc)["passed"], 0)
        self.assertEqual(doc.ext["potential"], 9)

    def test_mijing_雷劫失败不推进路线等级(self):
        doc = self._mijing_player(10)
        ok, _message, _ = daolu.run_mijing(
            doc, "斩道", now=1_800_000_000, rng=_SequenceRng(0.99))

        self.assertFalse(ok)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 10)
        self.assertEqual(daolu.state_of(doc)["passed"], -1)
        self.assertEqual(doc.ext["potential"], 10)

    def test_mijing_后续雷劫需先圆满对应悟道节点(self):
        doc = self._mijing_player(11)
        exp_before = doc.exp
        ok, message, _ = daolu.run_mijing(
            doc, "圣人", now=1_800_000_000, rng=_SequenceRng(0.0, 0.0, 0.0))

        self.assertFalse(ok)
        self.assertIn("王者道则未圆", message)
        self.assertEqual(doc.exp, exp_before)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 11)

        doc.ext["wudao"] = {"exp": {"王者道则": 600}, "completed": ["王者道则"]}
        ok, _message, _ = daolu.run_mijing(
            doc, "圣人", now=1_800_000_000, rng=_SequenceRng(0.0, 0.0, 0.0))
        self.assertTrue(ok)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 12)

    def test_mijing_红尘与仙王阶段读取各自的悟道门槛(self):
        doc = self._mijing_player(17)
        doc.ext["wudao"] = {"exp": {}, "completed": ["红尘仙道"]}

        red_dust_gate = wudao.mijing_gate_state(doc, 17)
        immortal_king_gate = wudao.mijing_gate_state(doc, 18)

        self.assertTrue(red_dust_gate["ok"])
        self.assertEqual(red_dust_gate["rule"]["name"], "红尘仙道")
        self.assertFalse(immortal_king_gate["ok"])
        self.assertEqual(immortal_king_gate["rule"]["name"], "仙王道则")

    def test_mijing_雷劫拒绝越级且不扣资源(self):
        doc = self._mijing_player(10)
        exp_before = doc.exp
        potential_before = doc.ext["potential"]
        ok, message, _ = daolu.run_mijing(
            doc, "圣人", now=1_800_000_000, rng=_SequenceRng(0.0))

        self.assertFalse(ok)
        self.assertIn("斩道雷劫", message)
        self.assertEqual(doc.exp, exp_before)
        self.assertEqual(doc.ext["potential"], potential_before)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 10)

    def test_mijing_旧雷劫记录补齐原路线阶段(self):
        doc = self._mijing_player(10)
        doc.ext["daolu"] = {"passed": 0, "fails": 0, "dispersed": 0, "history": []}
        ok, message, _ = daolu.run_mijing(
            doc, "斩道", now=1_800_000_000, rng=_SequenceRng(0.0))

        self.assertFalse(ok)
        self.assertIn("圣人雷劫", message)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 11)
        self.assertEqual(daolu.state_of(doc)["passed"], 0)

    def test_mijing_祭道成功晋升至第二十二境(self):
        doc = PlayerDoc(
            uid="mijing-jidao-pass", exp=20_000_000, stones=100_000_000,
            ext={"xueqi": 20_000_000, "potential": 10_000,
                 "daoshang": {"reached": True},
                 "selfdao": {"layers": 10, "sacrifice_attempts": 10},
                 "wudao": {"completed": ["红尘仙道"], "exp": {"红尘仙道": 19_200}},
                 "ownway": {"name": "己道", "type": "攻伐", "seg": 431,
                            "cultivation_count": 400},
                 "yuanshen": {"cur": 1_000_000_000, "max": 1_000_000_000,
                              "heart": {"cur": 1_000, "max": 1_000,
                                        "last": 1_800_000_000}},
                 "sacrifice": {"bubble": {"status": "transcended", "route": "mijing"}},
                 "suiyun": {"seals": {"理想": {}, "长生": {}, "守护": {},
                                       "感悟": {}, "剑道": {}}}},
        )
        extra_cultivation.select_track(doc, "mijing")
        extra_cultivation.set_level(doc, "mijing", 21)
        result = ownway.sacrifice(doc, {"emperors": [{} for _ in range(10)]}, now=1,
                                  rng=_SequenceRng(0.0))

        self.assertTrue(result[0])
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 22)
        self.assertTrue(ownway.state_of(doc)["jidao"])

    def test_xiangu_仙帝路线无需秘境全服证道收据即可进入祭道条件校验(self):
        doc = PlayerDoc(
            uid="xiangu-jidao-gate", exp=20_000_000, stones=100_000_000,
            ext={"xueqi": 20_000_000, "potential": 10_000,
                 "selfdao": {"layers": 20, "sacrifice_attempts": 10},
                 "wudao": {"completed": ["红尘仙道"], "exp": {"红尘仙道": 19_200}},
                 "ownway": {"name": "己道", "type": "攻伐", "seg": 431,
                            "cultivation_count": 400}})
        extra_cultivation.select_track(doc, "xiangu")
        extra_cultivation.set_level(doc, "xiangu", 22)

        ok, message, _ = ownway.sacrifice(doc, {"emperors": []}, now=1,
                                          rng=_SequenceRng(0.0))

        self.assertFalse(ok)
        self.assertIn("当世证道者", message)
        self.assertNotIn("先 #证道成帝", message)

    def test_mijing_祭道失败回落并清除帝劫凭据(self):
        doc = PlayerDoc(
            uid="mijing-jidao-fail", exp=20_000_000, stones=100_000_000,
            ext={"xueqi": 20_000_000, "potential": 10_000,
                 "daoshang": {"reached": True},
                 "selfdao": {"layers": 10, "sacrifice_attempts": 10},
                 "wudao": {"completed": ["红尘仙道"], "exp": {"红尘仙道": 19_200}},
                 "ownway": {"name": "己道", "type": "攻伐", "seg": 431,
                            "cultivation_count": 400},
                 "yuanshen": {"cur": 1_000_000_000, "max": 1_000_000_000,
                              "heart": {"cur": 1_000, "max": 1_000,
                                        "last": 1_800_000_000}},
                 "sacrifice": {"bubble": {"status": "transcended", "route": "mijing"}},
                 "suiyun": {"seals": {}},
                 "worldline": {"tribulations": {"mijing": {"status": "passed"}}}},
        )
        extra_cultivation.select_track(doc, "mijing")
        extra_cultivation.set_level(doc, "mijing", 21)
        result = ownway.sacrifice(doc, {"emperors": [{} for _ in range(10)]}, now=1,
                                  rng=_SequenceRng(0.99))

        self.assertTrue(result[0])
        self.assertIn("跌落至第 20 境", result[1])
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 20)
        self.assertNotIn("mijing", doc.ext["worldline"]["tribulations"])
        self.assertEqual(selfdao.state_of(doc)["layers"], 0)

    def test_mijing_唯一道之上校验路线阶段并推进到第二十四境(self):
        doc = PlayerDoc(
            uid="mijing-unique", exp=100_000_000, ext={
                "xueqi": 100_000_000, "hp": 1,
                "ownway": {"jidao": True, "unique": False, "route": "mijing"},
                "sacrifice": {"bubble": {"status": "transcended", "route": "mijing"}},
                "daotreasure": {"owned": True}, "zhutian": {"current": "本源"},
            })
        extra_cultivation.select_track(doc, "mijing")
        extra_cultivation.set_level(doc, "mijing", 23)
        ok, message, _delta, _registry = ownway.unique_dao(doc, {}, now=1)

        self.assertTrue(ok)
        self.assertIn("第 24 境", message)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 24)
        self.assertTrue(ownway.state_of(doc)["unique"])

    def test_unique_dao_rejects_route_level_without_transcended_bubble(self):
        doc = PlayerDoc(uid="mijing-unique-bubble-gate", exp=100_000_000,
                        ext={"xueqi": 100_000_000, "hp": 1,
                             "ownway": {"jidao": True, "route": "mijing"},
                             "daotreasure": {"owned": True},
                             "zhutian": {"current": "本源"}})
        extra_cultivation.select_track(doc, "mijing")
        extra_cultivation.set_level(doc, "mijing", 23)

        ok, message, _delta, _registry = ownway.unique_dao(doc, {}, now=1)

        self.assertFalse(ok)
        self.assertIn("挣脱「#空间泡影」", message)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 23)

    def test_unique_dao_preserves_the_existing_server_wide_holder(self):
        doc = PlayerDoc(
            uid="mijing-unique-contender", exp=100_000_000,
            ext={"xueqi": 100_000_000, "hp": 1,
                 "ownway": {"jidao": True, "route": "mijing"},
                 "sacrifice": {"bubble": {"status": "transcended", "route": "mijing"}},
                 "daotreasure": {"owned": True}, "zhutian": {"current": "本源"}})
        extra_cultivation.select_track(doc, "mijing")
        extra_cultivation.set_level(doc, "mijing", 23)

        ok, message, _delta, registry = ownway.unique_dao(
            doc, {"unique_holder": "another-player"}, now=1)

        self.assertFalse(ok)
        self.assertIn("唯一席位已定", message)
        self.assertEqual(registry["unique_holder"], "another-player")

    def test_sacrifice_bubble_escape_advances_its_bound_route(self):
        from core import sacrifice

        doc = self._mijing_player(1)
        extra_cultivation.set_level(doc, "mijing", 22)
        doc.state = "空间泡影"
        doc.ext["hp"] = 0
        doc.ext["sacrifice"] = {
            "bubble": {"status": "bubble", "route": "mijing",
                       "started_at": 100.0, "ready_at": 100.0 + sacrifice.BUBBLE_SECONDS}}

        ok, message = sacrifice.escape_bubble(
            doc, 100.0 + sacrifice.BUBBLE_SECONDS, 1_000_000)

        self.assertTrue(ok)
        self.assertIn("第 23 境", message)
        self.assertEqual(extra_cultivation.level_of(doc, "mijing"), 23)
        self.assertEqual(doc.state, "空闲")
        self.assertEqual(doc.ext["hp"], 1_000_000)

    def test_mijing_二十一境己道推演改走十次祭道独立阶段(self):
        doc = self._mijing_player(1)
        extra_cultivation.set_level(doc, "mijing", 21)
        doc.exp = 100_000_000
        doc.ext.update({"xueqi": 100_000_000, "potential": 40_000,
                        "shouyuan": 10_000_000, "heart": 1_000,
                        "era_points": 1_000,
                        "selfdao": {"layers": 20, "sacrifice_attempts": 0},
                        "ownway": {"name": "己道", "seg": 431,
                                   "cultivation_count": 400},
                        "yuanshen": {"cur": 1_000_000_000, "max": 1_000_000_000,
                                     "extra_max": 100,
                                     "heart": {"cur": 100, "max": 100,
                                               "last": 1_800_000_000}}})

        ok, message, _ = selfdao.deduce(doc, now=1_800_000_000,
                                        rng=_SequenceRng(0.0))

        self.assertTrue(ok)
        self.assertIn("仙帝阶段推演 1/10", message)
        self.assertEqual(selfdao.state_of(doc)["layers"], 20)
        self.assertEqual(selfdao.state_of(doc)["sacrifice_attempts"], 1)

    def test_自身之道创建按当前路线使用原版境界门槛(self):
        doc = PlayerDoc(uid="ownway-xiangu-gate", exp=20_000_000,
                        ext={"xueqi": 20_000_000, "potential": 1_000})
        extra_cultivation.select_track(doc, "xiangu")
        extra_cultivation.set_level(doc, "xiangu", 11)

        ok, message = ownway.create(doc, "攻伐", "仙古剑道", now=1)

        self.assertFalse(ok)
        self.assertIn("第 12 境", message)

    def test_自身之道突破不能越过路线境界门槛(self):
        doc = PlayerDoc(uid="ownway-break-gate", exp=50_000_000,
                        ext={"xueqi": 50_000_000, "potential": 10_000,
                             "ownway": {"name": "己道", "type": "攻伐", "seg": 10,
                                        "cultivation_count": 10, "route": "xiangu"}})
        extra_cultivation.select_track(doc, "xiangu")
        extra_cultivation.set_level(doc, "xiangu", 12)

        ok, message = ownway.breakthrough(doc, now=1)

        self.assertFalse(ok)
        self.assertIn("第 13 境", message)

    def test_悟道命令路线分派支持仙古独立道途(self):
        doc = _xiangu_player(9, exp=10_000_000, xueqi=10_000_000,
                             ext={"yuanshen": {"level": 5, "cur": 1_000_000,
                                               "max": 1_000_000,
                                               "heart": {"cur": 100, "max": 100,
                                                         "last": 1}}})
        ok, message, _ = wudao.attempt(
            doc, {}, now=1_800_000_000, rng=_FixedRandom(0.0, 0.0, 0.0), route="xiangu")

        self.assertTrue(ok)
        self.assertIn("真神法则", message)

    def test_black_emperor_formation_consumes_pending_and_applies_original_multiplier(self):
        state = {"trib_pending": True, "chars": {"黑皇": {"events": []}}}
        result = story_npc.resolve_tribulation_formation(state, _SequenceRng(0.1, 0.5))

        self.assertTrue(result["consumed"])
        self.assertTrue(result["success"])
        self.assertEqual(result["damage_multiplier"], 0.75)
        self.assertEqual(result["range_shift"], 0)
        self.assertFalse(state["trib_pending"])

    def test_black_emperor_formation_failure_still_consumes_the_attempt(self):
        state = {"trib_pending": True}
        result = story_npc.resolve_tribulation_formation(state, _SequenceRng(0.9))

        self.assertTrue(result["consumed"])
        self.assertFalse(result["success"])
        self.assertEqual(result["damage_multiplier"], 1.0)
        self.assertFalse(state["trib_pending"])


if __name__ == "__main__":
    unittest.main()
