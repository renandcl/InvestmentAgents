"""Calibrate a finished A2 or A3 batch on its validation weeks (spec 009 DL-018 to DL-021).

uv run python -m utils.calibrate --output-root data/runs/a2-off --dataset-id study-2 \
  --max-drawdown 0.32
"""

from __future__ import annotations

import argparse
import json
import math
import statistics as st
from collections import defaultdict
from pathlib import Path
from typing import Any

from agents.hooks.reflection import DEFAULT_BAND
from utils.analyze_runs import ROOT, load_runs

VALIDATION = slice(5, 19)
TEST = slice(19, 38)
TEMPERATURES = [10 ** (i / 200) for i in range(-200, 601)]  # 0.1 to 1000
TAUS = [i / 20 for i in range(20)]
BINS = 10

type Case = dict[str, Any]
type Shares = dict[str, float]


def direction_labels(
    scoring: list[dict[str, Any]], epsilon: float, bps: float
) -> dict[tuple[str, str], str]:
    """The DL-006 label of each ticker-week, on net excess return."""
    weeks: dict[str, Shares] = defaultdict(dict)
    for row in scoring:
        weeks[row["date"]][row["ticker"]] = row["exit_close"] / row["execution_close"]
    labels = {}
    for date, week in weeks.items():
        for ticker, gross in week.items():
            net = gross - st.mean(week.values()) - bps / 1e4
            labels[ticker, date] = (
                "BUY" if net > epsilon else "SELL" if net < -epsilon else "HOLD"
            )
    return labels


def scaled(shares: Shares, temperature: float) -> Shares:
    powers = {k: max(v, 1e-6) ** (1 / temperature) for k, v in shares.items()}
    return {k: v / sum(powers.values()) for k, v in powers.items()}


def log_loss(cases: list[Case], temperature: float) -> float:
    return st.mean(
        -math.log(scaled(c["shares"], temperature)[c["label"]]) for c in cases
    )


def fit(cases: list[Case]) -> tuple[float, float]:
    """The temperature and tau_low of the validation cases."""
    temperature = min(TEMPERATURES, key=lambda t: log_loss(cases, t))
    authorized = [c for c in cases if c["authorized"]]

    def accuracy(tau: float) -> float:
        kept = [c for c in authorized if confidence(c, temperature) >= tau]
        if 2 * len(kept) < len(authorized):
            return -1.0
        return st.mean(c["action"] == c["label"] for c in kept)

    return temperature, max(TAUS, key=accuracy)


def confidence(case: Case, temperature: float) -> float:
    return max(scaled(case["shares"], temperature).values())


def quality(
    cases: list[Case], temperature: float, tau: float
) -> dict[str, float | None]:
    bins = defaultdict(list)
    for c in cases:
        top = confidence(c, temperature)
        bins[min(int(top * BINS), BINS - 1)].append(top - (c["action"] == c["label"]))
    kept = [c for c in cases if c["authorized"] and confidence(c, temperature) >= tau]
    return {
        "brier": st.mean(
            sum(
                (share - (action == c["label"])) ** 2
                for action, share in scaled(c["shares"], temperature).items()
            )
            for c in cases
        ),
        "log_loss": log_loss(cases, temperature),
        "ece": sum(abs(sum(gaps)) for gaps in bins.values()) / len(cases),
        "coverage": len(kept) / len(cases),
        "accuracy": st.mean(c["action"] == c["label"] for c in kept) if kept else None,
    }


def calibrate(
    runs: list[dict[str, Any]], labels: dict[tuple[str, str], str]
) -> dict[str, Any]:
    [provider] = {r["typed"]["provider"] for r in runs if r["typed"]}
    dates = sorted({r["date"] for r in runs})
    weeks = defaultdict(list)
    for r in runs:
        if r["status"] == "SUCCEEDED" and r["typed"]:
            weeks[r["date"]].append(
                {
                    "shares": r["typed"]["probabilities"],
                    "action": r["typed"]["action"],
                    "authorized": r["decision"] in ("BUY", "HOLD", "SELL"),
                    "label": labels[r["ticker"], r["date"]],
                }
            )
    validation = [c for date in dates[VALIDATION] for c in weeks[date]]
    test = [c for date in dates[TEST] for c in weeks[date]]
    temperature, tau = fit(validation)
    return {
        "provider": provider,
        "temperature": temperature,
        "tau_low": tau,
        "cases": {"validation": len(validation), "test": len(test)},
        "before": quality(test, 1.0, 0.0),
        "after": quality(test, temperature, tau),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--max-drawdown", type=float, default=1.0)
    parser.add_argument("--epsilon", type=float, default=DEFAULT_BAND)
    parser.add_argument("--cost-bps", type=float, default=10.0)
    args = parser.parse_args()
    scoring = ROOT / "data/scoring" / args.dataset_id / "scoring.json"
    labels = direction_labels(
        json.loads(scoring.read_text()), args.epsilon, args.cost_bps
    )
    runs = load_runs(ROOT / args.output_root, max_drawdown=args.max_drawdown)
    print(json.dumps(calibrate(runs, labels), indent=1))


if __name__ == "__main__":
    main()
