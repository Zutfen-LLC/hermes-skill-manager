"""F02/F03 admission and recovery accounting checks (offline, no dispatch)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import admission as A  # noqa: E402
import recovery as R  # noqa: E402


def valid_record(**over):
    campaign = A.load_recovery_campaign()
    rec = {
        "status": A.AUTHORIZED_DISPATCH,
        "campaign_id": campaign["campaign_id"],
        "preregistration_sha256": A.frozen_sha256(),
        "model": A.MODEL,
        "provider": A.PROVIDER,
        "ceilings": A.CEILINGS,
        "cumulative_accounting": A.cumulative_accounting(),
        "owner_authorization_ref": "test-owner-authorization",
        "request_namespace": "REC01.",
        "corrected_head_sha": "c" * 40,
    }
    rec.update(over)
    return rec


class TestAdmissionGate(unittest.TestCase):
    def test_no_admission_file_means_no_dispatch(self):
        self.assertFalse(A.ADMISSION_FILE.exists())
        with self.assertRaisesRegex(PermissionError, "no dispatch admission"):
            A.require_dispatch_admission()

    def test_proposed_record_cannot_arm(self):
        problems = A.validate_admission(valid_record(status="PROPOSED_NOT_ACTIVATED"))
        self.assertTrue(any("status" in p for p in problems), problems)

    def test_valid_record_in_temp_file_arms(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "DISPATCH_ADMISSION.json"
            target.write_text(json.dumps(valid_record()))
            with mock.patch.object(A, "ADMISSION_FILE", target):
                record = A.require_dispatch_admission(expected_head="c" * 40)
                self.assertEqual(record["campaign_id"], R.CAMPAIGN_ID)
                with self.assertRaises(PermissionError):
                    A.require_dispatch_admission(expected_head="d" * 40)

    def test_namespace_required_exact(self):
        rec = valid_record()
        del rec["request_namespace"]
        problems = A.validate_admission(rec)
        self.assertTrue(any("namespace" in p for p in problems), problems)
        problems = A.validate_admission(valid_record(request_namespace="H."))
        self.assertTrue(any("namespace" in p for p in problems), problems)

    def test_receipt_alone_does_not_arm(self):
        # A valid AUTHORIZATION.json plus frozen state still leaves
        # current_state at QUALIFIED_NOT_ARMED without admission.
        self.assertEqual(A.current_state(), A.QUALIFIED_NOT_ARMED)


class TestRecoveryAccounting(unittest.TestCase):
    def test_cumulative_remaining(self):
        acct = A.cumulative_accounting()
        self.assertEqual(acct["d1_settled_incident_usd"], 0.000007448)
        self.assertEqual(acct["remaining_cumulative_usd"], 0.249992552)
        self.assertEqual(acct["original_authorization_usd"], 0.25)

    def test_namespace_separation(self):
        self.assertEqual(R.generation_request_id("t01-cistern-desalting"),
                         "REC01.H.t01-cistern-desalting")
        self.assertNotEqual(R.generation_request_id("t01-cistern-desalting"), "H.t01")
        self.assertEqual(R.eval_request_id("H", "t01-cistern-desalting"),
                         "REC01.eval-H-t01-cistern-desalting")

    def test_ledger_totals_and_cumulative(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = Path(tmp) / "d1.jsonl"
            d1.write_text("\n".join([
                json.dumps({"type": "reserve", "request_id": "H.t01", "arm": "H",
                            "input_tokens": 20, "output_tokens": 2000,
                            "cost_usd": 0.0005}),
                json.dumps({"type": "settle", "request_id": "H.t01",
                            "input_tokens": 7, "output_tokens": 23,
                            "cost_usd": 0.000007448}),
            ]) + "\n")
            rec = Path(tmp) / "rec.jsonl"
            totals = R.cumulative_totals(d1, rec)
            self.assertEqual(totals["d1_campaign"]["calls"], 1)
            self.assertEqual(totals["d1_campaign"]["total_cost_usd"], 0.000007448)
            self.assertEqual(totals["recovery_campaign"]["calls"], 0)
            self.assertEqual(totals["cumulative_cost_usd"], 0.000007448)
            self.assertEqual(totals["remaining_usd"], 0.249992552)


class TestRecoveryRecord(unittest.TestCase):
    def test_record_is_proposed_not_activated(self):
        campaign = A.load_recovery_campaign()
        self.assertEqual(campaign["status"], "PROPOSED_NOT_ACTIVATED")
        self.assertEqual(campaign["campaign_id"], R.CAMPAIGN_ID)
        self.assertEqual(campaign["accounting"]["remaining_cumulative_usd"], 0.249992552)
        self.assertEqual(campaign["ceilings"], A.CEILINGS)
        self.assertFalse(campaign["activation"]["dispatch_authorized"])


if __name__ == "__main__":
    unittest.main()
