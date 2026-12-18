from __future__ import annotations

import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape


TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


class CurrentPanelTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.environment = Environment(
            loader=FileSystemLoader(TEMPLATES),
            autoescape=select_autoescape(["html", "xml"]),
        )

    def test_shop_renders_item_grid_status_and_player_facing_description(self):
        html = self.environment.get_template("shop.html").render(
            title="仙宠楼",
            shop_heading="仙宠楼",
            banner_subtitle="1 件商品",
            price_unit="灵石",
            hint_text="#购买 商品名 数量",
            rows=[{
                "name": "岁云剑灵",
                "price": 100000,
                "price_label": "10万 灵石",
                "cls": "仙宠",
                "typ": "战斗",
                "status_label": "不可出售",
                "description": "提升出战伙伴的战力",
            }],
        )
        self.assertIn('class="SHOP-ITEM"', html)
        self.assertIn("岁云剑灵", html)
        self.assertIn("不可出售", html)
        self.assertIn("提升出战伙伴的战力", html)

    def test_help_template_renders_current_command_groups(self):
        html = self.environment.get_template("help.html").render(
            title="修仙帮助",
            groups=[{
                "title": "基础修炼",
                "lines": [("#踏入仙途", "创建角色"), ("#修仙状态", "查看状态")],
            }],
        )
        self.assertIn("基础修炼", html)
        self.assertIn("#踏入仙途", html)
        self.assertIn("创建角色", html)

    def test_status_template_renders_avatar_and_never_needs_openid(self):
        html = self.environment.get_template("status.html").render(
            title="修仙状态", name="测试道友", avatar_url="https://q1.qlogo.cn/avatar.png",
            realm="化神初期", physique="凡体", power="10万", hp_cur=90, hp_max=100,
            xueqi=50, stones=1000, exp=20, req=100, next="化神中期", progress=20,
            atk=10, defense=8, hp=100, bao="5%", linggen="天灵根",
            gongfa=["太初经"], equips=[], set_lines=[], overview=[],
            footer="诸天修仙",
        )
        self.assertIn("测试道友", html)
        self.assertIn("天灵根", html)
        self.assertIn("https://q1.qlogo.cn/avatar.png", html)
        self.assertNotIn("openid", html.lower())


if __name__ == "__main__":
    unittest.main()
