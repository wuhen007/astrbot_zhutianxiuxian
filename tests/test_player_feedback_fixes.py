"""Focused regression coverage for the Dec 16 player-feedback fixes."""
import ast
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from core import daofa, meditate_heal, tianji
from core.player import PlayerDoc
from source_analysis import main_ast, main_source


ROOT = Path(__file__).resolve().parents[1]
MAIN_SOURCE = main_source()
MAIN_TREE = main_ast()
PLUGIN_CLASS = next(
    node for node in MAIN_TREE.body
    if isinstance(node, ast.ClassDef) and node.name == "ZhutianPlugin"
)


def _method(name):
    return next(
        node for node in PLUGIN_CLASS.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == name
    )


def _command_decorator(method):
    return next(
        node for node in method.decorator_list
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "command"
    )


class SubscriptionCardTests(unittest.TestCase):
    def test_all_subscription_cards_activate_and_extend_from_later_expiry(self):
        now = 1000.0
        for name, days in daofa.SUBSCRIPTION_CARD_DAYS.items():
            with self.subTest(card=name):
                doc = PlayerDoc(uid=name, ext={
                    "daofaxianshu": daofa.FLAG,
                    "daofaxianshu_endtime": (now + 3600) * 1000,
                })
                ok, _message, updated = daofa.consume_subscription_card(doc, name, now)
                self.assertTrue(ok)
                self.assertEqual(
                    updated.ext["daofaxianshu_endtime"],
                    (now + 3600 + days * 86400) * 1000,
                )
                self.assertEqual(doc.ext["daofaxianshu_endtime"], (now + 3600) * 1000)

    def test_expired_subscription_restarts_from_now(self):
        now = 2000.0
        doc = PlayerDoc(uid="expired", ext={"daofaxianshu": daofa.FLAG,
                                               "daofaxianshu_endtime": 1})
        ok, _message, updated = daofa.consume_subscription_card(
            doc, "道法仙术一日卡", now)
        self.assertTrue(ok)
        self.assertEqual(updated.ext["daofaxianshu_endtime"], (now + 86400) * 1000)


class MeditationHealingTests(unittest.TestCase):
    def test_healing_requires_a_full_ten_minute_period_then_interrupts(self):
        doc = PlayerDoc(uid="meditate", ext={"hp": 200})
        ok, _message = meditate_heal.start(doc, 1000, "qq", "user", "group")
        self.assertTrue(ok)

        changed, message, ended = meditate_heal.settle(
            doc, 1599, 200, 1000, interrupt=False)
        self.assertFalse(changed)
        self.assertFalse(ended)
        self.assertIn(meditate_heal.EXT_KEY, doc.ext)

        changed, message, ended = meditate_heal.settle(
            doc, 2201, 200, 1000, interrupt=True)
        self.assertTrue(changed)
        self.assertTrue(ended)
        self.assertEqual(doc.ext["hp"], 280)
        self.assertNotIn(meditate_heal.EXT_KEY, doc.ext)
        self.assertIn("完成 2 个周期", message)
        self.assertIn("已中断", message)

    def test_repeated_start_does_not_reset_session(self):
        doc = PlayerDoc(uid="meditate-repeat", ext={"hp": 500})
        self.assertTrue(meditate_heal.start(doc, 100, "qq", "user")[0])
        original = dict(doc.ext[meditate_heal.EXT_KEY])
        ok, _message = meditate_heal.start(doc, 200, "qq", "user")
        self.assertFalse(ok)
        self.assertEqual(doc.ext[meditate_heal.EXT_KEY], original)


class TianjiGridDataTests(unittest.TestCase):
    def test_grid_rows_keep_token_prices_and_daily_limits(self):
        with patch.object(tianji, "ge_list", return_value=[{
            "name": "邀请函", "class": "道具", "type": "凭证",
            "daibi": "仙兽玉", "daibi2": "命运仙轮", "出售价": 3,
        }]):
            ge_rows = tianji.ge_catalog_data()
        self.assertEqual(ge_rows[0]["name"], "邀请函")
        self.assertIn("仙兽玉 ×3", ge_rows[0]["price_label"])
        self.assertIn("命运仙轮 ×3", ge_rows[0]["price_label"])

        with patch.object(tianji, "fulou_list", return_value=[{
            "name": "限购丹", "class": "丹药", "type": "修为",
            "daibi": "灵石", "出售价": 5000, "每日限购": 8,
        }]), patch.object(tianji, "_bought_today", return_value={"限购丹": 3}):
            fulou_rows = tianji.fulou_catalog_data({})
        self.assertIn("灵石 ×5", fulou_rows[0]["price_label"])
        self.assertIn("今日余 5/8", fulou_rows[0]["price_label"])


class PlayerFeedbackRouteTests(unittest.TestCase):
    def test_failed_meditation_notice_still_refreshes_settled_player_document(self):
        require_source = ast.get_source_segment(MAIN_SOURCE, _method("_require_player"))
        send_error = require_source.index("打坐疗伤中断提示发送失败")
        refresh = require_source.index("doc = await self._find_player(event) or doc")
        self.assertLess(send_error, refresh)

    def test_author_message_route_uses_configured_private_recipient_and_failure_copy(self):
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        self.assertIn("AUTHOR_CONTACT_ID", schema)
        handler = ast.get_source_segment(MAIN_SOURCE, _method("handle_extras"))
        self.assertIn('self.config.get("AUTHOR_CONTACT_ID"', handler)
        self.assertIn("self._push_to_user(platform_id, author_id, payload)", handler)
        self.assertIn("传音发送失败", handler)
        self.assertIn("arg = command_tail(raw, (cmd,), arg)", handler)

    def test_catalog_grid_and_shop_alias_routes_are_registered(self):
        shop = _command_decorator(_method("handle_shop"))
        shop_keywords = {item.arg: ast.unparse(item.value) for item in shop.keywords}
        self.assertIn("#坊市", shop_keywords["alias"])
        shop_source = ast.get_source_segment(MAIN_SOURCE, _method("handle_shop"))
        self.assertIn("self.shop_stock, int(page or 1), 48", shop_source)

        aliases = next(
            node.value for node in MAIN_TREE.body
            if isinstance(node, ast.Assign)
            and any(getattr(target, "id", None) == "EXTRA_ALIASES" for target in node.targets)
        )
        self.assertNotIn("#修仙助手", {elt.value for elt in aliases.elts})
        assistant_handler = _command_decorator(_method("handle_asst"))
        self.assertEqual(ast.unparse(assistant_handler.args[0]), "CMD_ASST")

    def test_boss_and_teaching_routes_use_fixed_alias_and_mention_cleanup(self):
        boss_source = ast.get_source_segment(MAIN_SOURCE, _method("handle_boss_fight"))
        self.assertNotIn("busy=", boss_source)

        teach = _command_decorator(_method("handle_teach_gongfa"))
        aliases = next(item.value for item in teach.keywords if item.arg == "alias")
        self.assertIn("#传授全部功法", {elt.value for elt in aliases.elts})
        teach_source = ast.get_source_segment(MAIN_SOURCE, _method("handle_teach_gongfa"))
        self.assertIn("arg_names = named_arguments(", teach_source)
        command_args_source = (ROOT / "core" / "command_args.py").read_text(encoding="utf-8")
        self.assertIn(r"\[At:[^\]]*\]", command_args_source)

    def test_status_panel_and_xt_catalog_have_requested_content(self):
        status = ast.get_source_segment(MAIN_SOURCE, _method("_status_text"))
        self.assertIn('"gongfa": learned_gongfa', status)
        template = (ROOT / "templates" / "status.html").read_text(encoding="utf-8")
        self.assertIn("ui.head(\"已学功法\")", template)

        catalog = ast.get_source_segment(MAIN_SOURCE, _method("handle_xt_catalog"))
        self.assertIn('render.render_panel("catalog"', catalog)
        self.assertIn("xt_mod.CATALOG.items()", catalog)

    def test_card_route_has_all_aliases_and_atomic_inventory_update(self):
        handler = _method("handle_daofa_subscription_card")
        decorator = _command_decorator(handler)
        aliases = next(item.value for item in decorator.keywords if item.arg == "alias")
        self.assertEqual({elt.value for elt in aliases.elts}, {
            "#消耗道法仙术三日卡", "#消耗道法仙术周卡", "#消耗道法仙术月卡",
        })
        source = ast.get_source_segment(MAIN_SOURCE, handler)
        self.assertIn("transaction(immediate=True)", source)
        self.assertIn("remove_item(fresh.uid, item_name, 1)", source)
        self.assertIn("save_player(updated.model_dump())", source)

    def test_pet_and_tianji_catalogs_share_grid_template(self):
        source = MAIN_SOURCE
        self.assertIn('"仙宠楼", "锻造材料楼"', source)
        self.assertIn('render.render_panel("shop"', ast.get_source_segment(
            source, _method("handle_tjge_panel")))
        self.assertIn('render.render_panel("shop"', ast.get_source_segment(
            source, _method("handle_tjfl_panel")))


if __name__ == "__main__":
    unittest.main()
