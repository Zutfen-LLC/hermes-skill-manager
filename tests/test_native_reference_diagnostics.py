"""Pinned native read-only file-view controls for reference diagnostics."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PIN = '750c82d8c6ea29fe0d431cd71d4baef86692eb64'
IMPORTS = os.environ.get('HSM_IMPORTS')
PYTHON = os.environ.get('HSM_PYTHON')


@unittest.skipUnless(IMPORTS and PYTHON, 'pinned Hermes prerequisites unavailable')
class NativeReferenceControls(unittest.TestCase):
    def test_explicit_native_view_path_resolution(self):
        assert IMPORTS and PYTHON
        head = subprocess.run(['git', '-C', IMPORTS, 'rev-parse', 'HEAD'],
                              capture_output=True, text=True, check=True)
        self.assertEqual(head.stdout.strip(), PIN)
        with tempfile.TemporaryDirectory(prefix='hsm022-native-') as tmp:
            root = Path(tmp) / 'profile'
            package = root / 'skills' / 'synthetic-reference'
            (package / 'references').mkdir(parents=True)
            (package / 'SKILL.md').write_text(
                '---\nname: synthetic-reference\ndescription: synthetic fixture\n---\n'
                'No source commands are executed.\n')
            (package / 'references' / 'space name.md').write_text('synthetic\n')
            (package / 'references' / 'nested').mkdir()
            (package / 'references' / 'nested' / 'guide.md').write_text('[sibling](../space%20name.md)\n')
            (package / 'unlisted.txt').write_text('synthetic\n')
            (package / 'references' / 'non-utf8.md').write_bytes(b'\xef\xbb\xbfexample\xff\r\n')
            (package / 'references' / 'internal-link').symlink_to('space name.md')
            outside = Path(tmp) / 'outside.txt'
            outside.write_text('synthetic outside fixture\n')
            (package / 'references' / 'outside-link').symlink_to(outside)
            code = '''import json
from tools.skills_tool import skill_view
from tools.skill_linter import lint_content
from tools.skill_manager_tool import _validate_file_path
from pathlib import Path
root = Path("profile/skills/synthetic-reference").absolute()
paths = ["references/space name.md", "references/space%20name.md", "unlisted.txt", "references/../SKILL.md",
         "references/internal-link", "references/outside-link", "references/nested/guide.md", "space name.md",
         "../space%20name.md", "./references/space name.md", str(root / "unlisted.txt"), "references/non-utf8.md"]
views = [json.loads(skill_view("synthetic-reference", file_path=p, preprocess=False)) for p in paths]
body = ("---\\nname: synthetic-reference\\ndescription: fixture\\n---\\n"
        "Example: `references/missing.md`\\n```sh\\ncat references/fenced.md\\ncat scripts/ignored.sh\\n```\\n")
findings = [f.rule for f in lint_content(body, skill_dir=root)]
content_only = [f.rule for f in lint_content(body)]
print(json.dumps({"views": [v.get("success") for v in views], "replacement_decode": views[-1]["content"] == "example\\ufffd\\n",
                  "dangling_count": findings.count("dangling-reference"),
                  "content_only_dangling_count": content_only.count("dangling-reference"),
                  "write_path_checks": [_validate_file_path(p) is None for p in
                      ("SKILL.md", "references/nested/guide.md", "templates/demo.yml", "assets/demo.bin",
                       "scripts/demo.sh", "unlisted.txt", "references/../SKILL.md")]}))
'''
            env = {'HOME': tmp, 'HERMES_HOME': str(root), 'PYTHONPATH': IMPORTS,
                   'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1',
                   'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8',
                   'HERMES_DISABLE_LAZY_INSTALLS': '1', 'HF_HUB_OFFLINE': '1'}
            result = subprocess.run([PYTHON, '-Bs', '-c', code], env=env, cwd=tmp,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout.splitlines()[-1])
            self.assertEqual(report['views'], [True, False, True, False, True, False,
                                               True, False, False, True, True, True])
            self.assertTrue(report['replacement_decode'])
            self.assertEqual(report['dangling_count'], 2)
            self.assertEqual(report['content_only_dangling_count'], 0)
            self.assertEqual(report['write_path_checks'], [True, True, True, True, True, False, False])

    def test_duplicate_name_and_exact_native_path_are_distinct(self):
        assert IMPORTS and PYTHON
        with tempfile.TemporaryDirectory(prefix='hsm022-native-') as tmp:
            root = Path(tmp) / 'profile'
            for parent in ('first', 'second'):
                package = root / 'skills' / parent / 'synthetic-duplicate'
                package.mkdir(parents=True)
                (package / 'SKILL.md').write_text(
                    '---\nname: synthetic-duplicate\ndescription: synthetic fixture\n---\n')
                (package / 'guide.md').write_text(parent)
            code = '''import json
from tools.skills_tool import skill_view
names = ["synthetic-duplicate", "first/synthetic-duplicate", "second/synthetic-duplicate"]
reports = [json.loads(skill_view(name, file_path="guide.md", preprocess=False)) for name in names]
print(json.dumps({"ambiguous": not reports[0]["success"] and sorted(reports[0]["load_names"]) == names[1:],
                  "exact": [p["content"] if p["success"] else None for p in reports[1:]]}))
'''
            env = {'HOME': tmp, 'HERMES_HOME': str(root), 'PYTHONPATH': IMPORTS,
                   'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1',
                   'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8',
                   'HERMES_DISABLE_LAZY_INSTALLS': '1', 'HF_HUB_OFFLINE': '1'}
            result = subprocess.run([PYTHON, '-Bs', '-c', code], env=env, cwd=tmp,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout.splitlines()[-1]),
                             {'ambiguous': True, 'exact': ['first', 'second']})
