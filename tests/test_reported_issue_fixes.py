import ast
import asyncio
import json
from collections.abc import Mapping
from types import MethodType, SimpleNamespace
import unittest
from pathlib import Path

from core import academy, assistant, cultivate, dibing, items, market, quest, sellall, xiangu
from core.player import PlayerDoc
from source_analysis import main_ast, main_source


PLUGIN = Path(__file__).resolve().parents[1]
MAIN_SOURCE = main_source()
MAIN_TREE = main_ast()
PLUGIN_CLASS = next(
    node for node in MAIN_TREE.body
    if isinstance(node, ast.ClassDef) and node.name == "ZhutianPlugin"
)
HANDLERS = {
    node.name: node for node in PLUGIN_CLASS.body
    if isinstance(node, ast.AsyncFunctionDef)
}


def _extract_plugin_method(name, extra_globals=None):
    method = next(node for node in PLUGIN_CLASS.body
                  if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                  and node.name == name)
    method = ast.parse(ast.unparse(method)).body[0]
    method.decorator_list = []
    module = ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        method,
    ], type_ignores=[])
    namespace = dict(extra_globals or {})
    exec(compile(ast.fix_missing_locations(module), f"main.py:{name}", "exec"), namespace)
    return namespace[name], namespace


class ReportedIssueFixTests(unittest.TestCase):
    def test_other_shore_resident_check_is_an_instance_method(self):
        is_resident, _namespace = _extract_plugin_method(
            "_osw_is_resident", {"Mapping": Mapping})
        host = SimpleNamespace()
        player = SimpleNamespace(ext={
            "other_shore_session": {
                "active": True, "world_id": "canglan-prime-v1"},
            "plane": {"current": "彼岸世界"},
        })
        self.assertTrue(is_resident(host, player))

    def test_other_shore_message_joiners_use_real_line_breaks(self):
        handlers = {
            node.name: node for node in PLUGIN_CLASS.body
            if isinstance(node, ast.AsyncFunctionDef)
        }
        expected = {
            "handle_other_shore", "handle_other_shore_status",
            "handle_other_shore_coord", "handle_other_shore_observe",
            "handle_other_shore_explore", "handle_other_shore_anchor",
            "handle_other_shore_clear", "handle_other_shore_nearest",
        }
        self.assertTrue(expected <= handlers.keys())
        for name in sorted(expected):
            with self.subTest(handler=name):
                escaped_newline = [
                    node.value for node in ast.walk(handlers[name])
                    if isinstance(node, ast.Constant)
                    and node.value == r"\n"
                ]
                self.assertEqual(escaped_newline, [])

    def test_new_player_daily_stone_targets_fit_sign_in_income_and_scale(self):
        consume, earn, secret_runs = quest.requirements(1, 0)
        self.assertEqual((consume, earn, secret_runs), (200, 200, 2))
        self.assertLessEqual(consume, 400)
        self.assertLess(quest.requirements(10, 10)[0], (10 * 5 + 10 * 2) * 20_000)

    def test_work_rejects_silently_rounded_short_duration_with_guidance(self):
        player = PlayerDoc(uid="short-work")
        ok, message, updated = cultivate.start_work(player, 1)
        self.assertFalse(ok)
        self.assertIs(updated, player)
        self.assertIn("最短时长为 15 分钟", message)
        self.assertEqual(player.state, "空闲")

    def test_full_health_potion_is_not_consumed(self):
        player = PlayerDoc(uid="full-health", ext={"hp": 1_000})
        ok, message, updated, consumed = items.use_item(
            player, {"name": "还春丹", "HP": 5_923}, 1, max_hp=1_000
        )
        self.assertFalse(ok)
        self.assertFalse(consumed)
        self.assertIs(updated, player)
        self.assertIn("气血正满", message)

    def test_market_accepts_star_and_space_separated_targets(self):
        self.assertEqual(market.parse_trade_target("丹鼎阁*2", "buy"), ("丹鼎阁", 2))
        self.assertEqual(market.parse_trade_target("丹鼎阁 2", "buy"), ("丹鼎阁", 2))
        self.assertEqual(market.parse_trade_target("丹鼎阁", "sell"), ("丹鼎阁", -1))
        self.assertIsNone(market.parse_trade_target("丹鼎阁 两张", "buy"))

    def test_bound_imperial_cannot_be_sold_directly_or_in_bulk(self):
        player = PlayerDoc(uid="bound-sale", stones=10, ext={"imperial": ["废铁"]})
        item = {"name": "废铁", "出售价": 5}
        ok, message, updated = items.sell(player, item, 1)
        self.assertFalse(ok)
        self.assertIs(updated, player)
        self.assertIn("认主绑定", message)
        self.assertEqual(player.stones, 10)

        lookup = lambda name: {"name": name, "出售价": 5}
        inventory = {"废铁": 1, "生骨丹": 2}
        _text, _total, preview = sellall.preview(player, inventory, lookup)
        self.assertNotIn("废铁", preview)
        message, total, delta = sellall.execute(
            player, inventory, {"废铁": 1, "生骨丹": 2}, lookup
        )
        self.assertEqual((total, delta), (10, {"生骨丹": -2}))
        self.assertNotIn("废铁", message)

    def test_academy_top_rank_is_reachable_at_xiangu_level_cap(self):
        player = PlayerDoc(uid="academy-top", ext={
            "xiangu": {"academy": {
                "学院": academy.ACADEMY_NAME,
                "身份": "长老亲传",
                "分院": "仙院",
            }}
        })
        ok, _message, cost = academy.promote(player, 11, 20_000)
        self.assertTrue(ok)
        self.assertEqual(cost, 20_000)
        self.assertEqual(academy.rank_of(academy.state_of(player))["name"], "书院首席")
        self.assertLessEqual(max(rank["xg"] for rank in academy.RANKS), 11)

    def test_assistant_matches_the_tribulation_boundary(self):
        before = PlayerDoc(uid="tribulation-before", realm_index=39, ext={"power": 0})
        eligible = PlayerDoc(uid="tribulation-ready", realm_index=40, ext={"power": 0})
        self.assertNotIn("无妄真劫境", assistant.advice(before))
        self.assertIn("无妄真劫境", assistant.advice(eligible))

    def test_xiangu_run_summary_handles_seconds_and_legacy_milliseconds(self):
        start = 1_700_000_000
        for started_at, now in (
            (start, start + 125),
            (start * 1000, start + 125),
            (start * 1000, (start + 125) * 1000),
        ):
            with self.subTest(started_at=started_at, now=now):
                result = xiangu.run_summary({"run": {"started_at": started_at}, "bag": {}}, now)
                self.assertEqual(result["minutes"], 2)

    def test_xiangu_lifecycle_shows_next_check_and_guaranteed_opening_ceiling(self):
        text = xiangu.lifecycle_brief(
            {"stage": "closed", "prob": 0.15, "next_check_year": 120}, 100
        )
        self.assertIn("第 120 世界年再次判定", text)
        self.assertIn("提高 10%", text)
        self.assertIn("最高 100%", text)

    def test_help_overview_and_topic_buttons_use_supplemental_commands_in_three_columns(self):
        supplement, _ = _extract_plugin_method("_help_supplement_navigation")
        overview, _ = _extract_plugin_method("_help_overview_navigation")
        topic, _ = _extract_plugin_method("_help_topic_navigation")
        host = SimpleNamespace(HELP_SUPPLEMENT_COMMANDS={
            "基础帮助": "#基础帮助",
            "职业帮助": "#职业帮助",
            "灵根帮助": "#灵根帮助",
            "小世界帮助": "#小世界帮助",
            "师徒帮助": "#师徒帮助",
            "诸天帮助": "#诸天帮助",
            "活动帮助": "#活动帮助",
            "无尽轮回帮助": "#无尽轮回帮助",
        })
        host._help_supplement_navigation = MethodType(supplement, host)
        first_page = MethodType(overview, host)({"pages": [{}, {}]}, 1)
        second_page = MethodType(overview, host)({"pages": [{}, {}]}, 2)
        topic_page = MethodType(topic, host)({}, "基础修炼")

        self.assertEqual([len(page[offset:offset + 3])
                          for page in (first_page, second_page, topic_page)
                          for offset in range(0, len(page), 3)],
                         [3, 3, 2, 3, 3, 2, 3, 3, 3])
        self.assertEqual(first_page[:3], [
            ("基础帮助", "#基础帮助"), ("职业帮助", "#职业帮助"), ("灵根帮助", "#灵根帮助")
        ])
        self.assertEqual(first_page, list(host.HELP_SUPPLEMENT_COMMANDS.items()))
        self.assertEqual(second_page, list(host.HELP_SUPPLEMENT_COMMANDS.items()))
        self.assertEqual(topic_page[-1], ("返回总览", "首页"))

    def test_help_button_rows_are_three_wide_and_fallbacks_use_real_help_commands(self):
        rows_fn, globals_ = _extract_plugin_method("_help_rows", {
            "_uk_avail": lambda: True,
            "_uk_btn": lambda action, label, a1="": {
                "action": action, "label": label, "a1": a1,
            },
            "_uk_row": lambda buttons, fallback="": {
                "buttons": buttons, "fallback": fallback,
            },
        })
        navigation, _ = _extract_plugin_method("_help_navigation_command", {
            "CMD_HELP": "#修仙帮助",
        })
        host = SimpleNamespace(_help_navigation_command=navigation)
        entries = [
            ("基础帮助", "#基础帮助"), ("职业帮助", "#职业帮助"),
            ("灵根帮助", "#灵根帮助"), ("小世界帮助", "#小世界帮助"),
            ("师徒帮助", "#师徒帮助"), ("诸天帮助", "#诸天帮助"),
            ("活动帮助", "#活动帮助"), ("无尽轮回帮助", "#无尽轮回帮助"),
            ("进阶页", "总览页 2"),
        ]
        rows = MethodType(rows_fn, host)(entries, max_buttons=9)

        self.assertEqual([len(row["buttons"]) for row in rows], [3, 3, 3])
        self.assertEqual(rows[0]["fallback"], "#基础帮助 / #职业帮助 / #灵根帮助")
        self.assertIn("#修仙帮助 总览页 2", rows[-1]["fallback"])

    def test_help_guide_keeps_keyboard_in_image_result_chain(self):
        render_calls = []

        async def render_panel(*_args, **_kwargs):
            render_calls.append(True)
            return Path("help.png")

        render_guide, _ = _extract_plugin_method("_help_render_guide", {
            "render": SimpleNamespace(render_panel=render_panel),
        })

        class Result:
            def __init__(self, *chain):
                self.chain = list(chain)
                self.use_markdown_ = None

            def use_markdown(self, enabled):
                self.use_markdown_ = enabled
                return self

        event = SimpleNamespace(
            image_result=lambda path: Result(("image", path)),
            plain_result=lambda text: Result(("plain", text)),
        )
        action_row = object()

        def help_result(_event, _text, _rows, _fallback):
            result = Result(action_row)
            result.use_markdown(True)
            return result

        host = SimpleNamespace(
            panel_dir=Path("panels"),
            _help_rows=lambda _entries, max_buttons: [action_row],
            _help_result=help_result,
            _help_navigation_command=lambda target: target,
            _help_clean_copy=lambda text: str(text or ""),
        )
        sections = [{"title": "基础修炼", "commands": [{"command": "#踏入仙途"}]}]

        async def collect():
            return [result async for result in MethodType(render_guide, host)(
                event, "新手页", "简介", sections, [("基础帮助", "#基础帮助")]
            )]

        results = asyncio.run(collect())

        self.assertEqual(render_calls, [True])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].chain, [("image", "help.png")])
        self.assertEqual(results[1].chain, [action_row])
        self.assertIsNone(results[0].use_markdown_)
        self.assertIs(results[1].use_markdown_, True)

    def test_help_buttons_are_enabled_on_webchat_and_qq_official(self):
        help_result, _ = _extract_plugin_method("_help_result")
        host = SimpleNamespace(
            _kb=lambda _event, text, *rows: ("keyboard", text, rows),
        )

        def make_event(platform):
            return SimpleNamespace(
                get_platform_name=lambda: platform,
                plain_result=lambda text: ("plain", text),
            )

        for platform in ("webchat", "qq_official"):
            with self.subTest(platform=platform):
                self.assertEqual(
                    MethodType(help_result, host)(make_event(platform), "", ["row"], "#基础帮助"),
                    ("keyboard", "", ("row",)),
                )

        self.assertEqual(
            MethodType(help_result, host)(make_event("aiocqhttp"), "", ["row"], "#基础帮助"),
            ("plain", "\n\n#基础帮助"),
        )

    def test_official_help_button_fills_the_native_supplement_command(self):
        function = next(node for node in MAIN_TREE.body
                        if isinstance(node, ast.FunctionDef)
                        and node.name == "_qq_button_command")
        module = ast.Module(body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            function,
        ], type_ignores=[])
        namespace = {"CMD_HELP": "#修仙帮助"}
        exec(compile(ast.fix_missing_locations(module), "main.py:_qq_button_command", "exec"), namespace)

        self.assertEqual(namespace["_qq_button_command"](
            {"act": "help.topic", "a1": "#基础帮助"}), "#基础帮助")
        self.assertEqual(namespace["_qq_button_command"](
            {"act": "help.topic", "a1": "总览页 2"}), "#修仙帮助 总览页 2")

    def test_help_topic_opens_supplement_directly_and_help_aliases_need_no_player(self):
        topic_fn, _ = _extract_plugin_method("_help_topic", {
            "re": __import__("re"),
            "extras": SimpleNamespace(help_topic=lambda command, _groups: f"补充内容：{command}"),
        })
        host = SimpleNamespace(
            HELP_SUPPLEMENT_COMMANDS={"基础帮助": "#基础帮助"},
            _help_groups=lambda: [],
        )
        event = SimpleNamespace(plain_result=lambda text: text)

        async def smart(_event, text, _title):
            yield text

        host._smart = smart

        async def collect_topic():
            return [result async for result in MethodType(topic_fn, host)(event, "#基础帮助")]

        self.assertEqual(asyncio.run(collect_topic()), ["补充内容：#基础帮助"])
        handler = ast.unparse(HANDLERS["handle_extras"])
        self.assertLess(handler.index("extras.HELP_TOPICS"), handler.index("_require_player"))

    def test_help_catalog_and_forge_keep_full_commands_and_materials_visible(self):
        templates = PLUGIN / "templates"
        for name in ("catalog.html", "help.html", "forge.html"):
            with self.subTest(template=name):
                self.assertIn('class="IT long-content"',
                              (templates / name).read_text(encoding="utf-8"))
        css = (templates / "panel.css").read_text(encoding="utf-8")
        self.assertIn(".IT.long-content .it .n", css)
        self.assertIn(".IT.long-content .it .s", css)
        self.assertIn("white-space: normal", css)
        self.assertIn("-webkit-line-clamp: unset", css)

    def test_empty_equip_argument_has_usable_usage_hint(self):
        self.assertIn("格式：{CMD_EQUIP} 装备名", ast.unparse(HANDLERS["handle_equip"]))
        self.assertIn("{CMD_BAG}", ast.unparse(HANDLERS["handle_equip"]))

    def test_garden_handlers_reuse_loaded_player_document(self):
        for name in ("handle_sec_plant", "handle_sec_harvest", "handle_sec_uproot"):
            with self.subTest(handler=name):
                source = ast.unparse(HANDLERS[name])
                self.assertIn("_sec_open(event, doc=doc)", source)
        sec_open = ast.unparse(HANDLERS["_sec_open"])
        self.assertIn("doc: PlayerDoc | None", sec_open)
        self.assertIn("if doc is None", sec_open)

    def test_pet_feed_uses_the_player_pet_record_in_its_receipt(self):
        source = ast.unparse(HANDLERS["handle_pet_feed"])
        wrong_refs = [node for node in ast.walk(HANDLERS["handle_pet_feed"])
                      if isinstance(node, ast.Subscript)
                      and isinstance(node.value, ast.Name) and node.value.id == "pet"
                      and isinstance(node.slice, ast.Constant) and node.slice.value == "name"]
        self.assertEqual(wrong_refs, [])
        self.assertIn("target_name = str(active_pet.get('name') or '')", source)
        self.assertIn("目标：{target_name}", source)

    def test_pet_placement_requires_and_atomically_consumes_inventory(self):
        source = ast.unparse(HANDLERS["_place_pet_run"])
        self.assertIn("pet.take_pet_for_habitat", source)
        self.assertIn("source_kind == 'active'", source)
        self.assertIn("source_kind == 'pet_inventory'", source)
        self.assertIn("elif consume_name and (not await self.db.remove_item", source)
        self.assertIn("latest.ext.get('pet') != active", source)
        self.assertIn("await self.db.save_player", source)

    def test_imperial_hints_list_supported_gold_and_valid_nurture_syntax(self):
        source = ast.unparse(HANDLERS["handle_db_my"])
        self.assertIn("dibing.GOLD_RARITY", source)
        self.assertIn("#蕴养帝兵 次数", dibing.summary({"name": "测试剑"}))
        self.assertNotIn("#蕴养帝兵*次数", dibing.summary({"name": "测试剑"}))

    def test_xiangu_enter_and_confirm_do_not_reacquire_the_decorator_lock(self):
        for name in ("handle_xgm_enter", "handle_xgm_confirm"):
            with self.subTest(handler=name):
                source = ast.unparse(HANDLERS[name])
                self.assertNotIn("self._pl_lock", source)



if __name__ == "__main__":
    unittest.main()
