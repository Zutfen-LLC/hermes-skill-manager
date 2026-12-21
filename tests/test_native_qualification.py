"""Pinned native qualification pilot: a reduced run of the HSM-009 repeated-learning harness.

Requires HSM_IMPORTS (pinned Hermes v1.0.2 checkout) and HSM_PYTHON (its dependency environment), like the other
native tests. Uses disposable profiles and scripted loopback inference only.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIN = "750c82d8c6ea29fe0d431cd71d4baef86692eb64"


@unittest.skipUnless(os.getenv("HSM_IMPORTS") and os.getenv("HSM_PYTHON"), "requires pinned Hermes")
class NativeQualificationPilot(unittest.TestCase):
    def test_reduced_pilot_preserves_native_learning_in_every_arm(self):
        imports, python = os.environ["HSM_IMPORTS"], os.environ["HSM_PYTHON"]
        self.assertEqual(subprocess.check_output(["git", "-C", imports, "rev-parse", "HEAD"], text=True).strip(), PIN)
        with tempfile.TemporaryDirectory(prefix="hsm009-native-") as tmp:
            out = Path(tmp) / "pilot.json"
            run = subprocess.run([python, "-B", str(ROOT / "qualification/hsm009/pilot.py"), "--hermes-python", python,
                                  "--hermes-checkout", imports, "--workdir", str(Path(tmp) / "work"), "--out", str(out),
                                  "--rounds", "2"], cwd=str(ROOT), capture_output=True, text=True, timeout=900,
                                 env={"PATH": "/usr/bin:/bin", "HOME": tmp, "LC_ALL": "C.UTF-8"})
            self.assertEqual(run.returncode, 0, (run.stdout + run.stderr)[-3000:])
            report = json.loads(out.read_text(encoding="utf-8"))

        arms = report["arms"]
        self.assertEqual(sorted(arms), ["A", "B", "C_absent", "C_enabled", "C_faulting"])
        preserved = report["native_preservation"]
        for key in ("package_digests_equal_to_arm_A", "usage_metadata_equal_to_arm_A",
                    "per_round_native_outcomes_equal_to_arm_A"):
            self.assertTrue(all(preserved[key].values()), (key, preserved[key]))
        for arm, learned in preserved["background_review_learning"].items():
            self.assertTrue(learned["persisted"], arm)
            self.assertEqual(learned["requests"], 9, arm)
        # Native learning refused the locked skill identically in every arm and still persisted the rest.
        a = arms["A"]["per_skill"]
        self.assertEqual(a["pilot-locked"]["rounds_accepted"], 0)
        self.assertEqual(a["pilot-small-learner"]["rounds_accepted"], 2)
        # Scripted loopback inference only: two requests per round, no spend, no manager-originated requests.
        for arm, summary in arms.items():
            self.assertEqual(summary["inference"]["requests"], 4, arm)
            self.assertEqual(summary["inference"]["actual_spend_usd"], 0.0)
        # Reconciliation: healthy in B and C_enabled; the faulting arm's manager fails closed while native learning continues.
        self.assertEqual(arms["B"]["reconcile"]["rc"], [0])
        self.assertEqual(arms["C_enabled"]["reconcile"]["rc"], [0])
        self.assertEqual(arms["C_faulting"]["reconcile"]["rc"], [1])
        self.assertGreater(arms["C_faulting"]["adapter"]["consumer_errors"], 0)
        self.assertEqual(arms["C_faulting"]["doctor_exit"], 1)
        # Proposal stage: nothing applied or staged, native packages unchanged, ineligible packages rejected.
        proposed = [r for r in report["proposal_stage"] if r["status"] == "proposed"]
        self.assertGreaterEqual(len(proposed), 1)
        for row in proposed:
            self.assertEqual(row["validate_status"], "validated")
            self.assertEqual(row["apply_status"], "unsupported")
            self.assertIs(row["apply_persisted"], False)
            self.assertIs(row["apply_staged"], False)
            self.assertTrue(row["deterministic_repeat"])
        for row in report["proposal_stage"]:
            self.assertTrue(row["native_unchanged_after_all_operations"])
        by_skill = {r["skill"]: r for r in report["proposal_stage"]}
        self.assertEqual(by_skill["pilot-locked"]["reason"], "locked")
        self.assertEqual(by_skill["pilot-pinned"]["reason"], "pinned")
        # Scripted fixture preservation (lexical, not editorial) through native skill_view, original vs proposed.
        for name, row in report["fixture_comparison"].items():
            self.assertTrue(row["common_preserved"], name)
            self.assertTrue(row["conditional_preserved"], name)
            self.assertTrue(row["references_accessible"], name)


if __name__ == "__main__":
    unittest.main()
