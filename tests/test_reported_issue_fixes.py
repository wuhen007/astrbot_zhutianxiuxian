import ast
import asyncio
import json
from types import MethodType, SimpleNamespace
import unittest
from pathlib import Path

from core import academy, assistant, cultivate, dibing, items, market, quest, sellall, xiangu
from core.player import PlayerDoc


PLUGIN = Path(__file__).resolve().parents[1]
MAIN_SOURCE = (PLUGIN / "main.py").read_text(encoding="utf-8")
MAIN_TREE = ast.parse(MAIN_SOURCE)
PLUGIN_CLASS = next(
    node for node in MAIN_TREE.body
    if isinstance(node, ast.ClassDef) and node.name == "ZhutianPlugin"
)
HANDLERS = {
    node.name: node for node in PLUGIN_CLASS.body
    if isinstance(node, ast.AsyncFunctionDef)
}


class ReportedIssueFixTests(unittest.TestCase):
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

    def test_help_defaults_to_full_gameplay_catalog_and_direct_help_buttons(self):
        source = (PLUGIN / "main.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        plugin = next(node for node in tree.body
                      if isinstance(node, ast.ClassDef) and node.name == "ZhutianPlugin")
        methods = {node.name: node for node in plugin.body
                   if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        home = methods["_help_home"]
        topic = methods["_help_topic"]
        buttons = methods["_help_catalog_buttons"]
        called = {node.func.attr for node in ast.walk(home)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        self.assertIn("_help_catalog_pages", called)
        self.assertIn("_help_rows", called)
        self.assertIn('help/help', {node.value for node in ast.walk(home)
                                    if isinstance(node, ast.Constant) and isinstance(node.value, str)})
        self.assertIn("HELP_CATALOGS", {
            node.attr for node in ast.walk(buttons) if isinstance(node, ast.Attribute)
        })
        constants = {node.value for node in ast.walk(buttons)
                     if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertIn("\u4fee\u4ed9\u5e2e\u52a9", constants)
        self.assertIn("\u5168\u90e8\u73a9\u6cd5", constants)

    def test_help_home_text_fallback_uses_button_targets_without_duplicate_suffix(self):
        method = HANDLERS["_help_home"]
        module = ast.Module(body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            method,
        ], type_ignores=[])
        namespace = {"CMD_HELP": "#修仙帮助"}
        exec(compile(ast.fix_missing_locations(module), "main.py:_help_home", "exec"), namespace)

        topics = {"诸天": "zhutianhelp", "职业": "zhiyehelp"}
        catalog = [{"group": "基础", "list": [{"title": "#踏入仙途", "desc": "创建角色"}]}]
        helper_method = next(node for node in PLUGIN_CLASS.body
                             if isinstance(node, ast.FunctionDef)
                             and node.name == "_help_catalog_pages")
        helper_module = ast.Module(body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            helper_method,
        ], type_ignores=[])
        helper_namespace = {}
        exec(compile(ast.fix_missing_locations(helper_module),
                     "main.py:_help_catalog_pages", "exec"), helper_namespace)
        host = SimpleNamespace(
            HELP_CATALOGS=topics,
            content=SimpleNamespace(table=lambda _name: catalog),
            _help_catalog_pages=lambda groups: [groups],
            _help_rows=lambda _entries: ["row"],
            _help_result=lambda _event, text, _rows, fallback: (text, fallback),
            render_on=False,
        )
        event = SimpleNamespace(plain_result=lambda text: text)

        async def collect():
            return [result async for result in MethodType(namespace["_help_home"], host)(event)]

        results = asyncio.run(collect())
        self.assertEqual(results[0], "**诸天修仙 · 全部玩法 1/1**\n\n**基础**\n`#踏入仙途` · 创建角色")
        (_text, fallback), = results[1:]
        self.assertEqual(fallback, "其他帮助：#修仙帮助 诸天帮助 / #修仙帮助 职业帮助")

    def test_help_home_renders_all_pages_before_help_navigation(self):
        method = HANDLERS["_help_home"]
        module = ast.Module(body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            method,
        ], type_ignores=[])
        namespace = {"CMD_HELP": "#修仙帮助"}
        exec(compile(ast.fix_missing_locations(module), "main.py:_help_home", "exec"), namespace)
        catalog = json.loads((PLUGIN / "data" / "help" / "help.json").read_text(encoding="utf-8-sig"))
        rendered = []
        helper_method = next(node for node in PLUGIN_CLASS.body
                             if isinstance(node, ast.FunctionDef)
                             and node.name == "_help_catalog_pages")
        helper_module = ast.Module(body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            helper_method,
        ], type_ignores=[])
        helper_namespace = {}
        exec(compile(ast.fix_missing_locations(helper_module),
                     "main.py:_help_catalog_pages", "exec"), helper_namespace)

        async def render_panel(name, data, _out_dir):
            rendered.append((name, data))
            return f"{name}-{len(rendered)}.png"

        host = SimpleNamespace(
            HELP_CATALOGS={"诸天": "zhutianhelp", "职业": "zhiyehelp"},
            content=SimpleNamespace(table=lambda _name: catalog),
            _help_catalog_pages=helper_namespace["_help_catalog_pages"],
            _help_rows=lambda _entries: ["navigation-row"],
            _help_result=lambda _event, text, _rows, fallback: ("navigation", text, fallback),
            render_on=True,
            panel_dir=Path("panels"),
        )
        host.render_on = True
        host.render_module = SimpleNamespace(render_panel=render_panel)

        # The extracted handler imports the module-level renderer through its globals.
        namespace["render"] = host.render_module
        event = SimpleNamespace(image_result=lambda path: ("image", path))

        async def collect():
            return [result async for result in MethodType(namespace["_help_home"], host)(event)]

        results = asyncio.run(collect())
        expected_pages = host._help_catalog_pages(catalog)
        self.assertEqual(len(rendered), len(expected_pages))
        self.assertEqual([entry[0] for entry in rendered], ["catalog"] * len(expected_pages))
        self.assertEqual([result[0] for result in results[:-1]], ["image"] * len(expected_pages))
        self.assertEqual(results[-1], (
            "navigation", "其他帮助入口（点击按钮后发送）：",
            "其他帮助：#修仙帮助 诸天帮助 / #修仙帮助 职业帮助",
        ))

    def test_help_catalog_pages_split_long_gameplay_without_dropping_entries(self):
        method = next(node for node in PLUGIN_CLASS.body
                      if isinstance(node, ast.FunctionDef) and node.name == "_help_catalog_pages")
        method.decorator_list = []
        module = ast.Module(body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            method,
        ], type_ignores=[])
        namespace = {}
        exec(compile(ast.fix_missing_locations(module), "main.py:_help_catalog_pages", "exec"), namespace)
        groups = [
            {"group": "基础修炼", "list": [
                {"title": "#踏入仙途", "desc": "创建角色"},
                {"title": "#闭关 120分钟", "desc": "闭关修炼"},
                {"title": "#突破", "desc": "境界突破"},
            ]},
            {"group": "位面旅行", "list": [
                {"title": "#位面旅行", "desc": "前往其他世界"},
                {"title": "#传送阵", "desc": "刻画并使用"},
            ]},
        ]

        pages = namespace["_help_catalog_pages"](groups, max_chars=42)
        self.assertGreater(len(pages), 1)
        flattened = [(group["group"], item["title"], item["desc"])
                     for page in pages for group in page
                     for item in group["list"]]
        self.assertEqual(flattened, [(group["group"], item["title"], item["desc"])
                                     for group in groups for item in group["list"]])
        for page in pages:
            size = sum(len(group["group"]) + 5 + sum(
                len(item["title"]) + len(item["desc"]) + 8 for item in group["list"]
            ) for group in page)
            self.assertLessEqual(size, 42)

        source_groups = __import__("json").loads(
            (PLUGIN / "data" / "help" / "help.json").read_text(encoding="utf-8-sig")
        )
        source_pages = namespace["_help_catalog_pages"](source_groups)
        self.assertGreater(len(source_pages), 1)
        source_entries = [(group["group"], item["title"], item["desc"])
                          for group in source_groups for item in group["list"]]
        paged_entries = [(group["group"], item["title"], item["desc"])
                         for page in source_pages for group in page for item in group["list"]]
        self.assertEqual(paged_entries, source_entries)

    def test_help_catalog_pages_can_be_called_from_plugin_instance(self):
        method = next(node for node in PLUGIN_CLASS.body
                      if isinstance(node, ast.FunctionDef) and node.name == "_help_catalog_pages")
        module = ast.Module(body=[
            ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
            ast.ClassDef(name="Plugin", bases=[], keywords=[], body=[method], decorator_list=[]),
        ], type_ignores=[])
        namespace = {}
        exec(compile(ast.fix_missing_locations(module), "main.py:Plugin", "exec"), namespace)
        groups = [{"group": "基础", "list": [{"title": "#踏入仙途", "desc": "创建角色"}]}]

        self.assertEqual(namespace["Plugin"]()._help_catalog_pages(groups), [groups])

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
        self.assertIn("my_pet['name']", source)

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
