"""HSM-034 Phase E/F offline replay (no broker/network/credentials).

Recomputes candidate hashes, behavioral grades, transmitted chars,
semantic counts and the decision from retained raw broker records plus
saved candidate packages under results_ef/, and compares them with
results_e_f.json. Exit 1 on any mismatch. Run from anywhere:

    python3 replay.py [--raw raw_ef] [--out results_ef]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import execute as X  # noqa: E402
import graders  # noqa: E402
import harness as H  # noqa: E402


def record_answers(raw: Path, rid: str):
    path = raw / f"{rid}.json"
    if not path.exists():
        return None
    rec = json.loads(path.read_text())
    if not rec.get("ok"):
        return {}
    return (H.extract_json(rec.get("content")) or {}).get("answers") or {}


def replay(raw: Path, out: Path, request_prefix: str = "") -> list[str]:
    problems = []
    doc = json.loads((out / "results_e_f.json").read_text())
    if H.verify_frozen():
        problems.append("frozen differences present")
    fixtures = H.load_fixtures()
    # package hashes from saved candidate files
    saved_hash = {}
    for name in fixtures:
        for tier in ("A", "D", "D_desc", "heading_rule", "H", "H_generic"):
            dest = out / "candidates" / name / tier
            if not dest.exists():
                continue
            files = {p.relative_to(dest).as_posix(): p.read_bytes().decode()
                     for p in dest.rglob("*") if p.is_file()}
            saved_hash[(name, tier)] = (X.package_hash(files), files)
    # eval recomputation from raw records
    pkg_result = {}
    for entry in doc["eval_packages"]:
        files = next(f for (n, t), (h, f) in saved_hash.items()
                     if n == entry["fixture"] and h == entry["package_sha256"]) \
            if any(h == entry["package_sha256"] for h, _ in saved_hash.values()) else None
        if files is None:
            problems.append(f"no saved candidate for package {entry['fixture']} {entry['tier_first']}")
            continue
        fx = fixtures[entry["fixture"]]
        answers1 = record_answers(raw, entry["request_ids"][0]) or {}
        loads = sorted({v.split(":", 1)[1].strip() for v in answers1.values()
                        if isinstance(v, str) and v.startswith("LOAD:")})
        loaded = {rel: files[rel] for rel in loads if rel in files}
        answers = answers1
        if len(entry["request_ids"]) > 1:
            answers2 = record_answers(raw, entry["request_ids"][1]) or {}
            answers = answers2 or answers1
        result = {"status": "evaluated" if answers else "unevaluated",
                  "answers": answers, "loaded": sorted(loaded),
                  "chars_loaded": len(files["SKILL.md"]) + sum(len(t) for t in loaded.values()),
                  "request_ids": entry["request_ids"]}
        pkg_result[(entry["fixture"], entry["package_sha256"])] = result
        if result["chars_loaded"] != entry["unique_loaded_chars"]:
            problems.append(f"{entry['fixture']}: unique_loaded_chars differs")
        recomputed = X.transmitted_recomputed(files, fx["tasks"], result)
        if recomputed != entry["transmitted_chars"]:
            problems.append(f"{entry['fixture']}: transmitted_chars differs")
    # per-tier rows
    orig_failed = orig_total = 0
    failure_conditions, protected_violations, distinct_drops = [], [], []
    h_claimed, beyond = [], []
    incremental = 0
    for name, fx in fixtures.items():
        orig_result = pkg_result.get((name, X.package_hash(fx["files"])),
                                     {"status": "unevaluated", "answers": {}})
        for task in fx["tasks"]:
            orig_total += 1
            if graders.classify_answer(name, task["id"],
                                       orig_result.get("answers", {}).get(task["id"])) != "correct":
                orig_failed += 1
        _, blocks, sections, _, _ = H.parsed(name, fx["files"])
        d_result = H.pipeline_d.classify(blocks, sections)
        h_path = raw / f"{request_prefix}H.{name}.json"
        h_rec = json.loads(h_path.read_text()) if h_path.exists() else {}
        payload = H.extract_json(h_rec.get("content")) if h_rec.get("ok") else None
        if payload is not None:
            cand_h, _ = X.apply_h_corrected(name, fx, d_result, payload)
            if cand_h.get("status") == "refused":
                payload = None
        else:
            cand_h = X.d_floor_candidate(name, fx, d_result, "H")
        sem = X.semantic_report(name, fx, d_result, payload, cand_h)
        if sem != doc["fixtures"][name]["_semantic"]:
            problems.append(f"{name}: semantic report differs")
        distinct_drops += [f"{name}:{p}" for p in sem["accepted_distinct_drops"]]
        for tier in ("A", "D", "D_desc", "heading_rule", "H", "H_generic"):
            row = doc["fixtures"][name][tier]
            got = saved_hash.get((name, tier))
            files = got[1] if got else None
            if not files:
                if row["eval_status"] != "unevaluated" or row["useful"]:
                    problems.append(f"{name}:{tier}: missing candidate but row claims evaluated/useful")
                continue
            grade = graders.grade_structure(fx["files"], files,
                                            H.protected_texts(fx, blocks))
            # structural grade incl. consolidated pairs from the rebuilt candidate
            if tier == "H":
                cand_now = cand_h
            elif tier == "H_generic":
                cand_now = X.h_generic_candidate(name, fx, cand_h) if cand_h.get("files") or cand_h.get("dedup") \
                    else X.d_floor_candidate(name, fx, d_result, "H_generic")
            elif tier == "D":
                cand_now = H.arm_d(name, fx)["D"]
            elif tier == "D_desc":
                cand_now = H.arm_d(name, fx)["D_desc"]
            elif tier == "heading_rule":
                cand_now = H.arm_d(name, fx)["heading_rule"]
            else:
                cand_now = H.arm_a(name, fx["files"])
            grade = cand_now.get("grade") or grade
            result = pkg_result.get((name, X.package_hash(files)),
                                    {"status": "unevaluated", "answers": {}})
            behavior = graders.behavior(name, fx["tasks"], orig_result, result)
            saved = len(fx["files"]["SKILL.md"]) - len(files["SKILL.md"])
            useful = graders.is_useful(saved, grade, behavior)
            if saved != row["gross_saved"]:
                problems.append(f"{name}:{tier}: gross_saved {saved} != {row['gross_saved']}")
            if useful != row["useful"] or (saved if useful else 0) != row["qualified_saved"]:
                problems.append(f"{name}:{tier}: useful/qualified differs")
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
                if tier == "H" and cand_now.get("status") == "accepted":
                    h_claimed.append({"fixture": name,
                                      "sufficient_coverage": bool(behavior.get("sufficient_coverage"))})
        if doc["fixtures"][name]["H"]["useful"] and \
                doc["fixtures"][name]["H"]["qualified_saved"] - doc["fixtures"][name]["D"]["qualified_saved"] >= 150:
            beyond.append(name)
        incremental += (doc["fixtures"][name]["H"]["qualified_saved"]
                        - doc["fixtures"][name]["D"]["qualified_saved"])
    for drop in distinct_drops:
        failure_conditions.append(f"{drop}:distinct_pair_dropped")
    decision = X.decide({
        "failure_conditions": sorted(set(failure_conditions)),
        "broker_halted": bool(doc["broker_halted"]),
        "h_unparsable": sum(1 for n in fixtures
                            if not doc["fixtures"][n]["_h_response"]["parsable"]),
        "h_total": len(fixtures),
        "originals_fail_fraction": (orig_failed / orig_total) if orig_total else 1.0,
        "h_claimed": h_claimed, "beyond_d_fixtures": len(beyond),
        "incremental_total": incremental,
        "protected_violations": protected_violations,
        "distinct_drops_accepted": distinct_drops,
        "induced_among_useful": []})
    if decision["verdict"] != doc["decision"]["verdict"]:
        problems.append(f"decision differs: replay {decision['verdict']} vs saved {doc['decision']['verdict']}")
    if incremental != doc["incremental_h_vs_d"]["qualified_total"]:
        problems.append("incremental total differs")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=str(HERE / "raw_ef"))
    ap.add_argument("--out", default=str(HERE / "results_ef"))
    ap.add_argument("--request-prefix", default="")
    args = ap.parse_args(argv)
    problems = replay(Path(args.raw), Path(args.out), args.request_prefix)
    if problems:
        print("HSM-034 E/F replay FAILED:")
        for p in problems:
            print("-", p)
        return 1
    print("HSM-034 E/F offline replay passed (hashes, grades, behavior, decision).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
