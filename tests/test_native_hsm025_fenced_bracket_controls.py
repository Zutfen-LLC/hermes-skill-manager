"""Pinned native controls for HSM-025 fenced bracket-pair references.

Native explicit-file lookup is compared with HSM-inferred dependencies on a
disposable synthetic profile only. No production profile is read.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from hermes_skill_manager.proposal_transform import (  # noqa: E402
    _references,
    check_source_references,
    parse_document,
)

PIN = "750c82d8c6ea29fe0d431cd71d4baef86692eb64"
IMPORTS = os.environ.get("HSM_IMPORTS")
PYTHON = os.environ.get("HSM_PYTHON")

SKILL_TEXT = (
    "---\n"
    "name: synthetic-bracket-control\n"
    "description: synthetic fixture for native explicit file controls\n"
    "---\n"
    "\n"
    "Consult references/guide.md for details.\n"
    "\n"
    "```python\n"
    "value = table[row][column]\n"
    "```\n"
)


def tree_hashes(path: Path) -> dict[str, str]:
    return {str(item.relative_to(path)): hashlib.sha256(item.read_bytes()).hexdigest()
            for item in sorted(path.rglob("*")) if item.is_file()}


@unittest.skipUnless(IMPORTS and PYTHON, "pinned Hermes prerequisites unavailable")
class NativeFencedBracketControls(unittest.TestCase):
    def test_explicit_file_lookup_distinct_from_hsm_inferred_dependency(self):
        assert IMPORTS and PYTHON
        head = subprocess.run(["git", "-C", IMPORTS, "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=True)
        self.assertEqual(head.stdout.strip(), PIN)
        with tempfile.TemporaryDirectory(prefix="hsm025-native-") as tmp:
            root = Path(tmp) / "profile"
            package = root / "skills" / "synthetic-bracket-control"
            (package / "references").mkdir(parents=True)
            (package / "SKILL.md").write_text(SKILL_TEXT, encoding="utf-8")
            guide = "Synthetic explicit guide content.\n"
            (package / "references" / "guide.md").write_text(guide, encoding="utf-8")
            before = tree_hashes(package)

            _, frontmatter, body, _ = parse_document((package / "SKILL.md").read_bytes())
            self.assertTrue(frontmatter.startswith("---\n"))
            self.assertEqual(_references(body, "SKILL.md"), {"references/guide.md"})
            self.assertEqual(check_source_references(
                frontmatter + body, {"references/guide.md": guide.encode()}), [])

            code = (
                "import json\n"
                "from tools.skills_tool import skill_view\n"
                "paths = ['references/guide.md', 'references/absent.md', "
                "'table[row][column]']\n"
                "views = [json.loads(skill_view('synthetic-bracket-control', "
                "file_path=path, preprocess=False)) for path in paths]\n"
                "print(json.dumps({'success': [bool(view.get('success')) for view in views], "
                "'content': views[0].get('content') if views[0].get('success') else None, "
                "'missing_success': bool(views[1].get('success')), "
                "'bracket_success': bool(views[2].get('success'))}))\n"
            )
            env = {
                "HOME": tmp, "HERMES_HOME": str(root), "PYTHONPATH": IMPORTS,
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
                "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8",
                "HERMES_DISABLE_LAZY_INSTALLS": "1", "HF_HUB_OFFLINE": "1",
            }
            result = subprocess.run([PYTHON, "-Bs", "-c", code], env=env, cwd=tmp,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout.splitlines()[-1])
            self.assertEqual(report["success"], [True, False, False])
            self.assertEqual(report["content"], guide)
            self.assertFalse(report["missing_success"])
            self.assertFalse(report["bracket_success"])
            self.assertEqual(tree_hashes(package), before)
            self.assertEqual(before["SKILL.md"],
                             hashlib.sha256(SKILL_TEXT.encode()).hexdigest())


if __name__ == "__main__":
    unittest.main()
