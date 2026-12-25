"""F03 recovery campaign helpers (additive; campaign NOT activated).

The D1 campaign (``H.*`` request namespace, its ledger and evidence)
is preserved untouched and retired. The proposed recovery campaign
uses a distinct namespace and a separate ledger, bound to the
unchanged frozen experiment and the corrected implementation, with
cumulative accounting against the original $0.25 authorization.
No replacement dispatch is authorized by these helpers.
"""
from __future__ import annotations

import json
from pathlib import Path

import admission as A

CAMPAIGN_ID = "hsm-034-e0-rec01"
REQUEST_PREFIX = "REC01."
D1_REQUEST_PREFIX = "H."
STATE_DIR_NAME = "broker-state-034-rec01"


def generation_request_id(fixture: str, prefix: str = REQUEST_PREFIX) -> str:
    return f"{prefix}H.{fixture}"


def eval_request_id(tier: str, fixture: str, prefix: str = REQUEST_PREFIX) -> str:
    return f"{prefix}eval-{tier}-{fixture}"


def ledger_totals(path: Path) -> dict:
    """Settled totals from a broker ledger JSONL (reserve/settle/halt).

    Mirrors the frozen broker's accounting: an unsettled reservation
    counts at its full worst case.
    """
    calls: dict[str, dict] = {}
    halted = None
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec["type"] == "reserve":
                calls[rec["request_id"]] = dict(rec, settled=False)
            elif rec["type"] == "settle":
                calls[rec["request_id"]].update(rec, type="reserve", settled=True)
            elif rec["type"] == "halt":
                halted = rec["reason"]
    by_arm: dict[str, dict] = {}
    total = 0.0
    for call in calls.values():
        bucket = by_arm.setdefault(
            call["arm"], {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
        bucket["calls"] += 1
        bucket["input_tokens"] += call["input_tokens"]
        bucket["output_tokens"] += call["output_tokens"]
        bucket["cost_usd"] += call["cost_usd"]
        total += call["cost_usd"]
    return {"by_arm": by_arm, "total_cost_usd": total, "halted": halted, "calls": len(calls)}


def cumulative_totals(d1_ledger: Path, recovery_ledger: Path) -> dict:
    """Separate per-campaign accounting plus cumulative HSM-034 spend."""
    d1 = ledger_totals(d1_ledger)
    rec = ledger_totals(recovery_ledger)
    cumulative = d1["total_cost_usd"] + rec["total_cost_usd"]
    return {
        "d1_campaign": d1,
        "recovery_campaign": rec,
        "cumulative_cost_usd": cumulative,
        "remaining_usd": round(A.ORIGINAL_AUTHORIZATION_USD - cumulative, 9),
        "cap_usd": A.ORIGINAL_AUTHORIZATION_USD,
    }
