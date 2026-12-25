#!/usr/bin/env python3
"""F02 broker launcher: qualification (non-forwarding) vs armed dispatch.

Additive wrapper around the frozen ``broker.py`` (unchanged: exact
model/provider identity, persistent halt, worst-case reservation,
one-send-ever, ceilings). The launcher adds the admission gate the
frozen broker does not have:

- ``--mode qualification`` (states ISOLATION_QUALIFICATION /
  QUALIFIED_NOT_ARMED): ``/experiment/chat`` is refused before any
  ledger write or upstream call. Status reports ``armed=false``.
  A committed authorization receipt alone cannot arm this mode.
- ``--mode armed`` (state AUTHORIZED_DISPATCH): requires a valid
  ``DISPATCH_ADMISSION.json`` for the recovery campaign (exact head,
  frozen hash, unchanged ceilings, cumulative accounting incl. the
  D1 incident charge). Cumulative spend (opening balance + this
  ledger + worst-case reservation) is checked before dispatch.
  Exit nonzero before serving if admission is invalid.

Controller traffic (``/anthropic/v1/messages``) is not experiment
dispatch authority and is unchanged.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import broker as B  # noqa: E402

QUALIFICATION = "ISOLATION_QUALIFICATION"
ARMED = "AUTHORIZED_DISPATCH"


class Gate:
    def __init__(self, mode, opening_balance_usd=0.0, upstream=None):
        if mode not in ("qualification", "armed"):
            raise ValueError(f"unknown mode: {mode}")
        self.mode = mode
        self.state = QUALIFICATION if mode == "qualification" else ARMED
        self.armed = mode == "armed"
        self.opening_balance_usd = float(opening_balance_usd)
        self.upstream = upstream or B.upstream_openrouter


def validate_admission_record(record, expected_head, frozen_sha256, campaign_id):
    """Mirror of experiment/admission.py checks for the launcher."""
    problems = []
    if record.get("status") != ARMED:
        problems.append(f"status is {record.get('status')!r}, not {ARMED}")
    if record.get("campaign_id") != campaign_id:
        problems.append("campaign_id mismatch")
    if record.get("preregistration_sha256") != frozen_sha256:
        problems.append("preregistration_sha256 mismatch")
    if record.get("model") != B.MODEL:
        problems.append("model mismatch")
    ceilings = record.get("ceilings") or {}
    if ceilings.get("max_spend_usd") != B.MAX_SPEND:
        problems.append("max_spend_usd mismatch")
    for arm, limits in B.ARMS.items():
        got = ceilings.get(arm) or {}
        want = {"calls": limits[0], "input_tokens": limits[1], "output_tokens": limits[2]}
        if {k: got.get(k) for k in want} != want:
            problems.append(f"ceilings[{arm}] mismatch")
    if expected_head is not None and record.get("corrected_head_sha") != expected_head:
        problems.append("corrected_head_sha mismatch")
    if not record.get("owner_authorization_ref"):
        problems.append("owner_authorization_ref missing")
    return problems


def build_handler(state_dir, ledger, gate: Gate):
    rawdir = os.path.join(state_dir, "responses")
    os.makedirs(rawdir, exist_ok=True)
    base = B.make_handler(state_dir, ledger)

    class Gated(base):
        def do_GET(self):
            if self.path == "/experiment/status":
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
            return super().do_GET()

        def do_POST(self):
            if self.path != "/experiment/chat":
                return super().do_POST()
            if not gate.armed:
                return self.reply(403, {"error": {"type": "refused", "message":
                    f"broker not armed ({gate.state}): dispatch admission required"}})
            try:
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                req = json.loads(raw)
                _payload, bound, mt = B.validate(ledger, req)
                _arms, cost = ledger.totals()
                if gate.opening_balance_usd + cost + B.worst_cost(bound, mt) > B.MAX_SPEND:
                    raise B.Refused("cumulative spend ceiling (incl. D1 incident charge)")
                return self.reply(200, B.experiment(ledger, req, rawdir, gate.upstream))
            except B.Refused as e:
                return self.reply(403, {"error": {"type": "refused", "message": str(e)}})
            except (ValueError, KeyError) as e:
                return self.reply(400, {"error": {"type": "bad_request",
                                                  "message": type(e).__name__}})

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
        if not args.admission or not args.campaign_id or not args.frozen_sha256:
            print("armed mode requires --admission, --campaign-id, --frozen-sha256",
                  file=sys.stderr)
            return 2
        record = json.load(open(args.admission))
        problems = validate_admission_record(
            record, args.expected_head, args.frozen_sha256, args.campaign_id)
        if problems:
            print("dispatch admission invalid: " + "; ".join(problems), file=sys.stderr)
            return 2
        acct = record.get("cumulative_accounting") or {}
        gate.opening_balance_usd = float(acct.get("d1_settled_incident_usd", 0.0))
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
