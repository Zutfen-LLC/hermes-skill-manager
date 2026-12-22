"""HSM-025 FIX1 regressions, using only synthetic reference text and packages."""
from __future__ import annotations

import unittest

from support import snapshot
from test_proposals import ProposalTestBase
from hermes_skill_manager.proposal_review import review
from hermes_skill_manager.proposal_source import ProposalRejected
from hermes_skill_manager.proposal_transform import _references, check_source_references
from hermes_skill_manager.proposals import run_proposal
from hermes_skill_manager.reference_diagnostics import diagnose


INDEX = "value = table[row][column]\n"
FINDINGS = {
    "F01": "  ```text\n  note\n```\nRead[guide][missing].\n```python\npass\n```\n",
    "F02": "  ````markdown\n```python\nRead[guide][missing].\n```\n  ````\n",
    "F03": '```python\nmessage = "Read[guide][missing]."\n```\n',
    "F04": '```python\nvalue = table["two words"][column]\n```\n',
}


def fenced(body, language="python"):
    return f"```{language}\n{body}```\n"


class Fix1RecognitionTests(unittest.TestCase):
    def assert_unresolved(self, text):
        with self.assertRaises(ProposalRejected) as caught:
            _references(text, "SKILL.md")
        self.assertEqual(caught.exception.reason, "unresolved_reference")

    def test_f01_indented_opener_does_not_hide_intervening_prose(self):
        self.assert_unresolved(FINDINGS["F01"])

    def test_f02_nested_markdown_fences_do_not_enable_inner_fences(self):
        self.assert_unresolved(FINDINGS["F02"])

    def test_f03_string_is_not_an_index_expression(self):
        self.assert_unresolved(FINDINGS["F03"])

    def test_f04_quoted_atoms_with_spaces_do_not_qualify(self):
        self.assert_unresolved(FINDINGS["F04"])

    def test_excluded_fences_are_structural_even_around_valid_python(self):
        valid = fenced(INDEX)
        # The backtick closer is shorter than the outer tilde opener and is a
        # different delimiter. The apparent Python block is outer content.
        cases = {
            "indented-long-markdown": "  ````markdown\n" + valid + "  ````\n",
            "tilde-markdown-with-backtick-inner": "~~~~markdown\n" + valid + "~~~~\n",
            "same-marker-short-inner": "````text\n" + valid + "````\n",
            "indented-shell-with-tilde-inner": "   ```sh\n~~~python\n" + INDEX + "~~~\n```\n",
            "unclosed-excluded": "  ````markdown\n" + valid,
            "four-space-unknown": "    ````markdown\n" + valid + "    ````\n",
            "tab-unknown": "\t````markdown\n" + valid + "\t````\n",
            "list-with-indented-outer": "- Example:\n  ````markdown\n" + valid + "  ````\n",
            "blockquote": "> ```python\n> " + INDEX + "> ```\n",
            "frontmatter-lookalike": "---\n  ````markdown\n---\n" + valid + "  ````\n",
            "assignment-shaped-prose-between-fences": "  ```text\n  note\n```\n" + INDEX + valid,
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.assert_unresolved(text)
        self.assertEqual(_references("  ```text\n  note\n```\n" + valid, "SKILL.md"), set())
        self.assertEqual(_references("  ````markdown\n```python\npass\n```\n  ````\n" + valid,
                                     "SKILL.md"), set())

    def test_non_code_and_uncertain_expressions_do_not_qualify(self):
        cases = {
            "comment": fenced("# Read[guide][missing].\n"),
            "comment-in-otherwise-recognizable-block": fenced(INDEX + "# Read[guide][missing].\n"),
            "docstring-with-assignment-shaped-line": fenced('"""Synthetic documentation.\n' + INDEX + '"""\n'),
            "markdown-template-in-python-string": fenced('page = """# Markdown template\n' + INDEX + '"""\n'),
            "markdown-template-container": "{% raw %}\n" + fenced(INDEX) + "{% endraw %}\n",
            "html-comment": "<!--\n" + fenced(INDEX) + "-->\n",
            "html-documentation-block": "<pre>\n" + fenced(INDEX) + "</pre>\n",
            "markdown-attribute": fenced(INDEX, "python {.markdown}"),
            "info-string-attributes": fenced(INDEX, 'python title="Example"'),
            "ambiguous-language": fenced(INDEX, "py"),
            "unknown-language": fenced(INDEX, "assembly"),
            "no-language": fenced(INDEX, ""),
            "bare-receiver": fenced("Read[guide][missing]\n"),
            "invalid-assignment": fenced("return = table[row][column]\n"),
            "call-receiver": fenced("value = lookup()[row][column]\n"),
            "trailing-ambiguous-expression": fenced("value = table[row][column].\n"),
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.assert_unresolved(text)

    def test_list_fence_cannot_consume_the_start_of_a_root_markdown_fence(self):
        # The unindented tilde opener ends the list. A backtick line inside
        # that root fence must not be treated as the list fence's closer.
        for continuation in ("", "Lazy list continuation.\n"):
            with self.subTest(continuation=continuation):
                text = "- Example\n" + continuation + "  ```sh\n~~~~markdown\n```\n" + fenced(INDEX) + "~~~~\n"
                self.assert_unresolved(text)

    def test_escaped_whitespace_and_ambiguous_atoms_do_not_qualify(self):
        atoms = (r'"two\twords"', r'"two\x20words"', r'"two\u0020words"',
                 r'"two\040words"', '"two%20words"', '"two\N{NO-BREAK SPACE}words"',
                 r'"\x6bey"', '"café"', '""', '"' + 'x' * 63 + '"', '012')
        for atom in atoms:
            with self.subTest(atom=atom):
                self.assert_unresolved(fenced(f"value = table[{atom}][column]\n"))
        self.assert_unresolved(fenced("# coding: utf-7\n" + INDEX))

    def test_template_document_is_not_a_code_context_for_exemption(self):
        with self.assertRaises(ProposalRejected) as caught:
            _references(fenced(INDEX), "templates/example.md")
        self.assertEqual(caught.exception.reason, "unresolved_reference")


class Fix1SurfaceAgreementTests(ProposalTestBase):
    def test_findings_block_generation_and_review_with_same_diagnostic_reason(self):
        private = self.tmp / "review"
        private.mkdir(mode=0o700)
        artifact = private / "accepted"
        rejected_target = private / "rejected"
        body = ("## Notes\n\n"
                "The synthetic catalog contains one row for each sample collected during the previous lab run.\n\n")
        package = self.write("demo", body=body + fenced(INDEX))
        original = snapshot(self.root)
        accepted = run_proposal(self.root, "demo", artifact_dir=artifact)
        self.assertEqual(accepted["status"], "proposed", accepted.get("reason"))
        self.assertTrue(accepted["proposal"]["verification"]["references_resolved"])
        self.assertEqual(review(self.root, "demo", artifact)["status"], "validated")
        self.assertEqual(snapshot(self.root), original)
        frozen_artifact = snapshot(artifact)

        for name, finding in FINDINGS.items():
            with self.subTest(name=name):
                self.write("demo", body=body + fenced(INDEX) + "\n" + finding)
                before = snapshot(self.root)
                diagnosis = diagnose(package)
                self.assertEqual(diagnosis["checker_document_errors"], {"SKILL.md": "unresolved_reference"})
                self.assertEqual(diagnosis["checker_unattributed_documents"], [])
                labels = [row for row in diagnosis["occurrences"] if row["syntax"] == "markdown_label"]
                self.assertEqual([row["checker_would_reject"] for row in labels], [False, True])
                self.assertEqual(labels[0]["reason"], "fenced_code_non_link_bracket_pair")
                for result in (run_proposal(self.root, "demo", artifact_dir=rejected_target),
                               review(self.root, "demo", artifact)):
                    self.assertEqual((result["status"], result.get("reason")), ("rejected", "unresolved_reference"))
                self.assertFalse(rejected_target.exists())
                self.assertEqual(snapshot(self.root), before)
                self.assertEqual(snapshot(artifact), frozen_artifact)

    def test_real_bound_label_and_inline_target_are_still_required(self):
        artifact = self.tmp / "reviewed"
        body = ("## Notes\n\n"
                "The synthetic catalog contains one row for each sample collected during the previous lab run.\n\n"
                + fenced(INDEX + "# Read[guide][needed].\n# [extra](references/extra.md)\n")
                + "\n[needed]: references/guide.md\n")
        guide, extra = "references/guide.md", "references/extra.md"
        self.assertEqual(_references(body, "SKILL.md"), {guide, extra})
        self.assertEqual({w["reference"] for w in check_source_references(body, {})}, {guide, extra})
        package = self.write("demo", body=body, extra_files={guide: b"Synthetic guide.\n", extra: b"Synthetic extra.\n"})
        before = snapshot(self.root)
        generated = run_proposal(self.root, "demo", artifact_dir=artifact)
        self.assertEqual(generated["status"], "proposed", generated.get("reason"))
        self.assertEqual(review(self.root, "demo", artifact)["status"], "validated")
        self.assertEqual(snapshot(self.root), before)
        frozen_artifact = snapshot(artifact)

        for target, contents in ((guide, b"Synthetic guide.\n"), (extra, b"Synthetic extra.\n")):
            with self.subTest(target=target):
                (package / target).unlink()
                current = snapshot(self.root)
                diagnostic = diagnose(package)
                self.assertEqual(diagnostic["checker_document_errors"], {})
                self.assertEqual(diagnostic["checker_unattributed_documents"], [])
                self.assertIn(target, {row["normalized_target"] for row in diagnostic["occurrences"]
                                       if row["checker_would_reject"] is True})
                no_artifact = self.tmp / "must-not-exist"
                for result in (run_proposal(self.root, "demo", artifact_dir=no_artifact),
                               review(self.root, "demo", artifact)):
                    self.assertEqual((result["status"], result.get("reason")), ("rejected", "unresolved_reference"))
                self.assertFalse(no_artifact.exists())
                self.assertEqual(snapshot(self.root), current)
                self.assertEqual(snapshot(artifact), frozen_artifact)
                (package / target).write_bytes(contents)
