"""HSM-034 offline report: Arms A / D / D-desc / heading-rule + D coverage.

Writes results/results.json and results/tables.txt. Arm H is reported as
NOT_RUN_PENDING_AUTHORIZATION (no inference dispatched in this phase).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as H  # noqa: E402

HERE = Path(__file__).resolve().parent


def main() -> None:
    fixtures = H.load_fixtures()
    frozen_notes = H.verify_frozen()
    arms: dict[str, list[dict]] = {"A": [], "D": [], "D_desc": [], "heading_rule": []}
    coverage: dict[str, dict] = {}
    unresolved_all: dict[str, list] = {}
    per_skill: dict[str, dict] = {}
    for name, fx in fixtures.items():
        a = H.arm_a(name, fx["files"])
        arms["A"].append(H.metrics(name, fx, a))
        out = H.arm_d(name, fx)
        for label in ("D", "D_desc", "heading_rule"):
            arms[label].append(H.metrics(name, fx, out[label]))
        result = out["result"]
        coverage[name] = H.truth_pair_report(name, fx, result)
        unresolved_all[name] = result["unresolved"]
        # H prompt size per fixture (byte bound input for budget accounting)
        per_skill[name] = {
            "pairs": result["pairs"], "unresolved": result["unresolved"],
            "blocks": {bid: d for bid, d in result["blocks"].items()},
            "h_prompt_bytes": len(H.h_prompt(name, H.parsed(name, fx["files"])[1], result).encode()),
            "fixture_chars": len(fx["files"]["SKILL.md"]),
        }
    totals = {arm: sum(r["common_path_reduction_chars"] for r in rows)
              for arm, rows in arms.items()}
    unresolved_blob = json.dumps(unresolved_all, sort_keys=True).encode()
    doc = {
        "frozen_differences": frozen_notes,
        "fixture_skills": sorted(fixtures),
        "arms": arms,
        "common_path_reduction_totals": totals,
        "d_coverage_vs_truth": coverage,
        "unresolved_opportunities_sha256": hashlib.sha256(unresolved_blob).hexdigest(),
        "unresolved_counts": {
            name: {"pairs": len(v["pairs"]),
                   "movable": sum(1 for i in v["unresolved"] if i["kind"] == "movable")}
            for name, v in per_skill.items()},
        "h_prompt_bytes": {name: v["h_prompt_bytes"] for name, v in per_skill.items()},
        "per_skill": per_skill,
        "H": {"status": "NOT_RUN_PENDING_AUTHORIZATION"},
    }
    results_dir = HERE / "results"
    results_dir.mkdir(exist_ok=True)
    (results_dir / "results.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")

    lines = [
        "totals (common-path chars removed): " + json.dumps(totals),
        f"unresolved sha256: {doc['unresolved_opportunities_sha256']}",
        "",
        "per arm and skill: arm skill status admitted saved headroom_after pkg_after",
    ]
    for arm, rows in arms.items():
        for r in rows:
            lines.append(
                f"{arm} {r['skill']} {r['status']} {r['validator_admitted']} "
                f"{r['common_path_reduction_chars']} {r['headroom_after']} "
                f"{r['package_bytes_after']}")
    lines += ["", "D coverage vs truth:"]
    for name, cov in coverage.items():
        lines.append(
            f"{name}: found={len(cov['truth_pairs_found'])} "
            f"mechanical={len(cov['truth_pairs_mechanical'])} "
            f"missed={len(cov['truth_pairs_missed'])} "
            f"extra_pairs={cov['extra_candidate_pairs']} "
            f"movable_truth_covered={len(cov['movable_truth_in_unresolved_or_mechanical'])}"
            f"/{len(cov['movable_truth'])}")
    (results_dir / "tables.txt").write_text("\n".join(lines) + "\n")
    print("totals:", totals)
    print("unresolved sha256:", doc["unresolved_opportunities_sha256"])
    print("counts:", doc["unresolved_counts"])


if __name__ == "__main__":
    main()
