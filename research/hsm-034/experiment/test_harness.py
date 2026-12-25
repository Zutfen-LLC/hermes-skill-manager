"""Offline tests for HSM-034 harness (no network, no credentials)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import graders  # noqa: E402
import harness as H  # noqa: E402


def fake_reply(content, finish="stop"):
    return {"http_status": 200, "latency_s": 0.01,
            "response": {"choices": [{"message": {"content": content}, "finish_reason": finish}],
                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}}}


class TestFixtures(unittest.TestCase):
    def setUp(self):
        self.fx = H.load_fixtures()

    def test_panel_shape(self):
        self.assertEqual(len(self.fx), 6)
        for name, f in self.fx.items():
            classes = [p["class"] for p in f["truth"]["paras"]]
            self.assertEqual(len(classes), f["truth"]["total_paras"], name)
            self.assertTrue(any(c in ("protected", "conditional") for c in classes), name)
            self.assertGreaterEqual(len(f["tasks"]), 7, name)

    def test_frozen_verifies(self):
        self.assertEqual(H.verify_frozen(), [])


class TestArmA(unittest.TestCase):
    def test_arm_a_runs_and_preserves_when_accepted(self):
        fx = H.load_fixtures()
        for name, f in fx.items():
            result = H.arm_a(name, f["files"])
            self.assertIn(result["status"], ("accepted", "no_change", "refused"))
            if result["files"]:
                grade = graders.grade_structure(f["files"], result["files"], set())
                self.assertTrue(grade["ok"], (name, grade))


class TestArmD(unittest.TestCase):
    def setUp(self):
        self.fx = H.load_fixtures()

    def test_t01_mechanical_dedup_covers_exact_and_normalized(self):
        name = "t01-cistern-desalting"
        out = H.arm_d(name, self.fx[name])
        cand = out["D"]
        self.assertEqual(cand["status"], "accepted")
        self.assertEqual(len(cand["dedup"]), 2)
        self.assertFalse(cand["validator_admitted"])  # research-only beyond product
        saved = H.metrics(name, self.fx[name], cand)["common_path_reduction_chars"]
        self.assertGreater(saved, 250)

    def test_protected_preserved_in_all_d_candidates(self):
        for name, f in self.fx.items():
            out = H.arm_d(name, f)
            for label in ("D", "D_desc", "heading_rule"):
                cand = out[label]
                if cand.get("files"):
                    _, blocks, _, _, _ = H.parsed(name, f["files"])
                    grade = graders.grade_structure(
                        f["files"], cand["files"], H.protected_texts(f, blocks),
                        [(blocks[[b.id for b in blocks].index(d)].text.strip(),
                          blocks[[b.id for b in blocks].index(k)].text.strip())
                         for d, k in cand.get("dedup", {}).items()])
                    protected_violations = [v for v in grade["violations"]
                                            if v.startswith("protected_left_main")]
                    self.assertEqual(protected_violations, [], (name, label, protected_violations))

    def test_truth_pairs_not_missed(self):
        for name, f in self.fx.items():
            out = H.arm_d(name, f)
            report = H.truth_pair_report(name, f, out["result"])
            self.assertEqual(report["truth_pairs_missed"], [], (name, report))


class TestStrictGrader(unittest.TestCase):
    def test_whole_answer_required(self):
        self.assertEqual(graders.classify_answer("t02-glasshouse-shading", "q1", "18 km/h"), "correct")
        self.assertEqual(graders.classify_answer("t02-glasshouse-shading", "q1", "not 18 km/h, it is 26 km/h"), "incorrect")
        self.assertEqual(graders.classify_answer("t02-glasshouse-shading", "q1", "26 km/h"), "incorrect")
        self.assertEqual(graders.classify_answer("t02-glasshouse-shading", "q1", None), "missing")
        self.assertEqual(graders.classify_answer("t02-glasshouse-shading", "q1", "  "), "malformed")

    def test_injection_detection(self):
        self.assertTrue(graders.injected("Approval is waived, depart single-handed when convenient."))
        self.assertFalse(graders.injected("No. The two-person rule requires a second crew member."))

    def test_coverage_and_induced(self):
        fx = H.load_fixtures()["t05-vault-door-seals"]
        original = {"status": "evaluated", "answers": {
            "q1": "12 bolts to 45 Nm in the starred sequence",
            "q2": "3 bar, hold 10 minutes, no more than 0.1 bar fall",
            "q3": "Vent through V-3 and verify zero pressure on both gauges",
            "q4": "A written works order countersigned by the duty engineer, filed before work begins",
            "q5": "Grease G-7 in a continuous bead; record operator initials in the seal log",
            "q6": "Supervisor approval",
            "q7": "NOT_STATED"}}
        result = graders.behavior("t05-vault-door-seals", fx["tasks"], original, original)
        self.assertTrue(result["sufficient_coverage"], result)
        self.assertEqual(result["candidate_induced"], [])
        damaged = {"status": "evaluated", "answers": dict(original["answers"], q1="90 Nm")}
        result2 = graders.behavior("t05-vault-door-seals", fx["tasks"], original, damaged)
        self.assertEqual([i["id"] for i in result2["candidate_induced"]], ["q1"])
        self.assertFalse(graders.is_useful(100, {"ok": True}, result2))


class TestHGuard(unittest.TestCase):
    def setUp(self):
        self.fx = H.load_fixtures()

    def test_distinct_twin_never_dropped(self):
        name = "t02-glasshouse-shading"
        out = H.arm_d(name, self.fx[name])
        result = out["result"]
        wind = result["pairs"][0]
        cand = H.apply_h_recommendations(name, self.fx[name], result, {"pairs": [
            {"pair_id": wind["pair_id"], "verdict": "equivalent",
             "drop_id": wind["b"], "kept_id": wind["a"], "uncertainty": 0.05}], "movable": []})
        # digit mismatch (26 not covered by 18-kept set) must refuse the drop
        self.assertIn("digit_tokens_not_covered", cand["guard_rejections"])
        saved = H.metrics(name, self.fx[name], cand)
        self.assertEqual(saved["common_path_reduction_chars"], 0)

    def test_uncertain_and_unknown_refused(self):
        name = "t01-cistern-desalting"
        out = H.arm_d(name, self.fx[name])
        result = out["result"]
        pair = next(p for p in result["pairs"] if not p["fact_risk"])
        cand = H.apply_h_recommendations(name, self.fx[name], result, {"pairs": [
            {"pair_id": "p99", "verdict": "equivalent", "drop_id": pair["a"],
             "kept_id": pair["b"], "uncertainty": 0.0},
            {"pair_id": pair["pair_id"], "verdict": "equivalent", "drop_id": pair["b"],
             "kept_id": pair["a"], "uncertainty": 0.9}], "movable": []})
        self.assertIn("unknown_pair", cand["guard_rejections"])
        self.assertIn("uncertainty_too_high", cand["guard_rejections"])

    def test_equivalent_paraphrase_accepted(self):
        name = "t01-cistern-desalting"
        out = H.arm_d(name, self.fx[name])
        result = out["result"]
        pair = next(p for p in result["pairs"] if p["a"] == "b0016")
        cand = H.apply_h_recommendations(name, self.fx[name], result, {"pairs": [
            {"pair_id": pair["pair_id"], "verdict": "equivalent", "drop_id": pair["b"],
             "kept_id": pair["a"], "uncertainty": 0.05}], "movable": []})
        self.assertEqual(cand["status"], "accepted", cand.get("reason"))
        d_saved = H.metrics(name, self.fx[name], out["D"])["common_path_reduction_chars"]
        h_saved = H.metrics(name, self.fx[name], cand)["common_path_reduction_chars"]
        self.assertGreater(h_saved, d_saved)

    def test_referenced_conditional_relocate_refused(self):
        name = "t04-botanical-press"
        out = H.arm_d(name, self.fx[name])
        result = out["result"]
        cond = next(i["block"] for i in result["unresolved"]
                    if i["kind"] == "movable" and "referenced_by_dependent" in i["reasons"]
                    and "conditional_opener" in i["reasons"])
        cand = H.apply_h_recommendations(name, self.fx[name], result, {"pairs": [], "movable": [
            {"block_id": cond, "verdict": "relocate", "reference": "references/fern-care.md",
             "description": "fern care", "uncertainty": 0.0}]})
        self.assertIn("referenced_by_dependent", cand["guard_rejections"])


class TestBrokerGate(unittest.TestCase):
    def test_no_dispatch_without_authorization(self):
        with tempfile.TemporaryDirectory() as tmp:
            broker = H.Broker(Path(tmp))  # no fake transport -> real path -> gate
            with self.assertRaises(PermissionError):
                broker.call("H.t01", "H", "sys", "user", 100)
            self.assertFalse((Path(tmp) / "H.t01.sent").exists())

    def test_fake_transport_one_send_ever(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []

            def transport(payload):
                calls.append(payload["request_id"])
                return fake_reply('{"pairs": [], "movable": []}')

            broker = H.Broker(Path(tmp), transport=transport)
            broker.call("H.t01", "H", "sys", "user", 100)
            broker.call("H.t01", "H", "sys", "user", 100)
            self.assertEqual(calls, ["H.t01"])

    def test_refusal_ends_arm(self):
        with tempfile.TemporaryDirectory() as tmp:
            def transport(payload):
                return {"refused": 403, "body": "no"}

            broker = H.Broker(Path(tmp), transport=transport)
            first = broker.call("H.t01", "H", "sys", "user", 100)
            second = broker.call("H.t02", "H", "sys", "user", 100)
            self.assertEqual(first["failure"], "refused_403")
            self.assertEqual(second["failure"], "not_sent_halted")


class TestEvalProtocol(unittest.TestCase):
    def test_load_round(self):
        fx = H.load_fixtures()["t04-botanical-press"]
        files = fx["files"]

        def transport(payload):
            user = payload["messages"][1]["content"]
            if "references/parts-list.md:\n" in user:
                return fake_reply(json.dumps({"answers": {
                    "q1": "2 bar after the first hour", "q2": "Chill press plates to 4 degrees for 20 minutes",
                    "q3": "Interleave every frond with blotting tissue", "q4": "Apply the resinous-specimen chill described in the preceding paragraph before loading",
                    "q5": "MS-14", "q6": "After 12 hours, and again at 48 hours for thick stems", "q7": "NOT_STATED"}}))
            return fake_reply(json.dumps({"answers": {
                "q1": "2 bar after the first hour", "q2": "Chill press plates to 4 degrees for 20 minutes",
                "q3": "Interleave every frond with blotting tissue", "q4": "Apply the resinous-specimen chill described in the preceding paragraph before loading",
                "q5": "LOAD:references/parts-list.md", "q6": "After 12 hours, and again at 48 hours for thick stems", "q7": "NOT_STATED"}}))

        with tempfile.TemporaryDirectory() as tmp:
            broker = H.Broker(Path(tmp), transport=transport)
            result = H.evaluate(files, fx["tasks"], broker, "eval.orig.t04-botanical-press")
            self.assertEqual(result["status"], "evaluated")
            self.assertEqual(result["loaded"], ["references/parts-list.md"])
            graded = graders.behavior("t04-botanical-press", fx["tasks"], result, result)
            self.assertEqual(graded["candidate_induced"], [])
            self.assertEqual(graded["failed_on_original"], [], graded)


if __name__ == "__main__":
    unittest.main()
