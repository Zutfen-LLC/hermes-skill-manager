"""Pinned Hermes integration/research tests for compaction proposals.

Requires an already provisioned pinned Hermes v1.0.2 checkout and runtime:

    HSM_IMPORTS  /path/to/hermes-agent-at-750c82d8
    HSM_PYTHON   /path/to/that-runtime/bin/python

All profiles are disposable temporary directories prefixed ``hsm007-``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WORKER = ROOT / "tests" / "proposal_worker.py"
EXPECTED_HERMES_REVISION = "750c82d8c6ea29fe0d431cd71d4baef86692eb64"
HSM_IMPORTS = os.environ.get("HSM_IMPORTS")
HSM_PYTHON = os.environ.get("HSM_PYTHON")

sys.path.insert(0, str(SRC))
sys.path.insert(0, str(ROOT / "tests" / "standalone"))
from proposal_fixtures import FRONTMATTER, build_body_incident, write_skill  # noqa: E402
from hermes_skill_manager.proposals import run_proposal  # noqa: E402


def _skill_text(name: str, body: str) -> str:
    return FRONTMATTER.format(name=name) + body


@unittest.skipUnless(bool(HSM_IMPORTS and HSM_PYTHON),
                     "optional integration prerequisites not set: HSM_IMPORTS and HSM_PYTHON")
class NativeProposalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.imports = Path(os.path.abspath(HSM_IMPORTS))
        cls.python = Path(os.path.abspath(HSM_PYTHON))
        assert (cls.imports / "tools" / "skill_linter.py").is_file()
        head = subprocess.run(["git", "-C", str(cls.imports), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=30)
        assert head.returncode == 0, head.stderr
        assert head.stdout.strip() == EXPECTED_HERMES_REVISION, head.stdout

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hsm007-native-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.root = self.tmp / "profile"
        self.root.mkdir()
        (self.root / "skills").mkdir()

    def _env(self, **extra):
        env = {
            "HOME": str(self.tmp),
            "HERMES_HOME": str(self.root),
            "TMPDIR": str(self.tmp),
            "PATH": "/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LC_ALL": "C.UTF-8",
            "NO_PROXY": "127.0.0.1,localhost",
            "HERMES_DISABLE_LAZY_INSTALLS": "1",
            "HF_HUB_OFFLINE": "1",
        }
        env.update(extra)
        return env

    def _run_worker(self, mode: str, input_path: Path | None = None, timeout: int = 180) -> dict:
        env = self._env(PYTHONPATH=str(self.imports), HSM_PROPOSAL_MODE=mode)
        if input_path is not None:
            env["HSM_PROPOSAL_INPUT"] = str(input_path)
        result = subprocess.run([str(self.python), "-Bs", str(WORKER)],
                                cwd=str(self.tmp), env=env, capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            self.fail(f"worker mode={mode} failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}")
        for line in result.stdout.splitlines():
            if line.startswith("HSM_RESULT "):
                payload = json.loads(line.removeprefix("HSM_RESULT "))
                self.assertEqual(payload["mode"], mode)
                return payload
        self.fail(f"worker produced no HSM_RESULT: {result.stdout!r}")

    def _run_manager_cli(self, args: list[str]) -> dict:
        env = self._env(PYTHONPATH=str(SRC))
        result = subprocess.run([str(self.python), "-B", "-m", "hermes_skill_manager", *args],
                                cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def _write_usage(self, records: dict) -> None:
        (self.root / "skills" / ".usage.json").write_text(json.dumps(records), encoding="utf-8")

    def test_native_protection_guards_agree_with_proposal_eligibility(self):
        for name in ("locked-skill", "pinned-skill", "agent-skill"):
            write_skill(self.root, name, name, "## When to Use\n\nUse this synthetic skill for a native guard check.\n\n"
                                              "## Procedure\n\nSynthetic body.\n",
                        usage=None, frontmatter_name=name)
        self._write_usage({
            "locked-skill": {"created_by": "agent", "locked": True, "pinned": False},
            "pinned-skill": {"created_by": "agent", "locked": False, "pinned": True},
            "agent-skill": {"created_by": "agent", "locked": False, "pinned": False},
        })
        (self.root / "config.yaml").write_text("skills:\n  creation_nudge_interval: 1\n", encoding="utf-8")
        guards = self._run_worker("guards")["results"]
        self.assertFalse(guards["locked-skill"].get("success"), guards["locked-skill"])
        locked_message = json.dumps(guards["locked-skill"]).lower()
        self.assertIn("lock", locked_message)
        self.assertTrue(guards["pinned-skill"].get("success"), guards["pinned-skill"])
        self.assertTrue(guards["agent-skill"].get("success"), guards["agent-skill"])
        self.assertFalse(guards["pinned-delete"].get("success"), guards["pinned-delete"])
        self.assertIn("pinned", json.dumps(guards["pinned-delete"]).lower())

        locked = run_proposal(self.root, "locked-skill")
        self.assertEqual(locked["status"], "rejected")
        self.assertEqual(locked["reason"], "locked")
        pinned = run_proposal(self.root, "pinned-skill")
        self.assertEqual(pinned["status"], "rejected")
        self.assertEqual(pinned["reason"], "pinned")
        agent = run_proposal(self.root, "agent-skill")
        self.assertIn(agent["status"], ("proposed", "no_changes"), agent)
        self.assertTrue(agent["eligibility"]["eligible"])
        self.assertEqual(agent["eligibility"]["protection"]["ownership"], "agent-managed")

    def test_native_capacity_counting_matches_pinned_hermes(self):
        capacity = self._run_worker("capacity")
        self.assertEqual(capacity["max_chars"], 100000)
        self.assertIsNone(capacity["at_limit"])
        self.assertIsInstance(capacity["over_limit"], str)
        self.assertIn("100,000", capacity["over_limit"])
        self.assertEqual(capacity["essential"], ["hermes-agent"])

        # Exact full-file length at the pinned boundary.
        name = "boundary-at"
        prefix = FRONTMATTER.format(name=name)
        body_prefix = "## When to Use\n\nUse this synthetic boundary fixture.\n\n## Procedure\n\n"
        pad = 100_000 - len(prefix) - len(body_prefix) - 1
        body = body_prefix + ("x" * pad) + "\n"
        self.assertEqual(len(prefix + body), 100_000)
        write_skill(self.root, name, name, body, usage=None, frontmatter_name=name)
        self._write_usage({name: {"created_by": "agent", "locked": False, "pinned": False}})
        report = run_proposal(self.root, name)
        self.assertEqual(report["status"], "no_changes")  # body has no changes; source is exactly at the limit
        self.assertEqual(report["proposal"]["native_capacity"]["before"]["content_chars"], 100000)
        self.assertEqual(report["proposal"]["native_capacity"]["before"]["remaining_chars"], 0)
        self.assertEqual(report["proposal"]["native_capacity"]["before"]["over_limit_chars"], 0)

        name_over = "boundary-over"
        prefix_over = FRONTMATTER.format(name=name_over)
        pad_over = 100_001 - len(prefix_over) - len(body_prefix) - 1
        body_over = body_prefix + ("y" * pad_over) + "\n"
        self.assertEqual(len(prefix_over + body_over), 100_001)
        write_skill(self.root, name_over, name_over, body_over, usage=None, frontmatter_name=name_over)
        self._write_usage({name_over: {"created_by": "agent", "locked": False, "pinned": False}})
        report_over = run_proposal(self.root, name_over)
        self.assertEqual(report_over["status"], "no_changes")
        self.assertEqual(report_over["proposal"]["native_capacity"]["before"]["content_chars"], 100001)
        self.assertEqual(report_over["proposal"]["native_capacity"]["before"]["over_limit_chars"], 1)
        self.assertEqual(report_over["proposal"]["native_capacity"]["before"]["remaining_chars"], 0)  # F04: excess is reported separately
        # Confirm the pinned validator agrees on the exact strings.
        at = self._run_worker("validate", self._input({"text": prefix + body}))
        self.assertEqual(at["length"], 100000)
        self.assertIsNone(at["error"])
        over = self._run_worker("validate", self._input({"text": prefix_over + body_over}))
        self.assertEqual(over["length"], 100001)
        self.assertIsInstance(over["error"], str)
        self.assertIn("100,000", over["error"])

    def test_native_boundary_with_bom_newlines_and_unicode(self):
        from hashlib import sha256

        main = write_skill(self.root, "mixed", "mixed", "## Overview\n\nCafe\u0301 🛰\n") / "SKILL.md"
        prefix = "\ufeff" + main.read_bytes().decode("utf-8").replace("---\n", "---\r\n", 1).replace("Overview\n", "Overview\r", 1)
        for chars in (100_000, 100_001):
            with self.subTest(chars=chars):
                content = prefix + "z" * (chars - len(prefix))
                main.write_bytes(content.encode("utf-8"))
                before = sha256(main.read_bytes()).hexdigest()
                native = self._run_worker("validate", self._input({"text": content, "baseline": "skills/mixed/SKILL.md"}))
                report = run_proposal(self.root, "mixed")
                self.assertEqual(report["status"], "no_changes", report.get("reason"))
                capacity = report["proposal"]["native_capacity"]
                self.assertEqual(capacity["before"]["content_chars"], native["baseline_length"])
                self.assertEqual(capacity["after"]["content_chars"], native["length"])
                self.assertEqual(capacity["candidate_within_size_limit"], native["error"] is None)
                self.assertEqual(sha256(main.read_bytes()).hexdigest(), before)

    def _input(self, payload: dict) -> Path:
        path = self.tmp / "worker-input.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_native_lint_findings_are_reused_from_pinned_linter(self):
        body = build_body_incident(target=30_000)
        write_skill(self.root, "demo", "demo", body)
        out = self.tmp / "artifacts"
        report = self._run_manager_cli([
            "proposal", "generate", "--root", str(self.root), "--skill", "demo",
            "--artifact-dir", str(out), "--native-hermes", str(self.imports), "--json"])
        self.assertEqual(report["status"], "proposed", report.get("reason"))
        lint = report["native_lint"]
        self.assertEqual(lint["status"], "available")
        self.assertEqual(lint["revision"], EXPECTED_HERMES_REVISION)
        self.assertTrue(lint["before"])
        self.assertIn("oversized-body", {item["rule"] for item in lint["before"]})
        before_text = (self.root / "skills" / "demo" / "SKILL.md").read_text(encoding="utf-8")
        candidate_text = (out / "candidate" / "SKILL.md").read_text(encoding="utf-8")
        native = self._run_worker("lint", self._input({"before": before_text, "after": candidate_text}))
        manager_before = {(item["severity"], item["rule"], item["message"]) for item in lint["before"]}
        manager_after = {(item["severity"], item["rule"], item["message"]) for item in lint["after"]}
        self.assertEqual(manager_before, {(row[0], row[1], row[2]) for row in native["before"]})
        self.assertEqual(manager_after, {(row[0], row[1], row[2]) for row in native["after"]})
        # The candidate may or may not resolve every finding; the reuse must be exact either way.
        self.assertEqual({(row[0], row[1], row[2]) for row in native["before"]} - manager_after,
                         {(item["severity"], item["rule"], item["message"]) for item in lint["resolved"]})
        self.assertEqual(report["proposal"]["verification"]["semantic_equivalence"], "not_proven")
        self.assertTrue(report["native_source_preserved"]["byte_for_byte"])


if __name__ == "__main__":
    unittest.main()
