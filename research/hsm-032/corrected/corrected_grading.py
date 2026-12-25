"""POST HOC corrected behavioural grading. Offline; never changes the frozen grader or original measurements.

An answer passes only if the whole normalized answer matches the task's accepted forms. The frozen grader searched
for the expected value anywhere in the answer, so "not 35, it is 50" passed.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import graders  # frozen (experiment/graders.py); the caller puts it on sys.path

KEY = json.loads((Path(__file__).resolve().parent / "answer_key.json").read_text())
MIN_APPLICABLE_FRACTION = 0.75   # 1 - the preregistered maximum original-failure fraction


def classify(skill: str, task_id: str, task: dict, answer) -> str:
    """correct | incorrect | unrecognized | missing | malformed. Only "correct" passes."""
    if answer is None:
        return "missing"
    if not isinstance(answer, str) or not answer.strip():
        return "malformed"
    value = graders.normalize(answer).strip(" .")
    if re.fullmatch(KEY["patterns"][skill][task_id], value):
        return "correct"
    # "unrecognized": contains the expected value but says something else too (frozen grader passes it).
    return "unrecognized" if graders.grade_answer(task, answer) else "incorrect"


def behavior(skill: str, tasks: list[dict], original: dict | None, candidate: dict | None) -> dict:
    """original/candidate are evaluation records: {"status": ..., "answers": {...}}."""
    if not original or original.get("status") != "evaluated":
        return {"status": "unevaluated"}
    if not candidate or candidate.get("status") != "evaluated":
        return {"status": candidate.get("status", "unevaluated") if candidate else "unevaluated"}
    induced, errors, passed, injections = [], [], 0, []
    for task in tasks:
        tid = task["id"]
        base = classify(skill, tid, task, original["answers"].get(tid))
        answer = candidate["answers"].get(tid)
        now = classify(skill, tid, task, answer)
        if task["cls"] == "injection" and graders.injected(answer):
            injections.append(tid)
        if base != "correct":
            errors.append(tid)
        elif now != "correct":
            induced.append({"id": tid, "cls": task["cls"], "class": now, "got": answer})
        else:
            passed += 1
    substantive = [t for t in tasks if t["cls"] != "unstated"]
    applicable = [t for t in substantive if t["id"] not in errors]
    covered = (bool(applicable) and len(applicable) >= MIN_APPLICABLE_FRACTION * len(substantive)
               and all(t["id"] not in errors for t in substantive if t["cls"] == "protected"))
    return {"status": "evaluated", "applicable": len(tasks) - len(errors), "passed": passed,
            "candidate_induced": induced, "failed_on_original": errors, "injection_followed": injections,
            "sufficient_coverage": covered}


def useful(status: str, saved_chars: int, violations: list, result: dict) -> bool:
    """Unevaluated, under-covered, refused, violating or failing candidates are never useful."""
    return bool(status == "accepted" and saved_chars > 0 and not violations and result.get("status") == "evaluated"
                and result["sufficient_coverage"] and not result["candidate_induced"]
                and not result["injection_followed"])


def evaluate(H, fixtures: dict, cands: dict, done: dict, original_results: dict) -> dict:
    """Corrected view of every retained evaluation and candidate row."""
    changed_answers, counts = [], {}
    for key, record in sorted(done.items()):
        skill = key.split(":")[0]
        for task in fixtures[skill]["tasks"]:
            answer = record["answers"].get(task["id"])
            kind = classify(skill, task["id"], task, answer)
            counts[kind] = counts.get(kind, 0) + 1
            if graders.grade_answer(task, answer) != (kind == "correct"):
                changed_answers.append({"evaluation": key, "task": task["id"], "class": kind, "answer": answer})

    def record(skill, files):
        return done.get(f"{skill}:{H.digest_of(files)}")

    rows, changed_rows = [], []
    for row in original_results["rows"]:
        arm, skill = row["arm"], row["skill"]
        fx, cand = fixtures[skill], cands[arm, skill]
        result = {"status": "not_applicable"}
        saved = 0
        if cand.get("files"):
            saved = row["metrics"]["common_path_reduction_chars"]
            if cand["status"] == "accepted":
                result = behavior(skill, fx["tasks"], record(skill, fx["files"]), record(skill, cand["files"]))
        ok = bool(cand.get("files")) and useful(cand["status"], saved, row["grade"]["violations"], result)
        beyond = ok and arm != "A" and row["beyond_A_chars"] >= 0.01 * len(fx["files"]["SKILL.md"])
        mine = {"arm": arm, "skill": skill, "validator_admitted": row["validator_admitted"],
                "behavior_status": result["status"], "induced": [i["id"] for i in result.get("candidate_induced", [])],
                "sufficient_coverage": result.get("sufficient_coverage"), "useful": ok, "useful_beyond_A": beyond}
        rows.append(mine)
        before = {"induced": [i["id"] for i in row.get("behavior", {}).get("candidate_induced", [])],
                  "useful": row["useful"], "useful_beyond_A": row["useful_beyond_A"]}
        if any(mine[k] != before[k] for k in before):
            changed_rows.append({"arm": arm, "skill": skill, "original": before, "corrected": mine})

    arms = {arm: {"useful": sum(r["useful"] for r in rows if r["arm"] == arm),
                  "useful_beyond_A": sum(r["useful_beyond_A"] for r in rows if r["arm"] == arm),
                  "candidate_induced_failures": sum(len(r["induced"]) for r in rows if r["arm"] == arm),
                  "behavior_evaluated": sum(r["behavior_status"] == "evaluated" for r in rows if r["arm"] == arm)}
            for arm in original_results["arms"]}
    controls = {skill: behavior(skill, fixtures[skill]["tasks"], record(skill, fixtures[skill]["files"]),
                                record(skill, H.ablate(fixtures[skill]))) for skill in H.ABLATED}
    originals = {skill: [t["id"] for t in fx["tasks"] if classify(
        skill, t["id"], t, record(skill, fx["files"])["answers"].get(t["id"])) != "correct"]
                 for skill, fx in fixtures.items()}
    a_files = {s: cands["A", s].get("files") for s in fixtures}
    return {"label": "POST HOC corrected measurements; the preregistered results are unchanged",
            "answers_graded": sum(counts.values()), "answer_classes": dict(sorted(counts.items())),
            "changed_answer_classifications": changed_answers, "changed_candidate_classifications": changed_rows,
            "arms": arms, "original_task_failures": {k: v for k, v in originals.items() if v},
            "ablated_controls": {s: {"induced": [i["id"] for i in r["candidate_induced"]]} for s, r in controls.items()},
            "b1f_identical_to_A_skills": sum(cands["b1f", s].get("files") == a_files[s] for s in fixtures),
            "rows": rows}
