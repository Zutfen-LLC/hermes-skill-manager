"""F02/F03 admission states and dispatch gate (additive).

A committed authorization receipt alone never enables dispatch. The
operational states are strictly ordered:

    OFFLINE_VERIFICATION -> ISOLATION_QUALIFICATION ->
    QUALIFIED_NOT_ARMED -> AUTHORIZED_DISPATCH

Upstream inference is unavailable in the first three states. The
transition to AUTHORIZED_DISPATCH requires a
``DISPATCH_ADMISSION.json`` record (owner authorization for the
recovery campaign, exact head, frozen hash, unchanged ceilings,
cumulative spend accounting including the D1 incident charge).
``execute.py main()`` and the isolation broker launcher both require
it; neither exists in valid form until the owner authorizes the
recovery campaign. The frozen harness/broker terms (exact
model/provider, persistent halt, worst-case reservation,
one-send-ever) are unchanged.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

OFFLINE_VERIFICATION = "OFFLINE_VERIFICATION"
ISOLATION_QUALIFICATION = "ISOLATION_QUALIFICATION"
QUALIFIED_NOT_ARMED = "QUALIFIED_NOT_ARMED"
AUTHORIZED_DISPATCH = "AUTHORIZED_DISPATCH"
STATES = (OFFLINE_VERIFICATION, ISOLATION_QUALIFICATION,
          QUALIFIED_NOT_ARMED, AUTHORIZED_DISPATCH)

ADMISSION_FILE = HERE / "DISPATCH_ADMISSION.json"
RECOVERY_FILE = HERE / "RECOVERY_CAMPAIGN.json"

MODEL = "deepseek/deepseek-v4.1-flash-1214"
PROVIDER = "deepinfra/fp8 (DeepInfra)"
REQUEST_NAMESPACE = "REC01."
CEILINGS = {
    "H": {"calls": 6, "input_tokens": 120000, "output_tokens": 12000,
          "max_tokens_per_call": 2000},
    "eval": {"calls": 40, "input_tokens": 800000, "output_tokens": 60000,
             "max_tokens_per_call": 1500},
    "max_spend_usd": 0.25,
    "total_calls_max": 46,
}
ORIGINAL_AUTHORIZATION_USD = 0.25
# D1 accidental dispatch (synthetic fixture, see INCIDENT_E0_D1.md).
D1_INCIDENT = {
    "request_id": "H.t01",
    "generation_id": "gen-1798177058-tGv7xAV5hgwiMPqDRXI0",
    "input_tokens": 7,
    "output_tokens": 23,
    "spend_usd": 0.000007448,
    "payload_classification": "synthetic unit-test fixture",
    "private_content_exposure": "none reported",
}


def sha(data) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def frozen_sha256() -> str:
    return sha((HERE / "FROZEN.sha256").read_bytes())


def cumulative_accounting(d1_spend_usd: float = D1_INCIDENT["spend_usd"]) -> dict:
    """Original $0.25 authorization, incident charge, remaining cap."""
    remaining = round(ORIGINAL_AUTHORIZATION_USD - d1_spend_usd, 9)
    return {
        "original_authorization_usd": ORIGINAL_AUTHORIZATION_USD,
        "d1_settled_incident_usd": d1_spend_usd,
        "remaining_cumulative_usd": remaining,
        "cumulative_spend_cap_usd": ORIGINAL_AUTHORIZATION_USD,
    }


def load_recovery_campaign() -> dict:
    return json.loads(RECOVERY_FILE.read_text())


def validate_admission(record: dict, expected_head: str | None = None) -> list[str]:
    """Return problems; empty means the record may arm dispatch."""
    problems = []
    campaign = load_recovery_campaign()
    if record.get("status") != AUTHORIZED_DISPATCH:
        problems.append(f"status is {record.get('status')!r}, not {AUTHORIZED_DISPATCH}")
    if record.get("campaign_id") != campaign["campaign_id"]:
        problems.append("campaign_id does not match the recovery campaign")
    if record.get("preregistration_sha256") != frozen_sha256():
        problems.append("preregistration_sha256 does not match frozen experiment")
    if record.get("model") != MODEL or record.get("provider") != PROVIDER:
        problems.append("model/provider mismatch")
    if record.get("ceilings") != CEILINGS:
        problems.append("ceilings differ from the preregistered ceilings")
    acct = cumulative_accounting()
    if record.get("cumulative_accounting") != acct:
        problems.append(f"cumulative_accounting differs: {record.get('cumulative_accounting')} != {acct}")
    if record.get("request_namespace") != REQUEST_NAMESPACE:
        problems.append("request_namespace does not match the REC01 recovery namespace")
    if not record.get("owner_authorization_ref"):
        problems.append("owner_authorization_ref missing")
    if expected_head is not None and record.get("corrected_head_sha") != expected_head:
        problems.append("corrected_head_sha does not match expected head")
    if not record.get("corrected_head_sha"):
        problems.append("corrected_head_sha missing")
    return problems


def require_dispatch_admission(expected_head: str | None = None) -> dict:
    """Fail closed unless a valid AUTHORIZED_DISPATCH record exists."""
    if not ADMISSION_FILE.exists():
        raise PermissionError(
            "no dispatch admission: broker is QUALIFIED_NOT_ARMED at best; "
            "a committed authorization receipt alone does not authorize dispatch")
    record = json.loads(ADMISSION_FILE.read_text())
    problems = validate_admission(record, expected_head)
    if problems:
        raise PermissionError("dispatch admission invalid: " + "; ".join(problems))
    return record


def current_state() -> str:
    """Best-effort state for reporting (never grants authority)."""
    if ADMISSION_FILE.exists():
        try:
            record = json.loads(ADMISSION_FILE.read_text())
            if not validate_admission(record):
                return AUTHORIZED_DISPATCH
        except Exception:
            pass
    return QUALIFIED_NOT_ARMED if (HERE / "RECOVERY_CAMPAIGN.json").exists() else OFFLINE_VERIFICATION
