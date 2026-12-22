"""HSM-025 FIX2 (F05) definition-recognition regressions; synthetic only."""
from __future__ import annotations

import unittest
from pathlib import Path
import tempfile

from support import snapshot
from test_proposals import ProposalTestBase
from hermes_skill_manager.proposal_review import review
from hermes_skill_manager.proposal_source import ProposalRejected
from hermes_skill_manager.proposal_transform import _references, check_source_references
from hermes_skill_manager.proposals import run_proposal
from hermes_skill_manager.reference_diagnostics import diagnose


INDEX = "value = table[row][column]"
F05_SAMPLES = {
    "multiline-lf": "~~~python\nvalue = table[row][column]\n~~~\n\n[column]:\n  guide.md\n",
    "lone-cr-existent": "~~~python\rvalue = table[row][column]\r~~~\r\r[column]: guide.md\r",
    "lone-cr-outside": "~~~python\rvalue = table[row][column]\r~~~\r\r[column]: ../outside.md\r",
}
PROSE = ("The synthetic catalog contains one row for each sample collected during "
         "the previous lab run.")


def fenced(body: str = INDEX + "\n", language: str = "python", newline: str = "\n") -> str:
    return f"```{language}{newline}{body}```{newline}"


def package_with_body(root: Path, body: str, **extra_files) -> Path:
    package = root / "skills" / "demo"
    package.mkdir(parents=True, exist_ok=True)
    for relative, data in extra_files.items():
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
    (package / "SKILL.md").write_bytes(
        (b"---\nname: demo\ndescription: synthetic fixture\n---\n" + body.encode()))
    return package


class Fix2DefinitionRecognitionTests(unittest.TestCase):
    def assert_unresolved(self, text: str) -> None:
        with self.assertRaises(ProposalRejected) as caught:
            _references(text, "SKILL.md")
        self.assertEqual(caught.exception.reason, "unresolved_reference")

    def test_f05_reproductions_withhold_exemptions(self):
        for name, text in F05_SAMPLES.items():
            with self.subTest(name=name):
                self.assert_unresolved(text)
                with self.assertRaises(ProposalRejected) as caught:
                    check_source_references(text, {})
                self.assertEqual(caught.exception.reason, "unresolved_reference")

    def test_reproductions_reject_unsafe_targets_without_exemption(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in F05_SAMPLES.items():
                with self.subTest(name=name):
                    root = Path(tmp) / name
                    package = package_with_body(root, text)
                    report = diagnose(package)
                    self.assertEqual(report["checker_document_errors"],
                                     {"SKILL.md": "unresolved_reference"})
                    self.assertEqual(report["checker_unattributed_documents"], [])
                    labels = [row for row in report["occurrences"]
                              if row["syntax"] == "markdown_label"]
                    self.assertEqual(len(labels), 1)
                    self.assertIs(labels[0]["checker_would_reject"], True)
                    self.assertNotEqual(labels[0]["reason"],
                                        "fenced_code_non_link_bracket_pair")

    def test_matching_definition_with_lf_and_crlf_keeps_checks(self):
        for name, newline in (("lf", "\n"), ("crlf", "\r\n")):
            with self.subTest(name=name):
                text = (fenced(INDEX + newline, newline=newline) + newline
                        + f"[column]: guide.md{newline}")
                self.assertEqual(_references(text, "SKILL.md"), {"guide.md"})
                with tempfile.TemporaryDirectory() as tmp:
                    package = package_with_body(
                        Path(tmp), text, **{"guide.md": b"synthetic guide\n"})
                    report = diagnose(package)
                    self.assertEqual(report["checker_document_errors"], {})
                    pair, = [row for row in report["occurrences"]
                             if row["syntax"] == "markdown_label"]
                    self.assertEqual(pair["normalized_target"], "guide.md")
                    self.assertIs(pair["checker_would_reject"], False)
                    self.assertNotEqual(pair["reason"],
                                        "fenced_code_non_link_bracket_pair")

    def test_matching_definition_with_absent_or_unsafe_target(self):
        for name, newline in (("lf", "\n"), ("crlf", "\r\n")):
            with self.subTest(name=name):
                absent = (fenced(INDEX + newline, newline=newline) + newline
                          + f"[column]: references/absent.md{newline}")
                self.assertEqual(_references(absent, "SKILL.md"), {"references/absent.md"})
                warnings = check_source_references(absent, {})
                self.assertEqual([item["code"] for item in warnings],
                                 ["existing_broken_reference"])
                self.assertEqual(warnings[0]["reference"], "references/absent.md")

                unsafe = (fenced(INDEX + newline, newline=newline) + newline
                          + f"[column]: ../outside.md{newline}")
                with self.assertRaises(ProposalRejected) as caught:
                    _references(unsafe, "SKILL.md")
                self.assertEqual(caught.exception.reason, "unsafe_reference_link")

    def test_line_endings_for_positive_control_and_definitions(self):
        positives = (
            f"```python\n{INDEX}\n```\n",
            f"```python\r\n{INDEX}\r\n```\r\n",
            f"```python\r{INDEX}\r```\r",
            f"```python\r\n{INDEX}\n```\r",
        )
        for text in positives:
            with self.subTest(positive=text):
                self.assertEqual(_references(text, "SKILL.md"), set())

        recognized = (
            f"```python\n{INDEX}\n```\n\n[column]: guide.md\n",
            f"```python\r\n{INDEX}\r\n```\r\n\r\n[column]: guide.md\r\n",
            f"```python\r{INDEX}\r```\r\n\n[column]: guide.md\r",
        )
        for text in recognized:
            with self.subTest(recognized=text):
                self.assertEqual(_references(text, "SKILL.md"), {"guide.md"})

        unresolved = (
            f"```python\r{INDEX}\r```\r\r[column]: guide.md\r",
            f"```python\n{INDEX}\n```\n\r[column]: guide.md\r",
            f"```python\r\n{INDEX}\r\n```\r\n\r[column]:\n  guide.md\r",
        )
        for text in unresolved:
            with self.subTest(unresolved=text):
                self.assert_unresolved(text)

    def test_ambiguous_malformed_and_duplicate_definitions_fail_closed(self):
        cases = {
            "duplicate": fenced() + "\n[column]: guide.md\n[column]: other.md\n",
            "duplicate-normalized": (fenced() + "\n[Column]: guide.md\n"
                                     "[ column ]: guide.md\n"),
            "malformed-space-before-colon": fenced() + "\n[column] : guide.md\n",
            "malformed-empty-destination": fenced() + "\n[column]:\n",
            "malformed-colon-next-line": fenced() + "\n[column]\n: guide.md\n",
            "malformed-empty-label": fenced() + "\n[]: guide.md\n",
            "malformed-nested-label": fenced() + "\n[a[b]]: guide.md\n",
            "malformed-multiline-label": fenced() + "\n[col\numn]: guide.md\n",
            "quoted-definition": fenced() + "\n> [column]: guide.md\n",
            "indented-definition": fenced() + "\n    [column]: guide.md\n",
            "escaped-definition": fenced() + "\n\\[column]: guide.md\n",
            "marker-inside-target": fenced() + "\n[other]: guide[column]: md\n",
            "cr-in-definition-label": fenced() + "\n[col\rumn]: guide.md\r",
            "malformed-multiline-angle-destination": fenced() + "\n[other]: <\n  guide.md>\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.assert_unresolved(text)

    def test_valid_positive_controls_are_unchanged(self):
        cases = (
            fenced(),
            "~~~python\n" + INDEX + "\n~~~\n",
            fenced(INDEX + "\n# Synthetic comment\n\n# Another comment\n"),
            fenced('value = table["key"][0]\n'),
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(_references(text, "SKILL.md"), set())


class Fix2SurfaceAgreementTests(ProposalTestBase):
    def artifact_path(self, name: str) -> Path:
        parent = self.tmp / "review"
        parent.mkdir(mode=0o700, exist_ok=True)
        return parent / name

    def test_f05_diagnostic_generation_and_validation_agree(self):
        body = "## Notes\n\n" + PROSE + "\n\n" + fenced()
        package = self.write("demo", body=body)
        artifact = self.artifact_path("accepted")
        original = snapshot(self.root)
        generated = run_proposal(self.root, "demo", artifact_dir=artifact)
        self.assertEqual(generated["status"], "proposed", generated.get("reason"))
        self.assertEqual(review(self.root, "demo", artifact)["status"], "validated")
        self.assertEqual(snapshot(self.root), original)
        frozen_artifact = snapshot(artifact)

        for name, sample in F05_SAMPLES.items():
            with self.subTest(name=name):
                rejected_target = self.artifact_path("rejected-" + name)
                self.write("demo", body=body + "\n" + sample)
                before = snapshot(self.root)
                diagnosis = diagnose(package)
                self.assertEqual(diagnosis["checker_document_errors"],
                                 {"SKILL.md": "unresolved_reference"})
                self.assertEqual(diagnosis["checker_unattributed_documents"], [])
                labels = [row for row in diagnosis["occurrences"]
                          if row["syntax"] == "markdown_label"]
                self.assertEqual(len(labels), 2)
                for row in labels:
                    self.assertIs(row["checker_would_reject"], True)
                    self.assertNotEqual(row["reason"],
                                        "fenced_code_non_link_bracket_pair")
                for result in (run_proposal(self.root, "demo", artifact_dir=rejected_target),
                               review(self.root, "demo", artifact)):
                    self.assertEqual((result["status"], result.get("reason")),
                                     ("rejected", "unresolved_reference"))
                self.assertFalse(rejected_target.exists())
                self.assertEqual(snapshot(self.root), before)
                self.assertEqual(snapshot(artifact), frozen_artifact)

    def test_matching_definition_targets_agree_across_surfaces(self):
        existing_body = ("## Notes\n\n" + PROSE + "\n\n" + fenced()
                         + "\n[column]: guide.md\n")
        with self.subTest(target="existing"):
            self.write("demo", body=existing_body, extra_files={"guide.md": b"synthetic\n"})
            before = snapshot(self.root)
            diagnosis = diagnose(self.root / "skills" / "demo")
            self.assertEqual(diagnosis["checker_document_errors"], {})
            pair, = [row for row in diagnosis["occurrences"]
                     if row["syntax"] == "markdown_label"]
            self.assertEqual(pair["normalized_target"], "guide.md")
            self.assertIs(pair["checker_would_reject"], False)
            self.assertNotEqual(pair["reason"], "fenced_code_non_link_bracket_pair")
            artifact = self.artifact_path("existing")
            generated = run_proposal(self.root, "demo", artifact_dir=artifact)
            self.assertEqual(generated["status"], "proposed", generated.get("reason"))
            self.assertEqual(review(self.root, "demo", artifact)["status"], "validated")
            self.assertEqual(snapshot(self.root), before)

        with self.subTest(target="absent"):
            guide = self.root / "skills" / "demo" / "guide.md"
            if guide.exists():
                guide.unlink()
            self.write("demo", body=existing_body)
            before = snapshot(self.root)
            diagnosis = diagnose(self.root / "skills" / "demo")
            self.assertEqual(diagnosis["checker_document_errors"], {})
            pair, = [row for row in diagnosis["occurrences"]
                     if row["syntax"] == "markdown_label"]
            self.assertEqual(pair["normalized_target"], "guide.md")
            self.assertIs(pair["checker_would_reject"], True)
            no_artifact = self.artifact_path("absent")
            result = run_proposal(self.root, "demo", artifact_dir=no_artifact)
            self.assertEqual((result["status"], result.get("reason")),
                             ("rejected", "unresolved_reference"))
            self.assertFalse(no_artifact.exists())
            self.assertEqual(snapshot(self.root), before)

        with self.subTest(target="unsafe"):
            unsafe_body = ("## Notes\n\n" + PROSE + "\n\n" + fenced()
                           + "\n[column]: ../outside.md\n")
            self.write("demo", body=unsafe_body)
            before = snapshot(self.root)
            diagnosis = diagnose(self.root / "skills" / "demo")
            self.assertEqual(diagnosis["checker_document_errors"],
                             {"SKILL.md": "unsafe_reference_link"})
            pair, = [row for row in diagnosis["occurrences"]
                     if row["syntax"] == "markdown_label"]
            self.assertEqual(pair["classification"], "unsafe_path")
            self.assertNotEqual(pair["reason"], "fenced_code_non_link_bracket_pair")
            no_artifact = self.artifact_path("unsafe")
            result = run_proposal(self.root, "demo", artifact_dir=no_artifact)
            self.assertEqual((result["status"], result.get("reason")),
                             ("rejected", "unsafe_reference_link"))
            self.assertFalse(no_artifact.exists())
            self.assertEqual(snapshot(self.root), before)

        with self.subTest(validation="stale-artifact"):
            valid_body = "## Notes\n\n" + PROSE + "\n\n" + fenced()
            self.write("demo", body=valid_body)
            artifact = self.artifact_path("stale")
            self.assertEqual(run_proposal(self.root, "demo", artifact_dir=artifact)["status"],
                             "proposed")
            self.assertEqual(review(self.root, "demo", artifact)["status"], "validated")
            self.write("demo", body=valid_body + "\n" + F05_SAMPLES["multiline-lf"])
            current = snapshot(self.root)
            result = review(self.root, "demo", artifact)
            self.assertEqual((result["status"], result.get("reason")),
                             ("rejected", "unresolved_reference"))
            self.assertEqual(snapshot(self.root), current)


if __name__ == "__main__":
    unittest.main()
