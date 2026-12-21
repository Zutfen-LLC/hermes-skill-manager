"""Differential checks of the manager subset against the pinned native loader."""
import os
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
