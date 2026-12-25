#!/usr/bin/env python3
"""F02/F05/F06 broker launcher: qualification (non-forwarding) vs armed.

Additive wrapper around the frozen ``broker.py`` (unchanged: exact
model/provider identity, persistent halt, worst-case reservation,
one-send-ever, ceilings). The launcher is the only handler served on
the socket and never delegates to the frozen handler's dispatch:

- ``--mode qualification`` (ISOLATION_QUALIFICATION /
  QUALIFIED_NOT_ARMED): every inference-bearing POST is refused
  before credential access, ledger mutation, or upstream contact:
  ``/experiment/chat`` (not armed), the inherited controller route
  ``/anthropic/v1/messages`` (REC01 requires no live controller
  inference), and every unrecognized POST route. Only
  ``GET /experiment/status`` is served.
- ``--mode armed`` (AUTHORIZED_DISPATCH): only the approved
  experimental route ``/experiment/chat`` forwards, and only with a
  complete, independently validated ``DISPATCH_ADMISSION.json`` for
  recovery campaign ``hsm-034-e0-rec01`` (exact corrected head,
  frozen preregistration identity, REC01 namespace, exact
  model/provider, complete typed ceilings incl. per-call caps,
  explicit owner authorization reference, exact reconciled D1
  accounting: $0.000007448 charged of the original $0.25, remaining
  $0.249992552). Missing, malformed, contradictory, or mismatched
  fields fail closed; incident accounting never defaults to zero.
  Per request the launcher enforces the REC01 namespace and per-call
  caps, and holds a dispatch lock across the cumulative ceiling
  check (opening D1 balance + this ledger + worst-case reservation)
  and the frozen reservation, so validation and reservation cannot
  race across concurrent requests.

The frozen broker file is integrity-checked at armed startup.
Exit nonzero before serving if admission is invalid.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import broker as B  # noqa: E402

QUALIFICATION = "ISOLATION_QUALIFICATION"
ARMED = "AUTHORIZED_DISPATCH"

CAMPAIGN_ID = "hsm-034-e0-rec01"
REQUEST_PREFIX = "REC01."
FROZEN_SHA256 = "774dcec11b67daac274b9ab8c06ca430846f43a83489cc0653e48420be1e159c"
BROKER_PY_SHA256 = "7e7d0faad35f691d137854de6c4a56634e3496b0347853a26e0598501699fdf1"
MODEL = B.MODEL
PROVIDER = "deepinfra/fp8 (DeepInfra)"
CEILINGS = {
    "H": {"calls": 6, "input_tokens": 120000, "output_tokens": 12000,
          "max_tokens_per_call": 2000},
    "eval": {"calls": 40, "input_tokens": 800000, "output_tokens": 60000,
             "max_tokens_per_call": 1500},
    "max_spend_usd": 0.25,
    "total_calls_max": 46,
}
PER_CALL_CAPS = {"H": 2000, "eval": 1500}
ORIGINAL_AUTHORIZATION_USD = 0.25
D1_INCIDENT_USD = 0.000007448
REMAINING_CUMULATIVE_USD = 0.249992552
ACCOUNTING = {
    "original_authorization_usd": ORIGINAL_AUTHORIZATION_USD,
    "d1_settled_incident_usd": D1_INCIDENT_USD,
    "remaining_cumulative_usd": REMAINING_CUMULATIVE_USD,
    "cumulative_spend_cap_usd": ORIGINAL_AUTHORIZATION_USD,
}
STATUS_ROUTE = "/experiment/status"
EXPERIMENT_ROUTE = "/experiment/chat"
CONTROLLER_ROUTE = "/anthropic/v1/messages"
_HEAD_RE = re.compile(r"[0-9a-f]{40}")


def _is_int(value):
    return type(value) is int


def _is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


class Gate:
    def __init__(self, mode, opening_balance_usd=0.0, upstream=None):
        if mode not in ("qualification", "armed"):
            raise ValueError(f"unknown mode: {mode}")
        opening = float(opening_balance_usd)
        if not math.isfinite(opening) or opening < 0:
            raise ValueError(f"bad opening balance: {opening_balance_usd!r}")
        self.mode = mode
        self.state = QUALIFICATION if mode == "qualification" else ARMED
        self.armed = mode == "armed"
        self.opening_balance_usd = opening
        self.upstream = upstream or B.upstream_openrouter
        self.dispatch_lock = threading.Lock()


def validate_admission_record(record, expected_head, frozen_sha256, campaign_id):
    """Complete independent contract for REC01 dispatch admission.

    Mirrors no other module: every preregistered term is re-derived
    from the frozen constants above and anything missing, malformed,
    contradictory, or mismatched is a problem (fail closed).
    """
    problems = []
    if not isinstance(record, dict):
        return ["admission record is not an object"]
    if record.get("status") != ARMED:
        problems.append(f"status is {record.get('status')!r}, not {ARMED}")
    if campaign_id != CAMPAIGN_ID:
        problems.append("campaign_id parameter does not match the recovery campaign")
    if record.get("campaign_id") != CAMPAIGN_ID:
        problems.append("campaign_id does not match the recovery campaign")
    if frozen_sha256 != FROZEN_SHA256:
        problems.append("preregistration_sha256 parameter does not match the frozen experiment")
    if record.get("preregistration_sha256") != FROZEN_SHA256:
        problems.append("preregistration_sha256 does not match the frozen experiment")
    head = record.get("corrected_head_sha")
    if not isinstance(expected_head, str) or not _HEAD_RE.fullmatch(expected_head):
        problems.append("corrected_head_sha expected head missing or malformed")
    if not isinstance(head, str) or not _HEAD_RE.fullmatch(head):
        problems.append("corrected_head_sha missing or malformed")
    elif expected_head != head:
        problems.append("corrected_head_sha does not match expected head")
    if record.get("model") != MODEL:
        problems.append("model mismatch")
    if record.get("provider") != PROVIDER:
        problems.append("provider mismatch")
    if record.get("request_namespace") != REQUEST_PREFIX:
        problems.append("request_namespace does not match the REC01 namespace")
    owner = record.get("owner_authorization_ref")
    if not isinstance(owner, str) or not owner.strip():
        problems.append("owner_authorization_ref missing or malformed")
    ceilings = record.get("ceilings")
    if not isinstance(ceilings, dict) or set(ceilings) != set(CEILINGS):
        problems.append("ceilings keys differ from the preregistered ceilings")
    else:
        for arm in ("H", "eval"):
            got = ceilings[arm]
            want = CEILINGS[arm]
            if (not isinstance(got, dict) or set(got) != set(want)
                    or any(not _is_int(got[k]) or got[k] != want[k] for k in want)):
                problems.append(f"ceilings[{arm}] mismatch")
        if not _is_number(ceilings["max_spend_usd"]) or ceilings["max_spend_usd"] != B.MAX_SPEND:
            problems.append("ceilings[max_spend_usd] mismatch")
        if not _is_int(ceilings["total_calls_max"]) or ceilings["total_calls_max"] != 46:
            problems.append("ceilings[total_calls_max] mismatch")
    acct = record.get("cumulative_accounting")
    if not isinstance(acct, dict) or set(acct) != set(ACCOUNTING):
        problems.append("cumulative_accounting keys differ from the reconciled accounting")
    elif any(not _is_number(acct[k]) or acct[k] != v for k, v in ACCOUNTING.items()):
        problems.append(f"cumulative_accounting mismatch: {acct} != {ACCOUNTING}")
    elif round(acct["original_authorization_usd"] - acct["d1_settled_incident_usd"], 9) \
            != acct["remaining_cumulative_usd"]:
        problems.append("cumulative_accounting contradictory: remaining != original - d1")
    return problems


def _namespace_ok(req):
    rid, arm = req.get("request_id"), req.get("arm")
    if not isinstance(rid, str):
        return False
    if arm == "H":
        return rid.startswith(REQUEST_PREFIX + "H.")
    if arm == "eval":
        return rid.startswith(REQUEST_PREFIX + "eval-")
    return False


def build_handler(state_dir, ledger, gate: Gate):
    rawdir = os.path.join(state_dir, "responses")
    os.makedirs(rawdir, exist_ok=True)
    base = B.make_handler(state_dir, ledger)

    class Gated(base):
        def _route(self):
            return self.path.split("?", 1)[0]

        def _refuse(self, message):
            return self.reply(403, {"error": {"type": "refused", "message": message}})

        def do_GET(self):
            if self._route() == STATUS_ROUTE:
                with B.LOCK:
                    arms, cost = ledger.totals()
                cumulative = gate.opening_balance_usd + cost
                return self.reply(200, {
                    "model": B.MODEL, "provider": B.PROVIDER_TAG, "used": arms,
                    "limits": {a: dict(zip(("calls", "input_tokens", "output_tokens"), v))
                               for a, v in B.ARMS.items()},
                    "spend_usd": cost, "max_spend_usd": B.MAX_SPEND,
                    "halted": ledger.halted,
                    "state": gate.state, "armed": gate.armed,
                    "upstream": "forwarding" if gate.armed else "denied",
                    "opening_balance_usd": gate.opening_balance_usd,
                    "cumulative_spend_usd": cumulative,
                    "remaining_cumulative_usd": B.MAX_SPEND - cumulative})
            return self.reply(404, {"error": "not found"})

        def do_POST(self):
            route = self._route()
            if route == CONTROLLER_ROUTE:
                return self._refuse(
                    f"controller inference denied ({gate.state}): "
                    "REC01 permits no live controller inference")
            if route != EXPERIMENT_ROUTE:
                return self.reply(404, {"error": "not found"})
            if not gate.armed:
                return self._refuse(
                    f"broker not armed ({gate.state}): dispatch admission required")
            with gate.dispatch_lock:
                try:
                    raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                    req = json.loads(raw)
                    if not isinstance(req, dict):
                        raise B.Refused("request must be an object")
                    if not _namespace_ok(req):
                        raise B.Refused("request_id outside the REC01 namespace for arm")
                    arm, mt = req.get("arm"), req.get("max_tokens")
                    if not _is_int(mt) or mt <= 0 or mt > PER_CALL_CAPS[arm]:
                        raise B.Refused("max_tokens exceeds the per-call ceiling")
                    _payload, bound, mt = B.validate(ledger, req)
                    _arms, cost = ledger.totals()
                    if gate.opening_balance_usd + cost + B.worst_cost(bound, mt) > B.MAX_SPEND:
                        raise B.Refused("cumulative spend ceiling (incl. D1 incident charge)")
                    return self.reply(200, B.experiment(ledger, req, rawdir, gate.upstream))
                except B.Refused as e:
                    return self._refuse(str(e))
                except (ValueError, KeyError) as e:
                    return self.reply(400, {"error": {"type": "bad_request",
                                                      "message": type(e).__name__}})

        def _method_refused(self):
            return self.reply(405, {"error": {"type": "refused",
                                              "message": "method not allowed"}})

        do_PUT = _method_refused
        do_DELETE = _method_refused
        do_PATCH = _method_refused
        do_HEAD = _method_refused
        do_OPTIONS = _method_refused

    return Gated


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--socket", required=True)
    ap.add_argument("--state", required=True)
    ap.add_argument("--mode", choices=["qualification", "armed"], required=True)
    ap.add_argument("--admission", default=None)
    ap.add_argument("--campaign-id", default=None)
    ap.add_argument("--expected-head", default=None)
    ap.add_argument("--frozen-sha256", default=None)
    ap.add_argument("--opening-balance-usd", type=float, default=0.0)
    args = ap.parse_args(argv)
    gate = Gate(args.mode, args.opening_balance_usd)
    if args.mode == "armed":
        if (not args.admission or not args.campaign_id or not args.frozen_sha256
                or not args.expected_head):
            print("armed mode requires --admission, --campaign-id, --frozen-sha256, "
                  "--expected-head", file=sys.stderr)
            return 2
        try:
            with open(args.admission) as f:
                record = json.load(f)
        except (OSError, ValueError) as e:
            print(f"dispatch admission unreadable: {type(e).__name__}", file=sys.stderr)
            return 2
        problems = validate_admission_record(
            record, args.expected_head, args.frozen_sha256, args.campaign_id)
        if problems:
            print("dispatch admission invalid: " + "; ".join(problems), file=sys.stderr)
            return 2
        with open(B.__file__, "rb") as f:
            broker_hash = hashlib.sha256(f.read()).hexdigest()
        if broker_hash != BROKER_PY_SHA256:
            print("frozen broker identity mismatch: broker.py differs from the "
                  "preregistered file", file=sys.stderr)
            return 2
        gate.opening_balance_usd = float(
            record["cumulative_accounting"]["d1_settled_incident_usd"])
    os.makedirs(args.state, exist_ok=True)
    if os.path.exists(args.socket):
        os.unlink(args.socket)
    os.umask(0o077)
    ledger = B.Ledger(os.path.join(args.state, "ledger.jsonl"))
    srv = B.Server(args.socket, build_handler(args.state, ledger, gate))
    print(f"broker ready mode={args.mode} state={gate.state} armed={gate.armed}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
