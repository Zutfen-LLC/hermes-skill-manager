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
            (package / 'unlisted.txt').write_text('synthetic\n')
            (package / 'references' / 'internal-link').symlink_to('space name.md')
            (package / 'references' / 'outside-link').symlink_to('/etc/passwd')
            code = '''import json
from tools.skills_tool import skill_view
from tools.skill_linter import lint_content
from pathlib import Path
paths = ["references/space name.md", "references/space%20name.md", "unlisted.txt", "references/../SKILL.md", "references/internal-link", "references/outside-link"]
views = [json.loads(skill_view("synthetic-reference", file_path=p, preprocess=False)).get("success") for p in paths]
body = "---\\nname: synthetic-reference\\ndescription: fixture\\n---\\nExample: `references/missing.md`\\n```sh\\ncat references/fenced.md\\n```\\n"
findings = [f.rule for f in lint_content(body, skill_dir=Path("profile/skills/synthetic-reference"))]
print(json.dumps({"views": views, "dangling_count": findings.count("dangling-reference")}))
'''
            env = {'HOME': tmp, 'HERMES_HOME': str(root), 'PYTHONPATH': IMPORTS,
                   'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1',
                   'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8',
                   'HERMES_DISABLE_LAZY_INSTALLS': '1', 'HF_HUB_OFFLINE': '1'}
            result = subprocess.run([PYTHON, '-Bs', '-c', code], env=env, cwd=tmp,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout.splitlines()[-1])
            self.assertEqual(report['views'], [True, False, True, False, True, False])
            self.assertEqual(report['dangling_count'], 2)
