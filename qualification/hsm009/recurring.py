"""Standalone recurring-maintenance qualification (no Hermes installation required).

Each case runs the manager CLI against a disposable synthetic profile and returns a pass/fail record with
sanitized measurements. Bounded sequential proposal batches here are a QUALIFICATION construct only; the
product has no batch application or unattended proposal generation.

    python qualification/hsm009/recurring.py --out recurring.json [--manager /path/to/hermes-skill-manager]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "src"), str(REPO / "tests" / "standalone")]

import proposal_fixtures as pf  # noqa: E402
from qualification.hsm009.common import (dump_json, manager_cmd, manager_env, run_manager, summarize,  # noqa: E402
                                         tree_hashes)

MANAGER: Optional[str] = None
SCALE = 1.0  # tests may shrink workloads


def usage_path(root: Path) -> Path:
    return root / "skills" / (".usage" + ".json")


def new_profile(base: Path, label: str) -> tuple[Path, Path]:
    home = base / label
    home.mkdir(parents=True)
    root = home / "profile"
    (root / "skills").mkdir(parents=True)
    root.chmod(0o700)
    return home, root


def mgr(home: Path, *args: str, timeout: float = 120.0) -> dict[str, Any]:
    return run_manager(list(args), home, MANAGER, timeout=timeout)


def reconcile(home: Path, root: Path, *extra: str) -> dict[str, Any]:
    return mgr(home, "inventory", "reconcile", "--root", str(root), "--json", *extra)


def maintenance(home: Path, root: Path, *extra: str) -> dict[str, Any]:
    return mgr(home, "inventory", "maintenance", "--root", str(root), "--json", *extra)


def db_path(root: Path) -> Path:
    return root / "skill-manager" / "state" / "inventory.sqlite3"


def integrity(root: Path) -> str:
    with sqlite3.connect(f"file:{db_path(root)}?mode=ro", uri=True) as conn:
        return conn.execute("PRAGMA integrity_check").fetchone()[0]


def case(name: str):
    def wrap(fn: Callable[[Path], dict[str, Any]]):
        fn.case_name = name  # type: ignore[attr-defined]
        CASES.append(fn)
        return fn
    return wrap


CASES: list[Callable[[Path], dict[str, Any]]] = []


@case("standalone_without_hermes_complete_reconcile")
def standalone(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "standalone")
    pf.write_skill(root, "alpha", "alpha", pf.build_body_incident(4000))
    doctor = mgr(home, "doctor", "--root", str(root), "--json")
    rec = reconcile(home, root)
    hermes = (doctor["json"] or {}).get("hermes", {})
    ok = (doctor["rc"] == 0 and hermes.get("presence") in ("not_found", "unknown") and rec["rc"] == 0
          and rec["json"]["status"] == "complete" and rec["json"]["coverage"] == "complete"
          and "HERMES_HOME" not in manager_env(home, MANAGER))
    return {"passed": ok, "hermes_presence": hermes.get("presence"), "reconcile_rc": rec["rc"],
            "reconcile_wall_s": rec["wall_s"], "interactive_session_or_adapter_required": False}


@case("unchanged_and_growing_packages")
def unchanged_growing(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "growth")
    pf.write_skill(root, "steady", "steady", pf.build_body_incident(3000))
    pf.write_skill(root, "grower", "grower", pf.build_body_incident(3000))
    reconcile(home, root)
    time.sleep(1.1)
    reconcile(home, root)
    unchanged = {r["relative_path"]: r["change"] for r in (maintenance(home, root)["json"] or {})["locations"]}
    pf.write_skill(root, "grower", "grower", pf.build_body_incident(9000))
    time.sleep(1.1)
    reconcile(home, root)
    report = maintenance(home, root)["json"]
    rows = {r["relative_path"]: r for r in report["locations"]}
    grew = rows["skills/grower"]
    ok = (set(unchanged.values()) == {"unchanged"} and rows["skills/steady"]["change"] == "unchanged"
          and grew["change"] == "changed" and grew["growth"]["body_chars"]["delta"] > 5000)
    return {"passed": ok, "grower_body_delta": grew["growth"]["body_chars"]["delta"], "steady_change": rows["skills/steady"]["change"]}


@case("disappeared_and_newly_discovered_packages")
def appear_disappear(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "membership")
    pf.write_skill(root, "stays", "stays", pf.build_body_incident(2000))
    pf.write_skill(root, "leaves", "leaves", pf.build_body_incident(2000))
    reconcile(home, root)
    shutil.rmtree(root / "skills" / "leaves")
    pf.write_skill(root, "arrives", "arrives", pf.build_body_incident(2000))
    time.sleep(1.1)
    reconcile(home, root)
    report = maintenance(home, root)["json"]
    rows = {r["relative_path"]: r["change"] for r in report["locations"]}
    gone = [r["relative_path"] for r in report["no_longer_observed"]]
    ok = rows.get("skills/arrives") == "newly_observed" and gone == ["skills/leaves"] and rows.get("skills/stays") == "unchanged"
    return {"passed": ok, "newly_observed": 1 if ok else None, "no_longer_observed": len(gone),
            "wording": "no longer observed, not inferred deleted"}


@case("partial_observation_preserves_complete_baseline")
def partial(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "partial")
    pf.write_skill(root, "good", "good", pf.build_body_incident(2000))
    pf.write_skill(root, "later-unreadable", "later-unreadable", pf.build_body_incident(2000))
    first = reconcile(home, root)
    target = root / "skills" / "later-unreadable" / "SKILL.md"
    target.chmod(0)
    try:
        second = reconcile(home, root)
        report = (mgr(home, "inventory", "report", "--root", str(root), "--json")["json"] or {})
        maint = maintenance(home, root)["json"] or {}
    finally:
        target.chmod(0o600)
    ok = (first["rc"] == 0 and second["rc"] == 3 and second["json"]["status"] == "partial"
          and report.get("last_complete_scan_id") is not None and maint.get("no_longer_observed") == [])
    return {"passed": ok, "first_rc": first["rc"], "partial_rc": second["rc"], "unobservable": second["json"].get("unobservable"),
            "baseline_preserved": report.get("last_complete_scan_id") is not None,
            "partial_never_establishes_absence": maint.get("no_longer_observed") == []}


@case("retention_preserves_complete_baselines")
def retention(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "retention")
    pf.write_skill(root, "kept", "kept", pf.build_body_incident(2000))
    pf.write_skill(root, "flaky", "flaky", pf.build_body_incident(2000))
    reconcile(home, root, "--retain-scans", "2")
    flaky = root / "skills" / "flaky" / "SKILL.md"
    flaky.chmod(0)
    statuses = []
    try:
        for _ in range(6):
            statuses.append(reconcile(home, root, "--retain-scans", "2")["json"]["status"])
    finally:
        flaky.chmod(0o600)
    history = maintenance(home, root, "--json")["json"]
    kept = len(history["history"])
    baseline = history["last_complete"]
    ok = kept <= 4 and baseline is not None and baseline["coverage"] == "complete" and set(statuses) == {"partial"}
    return {"passed": ok, "attempts": 7, "retain_scans": 2, "snapshots_retained": kept,
            "complete_baseline_present_after_six_partials": baseline is not None}


@case("default_retention_90_attempts_plus_baselines")
def retention_default(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "retention-default")
    pf.write_skill(root, "kept", "kept", pf.build_body_incident(1500))
    total = max(8, int(95 * SCALE))
    reconcile(home, root)
    flaky = root / "skills" / "kept" / "SKILL.md"
    flaky.chmod(0)
    try:
        for _ in range(total - 1):
            reconcile(home, root)
    finally:
        flaky.chmod(0o600)
    report = maintenance(home, root)["json"]
    retained = len(report["history"])
    limit = 90 + 2
    ok = retained <= limit and report["last_complete"] is not None and (total < 93 or retained >= 90)
    return {"passed": ok, "attempts": total, "retained_snapshots": retained, "documented_maximum": limit,
            "complete_baseline_preserved": report["last_complete"] is not None}


@case("interrupted_reconciliation_leaves_consistent_database")
def interrupted(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "interrupt")
    for i in range(max(60, int(900 * SCALE))):
        pf.write_skill(root, f"bulk-{i:04d}", f"bulk-{i:04d}", "Synthetic body paragraph %d.\n" % i * 3)
    reconcile(home, root)
    base_scans = len(maintenance(home, root)["json"]["history"])
    kills = []
    for delay in (0.02, 0.05, 0.1, 0.15, 0.25):
        proc = subprocess.Popen(manager_cmd(MANAGER) + ["inventory", "reconcile", "--root", str(root), "--json"],
                                env=manager_env(home, MANAGER), cwd=str(home), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        time.sleep(delay)
        proc.send_signal(signal.SIGKILL)
        proc.wait()
        kills.append({"delay_s": delay, "rc": proc.returncode, "integrity": integrity(root)})
    recovered = reconcile(home, root)
    leftovers = sorted(p.name for p in (root / "skill-manager" / "state").iterdir())
    history = maintenance(home, root)["json"]
    ok = (all(k["integrity"] == "ok" for k in kills) and recovered["rc"] == 0 and recovered["json"]["status"] == "complete"
          and leftovers == ["inventory.sqlite3"] and history["status"] == "complete")
    return {"passed": ok, "packages": max(60, int(900 * SCALE)), "sigkill_delays_s": [k["delay_s"] for k in kills],
            "integrity_after_each_kill": sorted({k["integrity"] for k in kills}), "recovery_rc": recovered["rc"],
            "state_directory_entries": leftovers, "scans_before": base_scans, "scans_after": len(history["history"])}


@case("database_errors_fail_closed_without_mutation")
def db_errors(base: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    # 1. corrupted database
    home, root = new_profile(base, "db-corrupt")
    pf.write_skill(root, "s", "s", pf.build_body_incident(2000))
    reconcile(home, root)
    db = db_path(root)
    raw = db.read_bytes()
    db.write_bytes(b"NOT-A-SQLITE-DATABASE-" * 10 + raw[220:])
    corrupt_hash = tree_hashes(root / "skill-manager")
    rec = reconcile(home, root)
    out["corrupt"] = {"rc": rec["rc"], "status": (rec["json"] or {}).get("status"),
                      "database_untouched": tree_hashes(root / "skill-manager") == corrupt_hash}
    # 2. locked database (exclusive writer holds it)
    home, root = new_profile(base, "db-locked")
    pf.write_skill(root, "s", "s", pf.build_body_incident(2000))
    reconcile(home, root)
    holder = sqlite3.connect(str(db_path(root)), timeout=0.1, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    t0 = time.monotonic()
    busy = reconcile(home, root)
    elapsed = time.monotonic() - t0
    holder.execute("ROLLBACK")
    holder.close()
    after = reconcile(home, root)
    out["busy"] = {"rc": busy["rc"], "status": (busy["json"] or {}).get("status"), "bounded_wait_s": round(elapsed, 2),
                   "recovers_when_released": after["rc"] == 0}
    # 3. read-only state file
    home, root = new_profile(base, "db-readonly")
    pf.write_skill(root, "s", "s", pf.build_body_incident(2000))
    reconcile(home, root)
    db_path(root).chmod(0o400)
    ro = reconcile(home, root)
    db_path(root).chmod(0o600)
    out["read_only_file"] = {"rc": ro["rc"], "status": (ro["json"] or {}).get("status")}
    # 4. unexpected sidecar and group-readable state
    home, root = new_profile(base, "db-sidecar")
    pf.write_skill(root, "s", "s", pf.build_body_incident(2000))
    reconcile(home, root)
    side = db_path(root).with_name("inventory.sqlite3-wal")
    side.write_bytes(b"")
    side.chmod(0o600)
    sc = reconcile(home, root)
    out["sidecar"] = {"rc": sc["rc"], "status": (sc["json"] or {}).get("status")}
    out["passed"] = (out["corrupt"]["rc"] == 1 and out["corrupt"]["database_untouched"]
                     and out["busy"]["rc"] == 1 and out["busy"]["recovers_when_released"] and out["busy"]["bounded_wait_s"] < 10
                     and out["read_only_file"]["rc"] == 1 and out["sidecar"]["rc"] == 1)
    return out


@case("profile_binding_prevents_database_reuse")
def binding(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "binding-a")
    pf.write_skill(root, "s", "s", pf.build_body_incident(2000))
    reconcile(home, root)
    other_home, other = new_profile(base, "binding-b")
    pf.write_skill(other, "s", "s", pf.build_body_incident(2000))
    (other / "skill-manager" / "state").mkdir(parents=True, mode=0o700)
    (other / "skill-manager").chmod(0o700)
    shutil.copy2(db_path(root), db_path(other))
    rec = reconcile(other_home, other)
    return {"passed": rec["rc"] == 1 and "different profile" in ((rec["json"] or {}).get("error") or ""),
            "rc": rec["rc"]}


def bounded_batch(home: Path, root: Path, *, max_items: int, max_seconds: float, stop_on_failure: bool = True) -> dict[str, Any]:
    """QUALIFICATION-ONLY sequential dry-run batch over ranked maintenance candidates.

    Bounds: item count and wall-clock budget; stop on the first unexpected failure. Ineligible packages are
    recorded as skipped (never forced). Never applies, never writes artifacts (dry run).
    """
    ranked = (maintenance(home, root)["json"] or {}).get("candidates", [])
    started = time.monotonic()
    rows, stop = [], "exhausted"
    for candidate in ranked:
        if len(rows) >= max_items:
            stop = "max_items"
            break
        if time.monotonic() - started >= max_seconds:
            stop = "time_budget"
            break
        selector = candidate["relative_path"].removeprefix("skills/")
        result = mgr(home, "proposal", "generate", "--root", str(root), "--skill", selector, "--json")
        data = result["json"] or {}
        rows.append({"status": data.get("status"), "reason": data.get("reason")})
        if data.get("status") not in ("proposed", "no_changes", "rejected", "skipped"):
            stop = "unexpected_failure"
            if stop_on_failure:
                break
    return {"rows": rows, "stop": stop, "candidates_available": len(ranked)}


@case("bounded_sequential_proposal_batch_stop_conditions")
def batch(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "batch")
    for index, builder in enumerate((pf.build_body_incident, pf.build_body_duplication, pf.build_body_safeguards,
                                     pf.build_body_legitimate_long, pf.build_body_incident, pf.build_body_incident)):
        pf.write_skill(root, f"cand-{index}", f"cand-{index}", builder(18_000 + 2_000 * index))
    pf.write_skill(root, "cand-locked", "cand-locked", pf.build_body_incident(30_000),
                   usage={"created_by": "agent", "locked": True, "pinned": False})
    pf.write_skill(root, "cand-user", "cand-user", pf.build_body_incident(26_000), usage={"locked": False})
    reconcile(home, root)
    before = tree_hashes(root / "skills")
    by_count = batch_run(home, root, 3, 120)
    by_time = batch_run(home, root, 50, 0.0)
    full = batch_run(home, root, 50, 120)
    after = tree_hashes(root / "skills")
    skipped = [r for r in full["rows"] if r["status"] == "rejected"]
    ok = (by_count["stop"] == "max_items" and len(by_count["rows"]) == 3 and by_time["stop"] == "time_budget"
          and len(by_time["rows"]) == 0 and full["stop"] == "exhausted" and len(full["rows"]) == full["candidates_available"]
          and before == after and {r["reason"] for r in skipped} <= {"locked", "ownership_unknown", "ownership_not_agent_managed"}
          and len(skipped) >= 2)
    return {"passed": ok, "max_items_stop": by_count["stop"], "time_budget_stop": by_time["stop"], "full_batch_items": len(full["rows"]),
            "ineligible_recorded_not_forced": sorted({str(r["reason"]) for r in skipped}),
            "statuses": sorted({str(r["status"]) for r in full["rows"]}), "native_files_unchanged": before == after,
            "scheduler_batch_or_apply_added": False}


def batch_run(home, root, max_items, max_seconds):
    return bounded_batch(home, root, max_items=max_items, max_seconds=max_seconds)


@case("stale_proposals_changed_protection_and_candidate_bytes")
def stale(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "stale")
    review = home / "review"
    review.mkdir(mode=0o700)
    skills = ("fresh", "grown", "locked", "tampered", "tampered-diff")
    for name in skills:
        pf.write_skill(root, name, name, pf.build_body_incident(40_000))
    results: dict[str, Any] = {}

    def generate(name: str) -> Optional[str]:
        out = mgr(home, "proposal", "generate", "--root", str(root), "--skill", name, "--artifact-dir", str(review / name), "--json")
        return (out["json"] or {}).get("status")

    def validate(name: str):
        out = mgr(home, "proposal", "validate", "--root", str(root), "--skill", name, "--artifact-dir", str(review / name), "--json")
        return out["json"] or {}

    gen = {name: generate(name) for name in skills}
    fresh = validate("fresh")
    results["fresh"] = fresh.get("status")
    digest = fresh.get("review_digest")
    # changed source bytes after generation (a naturally concurrent native learning write)
    path = root / "skills" / "grown" / "SKILL.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nLater learned note.\n", encoding="utf-8")
    grown = validate("grown")
    results["source_grew"] = {"status": grown.get("status"), "reason": grown.get("reason")}
    # changed protection after generation
    usage = json.loads(usage_path(root).read_text())
    usage["locked"]["locked"] = True
    usage_path(root).write_text(json.dumps(usage))
    locked = validate("locked")
    results["protection_changed"] = {"status": locked.get("status"), "reason": locked.get("reason")}
    # changed candidate bytes
    cand = review / "tampered" / "candidate" / "SKILL.md"
    cand.write_bytes(cand.read_bytes() + b"\nTampered.\n")
    tampered = validate("tampered")
    results["candidate_bytes_changed"] = {"status": tampered.get("status"), "reason": tampered.get("reason")}
    # tampered diff
    diff = review / "tampered-diff" / "proposal.diff"
    diff.write_bytes(diff.read_bytes() + b"\n+injected\n")
    td = validate("tampered-diff")
    results["diff_changed"] = {"status": td.get("status"), "reason": td.get("reason")}
    # apply is refused in every case, before staging or native mutation
    before = tree_hashes(root / "skills")
    refusals = {}
    for name in skills:
        r = mgr(home, "proposal", "apply", "--root", str(root), "--skill", name, "--artifact-dir", str(review / name),
                "--reviewed-digest", digest or "0" * 64, "--json")
        j = r["json"] or {}
        refusals[name] = {"rc": r["rc"], "status": j.get("status"), "persisted": j.get("persisted"),
                          "native_approval_staged": j.get("native_approval_staged")}
    after = tree_hashes(root / "skills")
    ok = (set(gen.values()) == {"proposed"} and results["fresh"] == "validated"
          and all(results[k]["status"] == "rejected" for k in ("source_grew", "protection_changed", "candidate_bytes_changed", "diff_changed"))
          and all(v["rc"] == 1 and v["persisted"] is False and v["native_approval_staged"] is False for v in refusals.values())
          and before == after)
    return {"passed": ok, "results": results,
            "apply_refused": sorted({f"{v['status']}/{v['persisted']}/{v['native_approval_staged']}" for v in refusals.values()}),
            "native_files_unchanged_across_apply_attempts": before == after}


@case("reconcile_isolated_from_concurrent_native_writer")
def concurrent_writer(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "concurrent")
    for i in range(5):
        pf.write_skill(root, f"live-{i}", f"live-{i}", pf.build_body_incident(3000))
    reconcile(home, root)
    stop = threading.Event()
    writes = {"ok": 0, "errors": 0}

    def native_learning():
        n = 0
        while not stop.is_set():
            target = root / "skills" / f"live-{n % 5}" / "SKILL.md"
            try:
                with open(target, "a", encoding="utf-8") as handle:
                    handle.write(f"\nLearned note {n}.\n")
                writes["ok"] += 1
            except OSError:
                writes["errors"] += 1
            n += 1
            time.sleep(0.002)

    thread = threading.Thread(target=native_learning)
    thread.start()
    codes = []
    try:
        for _ in range(8):
            codes.append(reconcile(home, root)["rc"])
    finally:
        stop.set()
        thread.join()
    ok = writes["errors"] == 0 and writes["ok"] > 20 and set(codes) <= {0, 3}
    return {"passed": ok, "native_writes_succeeded": writes["ok"], "native_write_errors": writes["errors"],
            "reconcile_exit_codes": sorted(set(codes))}


@case("unavailable_manager_never_blocks_native_writer")
def manager_down(base: Path) -> dict[str, Any]:
    home, root = new_profile(base, "down")
    pf.write_skill(root, "s", "s", pf.build_body_incident(2000))
    (root / "skill-manager").mkdir(mode=0o700)
    (root / "skill-manager" / "state").mkdir(mode=0o500)
    rec = reconcile(home, root)
    target = root / "skills" / "s" / "SKILL.md"
    before = target.read_bytes()
    target.write_bytes(before + b"\nNative learning continues.\n")
    return {"passed": rec["rc"] == 1 and target.read_bytes().endswith(b"continues.\n"),
            "reconcile_rc": rec["rc"], "native_write_after_manager_failure": True}


def run_all(base: Path, selected: Optional[list[str]] = None) -> dict[str, Any]:
    results = []
    for fn in CASES:
        if selected and fn.case_name not in selected:  # type: ignore[attr-defined]
            continue
        started = time.monotonic()
        try:
            record = fn(base)
        except Exception as exc:  # a harness fault is a failed case, never a silent pass
            record = {"passed": False, "harness_error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        record["case"] = fn.case_name  # type: ignore[attr-defined]
        record["duration_s"] = round(time.monotonic() - started, 2)
        results.append(record)
    return {"schema_version": 1, "cases": results, "passed": sum(1 for r in results if r["passed"]),
            "total": len(results), "hermes_required": False}


def main(argv: Optional[list[str]] = None) -> int:
    global MANAGER, SCALE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--manager", help="installed hermes-skill-manager executable (default: this checkout)")
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--only", nargs="*")
    args = parser.parse_args(argv)
    MANAGER, SCALE = args.manager, args.scale
    with tempfile.TemporaryDirectory(prefix="hsm009-recurring-") as tmp:
        report = run_all(Path(tmp), args.only)
    dump_json(Path(args.out), report)
    print(f"recurring qualification: {report['passed']}/{report['total']} cases passed")
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
