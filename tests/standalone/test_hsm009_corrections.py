import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

from support import ROOT, SRC, snapshot
from test_proposals import ProposalTestBase, run_proposal
from hermes_skill_manager.inventory_roots import configured_stores
from hermes_skill_manager.proposal_source import _skills_setting, read_native_state


class MultilineConfigTests(ProposalTestBase):
    def test_direct_setting_reader_does_not_default_multiline_approval_off(self):
        self.assertEqual(_skills_setting('skills:\n  write_approval:\n    true\n', 'write_approval'), 'unknown')

    def test_multiline_native_fields_fail_closed(self):
        for field, values in {
            'write_approval': ['\n    true', 'false\n    true', '>\n    true', '|-\n    approve', '\n    other: true'],
            'inline_shell': ['\n    true', 'false\n    true', '>\n    false', '|-\n    false', '\n    other: false'],
            'create_dir': ['\n    ../external', '../a\n    b', '>\n    ../external', '|-\n    ../external', '\n    path: ../external'],
            'external_dirs': ['\n    ../external', '../a\n    b', '>\n    ../external', '|-\n    ../external',
                              '\n    path: ../external', '\n    - ../a\n      b', '\n    - >\n      ../external',
                              '\n    - ../a\n      - ../b'],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    (self.root / 'config.yaml').write_text(f'skills:\n  {field}: {value}\n')
                    state = read_native_state(self.root)
                    self.assertEqual((state.approval_gate, state.inline_shell, state.configured_stores),
                                     ('unknown', 'unknown', None))
                    self.assertIn({'path': 'config.yaml', 'reason': 'configured_roots_not_established'},
                                  configured_stores(self.root)[1])

    def test_external_block_sequence_controls(self):
        for indent in ('  ', '    '):
            with self.subTest(indent=indent):
                (self.root / 'config.yaml').write_text(
                    f'skills:\n  external_dirs:\n{indent}- ../a\n\n{indent}- "../b"\n  write_approval: false\n')
                state = read_native_state(self.root)
                self.assertEqual(state.approval_gate, 'off')
                assert state.configured_stores is not None
                self.assertEqual(set(state.configured_stores), {self.tmp / 'a', self.tmp / 'b'})

    def test_multiline_gate_rejects_otherwise_eligible_proposal(self):
        self.write('demo')
        config = self.root / 'config.yaml'
        config.write_text('skills:\n  write_approval: false\n')
        self.assertEqual(run_proposal(self.root, 'demo')['status'], 'proposed')
        config.write_text('skills:\n  write_approval:\n    true\n  create_dir:\n    external\n')
        before = snapshot(self.tmp)
        report = run_proposal(self.root, 'demo')
        self.assertEqual(report['status'], 'rejected')
        self.assertEqual(report['reason'], 'metadata_unavailable')
        self.assertEqual(report['eligibility']['protection']['approval_gate'], 'unknown')
        self.assertEqual(snapshot(self.tmp), before)

    def test_multiline_create_dir_blocks_artifact_destination(self):
        self.write('demo')
        external = self.tmp / 'external'
        external.mkdir(mode=0o700)
        output = external / 'proposal'
        (self.root / 'config.yaml').write_text('skills:\n  create_dir:\n    ../external\n')
        before = snapshot(self.tmp)
        proposal = run_proposal(self.root, 'demo', artifact_dir=output)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(proposal['status'], 'rejected')
        self.assertEqual(proposal['reason'], 'metadata_unavailable')
        self.assertIsNone(proposal['review_context']['configured_stores'])

    def test_multiline_create_dir_blocks_qualification_destination(self):
        external = self.tmp / 'external'
        external.mkdir(mode=0o700)
        output = external / 'qualification'
        (self.root / 'config.yaml').write_text('skills:\n  create_dir:\n    ../external\n')
        before = snapshot(self.tmp)
        harness = subprocess.run([sys.executable, '-B', str(ROOT / 'qualification/hsm009/live_profile.py'),
            '--root', str(self.root), '--manager', '/does-not-exist', '--private-dir', str(output),
            '--sanitized-out', str(self.tmp / 'aggregate.json'), '--hermes-checkout', '/does-not-exist',
            '--unsandboxed-for-tests'], env=dict(os.environ, HSM009_TEST_ONLY='1'),
            capture_output=True, text=True)
        self.assertNotEqual(harness.returncode, 0)
        self.assertIn('unsafe qualification destination', harness.stderr)
        self.assertEqual(snapshot(self.tmp), before)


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
