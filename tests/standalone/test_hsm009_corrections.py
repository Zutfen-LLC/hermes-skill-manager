import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

from support import ROOT, SRC


class CorrectionTests(unittest.TestCase):
    def test_unsupported_configurations_remain_closed(self):
        cases = {
            'value: &anchor false\nskills:\n  write_approval: *anchor\n': 'native_config_yaml_indirection',
            'skills:\n  <<: {write_approval: false}\n': 'native_config_yaml_indirection',
            'skills:\n  write_approval: !!bool false\n': 'native_config_yaml_indirection',
            'skills: {}\nskills: {}\n': 'native_config_duplicate_mapping',
            'skills:\n  write_approval: false\n  write_approval: true\n': 'native_config_ambiguous_skills_mapping',
            'settings: "unfinished *alias\nskills: {}\n': 'native_config_malformed_quote',
            'settings: "invalid \\q"\nskills: {}\n': 'native_config_malformed_quote',
            'skills:\n  inline_shell: "false"\n': 'native_config_inline_shell_ambiguous',
            'skills:\n  create_dir: "$HOME/native"\n': 'native_config_unsupported_store_path',
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'skills').mkdir()
            env = dict(os.environ, PYTHONPATH=str(SRC))
            for text, reason in cases.items():
                with self.subTest(text=text):
                    (root / 'config.yaml').write_text(text)
                    got = subprocess.run([sys.executable, '-B', '-c',
                        'from pathlib import Path; import sys; '
                        'from hermes_skill_manager.proposal_source import read_native_state; '
                        's=read_native_state(Path(sys.argv[1])); '
                        'assert s.approval_gate == "unknown" and s.configured_stores is None; '
                        'print(s.errors[0]["reason"])', tmp], env=env, capture_output=True, text=True, check=True)
                    self.assertEqual(got.stdout.strip(), reason)

    def test_quoted_tokens_do_not_hide_literal_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'skills').mkdir()
            (root / 'config.yaml').write_text(
                'label: "escaped \\" quote # *alias &anchor !tag" # &comment\n'
                "other: 'it''s literal *alias &anchor !tag'\n"
                'skills:\n  write_approval: false\n  inline_shell: true\n')
            env = dict(os.environ, PYTHONPATH=str(SRC))
            got = subprocess.run([sys.executable, '-B', '-c',
                'from pathlib import Path; import sys; '
                'from hermes_skill_manager.proposal_source import read_native_state; '
                's=read_native_state(Path(sys.argv[1])); print(s.approval_gate,s.inline_shell)', tmp],
                env=env, capture_output=True, text=True, check=True)
            self.assertEqual(got.stdout, 'off on\n')

    def test_rejected_destinations_leave_tree_unchanged(self):
        def snapshot(base):
            return {str(p.relative_to(base)): (stat.S_IMODE(p.lstat().st_mode),
                     os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None)
                    for p in base.rglob('*')}

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / 'profile'
            root.mkdir()
            (root / 'existing').mkdir(mode=0o755)
            native_file = root / 'keep'
            native_file.write_text('unchanged')
            (base / 'alias').symlink_to(root, target_is_directory=True)
            (base / 'existing').mkdir(mode=0o700)
            (base / 'existing/isolated-profile').mkdir()
            (base / 'existing/isolated-profile/keep').write_text('foreign')
            (base / 'external').mkdir()
            (base / 'create').mkdir()
            (root / 'config.yaml').write_text('skills:\n  external_dirs: ../external\n  create_dir: ../create\n')
            before = snapshot(base)
            output = base / 'aggregate.json'
            for private, sanitized in ((root / 'new', output), ('profile/new', output),
                    (base / 'alias/new', output), (root / 'existing', output),
                    (base / 'new', native_file), (base / 'existing', output),
                    (base / 'external/new', output), (base / 'new', base / 'create/result')):
                with self.subTest(private=private, sanitized=sanitized):
                    done = subprocess.run([sys.executable, '-B', str(ROOT / 'qualification/hsm009/live_profile.py'),
                        '--root', str(root), '--manager', '/does-not-exist', '--private-dir', str(private),
                        '--sanitized-out', str(sanitized), '--hermes-checkout', '/does-not-exist'],
                        cwd=base, capture_output=True, text=True)
                    self.assertNotEqual(done.returncode, 0)
                    self.assertEqual(snapshot(base), before)
                    self.assertIn('unsafe qualification destination', done.stderr)
