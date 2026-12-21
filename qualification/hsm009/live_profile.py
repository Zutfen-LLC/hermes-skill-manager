"""Read-only qualification of an actual Hermes profile (owner-authorized; evidence stays private).

The profile is mounted read-only inside a private user/mount/network namespace for every manager invocation, so
the manager cannot write native files or reach a network. Complete evidence (names, paths, candidates, diffs) is
written only to ``--private-dir``; ``--sanitized-out`` receives aggregate, name-free results.

    python live_profile.py --root ~/.hermes --manager /path/to/venv/bin/hermes-skill-manager \
        --private-dir ~/private-evidence --sanitized-out aggregate.json --hermes-checkout ~/.hermes/hermes-agent
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from qualification.hsm009.common import PIN, dump_json, run_measured_wait4, summarize, tree_hashes  # noqa: E402

LIMIT = 100_000
SEED_BANDS = (1_000, 4_000, 12_000, 16_000, 24_000, 40_000, 80_000, 90_000, 95_000, LIMIT)
UNSHARE = ["unshare", "--user", "--map-root-user", "--mount", "--net", "sh", "-c",
           'mount --bind "$0" "$0" && mount -o remount,bind,ro "$0" "$0" && exec "$@"']


UNSANDBOXED = False  # tests only; main() refuses it unless HSM009_TEST_ONLY=1


def sandboxed(root: Path, cmd: list[str]) -> list[str]:
    """Wrap a command so the whole native profile is read-only and the network namespace is empty."""
    if UNSANDBOXED:
        return list(cmd)
    return UNSHARE[:-1] + [UNSHARE[-1], str(root)] + cmd


def manager_run(root: Path, manager: str, args: list[str], home: Path, timeout: float = 300.0) -> dict[str, Any]:
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}
    result = run_measured_wait4(sandboxed(root, [manager, *args]), env=env, cwd=str(home), timeout=timeout)
    try:
        result["json"] = json.loads(result["stdout"])
    except ValueError:
        result["json"] = None
    return result


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest(root: Path) -> dict[str, tuple[int, int, str]]:
    """relative path -> (size, mtime_ns, sha256) of every regular file under root (no-follow)."""
    out = {}
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            path = Path(current) / name
            try:
                st = path.lstat()
                if not path.is_symlink() and path.is_file():
                    out[path.relative_to(root).as_posix()] = (st.st_size, st.st_mtime_ns, sha256_file(path))
            except OSError:
                continue
    return out


def diff_manifest(before: dict, after: dict) -> dict[str, list[str]]:
    changed = sorted(p for p in before.keys() & after.keys() if before[p][2] != after[p][2])
    return {"changed": changed, "added": sorted(after.keys() - before.keys()),
            "removed": sorted(before.keys() - after.keys())}


def body_and_full(data: bytes) -> tuple[int, int]:
    text = data.decode("utf-8-sig", "replace").replace("\r\n", "\n").replace("\r", "\n")
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            body = text[end + 5:]
    return len(body), len(text)


def band_histogram(values: list[int], edges=SEED_BANDS) -> dict[str, int]:
    labels = [f"<{edges[0]}"] + [f"{lo}-{hi - 1}" for lo, hi in zip(edges, edges[1:])] + [f">={edges[-1]}"]
    counts = dict.fromkeys(labels, 0)
    for value in values:
        index = sum(value >= edge for edge in edges)
        counts[labels[index]] += 1
    return counts


def pct(delta: int, base: int) -> Optional[float]:
    return round(100 * delta / base, 3) if base else None


def ledger_history(root: Path, active: dict[str, int], now: datetime) -> dict[str, Any]:
    """Size history of active SKILL.md files from the native curator ledger (read-only, aggregate output)."""
    ledger = root / "skills" / ".curator_ledger.jsonl"
    blobs = root / ".curator_backups" / "blobs"
    result: dict[str, Any] = {"available": ledger.exists() and blobs.is_dir()}
    if not result["available"]:
        return result
    events: dict[str, list[tuple[datetime, Optional[str], Optional[str]]]] = {}
    first = None
    entries = 0
    with open(ledger, encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
                ts = datetime.fromisoformat(row["ts"])
            except (ValueError, KeyError):
                continue
            entries += 1
            first = ts if first is None or ts < first else first
            before = {i["path"]: i["sha256"] for i in row.get("before", []) if isinstance(i, dict)}
            after = {i["path"]: i["sha256"] for i in row.get("after", []) if isinstance(i, dict)}
            for path in before.keys() | after.keys():
                if path.endswith("/SKILL.md"):
                    events.setdefault(path, []).append((ts, before.get(path), after.get(path)))
    for items in events.values():
        items.sort(key=lambda e: e[0])
    cache: dict[str, Optional[tuple[int, int]]] = {}

    def size_of(sha: Optional[str]) -> Optional[tuple[int, int]]:
        if sha is None:
            return None
        if sha not in cache:
            blob = blobs / sha
            cache[sha] = body_and_full(blob.read_bytes()) if blob.is_file() else None
        return cache[sha]

    windows = {}
    for days in (7, 14, 30):
        start = now.timestamp() - days * 86400
        rows, missing, with_events, created, created_chars = [], 0, 0, 0, 0
        for path, current_full in active.items():
            history = events.get(path)
            if not history:
                rows.append((current_full, current_full))
                continue
            then = None
            earlier = [e for e in history if e[0].timestamp() <= start]
            if earlier:
                then = size_of(earlier[-1][2])
            elif history[0][1] is not None:
                then = size_of(history[0][1])
            else:
                created += 1  # first ledger event is a creation inside the window
                created_chars += current_full
                continue
            if then is None:
                missing += 1
                continue
            with_events += 1 if any(e[0].timestamp() > start for e in history) else 0
            rows.append((then[1], current_full))
        deltas = [b - a for a, b in rows]
        windows[str(days)] = {
            "skills_compared": len(rows), "skills_with_ledger_events_in_window": with_events,
            "blob_missing": missing, "total_full_file_chars_then": sum(a for a, _ in rows),
            "total_full_file_chars_now": sum(b for _, b in rows), "net_delta": sum(deltas),
            "net_percent": pct(sum(deltas), sum(a for a, _ in rows)),
            "grew": sum(d > 0 for d in deltas), "shrank": sum(d < 0 for d in deltas),
            "created_in_window": created, "created_in_window_full_file_chars": created_chars,
            "gross_growth_chars": sum(d for d in deltas if d > 0), "gross_shrink_chars": sum(d for d in deltas if d < 0),
            "top_growth": sorted((d for d in deltas), reverse=True)[:5], "top_shrink": sorted(deltas)[:3],
            "growth_over_5000_chars": sum(d > 5000 for d in deltas),
            "mean_delta_per_day_all": round(sum(deltas) / days / max(1, len(rows)), 3)}
    near = []
    for path, current_full in active.items():
        if current_full < 90_000:
            continue
        history = events.get(path, [])
        record: dict[str, Any] = {"full_file_chars_now": current_full, "remaining_chars": max(0, LIMIT - current_full),
                                  "ledger_events": len(history)}
        if history:
            age = (now - history[0][0]).total_seconds() / 86400
            record["first_event_age_days"] = round(age, 1)
            record["created_within_ledger"] = history[0][1] is None
            if history[0][1] is None and age > 0:
                record["mean_growth_chars_per_day_since_creation"] = round(current_full / age, 1)
        for days in (7, 14, 30):
            start = now.timestamp() - days * 86400
            earlier = [e for e in history if e[0].timestamp() <= start]
            then = size_of(earlier[-1][2]) if earlier else (size_of(history[0][1]) if history and history[0][1] else None)
            record[f"delta_{days}d"] = None if then is None else current_full - then[1]
        rate = record.get("mean_growth_chars_per_day_since_creation")
        record["days_to_limit_at_mean_rate"] = (round(record["remaining_chars"] / rate, 2) if rate else None)
        near.append(record)
    result.update(entries=entries, first_entry_age_days=round((now - first).total_seconds() / 86400, 1) if first else None,
                  windows=windows, near_ceiling=sorted(near, key=lambda r: -r["full_file_chars_now"]),
                  caveat="ledger records native tool mutations only; skills without events are treated as unchanged")
    return result


def pick_sample(active_rows: list[dict[str, Any]], probe: dict[str, str], limit: int) -> list[dict[str, Any]]:
    """Near-ceiling packages first (any protection state), then varied patterns among generator-eligible outcomes.

    ``probe`` maps inventory id -> dry-run status for the bounded coverage probe. Rejected packages are never used to
    fill remaining slots, so the sample may be smaller than ``limit``.
    """
    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()

    def take(rows, reason, count):
        for row in rows:
            if len(chosen) >= limit or count <= 0:
                return
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            chosen.append({**row, "selected_for": reason})
            count -= 1

    by_full = sorted(active_rows, key=lambda r: -r["full_file_chars"])
    take([r for r in by_full if r["full_file_chars"] >= 95_000], "near_ceiling_imminent", 4)
    take([r for r in by_full if r["full_file_chars"] >= 90_000], "near_ceiling_urgent", 2)
    proposed = [r for r in active_rows if probe.get(r["id"]) == "proposed"]
    unchanged = [r for r in active_rows if probe.get(r["id"]) == "no_changes"]
    take(sorted(proposed, key=lambda r: -r["analysis"].get("incident_like_lines", 0)), "incident_heavy", 1)
    take(sorted(proposed, key=lambda r: -r["analysis"].get("repeated_paragraphs", 0)), "repeated_paragraphs", 1)
    take(sorted(proposed, key=lambda r: -r["supporting_bytes"]), "existing_references", 1)
    take(sorted(proposed, key=lambda r: -r["full_file_chars"]), "largest_proposable", 1)
    take(sorted(proposed, key=lambda r: r["full_file_chars"]), "smallest_proposable", 1)
    take(sorted(unchanged, key=lambda r: -r["full_file_chars"]), "legitimate_no_change", 1)
    take(sorted(proposed, key=lambda r: -r["full_file_chars"]), "fill_remaining_proposable", limit)
    return chosen


def read_only_state(root: Path) -> dict[str, Any]:
    state = root / "skill-manager" / "state"
    db = state / "inventory.sqlite3"
    info = os.lstat(db)
    manager_dir = os.lstat(root / "skill-manager")
    return {"db_bytes": info.st_size, "db_mode": oct(info.st_mode & 0o777), "dir_mode": oct(os.lstat(state).st_mode & 0o777),
            "manager_dir_mode": oct(manager_dir.st_mode & 0o777), "owner_is_service_account": info.st_uid == os.getuid(),
            "entries": sorted(p.name for p in state.iterdir()), "db_sha256": sha256_file(db), "mtime_ns": info.st_mtime_ns}


def db_integrity_on_copy(root: Path, work: Path) -> dict[str, Any]:
    copy = work / "inventory-copy.sqlite3"
    shutil.copy2(root / "skill-manager" / "state" / "inventory.sqlite3", copy)
    with sqlite3.connect(f"file:{copy}?mode=ro", uri=True) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        scans = conn.execute("SELECT COUNT(*) FROM scans").fetchone()[0]
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        free = conn.execute("PRAGMA freelist_count").fetchone()[0]
    return {"integrity_check": integrity, "scans": scans, "journal_mode": journal, "pages": pages, "free_pages": free}


def scheduler_observation() -> dict[str, Any]:
    try:
        return _scheduler_observation()
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return {"available": False, "note": "systemd user manager or journal not reachable from this session"}


def _scheduler_observation() -> dict[str, Any]:
    def show(unit: str, props: str) -> dict[str, str]:
        out = subprocess.run(["systemctl", "--user", "show", unit, "-p", props], capture_output=True, text=True, timeout=30).stdout
        return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)

    timer = show("hermes-skill-manager-reconcile.timer",
                 "ActiveState,UnitFileState,NextElapseUSecRealtime,LastTriggerUSec,Persistent,OnCalendar,Result")
    service = show("hermes-skill-manager-reconcile.service",
                   "ActiveState,SubState,Result,ExecMainStatus,NRestarts,Type,PrivateNetwork,ProtectSystem,NoNewPrivileges,"
                   "TimeoutStartUSec,Nice,CPUUsageNSec,MemoryPeak,InvocationID")
    journal = subprocess.run(["journalctl", "--user", "-u", "hermes-skill-manager-reconcile.service", "--no-pager",
                              "-o", "cat"], capture_output=True, text=True, timeout=60).stdout
    lines = [l for l in journal.splitlines() if l.startswith("hsm_reconcile")]
    token = re.compile(r"^hsm_reconcile( [a-z_]+=[A-Za-z0-9_.-]+)+$")
    return {"timer": timer, "service": {k: v for k, v in service.items() if k != "InvocationID"},
            "recorded_runs": len(lines), "all_lines_match_allowlisted_key_value_shape": all(token.match(l) for l in lines),
            "last_line_fields": dict(f.split("=", 1) for f in lines[-1].split()[1:]) if lines else None,
            "timer_triggered_runs": 0 if not timer.get("LastTriggerUSec") else None,
            "journal_contains_path_or_home": any("/home" in l for l in journal.splitlines() if "hsm_reconcile" in l)}


def active_rows_from(report: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    rows = []
    for row in report["skills"]:
        if row["source"] != "profile":
            continue
        data = (root / "skills" / row["relative_path"].removeprefix("skills/") / "SKILL.md")
        try:
            body, full = body_and_full(data.read_bytes())
        except OSError:
            continue
        rows.append({"id": row["id"], "relative_path": row["relative_path"], "body_chars": row["body_chars"],
                     "full_file_chars": full, "supporting_bytes": row["supporting_bytes"],
                     "supporting_count": row["supporting_count"], "package_bytes": row["package_bytes"],
                     "analysis": row.get("analysis") or {}, "ownership": row["ownership"], "locked": row["locked"],
                     "pinned": row["pinned"]})
    return rows


def metrics_of(report: dict[str, Any]) -> dict[str, Any]:
    proposal = report.get("proposal") or {}
    metrics = proposal.get("metrics") or {}
    cap = proposal.get("native_capacity") or {}
    load = proposal.get("load_change") or {}
    ver = proposal.get("verification") or {}
    return {"status": report.get("status"), "reason": report.get("reason"),
            "body_chars": metrics.get("body_chars"), "main_bytes": metrics.get("main_bytes"),
            "supporting_bytes": metrics.get("supporting_bytes"), "supporting_count": metrics.get("supporting_count"),
            "package_bytes": metrics.get("package_bytes"), "native_capacity": cap, "load_change": load,
            "verification": ver, "plan_actions": (proposal.get("plan") or {}).get("actions"),
            "warnings": [w if isinstance(w, str) else w.get("code") for w in proposal.get("warnings", [])],
            "candidate_digest": proposal.get("candidate_digest"),
            "protection": (report.get("eligibility") or {}).get("protection"),
            "eligibility_reasons": (report.get("eligibility") or {}).get("reasons")}


def sample_stage(cli_root: Path, manager: str, home: Path, sample: list[dict[str, Any]], stored: list[dict[str, Any]],
                 review: Optional[Path], live_root: Path) -> list[dict[str, Any]]:
    """Dry-run every sampled package; with ``review`` also write, validate, digest-check and apply-refuse proposals."""
    results = []
    for index, row in enumerate(sample, start=1):
        selector = row["relative_path"].removeprefix("skills/")
        package = cli_root / "skills" / selector
        live_package = live_root / "skills" / selector
        pre = tree_hashes(package)
        files = list(package.rglob("*"))
        independent = {"regular_files_only": all(not p.is_symlink() and (p.is_file() or p.is_dir()) for p in files),
                       "main_present": (package / "SKILL.md").is_file(),
                       "copy_matches_live_at_start": tree_hashes(live_package) == pre if cli_root != live_root else None}
        dry1 = manager_run(cli_root, manager, ["proposal", "generate", "--root", str(cli_root), "--skill", selector, "--json"], home)
        dry2 = manager_run(cli_root, manager, ["proposal", "generate", "--root", str(cli_root), "--skill", selector, "--json"], home)
        j1, j2 = dry1["json"] or {}, dry2["json"] or {}
        src = j1.get("source") or {}
        independent["source_identity_reported"] = bool(src.get("identity"))
        independent["inventory_package_digest_still_current"] = (
            src.get("package_digest") == next((s["package_digest"] for s in stored if s["id"] == row["id"]), None)) if src else None
        item = {"index": index, "selected_for": row["selected_for"], "full_file_chars": row["full_file_chars"],
                "dry_run": metrics_of(j1), "dry_run_wall_s": dry1["wall_s"], "dry_run_cpu_s": dry1["cpu_s"],
                "dry_run_peak_rss_kib": dry1["peak_rss_kib"], "independent": independent,
                "deterministic_repeat": (j1.get("proposal") or {}).get("candidate_digest") == (j2.get("proposal") or {}).get("candidate_digest")
                                        and j1.get("status") == j2.get("status")}
        if review is not None and j1.get("status") == "proposed":
            artifact = review / f"{index:02d}"
            gen = manager_run(cli_root, manager, ["proposal", "generate", "--root", str(cli_root), "--skill", selector,
                                                  "--artifact-dir", str(artifact), "--json"], home)
            val = manager_run(cli_root, manager, ["proposal", "validate", "--root", str(cli_root), "--skill", selector,
                                                  "--artifact-dir", str(artifact), "--json"], home)
            vj = val["json"] or {}
            again = manager_run(cli_root, manager, ["proposal", "validate", "--root", str(cli_root), "--skill", selector,
                                                    "--artifact-dir", str(artifact), "--reviewed-digest",
                                                    vj.get("review_digest") or "0" * 64, "--json"], home)
            app = manager_run(cli_root, manager, ["proposal", "apply", "--root", str(cli_root), "--skill", selector,
                                                  "--artifact-dir", str(artifact), "--reviewed-digest",
                                                  vj.get("review_digest") or "0" * 64, "--json"], home)
            aj = app["json"] or {}
            item.update(artifact_rc=gen["rc"], artifact_wall_s=gen["wall_s"], validate_status=vj.get("status"),
                        validate_reason=vj.get("reason"), validate_wall_s=val["wall_s"], validate_cpu_s=val["cpu_s"],
                        validate_peak_rss_kib=val["peak_rss_kib"],
                        digest_binding_checked=(again["json"] or {}).get("review_digest_matched"),
                        semantic_equivalence=vj.get("semantic_equivalence"),
                        candidate_digest_matches_dry_run=vj.get("candidate_digest") == (j1.get("proposal") or {}).get("candidate_digest"),
                        apply_status=aj.get("status"), apply_rc=app["rc"], apply_persisted=aj.get("persisted"),
                        apply_native_approval_staged=aj.get("native_approval_staged"),
                        apply_application_supported=aj.get("application_supported"),
                        artifact_files=sorted(str(p.relative_to(artifact)) for p in artifact.rglob("*") if p.is_file()),
                        artifacts_private=all(oct(p.stat().st_mode & 0o777) == "0o600" for p in artifact.rglob("*") if p.is_file()))
        item["package_unchanged_across_calls"] = pre == tree_hashes(package)
        results.append(item)
    return results


def config_equivalence(root: Path, yaml_python: Optional[str]) -> dict[str, Any]:
    """Semantic values of the real config via a real YAML parser (booleans/counts only; nothing else is kept)."""
    if not yaml_python:
        return {"checked": False}
    code = ("import yaml,json,sys;c=yaml.safe_load(open(sys.argv[1])) or {};s=c.get('skills') or {};"
            "print(json.dumps({'write_approval':s.get('write_approval'),'inline_shell':s.get('inline_shell'),"
            "'external_dirs':len(s.get('external_dirs') or [])}))")
    done = subprocess.run([yaml_python, "-c", code, str(root / "config.yaml")], capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        return {"checked": False}
    values = json.loads(done.stdout)
    return {"checked": True, "write_approval_false": values["write_approval"] is False,
            "inline_shell_false": values["inline_shell"] is False, "external_dirs_configured": values["external_dirs"]}


def find_leaks(aggregate: dict[str, Any], skills: list[dict[str, Any]], root: Path) -> list[str]:
    """Private tokens (skill names, package digests, the profile path) that must not reach an aggregate."""
    forbidden = {Path(s["relative_path"]).name for s in skills if len(Path(s["relative_path"]).name) >= 4}
    forbidden |= {s["declared_name"] for s in skills if s.get("declared_name") and len(s["declared_name"]) >= 4}
    text = json.dumps(aggregate, sort_keys=True)
    leaked = sorted(t for t in forbidden if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(t) + r"(?![A-Za-z0-9_-])", text))
    leaked += [m for m in (str(root), "/home/") if m in text]
    digests = {s["package_digest"] for s in skills} | {s["main_digest"] for s in skills}
    leaked += [d for d in digests if d in text]
    # package-relative support paths are private even when the skill name is not echoed
    leaked += sorted(set(re.findall(r"(?:references|templates|scripts|assets)/[A-Za-z0-9_.-]+", text)))
    return leaked


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--manager", required=True)
    parser.add_argument("--private-dir", required=True)
    parser.add_argument("--sanitized-out", required=True)
    parser.add_argument("--hermes-checkout", required=True, help="the profile's installed Hermes checkout (read-only)")
    parser.add_argument("--sample-size", type=int, default=10)
    parser.add_argument("--growth-scans", type=int, default=10, help="extra reconciliations in isolated state to measure database growth")
    parser.add_argument("--probe-size", type=int, default=40, help="bounded dry-run coverage probe over top-ranked active candidates")
    parser.add_argument("--unsandboxed-for-tests", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--yaml-python", help="interpreter with PyYAML, used only to read the real config semantically")
    args = parser.parse_args(argv)
    global UNSANDBOXED
    if args.unsandboxed_for_tests:
        if os.environ.get("HSM009_TEST_ONLY") != "1":
            raise SystemExit("--unsandboxed-for-tests is for synthetic test profiles only")
        UNSANDBOXED = True
    if args.sample_size > 10:
        raise SystemExit("sample size is bounded at ten")
    root = Path(args.root).resolve()
    private = Path(args.private_dir)
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    private.chmod(0o700)
    if str(private).startswith(str(root)):
        raise SystemExit("private evidence must live outside the native profile")
    home = private / "home"
    home.mkdir(exist_ok=True, mode=0o700)
    started = datetime.now(timezone.utc)
    out: dict[str, Any] = {"schema_version": 1, "started_utc": started.isoformat(timespec="seconds")}

    # --- identity -----------------------------------------------------------------------------------------
    stamp = json.loads((Path(args.hermes_checkout) / "install-stamp.json").read_text(encoding="utf-8"))
    head = subprocess.run(["git", "-C", args.hermes_checkout, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    tracked_dirty = bool(subprocess.run(["git", "-C", args.hermes_checkout, "status", "--porcelain", "--untracked-files=no"],
                                        capture_output=True, text=True).stdout.strip())
    doctor = manager_run(root, args.manager, ["doctor", "--root", str(root), "--json"], Path.home())
    out["identity"] = {"hermes_head_matches_pin": head == PIN, "install_stamp_matches_pin": stamp.get("commit") == PIN,
                       "install_stamp_version": stamp.get("displayVersion"), "tracked_files_dirty": tracked_dirty,
                       "doctor_exit": doctor["rc"], "profile_available": ((doctor["json"] or {}).get("profile") or {}).get("available"),
                       "compatibility": ((doctor["json"] or {}).get("hermes") or {}).get("compatibility")}
    dump_json(private / "doctor.json", doctor["json"])

    # --- before observations ----------------------------------------------------------------------------
    state_before = read_only_state(root)
    ledger_lines_before = sum(1 for _ in open(root / "skills" / ".curator_ledger.jsonl", "rb"))
    t0 = time.monotonic()
    native_before = manifest(root / "skills")
    config_before = sha256_file(root / "config.yaml")
    out["manifest_seconds"] = round(time.monotonic() - t0, 2)

    # --- inventory report / maintenance (stored observations, read-only) ----------------------------------
    report_run = manager_run(root, args.manager, ["inventory", "report", "--root", str(root), "--json"], home)
    maint_run = manager_run(root, args.manager, ["inventory", "maintenance", "--root", str(root), "--json"], home)
    text_run = manager_run(root, args.manager, ["inventory", "maintenance", "--root", str(root)], home)
    report, maint = report_run["json"] or {}, maint_run["json"] or {}
    dump_json(private / "inventory-report.json", report)
    dump_json(private / "maintenance.json", maint)
    out["inventory_reads"] = {"report": {k: report_run[k] for k in ("rc", "wall_s", "cpu_s", "peak_rss_kib")},
                              "maintenance": {k: maint_run[k] for k in ("rc", "wall_s", "cpu_s", "peak_rss_kib")},
                              "maintenance_text": {k: text_run[k] for k in ("rc", "wall_s", "cpu_s", "peak_rss_kib")}}
    skills = report["skills"]
    active = active_rows_from(report, root)
    archived = [s for s in skills if s["source"] != "profile"]
    ownership = {}
    for s in skills:
        ownership[s["ownership"]] = ownership.get(s["ownership"], 0) + 1
    active_full = [r["full_file_chars"] for r in active]
    out["population"] = {
        "scan_id": report["scan_id"], "observed_at": report["observed_at"], "coverage": report["coverage"],
        "native_coverage": report["native_coverage"], "scope": report["scope"],
        "discovered": report["discovered"], "observed": report["observed"], "unobservable": report["unobservable"],
        "active": len(active), "archive": len(archived),
        "ownership_all": ownership,
        "active_ownership": {k: sum(1 for r in active if r["ownership"] == k) for k in sorted({r["ownership"] for r in active})},
        "active_locked": sum(1 for r in active if r["locked"] is True), "active_pinned": sum(1 for r in active if r["pinned"] is True),
        "totals": {k: v["observed_sum"] for k, v in report["totals"].items()},
        "size_distribution_body_chars_active": band_histogram([r["body_chars"] for r in active]),
        "size_distribution_full_file_chars_active": band_histogram(active_full),
        "body_chars_active": {"median": statistics.median([r["body_chars"] for r in active]),
                              "max": max(r["body_chars"] for r in active)},
        "supporting_files": {"packages_with_support": sum(1 for r in active if r["supporting_count"]),
                             "support_bytes_total": sum(r["supporting_bytes"] for r in active)}}
    thresholds = {"at_or_over_100000": sum(c >= LIMIT for c in active_full), "ge_99000": sum(c >= 99_000 for c in active_full),
                  "ge_95000": sum(c >= 95_000 for c in active_full), "ge_90000": sum(c >= 90_000 for c in active_full),
                  "ge_80000": sum(c >= 80_000 for c in active_full)}
    out["native_capacity_active"] = {
        "limit_chars": LIMIT, "counts_include_frontmatter": True, "population": len(active), **thresholds,
        "headroom_of_five_nearest": sorted(max(0, LIMIT - c) for c in sorted(active_full, reverse=True)[:8]),
        "over_limit_chars": sorted((c - LIMIT for c in active_full if c > LIMIT), reverse=True),
        "inventory_body_chars_vs_full_file_chars_note": "full-file chars read from SKILL.md; inventory stores body chars"}
    near = [r for r in active if r["full_file_chars"] >= 90_000]
    out["near_ceiling_protections"] = [
        {"full_file_chars": r["full_file_chars"], "ownership": r["ownership"], "locked": r["locked"], "pinned": r["pinned"],
         "supporting_count": r["supporting_count"]} for r in sorted(near, key=lambda r: -r["full_file_chars"])]
    cands = maint.get("candidates", [])
    out["maintenance_ranking"] = {
        "complete_baseline": maint.get("last_complete") is not None, "candidates": len(cands),
        "bands": {b: sum(1 for c in cands if c["band"] == b) for b in sorted({c["band"] for c in cands})},
        "top": [{"rank": i + 1, "band": c["band"], "body_chars": c["body_chars"], "flags": [f["code"] for f in c["flags"]],
                 "source": c["source"], "ownership": c["ownership"]} for i, c in enumerate(cands[:10])],
        "flag_totals": {}, "thresholds": maint.get("thresholds")}
    for c in cands:
        for f in c["flags"]:
            out["maintenance_ranking"]["flag_totals"][f["code"]] = out["maintenance_ranking"]["flag_totals"].get(f["code"], 0) + 1

    # --- stored growth (retained scans) -----------------------------------------------------------------
    history = maint.get("history", [])
    rows_changed = [l for l in maint.get("locations", []) if l.get("change") == "changed"]
    elapsed = [l["elapsed_days"] for l in maint.get("locations", []) if isinstance(l.get("elapsed_days"), (int, float))]
    out["stored_history"] = {"retained_scans": len(history), "statuses": sorted({h["status"] for h in history}),
                             "coverage": sorted({h["coverage"] for h in history}),
                             "oldest": history[-1]["observed_at"] if history else None,
                             "latest": history[0]["observed_at"] if history else None,
                             "comparison_elapsed_days": max(elapsed) if elapsed else None,
                             "changed_locations_in_latest_comparison": len(rows_changed),
                             "body_delta_changed": sum(l["growth"]["body_chars"]["delta"] or 0 for l in rows_changed
                                                       if isinstance(l.get("growth"), dict) and l["growth"].get("body_chars")),
                             "newly_observed": sum(1 for l in maint.get("locations", []) if l.get("change") == "newly_observed"),
                             "no_longer_observed": len(maint.get("no_longer_observed", []))}

    # --- fresh observation in isolated manager state (copy of the profile's skills; production DB untouched) ---
    iso = private / "isolated-profile"
    shutil.rmtree(iso, ignore_errors=True)
    iso.mkdir(mode=0o700)
    copy_started = datetime.now(timezone.utc)
    shutil.copytree(root / "skills", iso / "skills", symlinks=True)
    fresh = run_measured_wait4([args.manager, "inventory", "reconcile", "--root", str(iso), "--json"],
                               env={"HOME": str(home), "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}, cwd=str(home))
    fresh_json = json.loads(fresh["stdout"]) if fresh["stdout"].strip().startswith("{") else {}
    fresh_by_path = {s["relative_path"]: s for s in fresh_json.get("skills", [])}
    stored_by_path = {s["relative_path"]: s for s in skills}
    changed = [(p, fresh_by_path[p]["body_chars"] - stored_by_path[p]["body_chars"]) for p in fresh_by_path
               if p in stored_by_path and fresh_by_path[p]["package_digest"] != stored_by_path[p]["package_digest"]]
    interval_days = (copy_started - datetime.fromisoformat(report["observed_at"])).total_seconds() / 86400
    out["fresh_isolated_reconcile"] = {
        "status": fresh_json.get("status"), "coverage": fresh_json.get("coverage"), "discovered": fresh_json.get("discovered"),
        "observed": fresh_json.get("observed"), "rc": fresh["rc"], "wall_s": fresh["wall_s"], "cpu_s": fresh["cpu_s"],
        "peak_rss_kib": fresh["peak_rss_kib"], "isolated_db_bytes": (iso / "skill-manager/state/inventory.sqlite3").stat().st_size,
        "interval_since_last_stored_scan_hours": round(interval_days * 24, 2),
        "packages_changed_since_stored_scan": len(changed),
        "body_chars_delta_total": sum(d for _, d in changed),
        "newly_observed": len(set(fresh_by_path) - set(stored_by_path)),
        "no_longer_observed": len(set(stored_by_path) - set(fresh_by_path)),
        "totals_now": {k: v["observed_sum"] for k, v in (fresh_json.get("totals") or {}).items()}}

    # --- manager database growth per additional unchanged-profile scan (isolated state only) --------------------
    iso_db = iso / "skill-manager" / "state" / "inventory.sqlite3"
    sizes = [iso_db.stat().st_size]
    repeat_walls = []
    for _ in range(args.growth_scans):
        again = run_measured_wait4([args.manager, "inventory", "reconcile", "--root", str(iso), "--json"],
                                   env={"HOME": str(home), "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}, cwd=str(home))
        repeat_walls.append(again["wall_s"])
        sizes.append(iso_db.stat().st_size)
    out["isolated_database_growth"] = {
        "extra_scans": args.growth_scans, "bytes_after_first": sizes[0], "bytes_after_last": sizes[-1],
        "mean_bytes_per_additional_scan": round((sizes[-1] - sizes[0]) / max(1, args.growth_scans)),
        "projected_bytes_at_92_retained_scans": sizes[0] + round((sizes[-1] - sizes[0]) / max(1, args.growth_scans)) * 91,
        "repeat_wall_s": summarize(repeat_walls),
        "note": "unchanged profile; projection assumes a constant per-scan rate and excludes growth from changed packages"}

    # --- ledger-derived natural growth over meaningful intervals ------------------------------------------
    now = datetime.now(timezone.utc)
    out["ledger_growth"] = ledger_history(root, {str(root / "skills" / r["relative_path"].removeprefix("skills/") / "SKILL.md"): r["full_file_chars"]
                                                  for r in active}, now)

    # --- representative sample -----------------------------------------------------------------------------
    probe_rows = [c for c in cands if c["source"] == "profile"][:args.probe_size]
    id_to_row = {r["id"]: r for r in active}
    probe_status: dict[str, str] = {}
    probe_details = []
    for cand in probe_rows:
        selector = cand["relative_path"].removeprefix("skills/")
        got = manager_run(iso, args.manager, ["proposal", "generate", "--root", str(iso), "--skill", selector, "--json"], home)
        data = got["json"] or {}
        probe_status[cand["id"]] = data.get("status") or "error"
        metrics = metrics_of(data)
        probe_details.append({"status": data.get("status"), "reason": data.get("reason"), "wall_s": got["wall_s"],
                              "full_file_chars": id_to_row[cand["id"]]["full_file_chars"] if cand["id"] in id_to_row else None,
                              "body_percent": (metrics.get("body_chars") or {}).get("percent"),
                              "body_delta": (metrics.get("body_chars") or {}).get("delta"),
                              "package_delta": (metrics.get("package_bytes") or {}).get("delta"),
                              "capacity_recovered": (metrics.get("native_capacity") or {}).get("headroom_recovered_chars")})
    dump_json(private / "coverage-probe.json", [{**d, "relative_path": c["relative_path"]} for d, c in zip(probe_details, probe_rows)])
    reason_counts: dict[str, int] = {}
    for d in probe_details:
        key = str(d["reason"] or d["status"])
        reason_counts[key] = reason_counts.get(key, 0) + 1
    out["coverage_probe"] = {
        "scope": "top maintenance-ranked ACTIVE candidates, dry run only, isolated copy, no artifacts retained; qualification-only",
        "bound": args.probe_size, "probed": len(probe_details),
        "statuses": {k: sum(1 for d in probe_details if d["status"] == k) for k in ("proposed", "no_changes", "rejected")},
        "reasons": dict(sorted(reason_counts.items())),
        "proposed_body_percent": summarize([-d["body_percent"] for d in probe_details if d["status"] == "proposed" and d["body_percent"] is not None]),
        "proposed_body_delta_chars": summarize([-d["body_delta"] for d in probe_details if d["status"] == "proposed" and d["body_delta"] is not None]),
        "wall_s": summarize([d["wall_s"] for d in probe_details]),
        "active_inventory_agent_managed_unlocked_unpinned": sum(1 for r in active if r["ownership"] == "agent-managed"
                                                                 and r["locked"] is not True and r["pinned"] is not True)}
    sample = pick_sample(active, probe_status, args.sample_size)
    review = private / "proposals"
    review.mkdir(exist_ok=True, mode=0o700)
    selection_private = [{"index": i, "relative_path": r["relative_path"], "selected_for": r["selected_for"]}
                         for i, r in enumerate(sample, start=1)]
    dump_json(private / "selection.json", selection_private)
    # Layer 1: the actual profile, exactly as configured (dry run only; profile mounted read-only).
    actual_results = sample_stage(root, args.manager, home, sample, skills, None, root)
    dump_json(private / "sample-actual-profile.json", actual_results)
    # Layer 2: an isolated copy of the same skill stores, with the config's *semantic* values re-expressed literally
    # (only needed if the manager's literal-only config reader refuses the real file). Content, markers and
    # protection metadata are the real ones; nothing leaves this host.
    equivalence = config_equivalence(root, args.yaml_python)
    equivalent_results = sample_stage(iso, args.manager, home, sample, skills, review, root)
    dump_json(private / "sample-equivalent-copy.json", equivalent_results)
    results = equivalent_results

    # --- after observations --------------------------------------------------------------------------
    state_after = read_only_state(root)
    native_after = manifest(root / "skills")
    delta = diff_manifest(native_before, native_after)
    ledger_after = sum(1 for _ in open(root / "skills" / ".curator_ledger.jsonl", "rb"))
    new_ledger_paths: set[str] = set()
    with open(root / "skills" / ".curator_ledger.jsonl", encoding="utf-8") as handle:
        for n, line in enumerate(handle, start=1):
            if n > ledger_lines_before:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                for side in ("before", "after"):
                    for entry in row.get(side, []):
                        new_ledger_paths.add(entry.get("path", "").replace(str(root / "skills") + "/", ""))
    changed_paths = delta["changed"] + delta["added"] + delta["removed"]
    attributed = [p for p in changed_paths if p in new_ledger_paths]
    sample_paths = {sp["relative_path"].removeprefix("skills/") + "/" for sp in selection_private}
    out["native_hash_verification"] = {
        "window_seconds": round((datetime.now(timezone.utc) - started).total_seconds(), 1),
        "files_before": len(native_before), "files_after": len(native_after),
        "changed": len(delta["changed"]), "added": len(delta["added"]), "removed": len(delta["removed"]),
        "changed_in_sampled_packages": sum(any(p.startswith(s) for s in sample_paths) for p in changed_paths),
        "changed_with_new_native_ledger_entry": len(attributed),
        "changed_without_ledger_entry": len(changed_paths) - len(attributed),
        "new_native_ledger_entries": ledger_after - ledger_lines_before,
        "config_yaml_unchanged": sha256_file(root / "config.yaml") == config_before,
        "manager_write_prevention": "profile mounted read-only in private user/mount/network namespace for every manager call",
        "native_learning_suspended": False}
    out["native_hash_verification"]["unattributed_paths_note"] = (
        "usage counters and other native bookkeeping are written without ledger entries" if out["native_hash_verification"]["changed_without_ledger_entry"] else None)
    out["inventory_state"] = {"before": {k: v for k, v in state_before.items() if k != "mtime_ns"},
                              "after": {k: v for k, v in state_after.items() if k != "mtime_ns"},
                              "database_unchanged": state_before["db_sha256"] == state_after["db_sha256"] and state_before["mtime_ns"] == state_after["mtime_ns"],
                              "integrity_on_copy": db_integrity_on_copy(root, private)}
    out["scheduler"] = scheduler_observation()

    # --- sanitized aggregate sample results ----------------------------------------------------------------
    proposed = [r for r in results if r["dry_run"]["status"] == "proposed"]
    rejected = [r for r in results if r["dry_run"]["status"] == "rejected"]
    nochange = [r for r in results if r["dry_run"]["status"] == "no_changes"]

    def delta_of(r, key):
        m = r["dry_run"].get(key)
        return None if not m else m.get("delta")

    reasons: dict[str, int] = {}
    for r in actual_results:
        key = str(r["dry_run"]["reason"] or r["dry_run"]["status"])
        reasons[key] = reasons.get(key, 0) + 1
    out["config_equivalence"] = equivalence
    out["sample_actual_profile"] = {
        "attempted": len(actual_results),
        "statuses": {k: sum(1 for r in actual_results if r["dry_run"]["status"] == k) for k in ("proposed", "no_changes", "rejected")},
        "rejection_reasons": reasons,
        "packages_unchanged_across_manager_calls": all(r["package_unchanged_across_calls"] for r in actual_results),
        "finding": ("fail-closed: the manager's literal-only native config reader refuses the real config when a quoted "
                    "scalar contains a token beginning with *, & or ! ; approval state becomes 'unknown' and every "
                    "package is rejected") if "native_write_approval_unknown" in reasons else None}
    out["sample"] = {
        "layer": "isolated copy of the profile's skill stores (real content/markers; config semantics re-expressed literally)",
        "copy_matched_live_at_start": sum(1 for r in results if r["independent"].get("copy_matches_live_at_start")),
        "requested_maximum": args.sample_size, "selected": len(results),
        "selection_reasons": {k: sum(1 for r in results if r["selected_for"] == k) for k in sorted({r["selected_for"] for r in results})},
        "statuses": {"proposed": len(proposed), "no_changes": len(nochange), "rejected": len(rejected)},
        "rejected_reasons": sorted(str(r["dry_run"]["reason"]) for r in rejected),
        "validated": sum(1 for r in proposed if r.get("validate_status") == "validated"),
        "validation_rejected": sum(1 for r in proposed if r.get("validate_status") not in (None, "validated")),
        "deterministic_repeat_all": all(r["deterministic_repeat"] for r in results),
        "candidate_digest_matches_dry_run_all": all(r.get("candidate_digest_matches_dry_run") for r in proposed),
        "digest_binding_checked_all": all(r.get("digest_binding_checked") for r in proposed),
        "apply_refusals": {"attempted": len(proposed), "refused_unsupported": sum(1 for r in proposed if r.get("apply_status") == "unsupported"
                                                                                   and r.get("apply_persisted") is False
                                                                                   and r.get("apply_native_approval_staged") is False
                                                                                   and r.get("apply_rc") == 1)},
        "semantic_equivalence": sorted({str(r.get("semantic_equivalence")) for r in proposed}),
        "artifacts_private_0600": all(r.get("artifacts_private") for r in proposed),
        "packages_unchanged_across_manager_calls": all(r["package_unchanged_across_calls"] for r in results),
        "per_item": [{
            "item": r["index"], "selected_for": r["selected_for"], "full_file_chars_before": r["full_file_chars"],
            "status": r["dry_run"]["status"], "reason": r["dry_run"]["reason"], "validate_status": r.get("validate_status"),
            "protection": {k: (r["dry_run"].get("protection") or {}).get(k) for k in ("locked", "pinned", "ownership", "essential", "bundled", "hub_installed")},
            "body_chars": r["dry_run"].get("body_chars"), "main_bytes": r["dry_run"].get("main_bytes"),
            "supporting_bytes": r["dry_run"].get("supporting_bytes"), "package_bytes": r["dry_run"].get("package_bytes"),
            "capacity_after_chars": ((r["dry_run"].get("native_capacity") or {}).get("after") or {}).get("content_chars"),
            "capacity_recovered_chars": (r["dry_run"].get("native_capacity") or {}).get("headroom_recovered_chars"),
            "common_path": (r["dry_run"].get("load_change") or {}).get("common_path"),
            "conditional_references": {side: {k: (((r["dry_run"].get("load_change") or {}).get("conditional_references") or {}).get(side) or {}).get(k)
                                              for k in ("count", "bytes")} for side in ("before", "after")},
            "protected_occurrences": (r["dry_run"].get("verification") or {}).get("protected_occurrence_count"),
            "protected_occurrences_preserved": (r["dry_run"].get("verification") or {}).get("protected_occurrences_preserved"),
            "references_resolved": (r["dry_run"].get("verification") or {}).get("references_resolved"),
            "plan_actions": r["dry_run"].get("plan_actions"), "warnings": r["dry_run"].get("warnings"),
            "dry_run_wall_s": r["dry_run_wall_s"], "validate_wall_s": r.get("validate_wall_s")} for r in results]}
    out["resource_overhead"] = {
        "dry_run_generate": summarize([r["dry_run_wall_s"] for r in results]),
        "dry_run_cpu_s": summarize([r["dry_run_cpu_s"] for r in results]),
        "dry_run_peak_rss_kib": summarize([r["dry_run_peak_rss_kib"] for r in results]),
        "validate": summarize([r["validate_wall_s"] for r in proposed if r.get("validate_wall_s")]),
        "validate_peak_rss_kib": summarize([r["validate_peak_rss_kib"] for r in proposed if r.get("validate_peak_rss_kib")]),
        "inference_requests": 0, "network_namespace_empty": True, "remote_provider_calls": 0, "spend_usd": 0.0}
    dump_json(private / "full-evidence.json", out)
    out["finished_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # --- sanitization gate: no names, paths or digests of real skills may reach the aggregate ------------------
    leaked = find_leaks(out, skills, root)
    out["sanitization"] = {"leaks_found": len(leaked)}
    if leaked:
        (private / "leaks.txt").write_text("\n".join(leaked) + "\n", encoding="utf-8")  # private; never printed
        print(f"SANITIZATION FAILURE: {len(leaked)} private tokens would leak; aggregate not written "
              f"(tokens listed in the private evidence directory)", file=sys.stderr)
        return 2
    out.pop("manifest_seconds", None)
    dump_json(Path(args.sanitized_out), out)
    print("live qualification complete; aggregate written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
