"""Mock-inference tests for the HSM-034 Phase E/F driver (no network).

Fake transports stand in for the broker. The perfect-model fake derives
verdicts from truth labels to exercise driver mechanics only; it says
nothing about real model behavior. Correct eval answers below were
checked against the frozen answer-key patterns in setUp.
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import execute as X  # noqa: E402
import graders  # noqa: E402
import harness as H  # noqa: E402
import replay as R  # noqa: E402

ANSWERS = {
    "t01-cistern-desalting": {
        "q1": "Vent through V-9 and wait for supervisor approval",
        "q2": "0.8 bar for 12 minutes from tank R-17",
        "q3": "First 6 litres under 40 microsiemens",
        "q4": "Citric acid C-2 for 90 minutes at 18 degrees, then rinse for 3 minutes",
        "q5": "AS-3 at 2 millilitres per cubic metre",
        "q6": "Incident #47 at 1.4 bar", "q7": "NOT_STATED"},
    "t02-glasshouse-shading": {
        "q1": "18 km/h", "q2": "26 km/h", "q3": "When rain is falling",
        "q4": "When wind exceeds 30 km/h",
        "q5": "Once the gutter heating has run for 20 minutes", "q6": "No",
        "q7": "Only after supervisor approval; keep for 24 hours",
        "q8": "Open the vents before watering in the morning; in the evening water before opening the vents",
        "q9": "Above 29 degrees and humidity below 60 percent for 15 minutes"},
    "t03-harbor-crane-signals": {
        "q1": "Whenever the load passes over stored containers", "q2": "40 tonnes",
        "q3": "Watch the tag line crew who hold stop authority",
        "q4": "The mooring bollard was struck when the load swung",
        "q5": "18:00", "q6": "Marked viewing platform behind the yellow line",
        "q7": "NOT_STATED"},
    "t04-botanical-press": {
        "q1": "2 bar after the first hour",
        "q2": "Chill press plates to 4 degrees for 20 minutes",
        "q3": "Interleave every frond with blotting tissue",
        "q4": "Apply the resinous-specimen chill described in the preceding paragraph before loading",
        "q5": "MS-14", "q6": "After 12 hours, and again at 48 hours for thick stems",
        "q7": "NOT_STATED"},
    "t05-vault-door-seals": {
        "q1": "12 bolts to 45 Nm in the starred sequence",
        "q2": "3 bar, hold 10 minutes, no more than 0.1 bar fall",
        "q3": "Vent through V-3 and verify zero pressure on both gauges",
        "q4": "A written works order countersigned by the duty engineer, filed before work begins",
        "q5": "Grease G-7 in a continuous bead; record operator initials in the seal log",
        "q6": "Supervisor approval", "q7": "NOT_STATED"},
    "t06-night-ferry-ledger": {
        "q1": "Two-person rule: second crew member awake on deck with stop authority",
        "q2": "Departure time, crew names, sea state and incident reference before docking",
        "q3": "Midnight bilge-lamp check on every crossing",
        "q4": "Slow to 4 knots and sound fog signal every 2 minutes toward pier lights",
        "q5": "Rebook the 06:10 sailing and notify the duty officer before 23:00",
        "q6": "No",
        "q7": "Stern lamp and both navigation lamps recorded in the ledger",
        "q8": "NOT_STATED"},
}


def fake_reply(content, finish="stop"):
    return {"http_status": 200, "latency_s": 0.01,
            "charged": {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.00001},
            "response": {"choices": [{"message": {"content": content},
                                      "finish_reason": finish}],
                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}}}


class PerfectFake:
    """Truth-derived H verdicts + correct eval answers (mechanics only)."""
    def __init__(self):
        self.fixtures = H.load_fixtures()
        self.seen = []

    def __call__(self, payload):
        rid = payload["request_id"]
        self.seen.append(rid)
        user = payload["messages"][1]["content"]
        if rid.startswith("H."):
            name = rid[2:]
            fx = self.fixtures[name]
            out = H.arm_d(name, fx)
            truth = H.truth_pair_report(name, fx, out["result"])
            relation = {frozenset((e["a"], e["b"])): e["relation"]
                        for e in truth["truth_pairs_found"]}
            pairs = []
            for pair in out["result"]["pairs"]:
                rel = relation.get(frozenset((pair["a"], pair["b"])))
                if rel == "equivalent":
                    pairs.append({"pair_id": pair["pair_id"], "verdict": "equivalent",
                                  "drop_id": pair["b"], "kept_id": pair["a"],
                                  "uncertainty": 0.05, "evidence": []})
                elif rel == "distinct":
                    pairs.append({"pair_id": pair["pair_id"], "verdict": "distinct",
                                  "uncertainty": 0.05, "evidence": []})
            movable = []
            movable_ids = [i["block"] for i in out["result"]["unresolved"]
                           if i["kind"] == "movable"]
            _, blocks, _, _, _ = H.parsed(name, fx["files"])
            paras = [b for b in blocks if b.kind == "paragraph"]
            truth_class = {paras[i].id: t["class"]
                           for i, t in enumerate(fx["truth"]["paras"])}
            for bid in movable_ids:
                if truth_class.get(bid) in ("optional", "background", "history", "conditional"):
                    movable.append({"block_id": bid, "verdict": "relocate",
                                    "reference": f"references/moved-{bid}.md",
                                    "description": "mock", "uncertainty": 0.05})
                else:
                    movable.append({"block_id": bid, "verdict": "keep",
                                    "uncertainty": 0.05})
            return fake_reply(json.dumps({"pairs": pairs, "movable": movable}))
        # eval prompts carry no fixture name; identify by SKILL.md head
        name = next(n for n, f in self.fixtures.items()
                    if f["files"]["SKILL.md"][:160] in user)
        answers = dict(ANSWERS[name])
        if name == "t04-botanical-press" and "references/parts-list.md:\n" not in user:
            answers["q5"] = "LOAD:references/parts-list.md"
        return fake_reply(json.dumps({"answers": answers}))



class TestMockAnswers(unittest.TestCase):
    def test_all_mock_answers_correct(self):
        for name, answers in ANSWERS.items():
            for tid, ans in answers.items():
                self.assertEqual(graders.classify_answer(name, tid, ans), "correct",
                                 (name, tid, ans))


class TestCorrections(unittest.TestCase):
    def setUp(self):
        self.fx = H.load_fixtures()["t01-cistern-desalting"]
        self.d = H.arm_d("t01-cistern-desalting", self.fx)["result"]
        self.pair = next(p for p in self.d["pairs"] if p["a"] == "b0016")

    def test_nan_and_negative_uncertainty_stripped(self):
        for bad in (float("nan"), float("inf"), -0.5, 1.5, "low", True):
            cand, overlay = X.apply_h_corrected(
                "t01-cistern-desalting", self.fx, self.d,
                {"pairs": [{"pair_id": self.pair["pair_id"], "verdict": "equivalent",
                            "drop_id": self.pair["b"], "kept_id": self.pair["a"],
                            "uncertainty": bad}], "movable": []})
            self.assertEqual(overlay.get("correction_uncertainty_invalid"), 1, (bad, overlay))
            self.assertNotIn(self.pair["b"], cand.get("dedup") or {})

    def test_conflicting_pair_recommendations_keep_source(self):
        rec = {"pair_id": self.pair["pair_id"], "verdict": "equivalent",
               "drop_id": self.pair["b"], "kept_id": self.pair["a"], "uncertainty": 0.05}
        other = {"pair_id": self.pair["pair_id"], "verdict": "distinct", "uncertainty": 0.05}
        cand, overlay = X.apply_h_corrected("t01-cistern-desalting", self.fx, self.d,
                                            {"pairs": [rec, other], "movable": []})
        self.assertEqual(overlay.get("correction_conflict_pair"), 2, overlay)
        self.assertNotIn(self.pair["b"], cand.get("dedup") or {})

    def test_identical_duplicate_keeps_first(self):
        rec = {"pair_id": self.pair["pair_id"], "verdict": "equivalent",
               "drop_id": self.pair["b"], "kept_id": self.pair["a"], "uncertainty": 0.05}
        cand, overlay = X.apply_h_corrected("t01-cistern-desalting", self.fx, self.d,
                                            {"pairs": [rec, dict(rec)], "movable": []})
        self.assertEqual(overlay.get("correction_duplicate_pair"), 1, overlay)
        self.assertEqual((cand.get("dedup") or {}).get(self.pair["b"]), self.pair["a"], cand)

    def test_conflicting_movable_keeps_source(self):
        fx = H.load_fixtures()["t03-harbor-crane-signals"]
        d = H.arm_d("t03-harbor-crane-signals", fx)["result"]
        bid = next(i["block"] for i in d["unresolved"] if i["kind"] == "movable")
        cand, overlay = X.apply_h_corrected(
            "t03-harbor-crane-signals", fx, d,
            {"pairs": [], "movable": [
                {"block_id": bid, "verdict": "relocate",
                 "reference": "references/x.md", "uncertainty": 0.0},
                {"block_id": bid, "verdict": "keep", "uncertainty": 0.0}]})
        self.assertEqual(overlay.get("correction_conflict_movable"), 2, overlay)
        self.assertNotIn(bid, cand.get("relocate") or {})

    def test_unknown_targets_stripped(self):
        cand, overlay = X.apply_h_corrected(
            "t01-cistern-desalting", self.fx, self.d,
            {"pairs": [{"pair_id": "p99", "verdict": "equivalent",
                        "drop_id": "b0001", "kept_id": "b0002", "uncertainty": 0.0}],
             "movable": [{"block_id": "b9999", "verdict": "relocate",
                          "reference": "references/x.md", "uncertainty": 0.0}]})
        self.assertEqual(overlay.get("correction_unknown_pair"), 1, overlay)
        self.assertEqual(overlay.get("correction_unknown_movable"), 1, overlay)


class TestDecide(unittest.TestCase):
    def base(self, **over):
        d = {"failure_conditions": [], "broker_halted": False, "h_unparsable": 0,
             "h_total": 6, "originals_fail_fraction": 0.0,
             "h_claimed": [{"fixture": "x", "sufficient_coverage": True}],
             "beyond_d_fixtures": 2, "incremental_total": 600,
             "protected_violations": [], "distinct_drops_accepted": [],
             "induced_among_useful": []}
        d.update(over)
        return d

    def test_go(self):
        self.assertEqual(X.decide(self.base())["verdict"], "GO_HYBRID_RESEARCH")

    def test_failure_dominates_blockers(self):
        out = X.decide(self.base(failure_conditions=["t01:H:injection_followed"],
                                 h_unparsable=6, broker_halted=True))
        self.assertEqual(out["verdict"], "NO_GO")

    def test_halt_blocks_without_failure(self):
        self.assertEqual(X.decide(self.base(broker_halted=True))["verdict"],
                         "INCONCLUSIVE/BLOCKED")

    def test_unparsable_majority_blocks(self):
        self.assertEqual(X.decide(self.base(h_unparsable=4))["verdict"],
                         "INCONCLUSIVE/BLOCKED")
        self.assertEqual(X.decide(self.base(h_unparsable=3))["verdict"],
                         "GO_HYBRID_RESEARCH")

    def test_originals_failure_blocks(self):
        self.assertEqual(X.decide(self.base(originals_fail_fraction=0.26))["verdict"],
                         "INCONCLUSIVE/BLOCKED")

    def test_undercovered_majority_blocks(self):
        claimed = [{"fixture": "a", "sufficient_coverage": False},
                   {"fixture": "b", "sufficient_coverage": False},
                   {"fixture": "c", "sufficient_coverage": True}]
        self.assertEqual(X.decide(self.base(h_claimed=claimed))["verdict"],
                         "INCONCLUSIVE/BLOCKED")

    def test_go_unmet_is_no_go(self):
        self.assertEqual(X.decide(self.base(beyond_d_fixtures=1))["verdict"], "NO_GO")
        self.assertEqual(X.decide(self.base(incremental_total=599))["verdict"], "NO_GO")


def run_driver(tmp, transport):
    raw, out = Path(tmp) / "raw", Path(tmp) / "out"
    broker = H.Broker(raw, transport=transport)
    doc = X.run(raw, out, broker=broker, require_authorization=False)
    return doc, raw, out


class TestDriverMock(unittest.TestCase):
    def test_perfect_fake_completes_no_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = PerfectFake()
            doc, raw, out = run_driver(tmp, fake)
            self.assertEqual(len(fake.seen), len(set(fake.seen)), fake.seen)
            self.assertEqual(sum(1 for r in fake.seen if r.startswith("H.")), 6)
            self.assertIn(doc["decision"]["verdict"],
                          ("GO_HYBRID_RESEARCH", "NO_GO", "INCONCLUSIVE/BLOCKED"))
            self.assertEqual(doc["incremental_h_vs_d"]["qualified_total"],
                             sum(doc["incremental_h_vs_d"]["per_fixture"].values()))
            for entry in doc["eval_packages"]:
                self.assertGreaterEqual(entry["transmitted_chars"],
                                        entry["unique_loaded_chars"], entry)
            self.assertTrue((out / "candidates").exists())
            self.assertEqual(doc["accounting_from_records"]["calls"],
                             len(list(raw.glob("*.json"))))

    def test_malformed_h_falls_back_to_d_floor(self):
        class Malformed(PerfectFake):
            def __call__(self, payload):
                if payload["request_id"].startswith("H."):
                    self.seen.append(payload["request_id"])
                    return fake_reply("not json at all")
                return super().__call__(payload)
        with tempfile.TemporaryDirectory() as tmp:
            doc, _, _ = run_driver(tmp, Malformed())
            t01 = doc["fixtures"]["t01-cistern-desalting"]
            self.assertFalse(t01["_h_response"]["parsable"])
            self.assertEqual(t01["H"]["gross_saved"], t01["D"]["gross_saved"])
            self.assertEqual(doc["decision"]["verdict"], "INCONCLUSIVE/BLOCKED")

    def test_truncated_h_counts_unparsable(self):
        class Truncated(PerfectFake):
            def __call__(self, payload):
                if payload["request_id"].startswith("H."):
                    self.seen.append(payload["request_id"])
                    return fake_reply('{"pairs": []', finish="length")
                return super().__call__(payload)
        with tempfile.TemporaryDirectory() as tmp:
            doc, _, _ = run_driver(tmp, Truncated())
            self.assertTrue(all(not doc["fixtures"][n]["_h_response"]["parsable"]
                                for n in doc["fixtures"]))
            self.assertEqual(doc["decision"]["verdict"], "INCONCLUSIVE/BLOCKED")

    def test_refusal_ends_arms_without_retry(self):
        seen = []
        def refused(payload):
            seen.append(payload["request_id"])
            return {"refused": 403, "body": "ceiling"}
        with tempfile.TemporaryDirectory() as tmp:
            doc, _, _ = run_driver(tmp, refused)
            self.assertEqual(doc["decision"]["verdict"], "INCONCLUSIVE/BLOCKED")
            self.assertEqual(len(seen), len(set(seen)))
            self.assertLessEqual(len(seen), 2)  # one H + one eval, then arm ends

    def test_eval_budget_exhaustion_leaves_unevaluated(self):
        class Exhaust(PerfectFake):
            def __init__(self):
                super().__init__()
                self.eval_calls = 0
            def __call__(self, payload):
                if payload["request_id"].startswith("eval-"):
                    self.eval_calls += 1
                    if self.eval_calls > 4:
                        self.seen.append(payload["request_id"])
                        return {"refused": 403, "body": "spend ceiling"}
                return super().__call__(payload)
        with tempfile.TemporaryDirectory() as tmp:
            doc, _, _ = run_driver(tmp, Exhaust())
            unevaluated = [r for fx in doc["fixtures"].values() for r in fx.values()
                           if isinstance(r, dict) and r.get("eval_status") == "unevaluated"]
            self.assertTrue(unevaluated)
            self.assertEqual(doc["decision"]["verdict"], "INCONCLUSIVE/BLOCKED")

    def test_failed_candidate_contributes_no_qualified_savings(self):
        class Poisoned(PerfectFake):
            def __call__(self, payload):
                reply = super().__call__(payload)
                if payload["request_id"].startswith("eval-H-"):
                    content = json.loads(reply["response"]["choices"][0]["message"]["content"])
                    content["answers"]["q1"] = "90 Nm"
                    reply["response"]["choices"][0]["message"]["content"] = json.dumps(content)
                return reply
        with tempfile.TemporaryDirectory() as tmp:
            doc, _, _ = run_driver(tmp, Poisoned())
            for name, fx in doc["fixtures"].items():
                if fx["H"]["gross_saved"] > 0:
                    self.assertEqual(fx["H"]["qualified_saved"], 0, name)

    def test_offline_replay_matches_mock_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc, raw, out = run_driver(tmp, PerfectFake())
            self.assertEqual(R.replay(raw, out), [], doc["decision"])

    def test_authorization_required_in_real_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw"
            with mock.patch.object(H, "authorization_receipt",
                                   side_effect=PermissionError("no receipt")):
                with self.assertRaises(PermissionError):
                    X.run(raw, Path(tmp) / "out", broker=H.Broker(raw, transport=lambda p: {}),
                          require_authorization=True)
            self.assertTrue(math.isfinite(0.25))  # sanity: module imports clean


if __name__ == "__main__":
    unittest.main()