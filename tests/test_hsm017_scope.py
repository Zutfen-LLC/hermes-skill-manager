"""Pinned native request-scope observations; no prompt or request transformation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PIN = '750c82d8c6ea29fe0d431cd71d4baef86692eb64'


@unittest.skipUnless(os.getenv('HSM_IMPORTS') and os.getenv('HSM_PYTHON'), 'requires pinned Hermes')
class AutonomousScope(unittest.TestCase):
    def test_request_scope(self):
        imports = os.environ['HSM_IMPORTS']
        self.assertEqual(subprocess.check_output(['git', '-C', imports, 'rev-parse', 'HEAD'],
                                                 text=True).strip(), PIN)
        for mode in ('off', 'observe', 'fault'):
            enabled = mode != 'off'
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='hsm017-') as tmp:
                profile = Path(tmp) / 'profile'
                plugin = profile / 'plugins/hsm-scope-probe'
                plugin.mkdir(parents=True)
                shutil.copyfile(ROOT / 'probes/hsm017/scope_probe.py', plugin / '__init__.py')
                (plugin / 'plugin.yaml').write_text('name: hsm-scope-probe\nversion: 0.1.0\n'
                    'manifest_version: 2\napi_version: 1\n')
                (profile / 'config.yaml').write_text('plugins:\n  enabled: '
                    + ('[hsm-scope-probe]' if enabled else '[]') + '\nskills:\n  creation_nudge_interval: 1\n')
                env = dict(HOME=tmp, HERMES_HOME=str(profile), TMPDIR=tmp, PATH='/usr/bin:/bin',
                           HSM017_MODE=mode, PYTHONPATH=imports, HF_HUB_OFFLINE='1', LC_ALL='C.UTF-8',
                           HERMES_DISABLE_LAZY_INSTALLS='1', NO_PROXY='127.0.0.1,localhost')
                run = subprocess.run([os.environ['HSM_PYTHON'], '-Bs', str(ROOT / 'tests/hsm017_worker.py')],
                                     cwd=tmp, env=env, timeout=110, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, (run.stdout + run.stderr).replace(tmp, '<temp>'))
                report = json.loads(next(line[7:] for line in run.stdout.splitlines() if line.startswith('HSM017 ')))
                print('HSM-017:', mode, json.dumps(report, sort_keys=True))
                self.assertTrue(report['native_write'])
                self.assertEqual(report['wire'], 16)
                if not enabled:
                    self.assertTrue(all(not report[k] for k in ('first', 'fork', 'shared', 'side', 'child', 'curator', 'collision')))
                    continue
                middleware = {key: next(row for row in report[key] if row[0] == 'llm_request')
                              for key in ('first', 'fork', 'shared', 'side', 'child', 'curator', 'collision')}
                self.assertEqual(middleware['side'][1], middleware['fork'][1])
                self.assertEqual(middleware['side'][2]['session_id'], middleware['fork'][2]['session_id'])
                self.assertEqual(middleware['side'][2]['platform'], middleware['fork'][2]['platform'])
                self.assertNotIn('pre_llm_call', [row[0] for row in report['side']])
                self.assertEqual(middleware['curator'][1], middleware['collision'][1])
                self.assertEqual(middleware['curator'][2]['platform'], 'curator')
                self.assertEqual(middleware['collision'][2]['platform'], 'curator')
                self.assertEqual(report['curator'][-1][0], 'post_curator_run')
                self.assertEqual(middleware['child'][2]['platform'], 'subagent')
                child = next(row[2] for row in report['child'] if row[0] == 'subagent_start')
                self.assertEqual(child['child_session_id'], middleware['child'][2]['session_id'])
                self.assertEqual(child['parent_session_id'], middleware['shared'][2]['session_id'])
                for key in ('first', 'fork', 'shared'):
                    self.assertEqual([row[0] for row in report[key] if row[0] != 'pre_llm_call'],
                                     ['llm_request', 'pre_api_request'])
                first, fork, shared = (next(row for row in report[k] if row[0] == 'llm_request')
                                       for k in ('first', 'fork', 'shared'))
                self.assertEqual(first[1], fork[1])
                self.assertEqual(fork[1], shared[1])
                for key in ('session_id', 'platform', 'api_call_count'):
                    self.assertEqual(first[2][key], fork[2][key])
                    self.assertEqual(fork[2][key], shared[2][key])
                self.assertNotIn('pre_llm_call', [row[0] for row in report['fork']])
