import unittest

from core.command_args import command_tail, named_arguments


class CommandTailTests(unittest.TestCase):
    def test_author_message_keeps_the_full_multiword_body(self):
        self.assertEqual(
            command_tail("#传音给作者 hello world", ("#传音给作者",), "hello"),
            "hello world",
        )

    def test_teaching_command_keeps_target_and_multiword_skill_name(self):
        self.assertEqual(
            command_tail(
                "#传授功法@player 太初 仙经",
                ("#传授功法", "#传授全部功法"),
                "[At:player]",
            ),
            "@player 太初 仙经",
        )

    def test_parser_argument_is_fallback_when_message_text_has_no_command(self):
        self.assertEqual(command_tail("", ("#传音给作者",), "hello world"), "hello world")

    def test_teaching_name_survives_component_and_qq_official_mentions(self):
        for marker in ("[At:player]", '<qqbot-at-user id="player"/>', "<@player>"):
            with self.subTest(marker=marker):
                self.assertEqual(
                    named_arguments(
                        f"#传授功法 {marker} 太初仙经",
                        ("#传授功法", "#传授全部功法"),
                        "[At:player]",
                        known_names=("太初仙经",),
                    ),
                    ["太初仙经"],
                )

    def test_named_skill_with_spaces_can_match_as_one_known_value(self):
        self.assertEqual(
            named_arguments(
                "#传授功法@player 太初 仙经",
                ("#传授功法",),
                "[At:player]",
                known_names=("太初 仙经",),
            ),
            ["太初 仙经"],
        )


if __name__ == "__main__":
    unittest.main()
