"""Exercise the CI entry point against disposable copies, never the archive."""
import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import verify


class TestRec01(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'src').symlink_to(verify.HERE.parents[1] / 'src')
        self.here = shutil.copytree(verify.HERE, root / 'research/hsm-034',
                                    ignore=shutil.ignore_patterns('__pycache__', '.pytest_cache'))
        self.exp = self.here / 'experiment'
        self.raw = self.exp / 'raw_rec01'
        self.out = self.exp / 'results_rec01'

    def entry(self):
        # Skip unrelated suites (including this one), not either REC01 process.
        run = verify.run_suite
        calls = []

        def selective(argv, cwd, **kwargs):
            if argv[1] == '-m':
                return []
            calls.append((Path(argv[1]).name, argv[2:], cwd))
            return run(argv, cwd, **kwargs)

        output = io.StringIO()
        with patch.object(verify, 'HERE', self.here), patch.object(verify, 'EXP', self.exp), \
                patch.object(verify, 'run_suite', selective), \
                patch.object(verify, 'check_report_replay', return_value=[]), \
                contextlib.chdir(self.here.parents[1]), contextlib.redirect_stdout(output):
            status = verify.main()
        return status, calls, output.getvalue()

    def test_ci_replays_completed_campaign_from_other_cwd(self):
        status, calls, log = self.entry()
        self.assertEqual(status, 0, log)
        self.assertIn(('replay.py', ['--raw', 'raw_rec01', '--out', 'results_rec01',
                                     '--request-prefix', 'REC01.'], self.exp), calls)
        self.assertIn(('audit_rec01.py', [], self.exp), calls)

    def test_no_completion_sentinel_escape(self):
        shutil.rmtree(self.raw)
        shutil.rmtree(self.out)
        (self.exp / 'RESULTS_REC01.md').unlink()
        self.assertNotEqual(self.entry()[0], 0)

    def test_damage(self):
        response = self.raw / 'REC01.H.t01-cistern-desalting.json'
        ledger = self.out / 'broker-ledger.jsonl'
        candidate = self.out / 'candidates/t02-glasshouse-shading/original/SKILL.md'
        cases = [
            ('missing truncated response', response, lambda b: None),
            ('marker', response.with_suffix('.sent'), lambda b: b'0' * 64),
            ('duplicate pair', ledger, lambda b: b + b''.join(b.splitlines(True)[:2])),
            ('missing settlement', ledger, lambda b: b''.join(b.splitlines(True)[:-1])),
            ('malformed ledger', ledger, lambda b: b + b'{'),
            ('provider', response, lambda b: b.replace(b'DeepInfra', b'DeepInfraX')),
            ('model', ledger, lambda b: b.replace(b'flash-1214', b'flash-1215')),
            ('token', ledger, lambda b: b.replace(b'879,', b'878,', 1)),
            ('cost', response, lambda b: b.replace(b'0.000674142', b'0.000674143')),
            ('identity', response, lambda b: b.replace(b'REC01.H.', b'REC02.H.')),
            ('admission', self.out / 'DISPATCH_ADMISSION.json', lambda b: b.replace(b'7d96a48', b'7d96a49')),
            ('D1', self.exp / 'RECOVERY_CAMPAIGN.json', lambda b: b.replace(b'7.448e-06', b'7.449e-06')),
            ('workload', self.out / 'results_e_f.json', lambda b: b.replace(b'849dc4cd', b'849dc4ce')),
            ('original package', candidate, lambda b: b'!' + b[1:]),
            ('extra response', self.raw / 'REC01.extra.json', lambda b: response.read_bytes()),
            ('ungraded byte', response, lambda b: b + b' '),
        ]
        for label, path, damage in cases:
            with self.subTest(label=label):
                before = path.read_bytes() if path.exists() else None
                after = damage(before)
                self.assertNotEqual(before, after)
                try:
                    if after is None:
                        path.unlink()
                    else:
                        path.write_bytes(after)
                    status, _, log = self.entry()
                    self.assertNotEqual(status, 0, log)
                    self.assertIn('REC01', log)
                    # Exercise reconstruction independently of the archive seal.
                    reason = {'marker': 'responses and dispatch markers',
                              'original package': 'candidate packages',
                              'token': 'settlement 0', 'provider': 'route 0'}.get(label)
                    if reason:
                        errors = verify.run_suite([sys.executable, str(self.here / 'audit_rec01.py')],
                                                  self.exp, guarded=True)
                        self.assertIn('REC01 mismatch: ' + reason, '\n'.join(errors))
                finally:
                    if before is None:
                        path.unlink()
                    else:
                        path.write_bytes(before)
