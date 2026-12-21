"""Integrated synthetic qualification pilot (HSM-009).

Runs the scripted repeated-learning pilot against disposable profiles under pinned Hermes, then generates and
independently validates proposals for the resulting packages and compares original/proposed packages in separate
disposable fixtures. Nothing here touches a production profile; scripted loopback inference only.

    python qualification/hsm009/pilot.py --hermes-python /path/to/pinned/.venv/bin/python \
        --hermes-checkout /path/to/hermes-agent@750c82d8 --workdir /path/to/empty/dir --out evidence.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "src")]

from qualification.hsm009 import synth  # noqa: E402
from qualification.hsm009.common import (PIN, dump_json, run_manager, run_measured_wait4, summarize,  # noqa: E402
                                         tree_digest, tree_hashes)

ARMS = ("A", "B", "C_absent", "C_enabled", "C_faulting")
RECONCILING = {"B", "C_enabled", "C_faulting"}
USAGE_KEYS = ("created_by", "locked", "pinned")


def native_env(home: Path, profile: Path, hermes: Path, **extra: str) -> dict[str, str]:
    env = {"HOME": str(home), "TMPDIR": str(home), "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8",
           "HERMES_HOME": str(profile), "PYTHONPATH": str(hermes), "HF_HUB_OFFLINE": "1",
           "HERMES_DISABLE_LAZY_INSTALLS": "1", "NO_PROXY": "127.0.0.1,localhost"}
    env.update(extra)
    return env


def usage_view(skills: Path) -> dict[str, Any]:
    path = skills / (".usage" + ".json")
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {name: {k: rec.get(k) for k in USAGE_KEYS} for name, rec in sorted(data.items())
            if name.startswith("pilot-")}


def prepare_arm(arm: str, base: Path) -> tuple[Path, Path]:
    home = base / f"hsm009-{arm.lower()}"
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    profile = home / "profile"
    synth.seed_profile(profile, adapter_enabled=arm in ("C_enabled", "C_faulting"))
    if arm in ("C_enabled", "C_faulting"):
        installed = run_manager(["adapter", "install", "--root", str(profile)], home)
        assert installed["rc"] == 0, installed["stderr"]
    if arm == "C_faulting":
        manager = profile / "skill-manager"
        manager.mkdir(mode=0o700)
        (manager / "config.json").write_text('{"schema_version": ', encoding="utf-8")  # malformed
        (manager / "state").mkdir(mode=0o500)  # unwritable state directory
    return home, profile


def run_arm(arm: str, base: Path, hermes: Path, python: str, rounds: int) -> dict[str, Any]:
    home, profile = prepare_arm(arm, base)
    out = home / "arm.json"
    env = native_env(home, profile, hermes, HSM_MODE="learn", HSM_ARM=arm, HSM_OUT=str(out),
                     HSM_ROUNDS=str(rounds), HSM_RECONCILE="1" if arm in RECONCILING else "0")
    worker = REPO / "qualification" / "hsm009" / "native_worker.py"
    run = run_measured_wait4([python, "-Bs", str(worker)], env=env, cwd=str(home), timeout=1500)
    if run["rc"] != 0 or not out.exists():
        raise SystemExit(f"arm {arm} failed rc={run['rc']}\n{run['stdout'][-1500:]}\n{run['stderr'][-3000:]}")
    report = json.loads(out.read_text(encoding="utf-8"))
    report["worker_wall_s"] = run["wall_s"]
    report["usage"] = usage_view(profile / "skills")
    report["_profile"] = str(profile)
    if arm == "C_faulting":
        doctor = run_manager(["doctor", "--root", str(profile), "--json"], home)
        report["doctor_exit"] = doctor["rc"]
    if arm == "B":
        maint = run_manager(["inventory", "maintenance", "--root", str(profile), "--json"], home)
        data = maint["json"] or {}
        report["maintenance"] = {
            "status": data.get("status"), "coverage": data.get("coverage"),
            "candidates": [{"name": c["relative_path"], "band": c["band"], "body_chars": c["body_chars"],
                            "flags": [f["code"] for f in c["flags"]]} for c in data.get("candidates", [])],
            "wall_s": maint["wall_s"]}
    return report


def seed_tokens(spec: synth.SkillSpec) -> tuple[list[str], list[str]]:
    seed = spec.seed()
    common = [line for line in seed.split("\n\n")
              if line.startswith(("You must", "Never skip", "Exception:", "Recovery:", "Safeguard", "Correction"))]
    conditional = re.findall(r"Session incident #\d+:", seed)
    return common, conditional


def fixture_spec(arm_report: dict[str, Any]) -> dict[str, Any]:
    """Required tokens per skill: seed safeguards + every successfully learned paragraph."""
    expect: dict[str, dict[str, list[str]]] = {}
    specs = synth.specs()
    for index, spec in enumerate(specs):
        common, conditional = seed_tokens(spec)
        for rnd, entry in enumerate(arm_report["rounds"]):
            if not entry["outcomes"].get(spec.name, {}).get("success"):
                continue
            for paragraph in spec.add(index, rnd):
                kind, token = synth.expected_markers(paragraph)
                if kind == "incident":
                    conditional.append(token)
                elif kind in ("correction", "safeguard", "lesson", "step"):
                    common.append(token)
        expect[spec.name] = {"common": sorted(set(common)), "conditional": sorted(set(conditional))}
    return {"skills": expect}


def copy_skills(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True)
    destination.chmod(0o700)
    shutil.copytree(source / "skills", destination / "skills", symlinks=True)
    (destination / "config.yaml").write_text("plugins:\n  enabled: []\nskills:\n  creation_nudge_interval: 0\n",
                                             encoding="utf-8")


def proposal_stage(arm_a: dict[str, Any], base: Path) -> tuple[list[dict[str, Any]], Path]:
    home = base / "hsm009-proposals"
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    root = home / "profile"
    copy_skills(Path(arm_a["_profile"]), root)
    review = home / "review"
    review.mkdir(mode=0o700)
    before = tree_hashes(root / "skills")
    rows = []
    for spec in synth.specs():
        dry = run_manager(["proposal", "generate", "--root", str(root), "--skill", spec.name, "--json"], home)
        data = dry["json"] or {}
        row: dict[str, Any] = {"skill": spec.name, "category": spec.category,
                               "expected": spec.manager_expected, "dry_run_rc": dry["rc"],
                               "status": data.get("status"), "reason": data.get("reason"),
                               "generate_wall_s": dry["wall_s"], "generate_cpu_s": dry["cpu_s"],
                               "generate_peak_rss_kib": dry["peak_rss_kib"]}
        proposal = data.get("proposal") or {}
        if proposal:
            row["metrics"] = proposal.get("metrics")
            row["native_capacity"] = proposal.get("native_capacity")
            row["load_change"] = proposal.get("load_change")
            row["verification"] = proposal.get("verification")
            row["plan_actions"] = (proposal.get("plan") or {}).get("actions")
            row["warnings"] = [w if isinstance(w, str) else w.get("code") for w in proposal.get("warnings", [])]
        if data.get("status") == "proposed":
            artifact = review / spec.name
            wrote = run_manager(["proposal", "generate", "--root", str(root), "--skill", spec.name,
                                 "--artifact-dir", str(artifact), "--json"], home)
            row["artifact_rc"] = wrote["rc"]
            row["deterministic_repeat"] = ((wrote["json"] or {}).get("proposal", {}).get("candidate_digest")
                                           == proposal.get("candidate_digest"))
            validated = run_manager(["proposal", "validate", "--root", str(root), "--skill", spec.name,
                                     "--artifact-dir", str(artifact), "--json"], home)
            vjson = validated["json"] or {}
            row.update(validate_status=vjson.get("status"), validate_rc=validated["rc"],
                       validate_wall_s=validated["wall_s"], validate_cpu_s=validated["cpu_s"],
                       validate_peak_rss_kib=validated["peak_rss_kib"], semantic_equivalence=vjson.get("semantic_equivalence"))
            digest = vjson.get("review_digest")
            applied = run_manager(["proposal", "apply", "--root", str(root), "--skill", spec.name,
                                   "--artifact-dir", str(artifact), "--reviewed-digest", digest or "0" * 64,
                                   "--json"], home)
            ajson = applied["json"] or {}
            row.update(apply_rc=applied["rc"], apply_status=ajson.get("status"),
                       apply_persisted=ajson.get("persisted"), apply_staged=ajson.get("native_approval_staged"),
                       apply_supported=ajson.get("application_supported"))
        rows.append(row)
    after = tree_hashes(root / "skills")
    for row in rows:
        row["native_unchanged_after_all_operations"] = before == after
    return rows, root


def build_candidate_fixture(source_root: Path, rows: list[dict[str, Any]], review: Path, base: Path) -> Path:
    """Candidate fixture: separate disposable profile; proposed candidate files overlaid on a copy of the source.

    This is fixture construction only. It is not a proposal application path and never touches native profiles.
    """
    home = base / "hsm009-candidate-fixture"
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    profile = home / "profile"
    copy_skills(source_root, profile)
    for row in rows:
        if row.get("status") != "proposed":
            continue
        artifact = review / row["skill"] / "candidate"
        package = profile / "skills" / row["skill"]
        for path in sorted(p for p in artifact.rglob("*") if p.is_file()):
            target = package / path.relative_to(artifact)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    return profile


def run_fixtures(label: str, profile: Path, spec_path: Path, base: Path, hermes: Path, python: str) -> dict[str, Any]:
    home = base / f"hsm009-fixture-{label}"
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    out = home / "fixtures.json"
    env = native_env(home, profile, hermes, HSM_MODE="fixtures", HSM_OUT=str(out), HSM_FIXTURE_SPEC=str(spec_path))
    worker = REPO / "qualification" / "hsm009" / "native_worker.py"
    run = run_measured_wait4([python, "-Bs", str(worker)], env=env, cwd=str(home), timeout=600)
    if run["rc"] != 0 or not out.exists():
        raise SystemExit(f"fixtures {label} failed\n{run['stdout'][-1000:]}\n{run['stderr'][-2000:]}")
    return json.loads(out.read_text(encoding="utf-8"))


def arm_summary(report: dict[str, Any]) -> dict[str, Any]:
    names = [s.name for s in synth.specs()]
    first, last = report["rounds"][0]["skills"], report["rounds"][-1]["skills"]
    per_skill = {}
    for name in names:
        accepted = sum(1 for r in report["rounds"] if r["outcomes"].get(name, {}).get("success"))
        refused = [r["outcomes"][name]["error"] for r in report["rounds"]
                   if name in r["outcomes"] and not r["outcomes"][name]["success"]]
        per_skill[name] = {
            "rounds_accepted": accepted, "rounds_refused": len(report["rounds"]) - accepted,
            "refusal_kinds": sorted({(e or "")[:48] for e in refused}),
            "body_chars_after_round_0": first[name]["body_chars"], "body_chars_final": last[name]["body_chars"],
            "full_file_chars_final": last[name]["full_file_chars"], "remaining_chars_final": last[name]["remaining_chars"],
            "main_bytes_final": last[name]["main_bytes"], "supporting_bytes_final": last[name]["supporting_bytes"],
            "package_bytes_final": last[name]["package_bytes"]}
    rec = [r for r in report["reconcile"] if r["round"] >= 0]
    return {"per_skill": per_skill, "package_digests": report["package_hashes"], "usage": report["usage"],
            "native_process": report["native_process"], "worker_wall_s": report["worker_wall_s"],
            "inference": report["inference"], "background_review": report["background_review"],
            "adapter": report["adapter"],
            "reconcile": {"runs": len(report["reconcile"]),
                          "rc": sorted({r["rc"] for r in report["reconcile"]}),
                          "status": sorted({str(r["status"]) for r in report["reconcile"]}),
                          "wall_s": summarize([r["wall_s"] for r in report["reconcile"]]),
                          "cpu_s": summarize([r["cpu_s"] for r in report["reconcile"]]),
                          "peak_rss_kib": summarize([r["peak_rss_kib"] for r in report["reconcile"]]),
                          "db_bytes_first": next((r.get("db_bytes") for r in rec), None),
                          "db_bytes_last": rec[-1].get("db_bytes") if rec else None,
                          "errors": sorted({r["error"] for r in report["reconcile"] if r.get("error")})}
            if report["reconcile"] else None,
            "doctor_exit": report.get("doctor_exit"), "maintenance": report.get("maintenance")}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-python", required=True)
    parser.add_argument("--hermes-checkout", required=True)
    parser.add_argument("--workdir", required=True, help="new or empty private working directory")
    parser.add_argument("--out", required=True)
    parser.add_argument("--rounds", type=int, default=synth.ROUNDS)
    args = parser.parse_args(argv)
    hermes = Path(args.hermes_checkout).resolve()
    revision = subprocess.check_output(["git", "-C", str(hermes), "rev-parse", "HEAD"], text=True).strip()
    if revision != PIN:
        raise SystemExit(f"Hermes checkout is {revision}, expected pinned {PIN}")
    base = Path(args.workdir).resolve()
    base.mkdir(parents=True, exist_ok=True)
    os.environ["HSM_ROUNDS"] = str(args.rounds)
    synth.ROUNDS = args.rounds

    reports = {arm: run_arm(arm, base, hermes, args.hermes_python, args.rounds) for arm in ARMS}
    summaries = {arm: arm_summary(reports[arm]) for arm in ARMS}

    ref = summaries["A"]["package_digests"]
    equivalence = {arm: summaries[arm]["package_digests"] == ref for arm in ARMS}
    usage_equal = {arm: summaries[arm]["usage"] == summaries["A"]["usage"] for arm in ARMS}
    outcomes_equal = {arm: [r["outcomes"] for r in reports[arm]["rounds"]] == [r["outcomes"] for r in reports["A"]["rounds"]]
                      for arm in ARMS}
    learned = {arm: reports[arm]["background_review"] for arm in ARMS}

    rows, proposal_root = proposal_stage(reports["A"], base)
    review = base / "hsm009-proposals" / "review"
    spec_path = base / "fixture-spec.json"
    dump_json(spec_path, fixture_spec(reports["A"]))
    candidate_profile = build_candidate_fixture(proposal_root, rows, review, base)
    original = run_fixtures("original", proposal_root, spec_path, base, hermes, args.hermes_python)
    candidate = run_fixtures("candidate", candidate_profile, spec_path, base, hermes, args.hermes_python)

    comparison = {}
    for name in original:
        o, c = original[name], candidate[name]
        comparison[name] = {"original": o, "candidate": c,
                            "common_preserved": c["common_found"] == o["common_found"] == o["common_total"],
                            "conditional_preserved": c["conditional_found"] == o["conditional_found"] == o["conditional_total"],
                            "references_accessible": c["reference_accessible"] == c["reference_mentions"]}
    evidence = {
        "schema_version": 1, "pinned_hermes": PIN, "rounds": args.rounds,
        "skills": [{"name": s.name, "category": s.category} for s in synth.specs()],
        "arms": summaries, "native_preservation": {
            "package_digests_equal_to_arm_A": equivalence, "usage_metadata_equal_to_arm_A": usage_equal,
            "per_round_native_outcomes_equal_to_arm_A": outcomes_equal, "background_review_learning": learned},
        "proposal_stage": rows, "fixture_comparison": comparison,
        "inference_summary": {arm: summaries[arm]["inference"] for arm in ARMS},
        "limits": ["Scripted fixture preservation is lexical (required tokens loaded through native skill_view); "
                   "it is not editorial or behavioral quality.",
                   "Loopback usage figures are ceil(bytes/4) observations, not billing; actual spend is zero by construction."]}
    dump_json(Path(args.out), evidence)
    print(json.dumps({"native_preserved": all(equivalence.values()) and all(usage_equal.values())
                      and all(outcomes_equal.values()), "arms": list(ARMS)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
