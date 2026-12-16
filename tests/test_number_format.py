import unittest

from infra.number_format import format_large_number


class LargeNumberFormatTests(unittest.TestCase):
    def test_keeps_grouped_numbers_below_one_hundred_million(self):
        self.assertEqual(format_large_number(99_999_999), "99,999,999")

    def test_uses_chinese_units_from_yi_through_jing(self):
        cases = {
            100_000_000: "1亿",
            1_000_000_000: "10亿",
            10_000_000_000: "100亿",
            100_000_000_000: "1000亿",
            1_000_000_000_000: "1兆",
            1_000_000_000_000_000: "1000兆",
            10_000_000_000_000_000: "1京",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(format_large_number(value), expected)

    def test_rounds_and_carries_into_the_next_unit(self):
        self.assertEqual(format_large_number(999_999_999_999), "1兆")
        self.assertEqual(format_large_number(123_456_789), "1.23亿")

    def test_preserves_sign_and_small_unformatted_style(self):
        self.assertEqual(format_large_number(1_000_000_000, sign=True), "+10亿")
        self.assertEqual(format_large_number(12_345, group_below=False), "12345")


if __name__ == "__main__":
    unittest.main()
