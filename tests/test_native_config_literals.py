"""Differential checks of the manager subset against the pinned native loader."""
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qualification.hsm009 import live_profile  # noqa: E402
from hermes_skill_manager.proposal_source import read_native_state  # noqa: E402


@unittest.skipUnless(os.getenv('HSM_IMPORTS') and os.getenv('HSM_PYTHON'), 'requires pinned Hermes')
class NativeConfigLiteralTests(unittest.TestCase):
    def test_multiline_settings_native_interpretation(self):
        checkout = Path(os.environ['HSM_IMPORTS'])
        self.assertEqual(subprocess.check_output(['git', '-C', str(checkout), 'rev-parse', 'HEAD'],
                                               text=True).strip(), live_profile.PIN)
        code = '''
import json
from agent.skill_utils import get_external_skills_dirs, get_skill_create_dir
from approval.write_approval import write_approval_enabled
from hermes_cli.config import load_config_readonly
s = load_config_readonly()['skills']
print(json.dumps([write_approval_enabled('skills'), bool(s.get('inline_shell')),
                  str(get_skill_create_dir()), list(map(str, get_external_skills_dirs()))]))
'''
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / 'profile'
            root.mkdir()
            (root / 'skills').mkdir()
            external = base / 'external'
            external.mkdir()
            for settings, expected in [
                ('  write_approval:\n    true\n  create_dir:\n    external\n',
                 [True, False, str(root / 'external'), []]),
                ('  write_approval: >\n    true\n  inline_shell: |-\n    false\n'
                 '  create_dir:\n    ../external\n  external_dirs: >-\n    ../external\n',
                 [True, True, str(external), [str(external)]]),
                ('  inline_shell:\n    true\n  external_dirs:\n  - ../external\n',
                 [False, True, 'None', [str(external)]]),
                ('  inline_shell:\n    flag: false\n  create_dir:\n    path: ../external\n',
                 [False, True, 'None', []]),
            ]:
                with self.subTest(settings=settings):
                    (root / 'config.yaml').write_text('skills:\n' + settings)
                    env = {'HOME': str(base), 'HERMES_HOME': str(root), 'PYTHONPATH': str(checkout),
                           'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}
                    raw = subprocess.check_output([os.environ['HSM_PYTHON'], '-Bs', '-c', code],
                                                  cwd=base, env=env, text=True, timeout=60)
                    self.assertEqual(json.loads(raw), expected)
                    state = read_native_state(root)
                    self.assertIsNone(state.configuration_digest, state)
                    self.assertIsNone(state.configured_stores, state)

    def test_settings_and_store_paths(self):
        checkout = Path(os.environ['HSM_IMPORTS'])
        python = os.environ['HSM_PYTHON']
        with tempfile.TemporaryDirectory() as tmp, patch.object(live_profile, 'UNSANDBOXED', True):
            root = Path(tmp) / 'profile'
            root.mkdir()
            for name in ('skills', 'external', 'create'):
                (root / name).mkdir()
            for approval, shell in [('false', 'false'), ('"approve"', 'true'), ('yes', 'off')]:
                for external in ['external', '[external]', '\n    - external']:
                    with self.subTest(approval=approval, shell=shell, external=external):
                        text = ('''label: "a \\" # *example &example !example" # !comment\n'''
                                "other: 'it''s *example &example !example'\n"
                                f'skills:\n  write_approval: {approval}\n  inline_shell: {shell}\n'
                                f'  external_dirs: {external}\n  create_dir: create\n')
                        (root / 'config.yaml').write_text(text)
                        state = read_native_state(root)
                        self.assertIsNotNone(state.configuration_digest, state.errors)
                        assert state.configured_stores is not None
                        self.assertEqual(set(state.configured_stores), {root / 'external', root / 'create'})
                        native = live_profile.verify_native_settings(root, checkout, python, text, state.configured_stores)
                        self.assertEqual(native['approval'], state.approval_gate == 'on')
                        self.assertEqual(native['inline_shell'], state.inline_shell == 'on')
