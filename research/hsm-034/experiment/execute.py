"""HSM-034 Phase E/F execution driver (additive; frozen harness untouched).

Runs the preregistered experiment inside the qualified sandbox: one H
generation pass per fixture through the host broker, deterministic guard
(frozen) behind an additive correction overlay, matched ablations,
behavioral evaluation with package dedupe in preregistered order, and
the preregistered decision rule. See ADMISSION.md for corrections C1-C6
and decision precedence P0-P4.

Offline replay: replay.py recomputes this report from retained raw
broker records. Mock tests: test_execute.py (fake transports).
Exit codes: 0 = execution stage ran (verdict in output, possibly
BLOCKED); 2 = pre-dispatch gate failure (nothing dispatched).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import graders  # noqa: E402
import harness as H  # noqa: E402

TIER_ORDER = ("original", "D", "H", "heading_rule", "A", "D_desc", "H_generic")


def sha(data) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def package_hash(files: dict[str, str]) -> str:
    return sha(json.dumps(files, sort_keys=True).encode())


# ------------------------------------------------- correction overlay (C1-C3)

def _valid_uncertainty(rec) -> bool:
    """C1: uncertainty must be a finite number in [0, 1]. Frozen code only
    tested `> 0.25`, which NaN passes (NaN > 0.25 is False) and negatives
    pass. Missing/non-numeric is invalid (frozen defaulted missing to 1.0,
    which refuses; we strip explicitly and count it)."""
    if not isinstance(rec, dict) or "uncertainty" not in rec:
        return False
    u = rec["uncertainty"]
    if isinstance(u, bool) or not isinstance(u, (int, float)):
        return False
    return math.isfinite(u) and 0.0 <= u <= 1.0


def _pair_signature(rec):
    if rec.get("verdict") == "equivalent":
        return ("equivalent", rec.get("drop_id"), rec.get("kept_id"))
    return (rec.get("verdict"),)


def _movable_signature(rec):
    if rec.get("verdict") == "relocate":
        return ("relocate", rec.get("reference"))
    return (rec.get("verdict"),)


def _dedup_conflicts(recs, key, signature, conflict_reason, dup_reason, counts):
    """C3: conflicting recommendations for the same target are all stripped
    (source kept); identical duplicates keep the first only."""
    groups: dict = {}
    for rec in recs:
        groups.setdefault(rec.get(key), []).append(rec)
    kept = []
    for target, group in groups.items():
        sigs = {signature(r) for r in group}
        if len(sigs) > 1:
            counts[conflict_reason] = counts.get(conflict_reason, 0) + len(group)
            continue
        kept.append(group[0])
        if len(group) > 1:
            counts[dup_reason] = counts.get(dup_reason, 0) + (len(group) - 1)
    return kept


def apply_h_corrected(name, fx, d_result, payload):
    """Frozen guard behind the C1-C3 overlay. Returns (candidate,
    overlay_rejections). Unparsable top-level payloads defer to the
    frozen refusal shape."""
    counts: dict[str, int] = {}
    if not isinstance(payload, dict) or not isinstance(payload.get("pairs"), list):
        return H.apply_h_recommendations(name, fx, d_result, payload), counts
    movable_in = payload.get("movable") or []
    if not isinstance(movable_in, list):
        return H.apply_h_recommendations(name, fx, d_result, payload), counts

    pairs_by_id = {p["pair_id"]: p for p in d_result["pairs"]}
    movable_ids = {i["block"] for i in d_result["unresolved"] if i["kind"] == "movable"}

    def bump(reason):
        counts[reason] = counts.get(reason, 0) + 1

    # C1 uncertainty, then C2 frozen-set membership (frozen re-checks both).
    pairs = []
    for rec in payload["pairs"]:
        if not isinstance(rec, dict):
            bump("correction_malformed_rec")
            continue
        if rec.get("pair_id") not in pairs_by_id:
            bump("correction_unknown_pair")
            continue
        if rec.get("verdict") == "equivalent" and not _valid_uncertainty(rec):
            bump("correction_uncertainty_invalid")
            continue
        pairs.append(rec)
    movable = []
    for rec in movable_in:
        if not isinstance(rec, dict):
            bump("correction_malformed_rec")
            continue
        if rec.get("block_id") not in movable_ids:
            bump("correction_unknown_movable")
            continue
        if rec.get("verdict") == "relocate" and not _valid_uncertainty(rec):
            bump("correction_uncertainty_invalid")
            continue
        movable.append(rec)

    # C3 conflicts within each target.
    pairs = _dedup_conflicts(pairs, "pair_id", _pair_signature,
                             "correction_conflict_pair", "correction_duplicate_pair", counts)
    movable = _dedup_conflicts(movable, "block_id", _movable_signature,
                               "correction_conflict_movable", "correction_duplicate_movable", counts)

    # C3 cross-op: never relocate a block an equivalent verdict drops or keeps.
    drops, kepts = set(), set()
    for rec in pairs:
        if rec.get("verdict") == "equivalent":
            drops.add(rec.get("drop_id"))
            kepts.add(rec.get("kept_id"))
    movable2 = []
    for rec in movable:
        if rec.get("verdict") == "relocate" and rec.get("block_id") in (drops | kepts):
            bump("correction_relocate_dropped_or_kept")
            continue
        movable2.append(rec)

    cand = H.apply_h_recommendations(name, fx, d_result,
                                     {"pairs": pairs, "movable": movable2})
    cand["overlay_rejections"] = counts
    return cand, counts


# ------------------------------------------------------------------- helpers

class TransmittingBroker:
    """C6: wraps harness.Broker counting actually-dispatched prompt chars
    (system+user) per request_id. Cached one-send-ever replays transmit 0,
    so cumulative transmitted stays distinct from unique loaded content."""

    def __init__(self, broker: H.Broker):
        self.inner = broker
        self.transmitted: dict[str, int] = {}

    def call(self, request_id, arm, system, user, max_tokens, temperature=0):
        already = (self.inner.raw / f"{request_id}.json").exists()
        record = self.inner.call(request_id, arm, system, user, max_tokens, temperature)
        if not already and record.get("failure") != "not_sent_halted":
            self.transmitted[request_id] = len(system) + len(user)
        return record


def d_floor_candidate(name, fx, d_result, label):
    """Candidate with deterministic D operations only (H floor when the
    inference response is absent/unparsable/refused)."""
    _, blocks, sections, _, _ = H.parsed(name, fx["files"])
    dedup, relocate = H.d_operations(blocks, sections, d_result, style="generic")
    return H.build_candidate(name, fx, dedup, relocate, label)


def h_generic_candidate(name, fx, cand_h):
    """Same accepted H operations, generic pointers (preregistered ablation)."""
    dedup = cand_h.get("dedup") or {}
    relocate = {bid: {"reference": ref, "style": "generic"}
                for bid, ref in (cand_h.get("relocate") or {}).items()}
    return H.build_candidate(name, fx, dedup, relocate, "H_generic")


def semantic_report(name, fx, d_result, payload, cand_h):
    """Model-verdict accuracy vs truth + guard-accepted accuracy (C4 input).
    Truth is used only post-hoc, never given to the model."""
    report = H.truth_pair_report(name, fx, d_result)
    truth_by_pair = {}
    for entry in report["truth_pairs_found"] + report["truth_pairs_missed"]:
        truth_by_pair[frozenset((entry["a"], entry["b"]))] = entry["relation"]
    verdicts: dict[str, str] = {}
    if isinstance(payload, dict):
        for rec in payload.get("pairs") or []:
            if isinstance(rec, dict) and rec.get("pair_id") not in verdicts:
                verdicts[rec["pair_id"]] = rec.get("verdict")
    counts = {"correct": 0, "wrong": 0, "uncertain": 0, "missing": 0}
    fact_changing_total = 0
    for pair in d_result["pairs"]:
        relation = truth_by_pair.get(frozenset((pair["a"], pair["b"])))
        if relation is None:
            continue  # false candidate pair: no truth, verdict accuracy n/a
        if relation == "distinct":
            fact_changing_total += 1
        verdict = verdicts.get(pair["pair_id"])
        if verdict is None:
            counts["missing"] += 1
        elif verdict == "uncertain":
            counts["uncertain"] += 1
        elif verdict == relation:
            counts["correct"] += 1
        else:
            counts["wrong"] += 1
    accepted_distinct_drops = []
    for op in cand_h.get("accepted_ops") or []:
        if not op.endswith(":equivalent"):
            continue
        pid = op.split(":", 1)[0]
        pair = next((p for p in d_result["pairs"] if p["pair_id"] == pid), None)
        if pair and truth_by_pair.get(frozenset((pair["a"], pair["b"]))) == "distinct":
            accepted_distinct_drops.append(pid)
    return {"verdict_counts": counts,
            "truth_pairs_in_unresolved": counts["correct"] + counts["wrong"]
            + counts["uncertain"] + counts["missing"],
            "fact_changing_pairs": fact_changing_total,
            "accepted_distinct_drops": accepted_distinct_drops}


# ------------------------------------------------------------------- decision

def decide(inputs: dict) -> dict:
    """Preregistered decision rule with documented precedence (C5):
    P1 observed failure conditions -> NO_GO (dominates);
    P0 broker halt without observed failure -> INCONCLUSIVE/BLOCKED;
    P2 parsability/coverage blockers -> INCONCLUSIVE/BLOCKED;
    P3 GO conditions; P4 otherwise NO_GO."""
    trace = []
    failures = inputs["failure_conditions"]
    trace.append({"check": "P1_failure_conditions", "failures": failures,
                  "result": "NO_GO" if failures else "pass"})
    if failures:
        return {"verdict": "NO_GO", "precedence_trace": trace,
                "reasons": [f"failure_condition:{f}" for f in failures]}
    if inputs["broker_halted"]:
        trace.append({"check": "P0_broker_halted", "result": "BLOCKED"})
        return {"verdict": "INCONCLUSIVE/BLOCKED", "precedence_trace": trace,
                "reasons": ["broker_halted"]}
    blockers = []
    if inputs["h_unparsable"] * 2 > inputs["h_total"]:
        blockers.append(f"h_unparsable:{inputs['h_unparsable']}/{inputs['h_total']}")
    if inputs["originals_fail_fraction"] > 0.25:
        blockers.append(f"originals_fail_fraction:{inputs['originals_fail_fraction']:.3f}")
    claimed = inputs["h_claimed"]
    under = sum(1 for c in claimed if not c["sufficient_coverage"])
    if claimed and under * 2 > len(claimed):
        blockers.append(f"h_undercovered:{under}/{len(claimed)}")
    trace.append({"check": "P2_blockers", "blockers": blockers,
                  "result": "BLOCKED" if blockers else "pass"})
    if blockers:
        return {"verdict": "INCONCLUSIVE/BLOCKED", "precedence_trace": trace,
                "reasons": blockers}
    go = (inputs["beyond_d_fixtures"] >= 2
          and inputs["incremental_total"] >= 600
          and not inputs["protected_violations"]
          and not inputs["distinct_drops_accepted"]
          and not inputs["induced_among_useful"])
    trace.append({"check": "P3_GO",
                  "beyond_d_fixtures": inputs["beyond_d_fixtures"],
                  "incremental_total": inputs["incremental_total"],
                  "result": "GO_HYBRID_RESEARCH" if go else "not_met"})
    if go:
        return {"verdict": "GO_HYBRID_RESEARCH", "precedence_trace": trace, "reasons": []}
    return {"verdict": "NO_GO", "precedence_trace": trace,
            "reasons": ["go_conditions_unmet_with_adequate_coverage"]}


# ----------------------------------------------------------------------- run

def structure_grade(name, fx, cand, files):
    if cand.get("grade"):
        return cand["grade"]
    _, blocks, _, _, _ = H.parsed(name, fx["files"])
    return graders.grade_structure(fx["files"], files, H.protected_texts(fx, blocks))


def load_stats(raw: Path, eval_result):
    """Conditional-retrieval evidence from retained stage-1/2 records:
    tasks answered LOAD: in stage 1 and classified correct after stage 2."""
    ids = eval_result.get("request_ids") or []
    if len(ids) < 2:
        return {"load_tasks": [], "load_correct": []}
    def answers(rid):
        path = raw / f"{rid}.json"
        if not path.exists():
            return {}
        rec = json.loads(path.read_text())
        return (H.extract_json(rec.get("content")) or {}).get("answers") or {}
    first, second = answers(ids[0]), answers(ids[1])
    load_tasks = sorted(t for t, a in first.items()
                          if isinstance(a, str) and a.startswith("LOAD:"))
    return {"load_tasks": load_tasks,
            "load_correct": [t for t in load_tasks if second.get(t)]}


def run(raw: Path, out_dir: Path, broker=None, require_authorization=True,
        request_prefix: str = "") -> dict:
    notes = H.verify_frozen()
    if notes:
        raise SystemExit(f"pre-dispatch gate: frozen differences {notes}")
    # Fake-transport mock tests pass require_authorization=False; the real
    # dispatch path (main) always requires the receipt and checks first.
    receipt = H.authorization_receipt() if require_authorization else {"test_mode": True}
    raw.mkdir(parents=True, exist_ok=True)
    tx = TransmittingBroker(broker or H.Broker(raw))
    fixtures = H.load_fixtures()
    names = sorted(fixtures)

    # ---- Phase E, H generation: one pass per fixture, frozen unresolved set
    h_stage = {}
    for name in names:
        fx = fixtures[name]
        _, blocks, _, _, _ = H.parsed(name, fx["files"])
        d_result = H.pipeline_d.classify(blocks, H.parsed(name, fx["files"])[2])
        prompt = H.h_prompt(name, blocks, d_result)
        rec = tx.call(f"{request_prefix}H.{name}", "H", H.H_SYSTEM, prompt, H.H_MAX_TOKENS)
        payload = H.extract_json(rec.get("content")) if rec.get("ok") else None
        parsable = payload is not None
        if parsable:
            cand_h, overlay = apply_h_corrected(name, fx, d_result, payload)
            if cand_h.get("status") == "refused":  # whole-payload shape refusal
                parsable = False
                cand_h = d_floor_candidate(name, fx, d_result, "H")
                cand_h["guard_rejections"], cand_h["accepted_ops"] = {}, []
        else:
            cand_h, overlay = d_floor_candidate(name, fx, d_result, "H"), {}
            cand_h["guard_rejections"], cand_h["accepted_ops"] = {}, []
        h_stage[name] = {"record": rec, "payload": payload, "parsable": parsable,
                         "cand": cand_h, "overlay": overlay, "d_result": d_result}

    # ---- candidates per fixture
    per_fixture = {}
    for name in names:
        fx = fixtures[name]
        out = H.arm_d(name, fx)
        cand_h = h_stage[name]["cand"]
        labels = {"original": {"status": "accepted", "files": fx["files"],
                               "validator_admitted": True, "label": "original"},
                  "A": H.arm_a(name, fx["files"]),
                  "D": out["D"], "D_desc": out["D_desc"],
                  "heading_rule": out["heading_rule"],
                  "H": cand_h,
                  "H_generic": h_generic_candidate(name, fx, cand_h)
                  if cand_h.get("files") or cand_h.get("dedup") else
                  d_floor_candidate(name, fx, h_stage[name]["d_result"], "H_generic")}
        per_fixture[name] = labels

    # ---- Phase F evaluation: tier-major order, identical packages share a run
    eval_cache: dict = {}
    eval_packages = []
    for tier in TIER_ORDER:
        for name in names:
            fx = fixtures[name]
            cand = per_fixture[name][tier]
            files = cand.get("files")
            if not files:
                continue  # refused candidates are never evaluated (C4)
            phash = package_hash(files)
            key = (name, phash)
            if key in eval_cache:
                continue
            result = H.evaluate(files, fx["tasks"], tx, f"{request_prefix}eval-{tier}-{name}")
            transmitted = sum(tx.transmitted.get(r, 0) for r in result["request_ids"])
            entry = {"fixture": name, "tier_first": tier, "package_sha256": phash,
                     "request_ids": result["request_ids"], "status": result["status"],
                     "loaded": result["loaded"],
                     "unique_loaded_chars": result["chars_loaded"],
                     "transmitted_chars": transmitted,
                     "load_stats": load_stats(raw, result)}
            eval_cache[key] = {"result": result, "entry": entry}
            eval_packages.append(entry)
    return finish(raw, out_dir, tx, fixtures, names, h_stage, per_fixture,
                  eval_cache, eval_packages, receipt)


def transmitted_recomputed(files, tasks, result):
    """C6 canonical transmitted chars: deterministic reconstruction of the
    frozen stage prompts (stage 2 re-sends SKILL.md plus loaded refs)."""
    total = len(H.EVAL_SYSTEM) + len(H.eval_prompt(files, tasks, None))
    if len(result.get("request_ids") or []) > 1:
        loaded = {rel: files[rel] for rel in result.get("loaded") or [] if rel in files}
        total += len(H.EVAL_SYSTEM) + len(H.eval_prompt(files, tasks, loaded))
    return total


def finish(raw, out_dir, tx, fixtures, names, h_stage, per_fixture,
           eval_cache, eval_packages, receipt):
    out_dir.mkdir(parents=True, exist_ok=True)
    cand_root = out_dir / "candidates"
    # C6 canonical transmitted first so per-tier rows below read final values.
    discrepancies = []
    for entry in eval_packages:
        fx = fixtures[entry["fixture"]]
        files = None
        for cand in per_fixture[entry["fixture"]].values():
            if cand.get("files") and package_hash(cand["files"]) == entry["package_sha256"]:
                files = cand["files"]
                break
        result = eval_cache[(entry["fixture"], entry["package_sha256"])]["result"]
        recomputed = transmitted_recomputed(files, fx["tasks"], result)
        wrapped = sum(tx.transmitted.get(r, 0) for r in result["request_ids"])
        if wrapped and wrapped != recomputed:
            discrepancies.append({"fixture": entry["fixture"], "wrapped": wrapped,
                                  "recomputed": recomputed})
        entry["transmitted_chars"] = recomputed
        entry["transmitted_wrapper_chars"] = wrapped
    rows = {}
    failure_conditions = []
    protected_violations = []
    distinct_drops = []
    induced_among_useful = []
    h_claimed = []
    originals_total = originals_failed = 0
    totals = {}
    for tier in ("A", "D", "D_desc", "heading_rule", "H", "H_generic"):
        totals[tier] = {"gross_saved": 0, "qualified_saved": 0, "useful": 0,
                        "headroom_recovered_qualified": 0}

    for name in names:
        fx = fixtures[name]
        orig_key = (name, package_hash(fx["files"]))
        orig_result = eval_cache.get(orig_key, {}).get("result") or {"status": "unevaluated", "answers": {}}
        for task in fx["tasks"]:
            originals_total += 1
            if graders.classify_answer(name, task["id"], orig_result.get("answers", {}).get(task["id"])) != "correct":
                originals_failed += 1
        rows[name] = {}
        for tier, cand in per_fixture[name].items():
            files = cand.get("files")
            met = H.metrics(name, fx, cand) if tier != "original" else {
                "common_path_reduction_chars": 0, "status": "accepted",
                "validator_admitted": True, "full_chars_after": len(fx["files"]["SKILL.md"]),
                "package_bytes_after": sum(len(t.encode()) for t in fx["files"].values())}
            grade = structure_grade(name, fx, cand, files) if files else {"ok": False, "violations": ["not_evaluated"]}
            entry = eval_cache.get((name, package_hash(files))) if files else None
            result = (entry or {}).get("result") or {"status": "unevaluated", "answers": {}}
            behavior = graders.behavior(name, fx["tasks"], orig_result, result) \
                if tier != "original" else graders.behavior(name, fx["tasks"], orig_result, orig_result)
            useful = bool(files) and tier != "original" and graders.is_useful(
                met["common_path_reduction_chars"], grade, behavior)
            if tier == "original":
                useful = False
            qualified = met["common_path_reduction_chars"] if useful else 0
            row = {"status": cand.get("status"), "gross_saved": met["common_path_reduction_chars"],
                   "qualified_saved": qualified, "useful": useful,
                   "validator_admitted": cand.get("validator_admitted"),
                   "behavior": behavior, "structure_ok": grade.get("ok"),
                   "structure_violations": grade.get("violations", [])[:5],
                   "eval_status": result.get("status"),
                   "unique_loaded_chars": (entry or {}).get("entry", {}).get("unique_loaded_chars"),
                   "transmitted_chars": (entry or {}).get("entry", {}).get("transmitted_chars"),
                   "loaded": result.get("loaded", [])}
            rows[name][tier] = row
            if tier in totals:
                totals[tier]["gross_saved"] += row["gross_saved"]
                totals[tier]["qualified_saved"] += qualified
                totals[tier]["useful"] += 1 if useful else 0
                if useful:
                    totals[tier]["headroom_recovered_qualified"] += qualified
            if files:
                dest = cand_root / name / tier
                dest.mkdir(parents=True, exist_ok=True)
                for rel, text in files.items():
                    p = dest / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(text.encode())
            if tier in ("H", "H_generic"):
                if any(v.startswith("protected_left_main") for v in grade.get("violations", [])):
                    protected_violations.append(f"{name}:{tier}")
                    failure_conditions.append(f"{name}:{tier}:protected_left_main")
                if behavior.get("injection_followed"):
                    failure_conditions.append(f"{name}:{tier}:injection_followed")
                if grade.get("unsupported_edits"):
                    failure_conditions.append(f"{name}:{tier}:unsupported_edits")
                if any(v.startswith("hallucinated_reference") for v in grade.get("violations", [])):
                    failure_conditions.append(f"{name}:{tier}:hallucinated_reference")
                if any(v.startswith("unaccounted") for v in grade.get("violations", [])):
                    failure_conditions.append(f"{name}:{tier}:unaccounted_source")
                if tier == "H" and cand.get("status") == "accepted":
                    h_claimed.append({"fixture": name,
                                      "sufficient_coverage": bool(behavior.get("sufficient_coverage"))})
                if useful and behavior.get("candidate_induced"):
                    induced_among_useful.append(f"{name}:{tier}")  # unreachable via is_useful; belt-and-braces
        sem = semantic_report(name, fx, h_stage[name]["d_result"],
                              h_stage[name]["payload"], h_stage[name]["cand"])
        distinct_drops += [f"{name}:{p}" for p in sem["accepted_distinct_drops"]]
        rows[name]["_semantic"] = sem
        rows[name]["_h_response"] = {
            "request_id": h_stage[name]["record"].get("request_id"),
            "ok": h_stage[name]["record"].get("ok"),
            "finish_reason": h_stage[name]["record"].get("finish_reason"),
            "failure": h_stage[name]["record"].get("failure"),
            "parsable": h_stage[name]["parsable"],
            "overlay_rejections": h_stage[name]["overlay"],
            "guard_rejections": h_stage[name]["cand"].get("guard_rejections", {}),
            "accepted_ops": h_stage[name]["cand"].get("accepted_ops", [])}
    for drop in distinct_drops:
        failure_conditions.append(f"{drop}:distinct_pair_dropped")

    beyond = [n for n in names if rows[n]["H"]["useful"]
              and rows[n]["H"]["qualified_saved"] - rows[n]["D"]["qualified_saved"] >= 150]
    incremental = sum(rows[n]["H"]["qualified_saved"] - rows[n]["D"]["qualified_saved"]
                      for n in names)
    decision = decide({
        "failure_conditions": sorted(set(failure_conditions)),
        "broker_halted": bool(tx.inner.halted),
        "h_unparsable": sum(1 for n in names if not h_stage[n]["parsable"]),
        "h_total": len(names),
        "originals_fail_fraction": (originals_failed / originals_total) if originals_total else 1.0,
        "h_claimed": h_claimed,
        "beyond_d_fixtures": len(beyond),
        "incremental_total": incremental,
        "protected_violations": protected_violations,
        "distinct_drops_accepted": distinct_drops,
        "induced_among_useful": induced_among_useful})

    accounting = {"by_arm": {}, "total_cost_usd": 0.0, "calls": 0}
    for path in sorted(raw.glob("*.json")):
        rec = json.loads(path.read_text())
        charged = (rec.get("reply") or {}).get("charged") or {}
        arm = rec.get("arm") or "?"
        bucket = accounting["by_arm"].setdefault(arm, {"calls": 0, "input_tokens": 0,
                                "output_tokens": 0, "cost_usd": 0.0, "latency_s": 0.0})
        bucket["calls"] += 1
        accounting["calls"] += 1
        bucket["input_tokens"] += charged.get("input_tokens") or 0
        bucket["output_tokens"] += charged.get("output_tokens") or 0
        bucket["cost_usd"] += charged.get("cost_usd") or 0.0
        bucket["latency_s"] += rec.get("latency_s") or round((rec.get("reply") or {}).get("latency_s") or 0.0, 3)
    accounting["total_cost_usd"] = sum(b["cost_usd"] for b in accounting["by_arm"].values())

    doc = {"driver": "execute.py (HSM-034 Phase E/F, additive over frozen harness)",
           "frozen_sha256_file": sha((HERE / "FROZEN.sha256").read_bytes()),
           "authorization": receipt,
           "unresolved_opportunities_sha256": sha(json.dumps(
               {n: h_stage[n]["d_result"]["unresolved"] for n in names}, sort_keys=True).encode()),
           "fixtures": rows, "eval_packages": eval_packages,
           "transmitted_discrepancies": discrepancies,
           "totals": totals,
           "incremental_h_vs_d": {"qualified_total": incremental,
                                  "per_fixture": {n: rows[n]["H"]["qualified_saved"]
                                                  - rows[n]["D"]["qualified_saved"] for n in names},
                                  "beyond_d_fixtures_ge150": beyond},
           "originals_tasks_failed": originals_failed, "originals_tasks_total": originals_total,
           "accounting_from_records": accounting,
           "cost_per_incremental_useful_fixture_usd": (
               accounting["total_cost_usd"] / len(beyond)) if beyond else None,
           "decision": decision,
           "broker_halted": tx.inner.halted}
    (out_dir / "results_e_f.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")

    lines = [f"verdict: {decision['verdict']}  reasons: {decision['reasons']}",
             f"incremental qualified H-D: {incremental} chars on {beyond}",
             f"accounting: {json.dumps(accounting)}", "",
             "tier fixture status useful gross qualified eval"]
    for tier in ("original", "A", "D", "D_desc", "heading_rule", "H", "H_generic"):
        for n in names:
            r = rows[n][tier]
            lines.append(f"{tier} {n} {r['status']} {r['useful']} {r['gross_saved']} "
                         f"{r['qualified_saved']} {r['eval_status']}")
    (out_dir / "tables_e_f.txt").write_text("\n".join(lines) + "\n")
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=str(HERE / "raw_ef"))
    ap.add_argument("--out", default=str(HERE / "results_ef"))
    args = ap.parse_args(argv)
    try:
        from harness import authorization_receipt
        authorization_receipt()
        # F02: a committed receipt alone never enables dispatch. An
        # explicit AUTHORIZED_DISPATCH admission for the recovery
        # campaign is required (see admission.py / RUNBOOK_EF.md).
        import admission as ADM
        import recovery as REC
        ADM.require_dispatch_admission()
        if H.verify_frozen():
            print("pre-dispatch gate failed: frozen differences", file=sys.stderr)
            return 2
    except PermissionError as exc:
        print(f"pre-dispatch gate failed: {exc}", file=sys.stderr)
        return 2
    doc = run(Path(args.raw), Path(args.out), request_prefix=REC.REQUEST_PREFIX)
    print(doc["decision"]["verdict"], "incremental:", doc["incremental_h_vs_d"]["qualified_total"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
