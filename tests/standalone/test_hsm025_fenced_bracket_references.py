"""HSM-025: narrow fenced-code non-link bracket-pair reference regressions.

All fixtures are synthetic. No production skill text is read or copied.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from support import run_cli, snapshot
from test_proposals import ProposalTestBase
from hermes_skill_manager.proposal_source import ProposalRejected
from hermes_skill_manager.proposal_transform import _references, check_source_references
from hermes_skill_manager.reference_diagnostics import diagnose
from hermes_skill_manager.proposal_review import review
from hermes_skill_manager.proposals import run_proposal


FENCE = "```"


def fenced(body: str, language: str = "python") -> str:
    return f"{FENCE}{language}\n{body}{FENCE}\n"


def rejects(text: str, reason: str = "unresolved_reference") -> None:
    try:
        _references(text, "SKILL.md")
    except ProposalRejected as caught:
        if caught.reason != reason:
            raise AssertionError(f"expected {reason}, got {caught.reason}") from caught
    else:
        raise AssertionError(f"expected {reason}, reference check accepted text")


class FencedBracketReferenceRuleTests(unittest.TestCase):
    def test_minimal_reproduction_is_accepted_after_correction(self):
        body = fenced("value = table[row][column]\n")
        self.assertEqual(_references(body, "SKILL.md"), set())

    def test_positive_bracket_pair_shapes_are_not_references(self):
        # FIX1 supersedes the receiver/atom heuristic: test real assignments.
        cases = {
            "identifier pair": fenced("value = table[row][column]\n"),
            "index and quoted key": fenced('value = data["key"][0]\n'),
            "index and single-quoted key": fenced("value = items[0]['name']\n"),
            "chained indexing": fenced("value = grid[0][1]\n"),
            "multiple lines": fenced(
                "x = grid[row][col]\n# Synthetic sample\n\ny = grid[row][0]\n"),
            "tilde fence": "~~~python\nvalue = table[row][column]\n~~~\n",
            "crlf newlines": "```python\r\nvalue = table[row][column]\r\n```\r\n",
            "lone cr newlines": "```python\rvalue = table[row][column]\r```\r",
            "fence after quote": "> synthetic quote\n\n" + fenced("value = table[row][column]\n"),
            "indented closer up to three spaces": "```python\nvalue = table[row][column]\n   ```\n",
        }
        for label, body in cases.items():
            with self.subTest(label=label):
                self.assertEqual(_references(body, "SKILL.md"), set())

    def test_indexing_proof_is_bounded_by_atom_and_complete_fence_length(self):
        key = "a" * 62
        assignment = f'value = table["{key}"][column]\n'
        comment = "# " + "x" * (4096 - len(assignment) - 3) + "\n"
        self.assertEqual(_references(fenced(assignment + comment), "SKILL.md"), set())
        rejects(fenced(assignment + "#" + comment))
        rejects(fenced(f'value = table["{key}a"][column]\n'))

    def test_fence_membership_or_language_alone_never_exempts(self):
        rejecting = {
            "bare label in language fence": fenced("[guide][missing]\n"),
            "spaced label in language fence": fenced("See [guide][missing].\n"),
            "bare label in plain fence": fenced("[guide][missing]\n", language=""),
            "no receiver": fenced("[row][column]\n"),
            "whitespace receiver": fenced("value [row][column]\n"),
            "empty collapsed label": fenced("table[row][]\n"),
            "space inside index": fenced("table[row + 1][column]\n"),
            "space inside second index": fenced("table[row][column + 1]\n"),
            "attribute inside index": fenced("table[row.attr][column]\n"),
            "unicode identifier": fenced("table[r\u00f6w][column]\n"),
            "markdown fence": fenced("table[row][column]\n", language="md"),
            "markdown long fence": fenced("table[row][column]\n", language="markdown"),
            "mdx fence": fenced("table[row][column]\n", language="mdx"),
            "inline code only": "Evaluate `table[row][column]`.\n",
            "indented code only": "    table[row][column]\n",
            "escaped fence opener": "\\```python\ntable[row][column]\n\\```\n",
            "escaped bracket in fence": fenced("table\\[row][column]\n"),
            "dunder escaped bracket": fenced("table\\\\[row][column]\n"),
            # FIX1: legacy positives outside the bounded statement grammar
            # stay checked, even when some of them are valid Python syntax.
            "bare indexing": fenced('data["key"][0]\n'),
            "call receiver": fenced("matrix[i][j] = lookup()[row][col]\n"),
            "control flow": fenced("for row in grid:\n    x = grid[row][col]\n    y = grid[row][0]\n"),
            "escaped closer inside open fence": "```python\n\\```\nvalue = table[row][column]\n```\n",
        }
        for label, body in rejecting.items():
            with self.subTest(label=label):
                rejects(body)

    def test_unclosed_mismatched_and_invalid_fences_preserve_rejection(self):
        cases = {
            "unclosed fence": "```python\ntable[row][column]\n",
            "mismatched closer": "```python\ntable[row][column]\n~~~\n",
            "shorter closer": "````python\ntable[row][column]\n```\n",
            "closer with trailing text": "```python\ntable[row][column]\n``` extra\n",
            "closer with info string": "```python\ntable[row][column]\n```python\n",
            "backtick in opener info": "```py`thon\ntable[row][column]\n```\n",
            "quoted fence": "> ```python\n> table[row][column]\n> ```\n",
            "indented fence": "  ```python\n  table[row][column]\n  ```\n",
            "list fenced code": "- item\n  ```python\n  table[row][column]\n  ```\n",
        }
        for label, body in cases.items():
            with self.subTest(label=label):
                rejects(body)

    def test_genuine_markdown_labels_and_definitions_are_preserved(self):
        rejects("[guide][notes]\n")
        rejects("[notes][]\n")
        self.assertEqual(_references("[guide][notes]\n[notes]: references/present.md\n", "SKILL.md"),
                         {"references/present.md"})
        self.assertEqual(_references("[notes][]\n[notes]: references/present.md\n", "SKILL.md"),
                         {"references/present.md"})
        rejects(fenced("[guide][missing]\n"))
        rejects(fenced("Read [guide][missing].\n"))
        self.assertEqual(
            _references(fenced("[guide][notes]\n[notes]: references/present.md\n"), "SKILL.md"),
            {"references/present.md"})
        rejects("[guide][notes]\n[notes]: references/one.md\n[notes]: references/two.md\n")
        rejects(fenced("table[row][column]\n") +
                "[notes]: references/one.md\n[notes]: references/two.md\n")
        self.assertEqual(
            _references("[one][notes] [two][notes]\n[notes]: references/present.md\n", "SKILL.md"),
            {"references/present.md"})

    def test_present_missing_and_mixed_dependencies_inside_one_fence(self):
        present = {
            "references/present.md": b"synthetic present\n",
            "references/space name.md": b"synthetic spaced\n",
        }
        # The paths in comments still count; only the indexing span is exempt.
        mixed = fenced("value = table[row][column]\n# cat references/present.md\n")
        self.assertEqual(_references(mixed, "SKILL.md"), {"references/present.md"})
        self.assertEqual(check_source_references(mixed, present), [])
        mixed_missing = fenced("value = table[row][column]\n# cat references/absent.md\n")
        self.assertEqual(_references(mixed_missing, "SKILL.md"), {"references/absent.md"})
        warnings = check_source_references(mixed_missing, present)
        self.assertEqual([item["code"] for item in warnings], ["existing_broken_reference"])
        self.assertEqual(warnings[0]["reference"], "references/absent.md")
        self.assertEqual(
            _references("Read `references/present.md` before continuing.\n", "SKILL.md"),
            {"references/present.md"})
        self.assertEqual(
            _references("Read `references/absent.md` before continuing.\n", "SKILL.md"),
            {"references/absent.md"})
        self.assertEqual(
            _references(fenced("[doc](references/present.md)\n"), "SKILL.md"),
            {"references/present.md"})
        self.assertEqual(
            _references(fenced("[doc](references/absent.md)\n"), "SKILL.md"),
            {"references/absent.md"})
        self.assertEqual(
            [item["code"] for item in check_source_references(
                fenced("[doc](references/absent.md)\n"), present)],
            ["existing_broken_reference"])
        rejects(fenced("value = table[row][column]\n# [guide][missing]\n"))
        self.assertEqual(
            _references(fenced("value = table[row][column]\n# [doc](references/absent.md)\n"), "SKILL.md"),
            {"references/absent.md"})
        self.assertEqual(
            [item["code"] for item in check_source_references(
                fenced("value = table[row][column]\n# [doc](references/absent.md)\n"), present)],
            ["existing_broken_reference"])
        self.assertEqual(
            _references("[spaced](references/space%20name.md)\n", "SKILL.md"),
            {"references/space name.md"})
        self.assertEqual(
            _references("[site](https://example.invalid/x) [part](#section) [mail](mailto:a@b.invalid)\n",
                        "SKILL.md"),
            set())
        self.assertEqual(
            _references("[guide][notes]\n[notes]: references/present.md\n", "SKILL.md"),
            {"references/present.md"})

    def test_unsafe_and_unsupported_syntax_never_acquire_a_bypass(self):
        rejects(fenced("value = table[row][column]\n# [x](../secret.md)\n"),
                "unsafe_reference_link")
        rejects(fenced("value = table[row][column]\n# cat ../references/secret.md\n"),
                "unsafe_reference_link")
        rejects(fenced("value = table[row][column]\n# [x](file with spaces.md)\n"),
                "unsupported_reference_syntax")
        rejects(fenced("value = table[row][column]\n# call](unbalanced\n"),
                "unsupported_reference_syntax")
        rejects("[escape](../escape.md)\n", "unsafe_reference_link")
        rejects("[escape](/etc/passwd)\n", "unsafe_reference_link")

    def test_nested_quoted_and_list_markdown_stays_checked(self):
        rejects("> See [guide][missing].\n")
        rejects("- [guide][missing]\n")
        rejects("1. See [guide][missing] and continue.\n")
        rejects("> ```python\n> table[row][column]\n> ```\n")
        rejects("- item\n  ```python\n  table[row][column]\n  ```\n")
        rejects("> table[row][column]\n")
        rejects("\t```python\n\ttable[row][column]\n\t```\n")
        self.assertEqual(
            _references("[guide][notes]\n  [notes]: references/present.md\n", "SKILL.md"),
            {"references/present.md"})
        # FIX1: the previous unlabelled-fence exemption was ambiguous.
        rejects(fenced("value = table[row][column]\n", language="") + "> synthetic quote\n")


class FencedBracketDiagnosticsTests(unittest.TestCase):
    def package(self, root: Path, body: str, **extra_files):
        root.mkdir(parents=True)
        for relative, data in extra_files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data if isinstance(data, bytes) else data.encode())
        (root / "SKILL.md").write_text(
            "---\nname: synthetic\ndescription: synthetic fixture\n---\n" + body,
            encoding="utf-8")
        return root

    def test_diagnostic_reports_corrected_pair_as_non_rejecting_occurrence(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = self.package(Path(tmp) / "synthetic", fenced("value = table[row][column]\n"))
            report = diagnose(root)
            self.assertEqual(report["status"], "observed")
            self.assertEqual(report["checker_document_errors"], {})
            self.assertEqual(report["checker_unattributed_documents"], [])
            rows = [row for row in report["occurrences"] if row["syntax"] == "markdown_label"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["context"], "fenced_code")
            self.assertEqual(rows[0]["classification"], "apparent_literal_example")
            self.assertEqual(rows[0]["reason"], "fenced_code_non_link_bracket_pair")
            self.assertIs(rows[0]["checker_would_reject"], False)

    def test_mixed_fence_attributes_only_genuine_unbound_label(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            body = fenced("value = table[row][column]\n# [guide][missing]\n")
            root = self.package(Path(tmp) / "synthetic", body)
            report = diagnose(root)
            self.assertEqual(report["checker_document_errors"], {"SKILL.md": "unresolved_reference"})
            self.assertEqual(report["checker_unattributed_documents"], [])
            rows = [row for row in report["occurrences"] if row["syntax"] == "markdown_label"]
            self.assertEqual(len(rows), 2)
            pair = next(row for row in rows if row["context"] == "fenced_code" and
                        row["reason"] == "fenced_code_non_link_bracket_pair")
            genuine = next(row for row in rows if row is not pair)
            self.assertIs(pair["checker_would_reject"], False)
            self.assertIs(genuine["checker_would_reject"], True)

    def test_matching_markdown_definition_keeps_the_pair_under_label_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            body = fenced("value = table[row][column]\n") + "\n[column]: references/absent.md\n"
            root = self.package(Path(tmp) / "synthetic", body)
            report = diagnose(root)
            self.assertEqual(report["checker_document_errors"], {})
            pair, = [row for row in report["occurrences"] if row["syntax"] == "markdown_label"]
            self.assertEqual(pair["normalized_target"], "references/absent.md")
            self.assertIs(pair["checker_would_reject"], True)

    def test_lone_cr_display_does_not_exempt_a_different_raw_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            # The legacy checker has a cross-CR label span. The display
            # scanner has a different, line-local span and cannot clear it.
            body = "Read [unfinished\r```python\rvalue = table[row][column]\r```\r"
            root = self.package(Path(tmp) / "synthetic", body)
            report = diagnose(root)
            self.assertEqual(report["checker_document_errors"], {"SKILL.md": "unresolved_reference"})
            self.assertEqual(report["checker_unattributed_documents"], ["SKILL.md"])
            pair, = [row for row in report["occurrences"] if row["syntax"] == "markdown_label"]
            self.assertNotEqual(pair["reason"], "fenced_code_non_link_bracket_pair")
            self.assertIsNone(pair["checker_would_reject"])

    def test_unclosed_or_markdown_fence_pair_still_rejected_in_diagnostics(self):
        import tempfile
        cases = {
            "unclosed": "```python\ntable[row][column]\n",
            "mismatched": "```python\ntable[row][column]\n~~~\n",
            "markdown": fenced("table[row][column]\n", language="md"),
            "inline": "Evaluate `table[row][column]`.\n",
        }
        for label, body in cases.items():
            with self.subTest(label=label), tempfile.TemporaryDirectory() as tmp:
                root = self.package(Path(tmp) / "synthetic", body)
                report = diagnose(root)
                self.assertEqual(report["checker_document_errors"], {"SKILL.md": "unresolved_reference"})
                rows = [row for row in report["occurrences"] if row["syntax"] == "markdown_label"]
                self.assertEqual(len(rows), 1)
                self.assertIs(rows[0]["checker_would_reject"], True)

    def test_prose_genuine_label_remains_ambiguous_with_exempt_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            body = fenced("value = table[row][column]\n") + "\n[guide][missing]\n"
            root = self.package(Path(tmp) / "synthetic", body)
            report = diagnose(root)
            self.assertEqual(report["checker_document_errors"], {"SKILL.md": "unresolved_reference"})
            self.assertEqual(report["checker_unattributed_documents"], [])
            rows = [row for row in report["occurrences"] if row["syntax"] == "markdown_label"]
            pair = next(row for row in rows if row["context"] == "fenced_code" and
                        row["reason"] == "fenced_code_non_link_bracket_pair")
            prose = next(row for row in rows if row is not pair)
            self.assertIs(pair["checker_would_reject"], False)
            self.assertEqual(prose["classification"], "ambiguous_unbound_label")
            self.assertIs(prose["checker_would_reject"], True)

    def test_supporting_file_pair_and_dependency_attribution_consistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.package(
                Path(tmp) / "synthetic",
                "Read [guide](references/notes.md).\n",
                **{"references/notes.md": fenced("value = table[row][column]\n# cat references/absent.md\n")})
            report = diagnose(root)
            self.assertEqual(report["checker_document_errors"], {})
            self.assertEqual(report["checker_unattributed_documents"], [])
            notes = [row for row in report["occurrences"] if row["source_document"] == "references/notes.md"]
            pair = next(row for row in notes if row["syntax"] == "markdown_label")
            mention = next(row for row in notes if row["syntax"] == "support_path_mention")
            self.assertIs(pair["checker_would_reject"], False)
            self.assertEqual(mention["classification"], "apparent_literal_example")
            self.assertIs(mention["checker_would_reject"], True)


class FencedBracketProposalTests(ProposalTestBase):
    PROSE = ("The synthetic catalog contains one row for each sample collected during "
             "the previous lab run.")

    def proposed_body(self, fenced_text: str) -> str:
        return (
            "## When to Use\n\nUse this synthetic skill to validate fenced bracket pairs.\n\n"
            "## Procedure\n\n"
            "1. Run `hermes-skill-manager doctor --json` and confirm the stored baseline.\n\n"
            "## Notes\n\n"
            + self.PROSE + "\n\n" + fenced(fenced_text) + "\n")

    def artifact_path(self, name: str) -> Path:
        parent = self.tmp / "review"
        parent.mkdir(mode=0o700, exist_ok=True)
        return parent / name

    def test_minimal_fixture_generates_no_changes_and_preserves_source(self):
        body = "## When to Use\n\nUse this synthetic skill.\n\n" + fenced("value = table[row][column]\n")
        self.write("demo", body=body)
        before = snapshot(self.root)
        report = run_proposal(self.root, "demo")
        self.assertEqual(report["status"], "no_changes", report.get("reason"))
        self.assertEqual(report["reason"], "no_changes_proposed")
        self.assertEqual(snapshot(self.root), before)

    def test_proposal_generation_validation_and_apply_refusal(self):
        body = self.proposed_body("value = table[row][column]\n")
        self.write("demo", body=body)
        before = snapshot(self.root)
        out = self.artifact_path("proposal-1")
        result = run_cli(["proposal", "generate", "--root", str(self.root), "--skill", "demo",
                          "--artifact-dir", str(out), "--json"], self.tmp)
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(report["status"], "proposed", report)
        self.assertTrue(report["proposal"]["verification"]["references_resolved"])
        self.assertTrue(report["artifacts"]["written"])
        self.assertEqual(snapshot(self.root), before)

        validated = review(self.root, "demo", out)
        self.assertEqual(validated["status"], "validated", validated)
        digest = validated["review_digest"]
        self.assertTrue(validated["review_digest_matched"] is False)
        applied = review(self.root, "demo", out, digest, apply=True)
        self.assertEqual(applied["status"], "unsupported")
        self.assertEqual(applied["reason"], "no_qualified_native_mutation_path")
        self.assertFalse(applied["persisted"])
        self.assertFalse(applied["native_approval_staged"])
        self.assertEqual(snapshot(self.root), before)

        cli_validate = run_cli(["proposal", "validate", "--root", str(self.root), "--skill", "demo",
                                "--artifact-dir", str(out), "--json"], self.tmp)
        self.assertEqual(cli_validate.returncode, 0, cli_validate.stderr + cli_validate.stdout)
        cli_apply = run_cli(["proposal", "apply", "--root", str(self.root), "--skill", "demo",
                             "--artifact-dir", str(out), "--reviewed-digest", digest, "--json"], self.tmp)
        self.assertEqual(cli_apply.returncode, 1, cli_apply.stderr + cli_apply.stdout)
        self.assertEqual(json.loads(cli_apply.stdout)["status"], "unsupported")
        self.assertEqual(snapshot(self.root), before)

    def test_supporting_file_bracket_pair_and_existing_notes_validate(self):
        existing = ("# Existing synthetic notes\n\n"
                    + fenced("value = table[row][column]\n"))
        body = self.proposed_body("value = table[row][column]\n")
        self.write("demo", body=body, extra_files={"references/notes.md": existing.encode()})
        before = snapshot(self.root)
        out = self.artifact_path("proposal-notes")
        report = run_proposal(self.root, "demo", artifact_dir=out)
        self.assertEqual(report["status"], "proposed", report.get("reason"))
        self.assertIn("references/notes.md", report["proposal"]["references"]["mentions"])
        self.assertEqual(review(self.root, "demo", out)["status"], "validated")
        self.assertEqual(snapshot(self.root), before)

    def test_missing_real_dependency_with_exempt_pair_still_rejected(self):
        body = self.proposed_body("value = table[row][column]\n# cat references/absent.md\n")
        self.write("demo", body=body)
        before = snapshot(self.root)
        out = self.artifact_path("proposal-missing")
        report = run_proposal(self.root, "demo", artifact_dir=out)
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report.get("reason"), "unresolved_reference")
        self.assertFalse(out.exists())
        self.assertEqual(snapshot(self.root), before)

    def test_tampered_and_stale_artifacts_still_reject(self):
        body = self.proposed_body("value = table[row][column]\n")
        self.write("demo", body=body)
        out = self.artifact_path("proposal-tamper")
        report = run_proposal(self.root, "demo", artifact_dir=out)
        self.assertEqual(report["status"], "proposed", report.get("reason"))
        validated = review(self.root, "demo", out)
        self.assertEqual(validated["status"], "validated")
        digest = validated["review_digest"]

        candidate = out / "candidate" / "SKILL.md"
        original = candidate.read_bytes()
        candidate.write_bytes(b"X" * len(original))
        self.assertEqual(review(self.root, "demo", out)["reason"], "candidate_bytes_mismatch")
        candidate.write_bytes(original)
        self.assertEqual(review(self.root, "demo", out)["status"], "validated")

        proposal_path = out / "proposal.json"
        original_json = proposal_path.read_bytes()
        document = json.loads(original_json)
        document["proposal"]["references"] = None
        proposal_path.write_text(json.dumps(document))
        self.assertEqual(review(self.root, "demo", out)["reason"], "proposal_reconstruction_mismatch")
        proposal_path.write_bytes(original_json)

        self.assertEqual(review(self.root, "demo", out, "0" * 64, apply=True)["reason"],
                         "review_digest_mismatch")
        self.assertEqual(review(self.root, "demo", out, apply=True)["reason"], "review_digest_required")

        skill = self.root / "skills" / "demo" / "SKILL.md"
        skill.write_text(skill.read_text() + "\nDescription text changed.\n")
        self.assertEqual(review(self.root, "demo", out, digest, apply=True)["reason"],
                         "source_manifest_mismatch")

        self.write("demo", body=body + "\n" + fenced("table[row][column]\n[guide][missing]\n"))
        self.assertEqual(review(self.root, "demo", out, "0" * 64)["status"], "rejected")

    def test_symlink_and_unsafe_package_entries_still_reject(self):
        package = self.write("demo", body=self.proposed_body("value = table[row][column]\n"))
        outside = self.tmp / "outside.md"
        outside.write_text("synthetic outside\n")
        (package / "references").mkdir(exist_ok=True)
        link = package / "references" / "link.md"
        link.symlink_to(outside)
        before = snapshot(self.root)
        report = run_proposal(self.root, "demo")
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report.get("reason"), "unsafe_package_entry")
        self.assertEqual(snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
