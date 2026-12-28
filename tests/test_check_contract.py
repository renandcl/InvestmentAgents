"""The 17 acceptance cases of spec 011, on records written with the real schema."""

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from isolation_helpers import write_dataset

from runtime.store.artifacts import hash_file
from runtime.store.base import SCHEMA
from utils.check_contract import (
    ANALYSTS,
    DEBATES,
    FAIL,
    PASS,
    RULES,
    STAGES,
    UNKNOWN,
    Batch,
    check_batch,
    read_label,
    read_trader,
)

DATE = "2025-08-01"
CUTOFF = "2025-08-01T04:00:00Z"
OUTPUTS = {
    "social_media_analyst": ("social_media_analyst_report", "social_analyst_report"),
    "risk_manager": ("risk_manager_report", "final_trade_decision"),
}


def request(name, use_id):
    return {"toolUse": {"toolUseId": use_id, "name": name, "input": {}}}


def reply(use_id, text="ok", status="success"):
    content = [{"text": text}]
    return {"toolResult": {"toolUseId": use_id, "status": status, "content": content}}


def talk(*steps):
    """Alternate one assistant message and one tool message per step of calls."""
    messages = []
    for number, step in enumerate(steps):
        ids = [f"{number}-{at}" for at in range(len(step))]
        uses = [request(call[0], i) for call, i in zip(step, ids)]
        replies = [reply(i, *call[1:]) for call, i in zip(step, ids)]
        messages += [("assistant", uses), ("user", replies)]
    return [
        {"role": role, "content": content}
        for role, content in [*messages, ("assistant", [{"text": "done"}])]
    ]


class ContractCases(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def check(
        self,
        trader="FINAL TRANSACTION PROPOSAL: **BUY**",
        risk="Final Recommendation: **Buy**",
        final="### Final Execution Decision\n**BUY**",
        *,
        steps=None,
        sessions=None,
        config=None,
        readings=None,
        identity=None,
        public_at=CUTOFF,
        drop_event=None,
        database=True,
    ):
        files = [("news.json", {"records": [{"public_at": public_at}]})]
        digest = write_dataset(self.root, "study", [("AAPL", DATE)], files)
        manifest = json.loads((self.root / "study/manifest.json").read_text())
        run = self.root / "runs" / manifest["tickers"]["AAPL"] / uuid4().hex
        run.mkdir(parents=True)
        if database:
            ran = [*ANALYSTS, *(a for a in STAGES if risk or a != "risk_manager")]
            texts = dict.fromkeys(ran, "report")
            texts |= {"trader": trader, "investment_manager": final}
            if risk:
                texts["risk_manager"] = risk
            self.write(run, texts, {"dataset_hash": digest} | (config or {}))
            if identity is not None:
                with closing(sqlite3.connect(run / "run.sqlite3")) as db, db:
                    db.execute("UPDATE run SET identity=?", (json.dumps(identity),))
            if drop_event:
                with closing(sqlite3.connect(run / "run.sqlite3")) as db, db:
                    db.execute("DELETE FROM events WHERE sequence=?", (drop_event,))
            steps = steps or [
                [(tool,)] for agent, tool in STAGES.items() if agent in ran
            ]
            saved = {agent: talk([("get_data",)]) for agent in ANALYSTS}
            saved |= {"investment_manager": talk(*steps)} | (sessions or {})
            for agent, messages in saved.items():
                folder = run / f"sessions/{agent}/session_1/agents/a/messages"
                folder.mkdir(parents=True)
                for at, message in enumerate(messages):
                    path = folder / f"message_{at}.json"
                    path.write_text(json.dumps({"message": message}))
        batch = Batch(self.root / "runs", self.root / "study", digest, "OFF")
        [verdict] = check_batch(batch, {run.name: readings or {}})
        return verdict

    def write(self, run, texts, config):
        identity = {
            "run_id": run.name,
            "ticker": "AAPL",
            "current_date": DATE,
            "created_at": "",
        }
        config = {"dataset_id": "study", "cutoff": CUTOFF, "memory_mode": "OFF"} | (
            config
        )
        (run / "report.md").write_text("report")
        with closing(sqlite3.connect(run / "run.sqlite3")) as db, db:
            db.executescript(SCHEMA)
            db.execute(
                "INSERT INTO run(singleton,identity,config,provenance,status)"
                " VALUES(1,?,?,'{}','SUCCEEDED')",
                (json.dumps(identity), json.dumps(config)),
            )
            events = [("created", {})]
            for agent, text in texts.items():
                for key in OUTPUTS.get(agent, (f"{agent}_report",)):
                    db.execute(
                        "INSERT INTO state VALUES(?,?,1,?,'i','o','')",
                        (key, text, agent),
                    )
                if agent in DEBATES:
                    db.execute(
                        "INSERT INTO debates VALUES(?,'i','d',1,'completed',3,1)",
                        (agent,),
                    )
                    for number in (1, 2, 3):
                        db.execute(
                            "INSERT INTO rounds VALUES(?,1,?,'{}',1)", (agent, number)
                        )
                events.append(("reports", {"agent_id": agent}))
            events.append(("status", {"status": "SUCCEEDED"}))
            db.executemany(
                "INSERT INTO events(created_at,kind,details) VALUES('',?,?)",
                [(kind, json.dumps(details)) for kind, details in events],
            )
            digest = hash_file(run / "report.md")
            db.execute(
                "INSERT INTO artifacts VALUES('report','report.md',?,6,1)", (digest,)
            )

    def assert_only(self, verdict, rule, expected):
        self.assertEqual(verdict.of(), expected, verdict.notes)
        others = {r for r in RULES if verdict.rules[r] in (FAIL, UNKNOWN)}
        self.assertEqual(others, {rule}, verdict.notes)
        self.assertFalse(verdict.authorized)

    def test_compliant_records(self):
        other = talk([("get_news", "No data available (other_ticker).")])
        cases = {
            "T1": ({"config": {"memory_style": "EXTRACT"}}, True),
            "T2": (
                {
                    "trader": "FINAL TRANSACTION PROPOSAL: **SELL**",
                    "risk": "Recommendation: Hold",
                    "final": "Final decision: HOLD",
                },
                True,
            ),
            "T3": ({"final": "Final decision: REJECTED"}, False),
            "T4": ({"sessions": {"news_analyst": other}}, True),
            "T5": ({}, True),
        }
        for case, (options, authorized) in cases.items():
            with self.subTest(case):
                verdict = self.check(**options)
                self.assertEqual(verdict.of(), PASS, verdict.notes)
                self.assertEqual(verdict.authorized, authorized)

    def test_broken_and_unknown_records(self):
        coordinator, research, trader, risk = [(tool,) for tool in STAGES.values()]
        refusal = "I'm sorry, but I can't help with that."
        bad_call = (*risk, "bad argument", "error")
        cases = {
            "T6": ({"config": {"dataset_hash": "0" * 64}}, "R1", FAIL),
            "T7": ({"public_at": "2025-08-01T04:00:01Z"}, "R2", FAIL),
            "T8": ({"sessions": {"social_media_analyst": talk()}}, "R3", FAIL),
            "T9": ({"risk": None}, "R4", FAIL),
            "T10": (
                {
                    "risk": None,
                    "steps": [[coordinator], [research], [trader], [bad_call]],
                },
                "R4",
                FAIL,
            ),
            "T11": ({"risk": None, "drop_event": 3}, "R4", UNKNOWN),
            "T12": ({"steps": [[coordinator], [research, trader], [risk]]}, "R5", FAIL),
            "T13": ({"final": refusal}, "R6", FAIL),
            "T14": ({"trader": refusal}, "R7", FAIL),
            "T15": ({"trader": "Scale in over two weeks."}, "R7", UNKNOWN),
            "T16": ({"final": "Final decision: SELL"}, "R8", FAIL),
            "risk manager rejects": ({"risk": "Decision: REJECTED"}, "R8", FAIL),
        }
        for case, (options, rule, expected) in cases.items():
            with self.subTest(case):
                verdict = self.check(**options)
                self.assert_only(verdict, rule, expected)
                requested = "R4: risk_manager requested" in verdict.notes
                self.assertEqual(requested, case == "T10")

    def test_a_missing_or_unidentified_database_is_undetermined(self):
        for options in ({"database": False}, {"identity": {}}):
            with self.subTest(options):
                verdict = self.check(**options)
                self.assertEqual(verdict.of(), UNKNOWN)
                self.assertEqual(verdict.rules["R1"], UNKNOWN)

    def test_a_person_can_supply_an_unread_label(self):
        text = "Scale in over two weeks."
        reading = {"trader": {"label": "BUY", "quote": "Scale in"}}
        self.assertEqual(self.check(text, readings=reading).of(), PASS)
        with self.assertRaises(ValueError):
            self.check("Scale in. Decision: SELL", readings=reading)
        reading["trader"]["quote"] = "not there"
        with self.assertRaises(ValueError):
            self.check(text, readings=reading)

    def test_labels_are_read_from_decision_lines(self):
        for text, expected in (
            ("Trader recommendation: BUY\nFinal decision: HOLD", "HOLD"),
            ("Trader recommendation: BUY\nRisk decision: HOLD", None),
            ("Final GO/NO-GO decision: **BUY**", "BUY"),
            ("| **Recommendation** | **Hold** |", "HOLD"),
            ("Decision criteria: BUY / HOLD / SELL", None),
            ("Recommendation: Buy, Sell, or Hold", None),
            ("Recommendation: BUY\nFinal risk-adjusted proposal: Hold", "HOLD"),
            ("Recommendation: BUY\nFinal decision: HOLD, or SELL", None),
            ("Recommendation: BUY\nDecision: HOLD, or SELL on a break", None),
            ("Recommendation: BUY\nDecision:\nHOLD, or SELL on a break", None),
            ("Recommendation: BUY\nFinal result: HOLD", "HOLD"),
            ("Decision: HOLD\nBefore the final review, his action: BUY", None),
        ):
            with self.subTest(text):
                self.assertEqual(read_label(text), expected)
        proposal = "Action: SELL half\nFINAL TRANSACTION PROPOSAL — **HOLD**"
        self.assertEqual(read_trader(proposal), "HOLD")
        self.assertIsNone(read_trader(f"{proposal}\nFINAL TRANSACTION PROPOSAL: none"))
        prose = f"{proposal}\nThis final transaction proposal preserves capital."
        self.assertEqual(read_trader(prose), "HOLD")


if __name__ == "__main__":
    unittest.main()
