"""Offline acceptance for outcome grading and lessons (spec 010 A3)."""

import unittest

from agents.hooks.contracts import ContractError
from agents.hooks.reflection import is_right, lesson, parse_decision, render_reflection


class ReflectionTests(unittest.TestCase):
    def test_calls_are_graded_on_excess_return(self):
        self.assertFalse(is_right("BUY", -0.03))
        self.assertTrue(is_right("SELL", -0.03))
        self.assertTrue(is_right("HOLD", 0.01))
        self.assertFalse(is_right("REJECTED", 0.05))
        self.assertEqual(parse_decision("Final decision: **REJECTED**"), "REJECTED")
        self.assertEqual(parse_decision("Final action: Buy"), "BUY")
        self.assertIsNone(parse_decision("I cannot help with that."))
        self.assertEqual(
            parse_decision("Final decision: HOLD\nRisk: a BUY adds concentration."),
            "HOLD",
        )
        self.assertIsNone(parse_decision("BUY looks early; HOLD for now."))

    def test_a_lesson_comes_only_from_the_closing_lines(self):
        prompt = render_reflection(
            role="trader",
            ticker="AAPL",
            date="2026-03-06",
            exit_date="2026-03-13",
            decision="BUY",
            ticker_return=0.03,
            benchmark_return=0.01,
            excess_return=0.02,
            grade="right",
            situation="Reports",
            report="Plan",
        )
        self.assertIn("an excess return of +2.00%", prompt)
        text = lesson(
            "Reasoning...\nSituation: Strong iPhone demand.\nLesson: Trust demand data.",
            "AAPL",
            "2026-03-06",
            0.02,
            "right",
        )
        self.assertEqual(
            text,
            "AAPL 2026-03-06 | Strong iPhone demand. | excess +2.00% | right"
            " | lesson: Trust demand data.",
        )
        self.assertEqual(
            lesson(
                "**Situation:** Strong iPhone demand.\n**Lesson:** Trust demand data.",
                "AAPL",
                "2026-03-06",
                0.02,
                "right",
            ),
            text,
        )
        with self.assertRaises(ContractError):
            lesson("No closing lines", "AAPL", "2026-03-06", 0.02, "right")
        self.assertIn(
            "| >5% growth. |",
            lesson(
                "Situation: >5% growth.\nLesson: x", "AAPL", "2026-03-06", 0, "right"
            ),
        )
        for closing in ("Situation:\nLesson: x", "**Situation:** x\n**Lesson:**"):
            with self.assertRaises(ContractError):
                lesson(closing, "AAPL", "2026-03-06", 0.02, "right")


if __name__ == "__main__":
    unittest.main()
