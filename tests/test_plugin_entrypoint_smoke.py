from __future__ import annotations

import unittest

from plugin_test_support import load_plugin_entrypoint


class PluginEntrypointSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main, cls.metadata, cls.filter_api = load_plugin_entrypoint(
            "ci_plugin_entrypoint_smoke"
        )

    def test_actual_entrypoint_module_imports_and_registers_plugin(self):
        self.assertTrue(hasattr(self.main, "ZhutianPlugin"))
        self.assertEqual(len(self.metadata), 1)
        self.assertEqual(self.metadata[0][0], "astrbot_zhutianxiuxian")
        self.assertRegex(self.metadata[0][3], r"^\d+\.\d+\.\d+$")

    def test_primary_current_player_commands_are_registered_to_handlers(self):
        expected = {
            "#踏入仙途": "handle_start",
            "#修仙签到": "handle_sign",
            "#裂界副本": "handle_rift",
            "#巡界签到": "handle_rift_sign",
            "#垂纶": "handle_fish_sign",
            "#星海之缘签到": "handle_ac_xh",
        }
        actual = {command: handler for command, handler, _kwargs in self.filter_api.commands}
        for command, handler in expected.items():
            with self.subTest(command=command):
                self.assertEqual(actual.get(command), handler)

    def test_rift_alias_is_kept_on_the_registered_handler(self):
        row = next(row for row in self.filter_api.commands if row[0] == "#裂界副本")
        self.assertIn("#裂界探索", row[2].get("alias", set()))


if __name__ == "__main__":
    unittest.main()
