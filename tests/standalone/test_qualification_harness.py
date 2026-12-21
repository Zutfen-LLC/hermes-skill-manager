"""Regression tests for the HSM-009 qualification harness (standard library only, no Hermes required)."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from support import ROOT, SRC  # noqa: F401  (adds src to sys.path)

sys.path.insert(0, str(ROOT))

from qualification.hsm009 import common, live_profile, recurring, synth, verify_guide  # noqa: E402
import proposal_fixtures as pf  # noqa: E402


class SyntheticSeedTests(unittest.TestCase):
    def test_seeds_are_deterministic_and_cover_required_classes(self):
        with tempfile.TemporaryDirectory(prefix="hsm009-seed-") as tmp:
            first, second = Path(tmp) / "a", Path(tmp) / "b"
            synth.seed_profile(first)
            synth.seed_profile(second)
            self.assertEqual(common.tree_hashes(first), common.tree_hashes(second))
            categories = {s.category for s in synth.specs()}
            for required in ("growing", "corrections", "incidents", "duplicates", "references", "legitimate-large",
                             "safeguards", "near-ceiling", "locked", "pinned", "ineligible"):
                self.assertIn(required, categories)
            usage = json.loads((first / "skills" / (".usage" + ".json")).read_text())
            self.assertTrue(usage["pilot-locked"]["locked"])
            self.assertTrue(usage["pilot-pinned"]["pinned"])
            self.assertNotIn("created_by", usage["pilot-user-owned"])
            self.assertTrue((first / "skills/pilot-existing-references/references/notes.md").is_file())

    def test_near_ceiling_seeds_sit_below_the_native_limit_and_anchor_is_unique(self):
        from hermes_skill_manager.guidance_plugin import assess_capacity
        with tempfile.TemporaryDirectory(prefix="hsm009-seed-") as tmp:
            root = Path(tmp) / "p"
            synth.seed_profile(root)
            for spec in synth.specs():
                data = (root / "skills" / spec.name / "SKILL.md").read_bytes()
                self.assertEqual(data.decode().count(synth.END), 1, spec.name)
                if spec.category == "near-ceiling":
                    capacity = assess_capacity(data, mode="patch_baseline")
                    self.assertGreaterEqual(capacity.consumed, 97_000)
                    self.assertLess(capacity.consumed, 100_000)

    def test_learning_rounds_are_identical_and_every_paragraph_is_classified(self):
        self.assertEqual(synth.round_operations(3), synth.round_operations(3))
        calls = synth.round_operations(0)
        self.assertEqual(len([c for c in calls if c.get("kind") != "reference"]), len(synth.specs()))
        for call in calls:
            for paragraph in call["paragraphs"]:
                kind, token = synth.expected_markers(paragraph)
                self.assertNotEqual(kind, "other", paragraph[:60])
                self.assertIn(token, paragraph)


class MeasurementTests(unittest.TestCase):
    def test_child_accounting_is_per_child(self):
        result = common.run_measured_wait4([sys.executable, "-c", "x=bytearray(40*1024*1024);print(1);raise SystemExit(3)"],
                                           env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(result["rc"], 3)
        self.assertEqual(result["stdout"].strip(), "1")
        self.assertGreaterEqual(result["peak_rss_kib"], 40 * 1024)
        self.assertLess(result["peak_rss_kib"], 400 * 1024)
        self.assertGreater(result["cpu_s"], 0)

    def test_timeout_is_reported_not_raised(self):
        result = common.run_measured_wait4([sys.executable, "-c", "import time;time.sleep(30)"], timeout=0.5)
        self.assertTrue(result["timeout"])
        self.assertEqual(result["rc"], -9)

    def test_summaries_ignore_missing_values(self):
        self.assertEqual(common.summarize([None, 2.0, 4.0])["n"], 2)
        self.assertEqual(common.summarize([])["n"], 0)


class RecurringQualificationTests(unittest.TestCase):
    def test_every_recurring_case_passes_at_reduced_scale(self):
        recurring.MANAGER, recurring.SCALE = None, 0.1
        with tempfile.TemporaryDirectory(prefix="hsm009-recurring-") as tmp:
            report = recurring.run_all(Path(tmp))
        failed = [c for c in report["cases"] if not c["passed"]]
        self.assertEqual(failed, [], json.dumps(failed)[:2000])
        names = {c["case"] for c in report["cases"]}
        for required in ("interrupted_reconciliation_leaves_consistent_database",
                         "stale_proposals_changed_protection_and_candidate_bytes",
                         "partial_observation_preserves_complete_baseline",
                         "bounded_sequential_proposal_batch_stop_conditions",
                         "unavailable_manager_never_blocks_native_writer"):
            self.assertIn(required, names)
        self.assertFalse(report["hermes_required"])


def _write_profile(base: Path) -> tuple[Path, Path]:
    home = base / "home"
    home.mkdir()
    root = base / "profile"
    (root / "skills").mkdir(parents=True)
    root.chmod(0o700)
    (root / "config.yaml").write_text("skills:\n  write_approval: false\n", encoding="utf-8")
    pf.write_skill(root, "private-alpha-incidents", "private-alpha-incidents", pf.build_body_incident(40_000))
    pf.write_skill(root, "private-beta-locked", "private-beta-locked", pf.build_body_incident(20_000),
                   usage={"created_by": "agent", "locked": True, "pinned": False})
    pf.write_skill(root, "private-gamma-long", "private-gamma-long", pf.build_body_legitimate_long(30_000))
    pf.write_skill(root, "private-delta-near", "private-delta-near", pf.build_body_incident(96_000))
    return home, root


class LiveProfileHarnessTests(unittest.TestCase):
    def test_band_histogram_boundaries(self):
        counts = live_profile.band_histogram([0, 999, 1000, 99_999, 100_000, 250_000])
        self.assertEqual(counts["<1000"], 2)
        self.assertEqual(counts["1000-3999"], 1)
        self.assertEqual(counts["95000-99999"], 1)
        self.assertEqual(counts[">=100000"], 2)
        self.assertEqual(sum(counts.values()), 6)

    def test_sample_never_exceeds_bound_and_never_fills_with_rejected(self):
        rows = [{"id": str(i), "relative_path": f"skills/s{i}", "full_file_chars": 99_000 - i, "supporting_bytes": i,
                 "analysis": {"incident_like_lines": i, "repeated_paragraphs": 20 - i}, "ownership": "agent-managed",
                 "locked": None, "pinned": False} for i in range(30)]
        probe = {str(i): ("proposed" if i % 3 == 0 else "no_changes" if i % 3 == 1 else "rejected") for i in range(30)}
        sample = live_profile.pick_sample(rows, probe, 10)
        self.assertLessEqual(len(sample), 10)
        near = [r for r in sample if r["selected_for"].startswith("near_ceiling")]
        self.assertEqual(len(near), 6)  # near-ceiling first, whatever the probe said
        for row in sample:
            if not row["selected_for"].startswith("near_ceiling"):
                self.assertNotEqual(probe[row["id"]], "rejected")
        self.assertEqual(len({r["id"] for r in sample}), len(sample))
        all_rejected = live_profile.pick_sample(rows, {r["id"]: "rejected" for r in rows}, 10)
        self.assertEqual(len(all_rejected), 6)  # smaller than the bound rather than forced

    def test_sandbox_command_is_read_only_and_networkless(self):
        cmd = live_profile.sandboxed(Path("/profile"), ["tool", "--flag"])
        self.assertIn("--net", cmd)
        self.assertIn("--user", cmd)
        script = next(part for part in cmd if "remount,bind,ro" in part)
        self.assertIn('mount -o remount,bind,ro "$p" "$p"', script)
        self.assertEqual(cmd[-3:], ["/profile", "tool", "--flag"])

    def test_ledger_history_reconstructs_size_over_windows(self):
        now = datetime(2026, 12, 20, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory(prefix="hsm009-ledger-") as tmp:
            root = Path(tmp)
            blobs = root / ".curator_backups" / "blobs"
            blobs.mkdir(parents=True)
            (root / "skills").mkdir()
            skill = str(root / "skills" / "x" / "SKILL.md")

            def blob(text: str) -> str:
                import hashlib
                data = text.encode()
                digest = hashlib.sha256(data).hexdigest()
                (blobs / digest).write_bytes(data)
                return digest

            old, mid, new = blob("---\nname: x\n---\n" + "a" * 100), blob("---\nname: x\n---\n" + "a" * 600), blob("---\nname: x\n---\n" + "a" * 1100)
            entries = [(now - timedelta(days=40), None, old), (now - timedelta(days=10), old, mid), (now - timedelta(days=2), mid, new)]
            with open(root / "skills" / ".curator_ledger.jsonl", "w") as handle:
                for ts, before, after in entries:
                    handle.write(json.dumps({"ts": ts.isoformat(), "before": [{"path": skill, "sha256": before}] if before else [],
                                             "after": [{"path": skill, "sha256": after}]}) + "\n")
            current = len("---\nname: x\n---\n" + "a" * 1100)
            result = live_profile.ledger_history(root, {skill: current}, now)
            self.assertTrue(result["available"])
            self.assertEqual(result["windows"]["7"]["net_delta"], 500)
            self.assertEqual(result["windows"]["30"]["net_delta"], 1000)
            self.assertEqual(result["windows"]["30"]["blob_missing"], 0)

    def test_leak_gate_flags_names_paths_and_digests(self):
        skills = [{"relative_path": "skills/secret-widget", "declared_name": "secret-widget", "package_digest": "a" * 64,
                   "main_digest": "b" * 64}]
        self.assertEqual(live_profile.find_leaks({"x": 1}, skills, Path("/p")), [])
        self.assertTrue(live_profile.find_leaks({"x": "see secret-widget"}, skills, Path("/p")))
        self.assertTrue(live_profile.find_leaks({"x": "a" * 64}, skills, Path("/p")))
        self.assertTrue(live_profile.find_leaks({"x": "/p/skills"}, skills, Path("/p")))
        self.assertFalse(live_profile.find_leaks({"x": "secret-widgets-plural"}, skills, Path("/p")))
        self.assertTrue(live_profile.find_leaks({"x": {"path": "references/some-private-topic.md"}}, skills, Path("/p")))

    def test_unsandboxed_mode_is_refused_outside_tests(self):
        env = dict(os.environ)
        env.pop("HSM009_TEST_ONLY", None)
        done = subprocess.run([sys.executable, str(ROOT / "qualification/hsm009/live_profile.py"), "--root", "/x",
                               "--manager", "/x", "--private-dir", "/x/p", "--sanitized-out", "/x/o",
                               "--hermes-checkout", "/x", "--unsandboxed-for-tests"],
                              capture_output=True, text=True, env=env)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("synthetic test profiles only", done.stderr)

    def test_end_to_end_on_a_synthetic_profile_publishes_no_private_names(self):
        with tempfile.TemporaryDirectory(prefix="hsm009-live-") as tmp:
            base = Path(tmp)
            home, root = _write_profile(base)
            wrapper = base / "manager.sh"
            wrapper.write_text(f"#!/bin/sh\nPYTHONPATH={SRC} PYTHONDONTWRITEBYTECODE=1 exec {sys.executable} -m hermes_skill_manager \"$@\"\n")
            wrapper.chmod(0o700)
            run = subprocess.run([str(wrapper), "inventory", "reconcile", "--root", str(root)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            # synthetic native ledger + blobs and a synthetic Hermes checkout (not the pinned revision)
            ledger_dir = root / ".curator_backups" / "blobs"
            ledger_dir.mkdir(parents=True)
            (root / "skills" / ".curator_ledger.jsonl").write_text("", encoding="utf-8")
            checkout = base / "hermes"
            checkout.mkdir()
            (checkout / "install-stamp.json").write_text(json.dumps({"commit": "0" * 40, "displayVersion": "0"}))
            for step in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
                                         "--allow-empty", "-m", "x"]):
                subprocess.run(["git", "-C", str(checkout), *step], check=True, capture_output=True)
            before = common.tree_hashes(root / "skills")
            out = base / "aggregate.json"
            private = base / "private"
            env = dict(os.environ, HSM009_TEST_ONLY="1", HOME=str(home))
            done = subprocess.run([sys.executable, str(ROOT / "qualification/hsm009/live_profile.py"), "--root", str(root),
                                   "--manager", str(wrapper), "--private-dir", str(private), "--sanitized-out", str(out),
                                   "--hermes-checkout", str(checkout), "--unsandboxed-for-tests", "--probe-size", "6"],
                                  capture_output=True, text=True, env=env, timeout=300)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            text = out.read_text(encoding="utf-8")
            for private_name in ("private-alpha", "private-beta", "private-gamma", "private-delta", str(root)):
                self.assertNotIn(private_name, text)
            aggregate = json.loads(text)
            self.assertNotRegex(text, r"(references|templates|scripts|assets)/[A-Za-z0-9_.-]+")
            self.assertEqual(aggregate["sanitization"]["leaks_found"], 0)
            self.assertFalse(aggregate["identity"]["hermes_head_matches_pin"])
            self.assertEqual(aggregate["population"]["active"], 4)
            self.assertGreaterEqual(aggregate["sample"]["statuses"]["proposed"], 1)
            self.assertEqual(aggregate["sample"]["validated"], aggregate["sample"]["statuses"]["proposed"])
            # F03 supersedes apply-refusal sampling: actual qualification never calls apply.
            self.assertNotIn("apply_refusals", aggregate["sample"])
            self.assertEqual(aggregate["sample"]["layer"], "actual profile")
            self.assertEqual(aggregate["fresh_isolated_reconcile"]["layer"], "counterfactual")
            self.assertNotIn("before", aggregate["inventory_state"])
            self.assertNotIn("last_line_fields", aggregate["scheduler"])
            self.assertEqual(aggregate["native_hash_verification"]["changed"], 0)
            self.assertTrue(aggregate["inventory_state"]["database_unchanged"])
            # complete material stays private, owner-only
            self.assertTrue((private / "selection.json").is_file())
            self.assertIn("private-alpha", (private / "selection.json").read_text())
            self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o700)
            self.assertEqual(before, common.tree_hashes(root / "skills"))
            self.assertLessEqual(aggregate["sample"]["selected"], 10)


class GuideTests(unittest.TestCase):
    def test_every_verified_command_is_documented_in_the_release_guide(self):
        text = verify_guide.GUIDE.read_text(encoding="utf-8")
        for label, template, _ in verify_guide.COMMANDS:
            self.assertTrue(verify_guide.guide_mentions(template, text), f"guide does not document: {label}: {template}")

    def test_guide_covers_every_required_topic_and_makes_no_apply_claim(self):
        text = verify_guide.GUIDE.read_text(encoding="utf-8").lower()
        for topic in ("installation and clean removal", "supported hermes", "standalone operation", "explicit profile selection",
                      "daily report-only reconciliation", "threshold and retention", "deterministic proposal", "private artifacts",
                      "review digest", "unsupported", "privacy", "resource overhead", "troubleshooting", "disable",
                      "experimental foreground guidance", "upstream autonomous-learning limitations", "#20",
                      "deployed scheduler"):
            self.assertIn(topic, text, topic)
        self.assertIn("not an automated skill compactor", text)
        for forbidden in ("automatically compacts", "rollback is supported", "apply is supported", "semantically equivalent",
                          "programmatic application is supported"):
            self.assertNotIn(forbidden, text)

    def test_example_units_keep_native_skills_read_only_and_output_private(self):
        service = (ROOT / "docs/examples/hermes-skill-manager-reconcile.service").read_text()
        timer = (ROOT / "docs/examples/hermes-skill-manager-reconcile.timer").read_text()
        for needle in ("Type=oneshot", "PrivateNetwork=yes", "ProtectSystem=strict", "StandardOutput=null",
                       "NoNewPrivileges=yes", "SuccessExitStatus=3", "inventory reconcile", "--retain-scans 90",
                       "ReadWritePaths=@PROFILE@/skill-manager"):
            self.assertIn(needle, service)
        self.assertNotIn("proposal", service)  # reconciliation only: no unattended proposal generation or apply
        self.assertIn("OnCalendar=*-*-* 03:15:00", timer)
        self.assertIn("Persistent=yes", timer)


if __name__ == "__main__":
    unittest.main()
