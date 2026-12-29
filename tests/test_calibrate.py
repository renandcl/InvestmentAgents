import unittest
from datetime import date, timedelta

from utils.calibrate import calibrate

DATES = [str(date(2026, 2, 27) + timedelta(weeks=i)) for i in range(38)]
SURE = {"BUY": 0.8, "HOLD": 0.1, "SELL": 0.1}
UNSURE = {"BUY": 0.5, "HOLD": 0.3, "SELL": 0.2}


class CalibrateTests(unittest.TestCase):
    def test_the_fit_uses_only_the_validation_weeks(self):
        runs, labels = [], {}
        for i, day in enumerate(DATES):
            for ticker, shares in (("AAPL", SURE), ("MSFT", UNSURE)):
                runs.append(
                    {
                        "ticker": ticker,
                        "date": day,
                        "status": "SUCCEEDED",
                        "decision": "BUY",
                        "typed": {
                            "probabilities": shares,
                            "action": "BUY",
                            "provider": "jev",
                        },
                    }
                )
            labels["AAPL", day] = "BUY" if i % 3 else "SELL"
            labels["MSFT", day] = "BUY" if i % 3 == 0 else "HOLD"
        result = calibrate(runs, labels)
        turned = labels | {("AAPL", day): "HOLD" for day in DATES[19:]}
        changed = calibrate(runs, turned)

        self.assertEqual(result["cases"], {"validation": 28, "test": 38})
        self.assertGreater(result["temperature"], 1)
        self.assertGreater(result["tau_low"], 0)
        self.assertEqual(result["after"]["coverage"], 0.5)
        self.assertLess(result["after"]["log_loss"], result["before"]["log_loss"])
        for fitted in ("temperature", "tau_low"):
            self.assertEqual(changed[fitted], result[fitted])
        self.assertNotEqual(changed["after"], result["after"])


if __name__ == "__main__":
    unittest.main()
