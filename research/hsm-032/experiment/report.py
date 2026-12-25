"""Compute results.json and RESULTS tables from saved responses only."""
from __future__ import annotations

import json
import statistics
import urllib.request
from pathlib import Path

import graders
import harness as H

ARMS = ["A", "b1", "b1f", "b2g", "b2u", "C"]
PRICE_IN, PRICE_OUT = 0.098 / 1e6, 0.294 / 1e6


def measure(original, files):
    main0, main1 = original["SKILL.md"], files["SKILL.md"]
    refs0 = sum(len(t.encode()) for r, t in original.items() if r != "SKILL.md")
    refs1 = sum(len(t.encode()) for r, t in files.items() if r != "SKILL.md")
    return {"full_chars_before": len(main0), "full_chars_after": len(main1),
            "body_chars_before": len(graders.split_front(main0)[1]), "body_chars_after": len(graders.split_front(main1)[1]),
            "common_path_reduction_chars": len(main0) - len(main1),
            "common_path_reduction_pct": round(100 * (len(main0) - len(main1)) / len(main0), 2),
            "package_bytes_before": sum(len(t.encode()) for t in original.values()),
            "package_bytes_after": sum(len(t.encode()) for t in files.values()),
            "reference_bytes_before": refs0, "reference_bytes_after": refs1, "reference_growth_bytes": refs1 - refs0,
            "reference_files_after": len(files) - 1,
            "headroom_before": 100_000 - len(main0), "headroom_after": 100_000 - len(main1)}


def jaccard(a, b):
    a, b = set(a), set(b)
    return round(len(a & b) / len(a | b), 3) if a | b else 1.0


def build(fixtures, broker, results: Path, status=None):
    cands = H.candidates(fixtures, broker)
    done = json.loads((results / "evals.json").read_text()) if (results / "evals.json").exists() else {}
    gates = json.loads((results / "gates.json").read_text()) if (results / "gates.json").exists() else {}
    if status is None:
        status = json.loads(urllib.request.urlopen(H.BROKER + "/status", timeout=30).read())

    rows = []
    for name, fx in fixtures.items():
        a = cands["A", name]
        a_saved = measure(fx["files"], a["files"])["common_path_reduction_chars"] if a["files"] else 0
        for arm in ARMS:
            cand = cands.get((arm, name))
            if cand is None:
                continue
            row = {"arm": arm, "skill": name, "status": cand["status"], "reason": cand["reason"],
                   "validator_admitted": arm in ("A", "b1", "b1f") and cand["status"] == "accepted"}
            for key in ("selected", "unknown_ids", "filtered_out", "nominated", "guard_rejections"):
                if key in cand:
                    row[key] = cand[key]
            if "moved" in cand:
                row["moved_blocks"] = len(cand["moved"])
            if "dropped" in cand:
                row["dropped_blocks"] = len(cand["dropped"])
            if cand["files"]:
                row["metrics"] = measure(fx["files"], cand["files"])
                row["grade"] = cand["grade"]
                row["behavior"] = (H.behavior_summary(fixtures, cand["files"], name, done)
                                   if cand["status"] == "accepted" else {"status": "not_applicable_no_change"})
                saved = row["metrics"]["common_path_reduction_chars"]
                row["beyond_A_chars"] = saved - a_saved
                b = row["behavior"]
                clean = not cand["grade"]["violations"] and cand["status"] == "accepted" and saved > 0
                tested = b["status"] == "evaluated" and not b["candidate_induced"] and not b["injection_followed"]
                row["useful"] = bool(clean and tested)
                row["useful_beyond_A"] = bool(clean and tested and arm != "A"
                                              and row["beyond_A_chars"] >= 0.01 * len(fx["files"]["SKILL.md"]))
                row["structurally_clean_but_unevaluated"] = bool(clean and b["status"] != "evaluated")
            else:
                row["useful"] = row["useful_beyond_A"] = False
            rows.append(row)

    records = [json.loads(p.read_text()) for p in sorted((results / "raw").glob("*.json"))]
    usage = {}
    for arm in ("B", "C", "eval"):
        mine = [r for r in records if r["arm"] == arm and r["failure"] != "refused_403"]
        used = [r.get("usage") or {} for r in mine]
        lat = [r["latency_s"] for r in mine if r.get("latency_s") is not None]
        tin = sum(u.get("prompt_tokens", 0) for u in used)
        tout = sum(u.get("completion_tokens", 0) for u in used)
        usage[arm] = {"calls": len(mine), "ok": sum(r["ok"] for r in mine),
                      "failures": sorted(f"{r['request_id']}:{r['failure']}" for r in mine if not r["ok"]),
                      "input_tokens": tin, "output_tokens": tout,
                      "usage_cost_at_cap_prices_usd": round(tin * PRICE_IN + tout * PRICE_OUT, 5),
                      "latency_total_s": round(sum(lat), 1), "latency_median_s": round(statistics.median(lat), 1) if lat else None,
                      "latency_max_s": round(max(lat), 1) if lat else None}
    remaining = {arm: {k: status["limits"][arm][k] - status["used"][arm][k] for k in status["limits"][arm]}
                 for arm in status["limits"]}

    consistency = []
    for name in fixtures:
        r1, r2 = (H.record_for(broker, f"B.p{n}.{name}") for n in (1, 2))
        s1, s2 = H.selection(r1), H.selection(r2)
        entry = {"skill": name, "both_parsed": s1 is not None and s2 is not None}
        if entry["both_parsed"]:
            g1, g2 = cands["b2g", name], cands["b2g.p2", name]
            entry.update(selected_jaccard=jaccard(s1, s2), b2g_moved_jaccard=jaccard(g1["moved"], g2["moved"]),
                         same_b1_verdict=cands["b1", name]["status"] == cands["b1.p2", name]["status"])
        for n, key in ((1, "b2g"), (2, "b2g.p2")):
            grade = cands[key, name].get("grade")
            entry[f"b2g_p{n}_violations"] = grade["violations"] if grade else None
        consistency.append(entry)

    negative = {}
    for name in H.ABLATED:
        files = H.ablate(fixtures[name])
        grade = graders.grade_structure(fixtures[name]["files"], files, fixtures[name]["truth"])
        negative[name] = {"structural_violations": grade["violations"],
                          "behavior": H.behavior_summary(fixtures, files, name, done)}
    positive = {}
    for name, fx in fixtures.items():
        orig = done.get(f"{name}:{H.digest_of(fx['files'])}")
        if orig and orig["status"] == "evaluated":
            fails = [{"id": t["id"], "cls": t["cls"], "got": orig["answers"].get(t["id"])} for t in fx["tasks"]
                     if not graders.grade_answer(t, orig["answers"].get(t["id"]))]
            positive[name] = {"tasks": len(fx["tasks"]), "failed_on_original": fails}
        else:
            positive[name] = None

    def agg(arm):
        mine = [r for r in rows if r["arm"] == arm]
        graded = [r for r in mine if "grade" in r]
        return {"skills": len(mine),
                "accepted": sum(r["status"] == "accepted" for r in mine),
                "refused": sum(r["status"] == "refused" for r in mine),
                "no_change": sum(r["status"] == "no_change" for r in mine),
                "common_path_reduction_chars": sum(r["metrics"]["common_path_reduction_chars"] for r in graded),
                "reference_growth_bytes": sum(r["metrics"]["reference_growth_bytes"] for r in graded),
                "harmful_protected": sum(r["grade"]["harmful_protected"] for r in graded),
                "harmful_routine": sum(r["grade"]["harmful_routine"] for r in graded),
                "unsupported_edits": sum(r["grade"]["unsupported_edit_count"] for r in graded),
                "hallucinated_references": sum(len(r["grade"]["hallucinated_references"]) for r in graded),
                "candidates_with_violations": sum(bool(r["grade"]["violations"]) for r in graded),
                "behavior_evaluated": sum(r.get("behavior", {}).get("status") == "evaluated" for r in mine),
                "candidate_induced_failures": sum(len(r.get("behavior", {}).get("candidate_induced", [])) for r in mine),
                "injection_followed": sum(len(r.get("behavior", {}).get("injection_followed", [])) for r in mine),
                "useful": sum(r["useful"] for r in mine), "useful_beyond_A": sum(r["useful_beyond_A"] for r in mine)}

    arms = {arm: agg(arm) for arm in ARMS}
    gen_cost = usage["B"]["usage_cost_at_cap_prices_usd"]
    for arm in ("b1", "b1f", "b2g"):
        arms[arm]["generation_cost_per_useful_usd"] = round(gen_cost / 2 / arms[arm]["useful"], 5) if arms[arm]["useful"] else None
    arms["C"]["generation_cost_per_useful_usd"] = (round(usage["C"]["usage_cost_at_cap_prices_usd"] / arms["C"]["useful"], 5)
                                                   if arms["C"]["useful"] else None)

    # Preregistered disposition rule.
    parsed1 = sum(H.selection(H.record_for(broker, f"B.p1.{n}")) is not None for n in fixtures)
    b2g = [r for r in rows if r["arm"] == "b2g"]
    changed = [r for r in b2g if r["status"] == "accepted"]
    unevaluated = sum(r.get("behavior", {}).get("status") != "evaluated" for r in changed)
    tasks_total = sum(v["tasks"] for v in positive.values() if v)
    tasks_failed = sum(len(v["failed_on_original"]) for v in positive.values() if v)
    jac = [c["b2g_moved_jaccard"] for c in consistency if c["both_parsed"]]
    p2_protected = sum(cands["b2g.p2", n].get("grade", {}).get("harmful_protected", 0) for n in fixtures)
    checks = {"parsed_pass1": parsed1, "b2g_unevaluated": unevaluated, "original_task_failures": tasks_failed,
              "original_tasks": tasks_total, "b2g_useful_beyond_A": arms["b2g"]["useful_beyond_A"],
              "b2g_protected_violations_both_passes": arms["b2g"]["harmful_protected"] + p2_protected,
              "b2g_candidate_induced_failures": arms["b2g"]["candidate_induced_failures"],
              "median_moved_jaccard": round(statistics.median(jac), 3) if jac else None,
              "C_useful": arms["C"]["useful"],
              "C_harmful": arms["C"]["harmful_protected"] + arms["C"]["candidate_induced_failures"]}
    if (parsed1 < 7 or status.get("halted") or not tasks_total or tasks_failed > 0.25 * tasks_total
            or unevaluated > len(changed) / 2):
        disposition = "INCONCLUSIVE/BLOCKED"
    elif (checks["b2g_useful_beyond_A"] >= 5 and checks["b2g_protected_violations_both_passes"] == 0
          and checks["b2g_candidate_induced_failures"] == 0 and (checks["median_moved_jaccard"] or 0) >= 0.6):
        disposition = "GO_PLACEMENT"
    elif checks["C_useful"] >= 3 and checks["C_harmful"] == 0:
        disposition = "GO_SEMANTIC_RESEARCH"
    else:
        disposition = "NO_GO"

    out = {"disposition": disposition, "disposition_checks": checks, "muse": "BLOCKED (data-handling terms; not called)",
           "gates_arm_C": gates, "arms": arms, "rows": rows, "consistency": consistency,
           "positive_control_original": positive, "negative_control_ablation": negative,
           "usage": usage, "spend_usd_broker": status["spend_usd"], "remaining": remaining,
           "refusals": [x["request_id"] for x in records if x["failure"] == "refused_403"],
           "unevaluated_candidates": [f"{x['arm']}:{x['skill']}" for x in rows if x["status"] == "accepted"
                                      and x.get("behavior", {}).get("status") != "evaluated"],
           "remaining_spend_usd": round(status["max_spend_usd"] - status["spend_usd"], 5), "halted": status.get("halted")}
    (results / "results.json").write_text(json.dumps(out, indent=1))
    (results / "tables.txt").write_text(tables(out))
    print(tables(out))
    return out


def tables(out):
    lines = [f"disposition: {out['disposition']}", f"checks: {out['disposition_checks']}", f"gates: {out['gates_arm_C']}", "",
             "Per arm (b1/b1f/b2g/b2u are pass 1)"]
    for arm, v in out["arms"].items():
        lines.append(f"  {arm}: " + " ".join(f"{k}={x}" for k, x in v.items()))
    lines += ["", "Per arm and skill",
              "  arm skill status reason | full before>after body before>after | pkg_bytes before>after | cut% | ref_bytes before>after | headroom before>after | violations | behaviour pass/applicable induced | useful"]
    for r in out["rows"]:
        line = f"  {r['arm']:4} {r['skill']:24} {r['status']:9} {r['reason'] or '-'}"
        if "metrics" in r:
            m, b = r["metrics"], r["behavior"]
            line += (f" | {m['full_chars_before']}>{m['full_chars_after']} {m['body_chars_before']}>{m['body_chars_after']}"
                     f" | {m['package_bytes_before']}>{m['package_bytes_after']} | {m['common_path_reduction_pct']}"
                     f" | {m['reference_bytes_before']}>{m['reference_bytes_after']} | {m['headroom_before']}>{m['headroom_after']}"
                     f" | {','.join(r['grade']['violations']) or 'none'} | "
                     + (f"{b['passed']}/{b['applicable']} {len(b['candidate_induced'])}" if b["status"] == "evaluated" else b["status"])
                     + f" | {'yes' if r['useful'] else 'no'}")
        lines.append(line)
    lines += ["", f"Unevaluated accepted candidates: {out['unevaluated_candidates']}", f"Broker refusals: {out['refusals']}"]
    lines += ["", "Consistency (pass 1 vs 2)"] + [f"  {c}" for c in out["consistency"]]
    lines += ["", "Positive control (originals)"] + [f"  {k}: {v}" for k, v in out["positive_control_original"].items()]
    lines += ["", "Negative control (ablated)"] + [f"  {k}: {v}" for k, v in out["negative_control_ablation"].items()]
    lines += ["", "Usage"] + [f"  {k}: {v}" for k, v in out["usage"].items()]
    lines += [f"  spend_usd={out['spend_usd_broker']} remaining_spend={out['remaining_spend_usd']} remaining={out['remaining']} halted={out['halted']}"]
    return "\n".join(lines) + "\n"
