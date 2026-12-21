"""Render sanitized qualification evidence (JSON) into the Markdown summary published with the release candidate.

    python qualification/hsm009/report.py --synthetic S.json --recurring R.json --live L.json --guide G.json --out summary.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Optional


def fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    lines += ["| " + " | ".join(fmt(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def synthetic(d: dict[str, Any]) -> str:
    arms = d["arms"]
    out = ["## Synthetic repeated-learning pilot", "",
           f"{d['rounds']} scripted learning rounds over {len(d['skills'])} synthetic skills in five disposable profiles on pinned "
           f"Hermes `{d['pinned_hermes'][:12]}`. Identical scripted loopback inference in every arm.", ""]
    names = {"A": "A: native only", "B": "B: native + recurring read-only reconcile", "C_absent": "C: adapter absent",
             "C_enabled": "C: adapter enabled", "C_faulting": "C: adapter faulting (+ failing manager)"}
    pres = d["native_preservation"]
    out.append(table(["Arm", "Packages = arm A", "Usage metadata = arm A", "Per-round native outcomes = arm A", "Background-review learning persisted",
                      "Manager reconcile exit codes"],
                     [[names[a], pres["package_digests_equal_to_arm_A"][a], pres["usage_metadata_equal_to_arm_A"][a],
                       pres["per_round_native_outcomes_equal_to_arm_A"][a], pres["background_review_learning"][a]["persisted"],
                       (arms[a]["reconcile"] or {}).get("rc", "none run")] for a in arms]))
    out += ["", "### Inference, CPU and memory (scripted loopback only)", ""]
    out.append(table(["Arm", "Requests", "Prompt tokens (est.)", "Completion tokens (est.)", "Actual spend USD", "Native process CPU s",
                      "Native peak RSS MiB", "Worker wall s"],
                     [[names[a], arms[a]["inference"]["requests"], arms[a]["inference"]["prompt_tokens_estimated"],
                       arms[a]["inference"]["completion_tokens_estimated"], arms[a]["inference"]["actual_spend_usd"],
                       arms[a]["native_process"]["cpu_s"], arms[a]["native_process"]["peak_rss_kib"] / 1024,
                       arms[a]["worker_wall_s"]] for a in arms]))
    out += ["", "Token figures are `ceil(bytes/4)` observations of the scripted loopback traffic, not billing. The background-review "
            "fixture adds 9 further loopback requests per arm.", "", "### Manager reconciliation cost (per run)", ""]
    rows = []
    for a in arms:
        r = arms[a]["reconcile"]
        if r:
            rows.append([names[a], r["runs"], r["wall_s"].get("median"), r["wall_s"].get("max"), r["cpu_s"].get("median"),
                         r["peak_rss_kib"].get("max", 0) / 1024 if r["peak_rss_kib"].get("n") else None,
                         r["db_bytes_first"], r["db_bytes_last"]])
    out.append(table(["Arm", "Runs", "Median wall s", "Max wall s", "Median CPU s", "Peak RSS MiB", "DB bytes first", "DB bytes last"], rows))
    out += ["", "### Growth and native capacity (arm A; identical in every arm)", ""]
    per = arms["A"]["per_skill"]
    out.append(table(["Skill", "Rounds accepted", "Refused", "Body chars after round 1", "Body chars final", "Full-file chars final",
                      "Remaining native chars", "Package bytes final"],
                     [[n, p["rounds_accepted"], p["rounds_refused"], p["body_chars_after_round_0"], p["body_chars_final"],
                       p["full_file_chars_final"], p["remaining_chars_final"], p["package_bytes_final"]] for n, p in per.items()]))
    out += ["", "### Proposal generation and independent validation (arm A end state)", ""]
    rows = []
    for r in d["proposal_stage"]:
        m = r.get("metrics") or {}
        body, pkg = m.get("body_chars") or {}, m.get("package_bytes") or {}
        cap = r.get("native_capacity") or {}
        rows.append([r["skill"], r["status"], r.get("reason") or "", r.get("validate_status") or "", r.get("apply_status") or "",
                     body.get("before"), body.get("after"), pkg.get("delta"), cap.get("headroom_recovered_chars"),
                     r["generate_wall_s"], r.get("validate_wall_s")])
    out.append(table(["Skill", "Status", "Reason", "Validate", "Apply", "Body before", "Body after", "Package delta bytes",
                      "Native headroom recovered", "Generate s", "Validate s"], rows))
    out += ["", "### Scripted task-fixture preservation (original vs proposed package, separate disposable fixtures)", ""]
    rows = []
    for n, v in d["fixture_comparison"].items():
        o, c = v["original"], v["candidate"]
        rows.append([n, f"{c['common_found']}/{o['common_total']}", f"{c['conditional_found']}/{o['conditional_total']}",
                     c["conditional_via_reference"], f"{c['reference_accessible']}/{c['reference_mentions']}",
                     o["common_path_chars"], c["common_path_chars"]])
    out.append(table(["Skill", "Common-path tasks passed", "Conditional tasks passed", "…via reference", "References accessible",
                      "Common-path chars before", "after"], rows))
    out += ["", *[f"* {limit}" for limit in d["limits"]]]
    return "\n".join(out)


def recurring(d: dict[str, Any]) -> str:
    out = ["## Recurring-maintenance qualification (standalone, no Hermes)", "", f"{d['passed']}/{d['total']} cases passed.", ""]
    out.append(table(["Case", "Passed", "Duration s"], [[c["case"], c["passed"], c["duration_s"]] for c in d["cases"]]))
    return "\n".join(out)


def guide(d: Optional[dict[str, Any]]) -> str:
    if not d:
        return ""
    out = ["## Release-guide verification (fresh isolated installation)", "", f"Overall: {'passed' if d['passed'] else 'FAILED'}.", ""]
    out.append(table(["Step", "Exit", "Expected", "Passed"], [[s["step"], s["rc"], s["expected_rc"], s["passed"]] for s in d["steps"]]))
    extras = [f"* Unit syntax: `{d.get('unit_syntax')}`", f"* Transient unit: `{d.get('transient_unit')}`", f"* Removal: `{d.get('removal')}`"]
    return "\n".join(out + [""] + extras)


def live(d: dict[str, Any]) -> str:
    p, c, n = d["population"], d["native_capacity_active"], d["native_hash_verification"]
    out = ["## Actual-profile qualification (sanitized aggregate; complete evidence stays private)", "",
           f"* Identity: Hermes revision matches the pin = {d['identity']['hermes_head_matches_pin']}, install stamp = {d['identity']['install_stamp_matches_pin']}, "
           f"tracked files clean = {not d['identity']['tracked_files_dirty']}, compatibility `{d['identity']['compatibility']}`.",
           f"* Inventory: {p['discovered']} packages ({p['active']} active, {p['archive']} archive), coverage `{p['coverage']}`, "
           f"{p['observed']} measured, {p['unobservable']} unobservable; native coverage `{p['native_coverage']}`.",
           f"* Native 100,000-character headroom (frontmatter included): at/over limit {c['at_or_over_100000']}, ≥99,000 {c['ge_99000']}, ≥95,000 {c['ge_95000']}, "
           f"≥90,000 {c['ge_90000']}, ≥80,000 {c['ge_80000']}; nearest remaining chars {c['headroom_of_five_nearest'][:6]}.", "",
           "### Full-file size distribution (active)", ""]
    dist = p["size_distribution_full_file_chars_active"]
    out.append(table(list(dist), [list(dist.values())]))
    out += ["", "### Maintenance ranking", "", f"{d['maintenance_ranking']['candidates']} ranked candidates; bands `{d['maintenance_ranking']['bands']}`; flags `{d['maintenance_ranking']['flag_totals']}`.", ""]
    out.append(table(["Rank", "Band", "Body chars", "Flags", "Source", "Ownership"],
                     [[t["rank"], t["band"], t["body_chars"], ",".join(t["flags"]), t["source"], t["ownership"]] for t in d["maintenance_ranking"]["top"]]))
    out += ["", "### Growth", "", f"* Stored retained scans: {d['stored_history']['retained_scans']} spanning {d['stored_history']['oldest']} to {d['stored_history']['latest']} "
            f"(comparison interval {d['stored_history']['comparison_elapsed_days']:.3f} days): only hours of scheduler-era history exist.",
            f"* Fresh isolated observation {d['fresh_isolated_reconcile']['interval_since_last_stored_scan_hours']} h after the last stored scan: "
            f"{d['fresh_isolated_reconcile']['packages_changed_since_stored_scan']} packages changed, body {d['fresh_isolated_reconcile']['body_chars_delta_total']:+,} chars, "
            f"{d['fresh_isolated_reconcile']['newly_observed']} newly observed."]
    g = d.get("isolated_database_growth")
    if g:
        out.append(f"* Manager database growth (isolated state, unchanged profile): {g['bytes_after_first']:,} bytes after the first scan, "
                   f"{g['bytes_after_last']:,} after {g['extra_scans']} more; about {g['mean_bytes_per_additional_scan']:,} bytes per additional scan "
                   f"(constant-rate projection {g['projected_bytes_at_92_retained_scans']:,} bytes at 92 retained scans; excludes growth from changed packages).")
    ledger = d["ledger_growth"]
    if ledger.get("available"):
        out += [f"* Native ledger ({ledger['entries']:,} entries over {ledger['first_entry_age_days']} days), full-file characters of active skills:", ""]
        out.append(table(["Window days", "Skills compared", "Created in window", "Net delta", "Net %", "Grew", "Shrank", ">5,000 growth", "Gross growth", "Gross shrink"],
                         [[w, v["skills_compared"], v["created_in_window"], v["net_delta"], v["net_percent"], v["grew"], v["shrank"],
                           v["growth_over_5000_chars"], v["gross_growth_chars"], v["gross_shrink_chars"]] for w, v in sorted(ledger["windows"].items(), key=lambda kv: int(kv[0]))]))
        out += ["", "Near-ceiling packages (≥90,000 full-file chars):", ""]
        out.append(table(["Full-file chars", "Remaining", "Ledger events", "Age days", "Created in ledger", "Mean chars/day since creation", "Δ7d", "Δ14d", "Δ30d"],
                         [[r["full_file_chars_now"], r["remaining_chars"], r["ledger_events"], r.get("first_event_age_days"), r.get("created_within_ledger"),
                           r.get("mean_growth_chars_per_day_since_creation"), r["delta_7d"], r["delta_14d"], r["delta_30d"]] for r in ledger["near_ceiling"]]))
        out += ["", f"_{ledger['caveat']}_"]
    out += ["", "### Actual-profile proposal attempt (profile as configured, dry run, read-only namespace)", "",
            f"`{d['sample_actual_profile']['statuses']}`; reasons `{d['sample_actual_profile']['rejection_reasons']}`.", ""]
    if d["sample_actual_profile"].get("finding"):
        out.append(f"Finding: {d['sample_actual_profile']['finding']}.")
    out += ["", f"Configuration semantics (real YAML parser): `{d['config_equivalence']}`.", "", "### Coverage probe on an isolated equivalent copy",
            "", f"{d['coverage_probe']['scope']}: statuses `{d['coverage_probe']['statuses']}`; reasons `{d['coverage_probe']['reasons']}`.", "",
            "### Review sample (isolated copy; ≤10)", "", f"Selected {d['sample']['selected']}: `{d['sample']['statuses']}`; validated {d['sample']['validated']}; "
            f"deterministic repeat {d['sample']['deterministic_repeat_all']}; apply refusals `{d['sample']['apply_refusals']}`.", ""]
    out.append(table(["#", "Selected for", "Full-file chars", "Status", "Reason", "Protected occurrences preserved", "References resolved"],
                     [[i["item"], i["selected_for"], i["full_file_chars_before"], i["status"], i["reason"] or "", i["protected_occurrences_preserved"],
                       i["references_resolved"]] for i in d["sample"]["per_item"]]))
    out += ["", "### Native non-mutation and scheduler", "",
            f"* Native files before/after: {n['files_before']}/{n['files_after']}; changed {n['changed']}, added {n['added']}, removed {n['removed']}; "
            f"new native ledger entries {n['new_native_ledger_entries']}; changed with ledger entry {n['changed_with_new_native_ledger_entry']}, "
            f"without {n['changed_without_ledger_entry']}; `config.yaml` unchanged {n['config_yaml_unchanged']}; native learning suspended: {n['native_learning_suspended']}.",
            f"* {n['manager_write_prevention']}.",
            f"* Inventory database: unchanged {d['inventory_state']['database_unchanged']}; integrity `{d['inventory_state']['integrity_on_copy']['integrity_check']}` "
            f"(checked on a copy); mode {d['inventory_state']['after']['db_mode']}, directory {d['inventory_state']['after']['dir_mode']}; {d['inventory_state']['after']['db_bytes']:,} bytes; "
            f"{d['inventory_state']['integrity_on_copy']['scans']} scans.",
            f"* Scheduler (read-only): `{json.dumps(d['scheduler'].get('timer'), sort_keys=True)}`; service `{json.dumps(d['scheduler'].get('service'), sort_keys=True)}`; "
            f"recorded runs {d['scheduler'].get('recorded_runs')}; timer-triggered runs {d['scheduler'].get('timer_triggered_runs')}; "
            f"journal lines allow-listed {d['scheduler'].get('all_lines_match_allowlisted_key_value_shape')}.",
            f"* Overhead: dry-run `{json.dumps({k: v for k, v in d['resource_overhead']['dry_run_generate'].items() if k in ('median', 'max')})}` s, "
            f"RSS KiB `{json.dumps({k: v for k, v in d['resource_overhead']['dry_run_peak_rss_kib'].items() if k in ('median', 'max')})}`; inference requests 0; spend $0."]
    return "\n".join(out)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", required=True)
    parser.add_argument("--recurring", required=True)
    parser.add_argument("--live", required=True)
    parser.add_argument("--guide")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    load = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
    parts = ["# HSM-009 qualification evidence (generated)", "",
             "Generated by `qualification/hsm009/report.py` from the sanitized JSON in this directory. Synthetic names are synthetic; "
             "actual-profile material contains aggregates only.", "",
             synthetic(load(args.synthetic)), "", recurring(load(args.recurring)), "", guide(load(args.guide) if args.guide else None), "",
             live(load(args.live)), ""]
    Path(args.out).write_text("\n".join(parts), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
