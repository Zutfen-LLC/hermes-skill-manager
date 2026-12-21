"""HSM-008 validation and fail-closed intervention tests."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from proposal_fixtures import (
    COMMAND_STEP, SAFEGUARD, SAFEGUARD_TWO, TRIGGER, build_body_incident,
    incident_paragraph, near_ceiling_cases, write_skill,
)
from support import ROOT

sys.path.insert(0, str(ROOT / "src"))
from hermes_skill_manager.proposal_review import review
from hermes_skill_manager import proposal_review
from hermes_skill_manager.proposals import run_proposal


def hashes(path):
    from hashlib import sha256
    return {str(p.relative_to(path)): sha256(p.read_bytes()).hexdigest()
            for p in path.rglob("*") if p.is_file()}


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="hsm008-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "profile"
        self.artifact = self.base / "proposal"
        self.package = write_skill(self.root, "demo", "demo", build_body_incident(4000))
        self.assertEqual(run_proposal(self.root, "demo", artifact_dir=self.artifact)["status"], "proposed")

    def validate(self, digest=None, **kwargs):
        before = hashes(self.root)
        report = review(self.root, "demo", self.artifact, digest, **kwargs)
        self.assertEqual(hashes(self.root), before)
        self.assertFalse(report["persisted"])
        self.assertFalse(report["native_approval_staged"])
        return report

    def test_review_digest_and_apply_refusal(self):
        preview = self.validate()
        self.assertEqual(preview["status"], "validated", preview)
        self.assertFalse(preview["review_digest_matched"])
        digest = preview["review_digest"]
        self.assertEqual(self.validate(digest, apply=True)["status"], "unsupported")
        self.assertEqual(self.validate("0" * 64, apply=True)["reason"], "review_digest_mismatch")
        self.assertEqual(self.validate(apply=True)["reason"], "review_digest_required")
        (self.artifact / "summary.txt").write_text("changed")
        self.assertEqual(self.validate(digest)["reason"], "review_digest_mismatch")

    def test_forged_claims(self):
        path = self.artifact / "proposal.json"
        original = path.read_bytes()
        for target in ("mapping", "candidate_manifest", "candidate_digest", "references", "verification"):
            with self.subTest(target=target):
                document = json.loads(original)
                document["proposal"][target] = None
                path.write_text(json.dumps(document))
                self.assertEqual(self.validate()["reason"], "proposal_reconstruction_mismatch")
        document = json.loads(original)
        document["source"]["files"] = []
        path.write_text(json.dumps(document))
        self.assertEqual(self.validate()["reason"], "source_manifest_mismatch")
        document["provenance"]["pinned_hermes_revision"] = "unknown"
        path.write_text(json.dumps(document))
        self.assertEqual(self.validate()["reason"], "unsupported_artifact")

    def test_candidate_membership_and_bytes(self):
        path = self.artifact / "candidate" / "SKILL.md"
        data = path.read_bytes()
        self.assertIn(SAFEGUARD.encode(), data)
        path.write_bytes(data.replace(SAFEGUARD.encode(), b"X" * len(SAFEGUARD)))
        self.assertEqual(self.validate()["reason"], "candidate_bytes_mismatch")
        path.unlink()
        self.assertEqual(self.validate()["reason"], "candidate_membership_mismatch")
        path.write_bytes(data)
        path.chmod(0o600)
        (path.parent / "extra").touch()
        self.assertEqual(self.validate()["reason"], "candidate_membership_mismatch")
        (path.parent / "extra").unlink()
        path.unlink()
        path.symlink_to(self.package / "SKILL.md")
        self.assertEqual(self.validate()["status"], "rejected")

    def test_config_and_protection_change_after_validation(self):
        digest = self.validate()["review_digest"]
        config = self.root / "config.yaml"
        config.write_text("skills:\n  inline_shell: true\n")
        self.assertEqual(self.validate(digest, apply=True)["reason"], "configuration_changed")
        config.write_text("skills:\n  write_approval: true\n")
        self.assertEqual(self.validate(digest, apply=True)["reason"], "native_write_approval_active")
        config.unlink()
        ledger = self.root / "skills" / ".usage.json"
        for record, reason in (({"created_by": "agent", "locked": True}, "locked"),
                               ({"created_by": "agent", "pinned": True}, "pinned"),
                               ({"created_by": "installed"}, "ownership_not_agent_managed"),
                               ({}, "ownership_unknown")):
            ledger.write_text(json.dumps({"demo": record}))
            self.assertEqual(self.validate(digest, apply=True)["reason"], reason)

    def test_changed_membership_and_broken_reference(self):
        (self.package / "extra.txt").touch()
        self.assertEqual(self.validate()["reason"], "source_manifest_mismatch")
        with (self.package / "SKILL.md").open("a") as stream:
            stream.write("\nSee [missing](references/missing.md).\n")
        self.assertEqual(self.validate()["reason"], "unresolved_reference")

    def test_ambiguous_identity_and_alias(self):
        alias = self.package.with_name("alias")
        alias.symlink_to(self.package, target_is_directory=True)
        self.assertEqual(self.validate()["reason"], "unsupported_native_identity_or_configuration")
        alias.unlink()
        write_skill(self.root, "peer", "demo", build_body_incident(4000))
        self.assertEqual(self.validate()["reason"], "ambiguous_selection")

    def test_io_failure_does_not_write(self):
        with patch("hermes_skill_manager.proposal_review._read", side_effect=OSError("synthetic I/O")):
            self.assertEqual(self.validate()["reason"], "artifact_unreadable_or_malformed")

    def test_artifact_drift_after_candidate_read(self):
        digest = self.validate()["review_digest"]
        candidate = self.artifact / "candidate" / "SKILL.md"
        original = candidate.read_bytes()
        read = proposal_review._read
        for operation in ("extra", "rewrite"):
            with self.subTest(operation=operation):
                def read_with_drift(fd, name, *args):
                    if name == "summary.txt":
                        if operation == "extra":
                            (candidate.parent / "extra").touch()
                        else:
                            candidate.write_bytes(b"X" * len(original))
                    return read(fd, name, *args)

                with patch.object(proposal_review, "_read", side_effect=read_with_drift):
                    result = self.validate(digest, apply=True)
                self.assertEqual(result["reason"], "artifact_changed_during_review")
                self.assertFalse(result["review_digest_matched"])
                (candidate.parent / "extra").unlink(missing_ok=True)
                candidate.write_bytes(original)

    def test_alias_introduced_during_artifact_read(self):
        digest = self.validate()["review_digest"]
        read = proposal_review._read

        def read_with_new_alias(fd, name, *args):
            if name == "summary.txt":
                self.package.with_name("alias").symlink_to(self.package, target_is_directory=True)
            return read(fd, name, *args)

        with patch.object(proposal_review, "_read", side_effect=read_with_new_alias):
            result = self.validate(digest, apply=True)
        self.assertEqual(result["reason"], "protection_changed")
        self.assertFalse(result["review_digest_matched"])

    def test_common_and_incident_paths_preserve_observed_instructions(self):
        original = (self.package / "SKILL.md").read_text()
        tree = self.artifact / "candidate"
        candidate = (tree / "SKILL.md").read_text()
        for instruction in (TRIGGER, COMMAND_STEP, SAFEGUARD, SAFEGUARD_TWO):
            self.assertEqual(original.count(instruction), 1)
            self.assertEqual(candidate.count(instruction), 1)
        incident = incident_paragraph(0, 420)
        self.assertIn(incident, original)
        self.assertNotIn(incident, candidate)
        destination, = [ref for ref in (tree / "references").glob("*.md")
                        if incident in ref.read_text()]
        self.assertIn(destination.relative_to(tree).as_posix(), candidate)
        self.assertEqual(self.validate()["semantic_equivalence"], "not_proven")

    def test_near_ceiling_fixtures(self):
        cases = near_ceiling_cases(self.root)
        before = hashes(self.root)
        statuses = []
        for case in cases:
            name = case["name"]
            artifact = self.base / name
            generated = run_proposal(self.root, name, artifact_dir=artifact)
            statuses.append(generated["status"])
            if generated["status"] == "no_changes":
                self.assertFalse(artifact.exists())
            else:
                result = review(self.root, name, artifact)
                self.assertEqual(result["status"], "validated", result)
                self.assertEqual(result["candidate_digest"], generated["proposal"]["candidate_digest"])
        self.assertEqual(statuses, ["no_changes", "proposed", "proposed", "no_changes", "proposed"])
        self.assertEqual(hashes(self.root), before)
