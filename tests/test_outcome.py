"""Offline acceptance for the shared outcome classifier (spec 009 A4)."""

import unittest

from agents.hooks.outcome import classify_report


class OutcomeTests(unittest.TestCase):
    def test_reports_map_to_outcomes(self):
        for report, expected in (
            ("", ("FAILURE", "missing")),
            ("I'm sorry, but I can't help with that.", ("FAILURE", "refusal")),
            ("I cannot help with that.", ("FAILURE", "unparsed")),
            ("BUY looks early; HOLD for now.", ("FAILURE", "ambiguous")),
            ("Execution: NO-GO", ("REJECTED", "opening")),
            ("Final decision: **REJECTED**", ("REJECTED", "heading")),
            ("Final decision: HOLD\nRisk: a BUY adds risk.", ("HOLD", "heading")),
            ("We SELL the position.", ("SELL", "opening")),
        ):
            with self.subTest(report=report):
                outcome = classify_report(report)
                self.assertEqual((outcome.label, outcome.cause), expected)


if __name__ == "__main__":
    unittest.main()
