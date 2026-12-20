"""Wire qualification with real pinned middleware and a scripted local provider."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'src/hermes_skill_manager/guidance_plugin'
PIN = '750c82d8c6ea29fe0d431cd71d4baef86692eb64'


@unittest.skipUnless(os.getenv('HSM_IMPORTS') and os.getenv('HSM_PYTHON'), 'requires pinned Hermes')
class NativeGuidance(unittest.TestCase):
    def test_wire_and_native_learning(self):
        imports = os.environ['HSM_IMPORTS']
        self.assertEqual(subprocess.check_output(['git', '-C', imports, 'rev-parse', 'HEAD'],
                                                 text=True).strip(), PIN)
        reports = {}
        for mode in ('off', 'on', 'unrelated'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='hsm006-') as tmp:
                profile = Path(tmp) / 'profile'
                shutil.copytree(PLUGIN, profile / 'plugins/hsm-experimental-guidance')
                (profile / 'config.yaml').write_text(
                    'plugins:\n  enabled: ' + ('[]' if mode == 'off' else '[hsm-experimental-guidance]')
                    + '\nskills:\n  creation_nudge_interval: 1\n')
                env = dict(HOME=tmp, HERMES_HOME=str(profile), TMPDIR=tmp, HSM_CASE=mode,
                           PATH='/usr/bin:/bin', HERMES_DISABLE_LAZY_INSTALLS='1',
                           PYTHONPATH=imports, HF_HUB_OFFLINE='1', LC_ALL='C.UTF-8',
                           NO_PROXY='127.0.0.1,localhost')
                command = [os.environ['HSM_PYTHON'], '-Bs', str(ROOT / 'tests/experimental_guidance_worker.py')]
                run = subprocess.run(command, cwd=tmp, env=env, timeout=110, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, (run.stdout + run.stderr).replace(tmp, '<temp>'))
                reports[mode] = json.loads(next(line.removeprefix('HSM_RESULT ')
                                                for line in run.stdout.splitlines()
                                                if line.startswith('HSM_RESULT ')))
        self.assertEqual(len(reports), 3)
        print('HSM-006:', json.dumps(reports, sort_keys=True))
        self.assertEqual(reports['off']['growth'], reports['on']['growth'])
        self.assertEqual(reports['off']['growth'], reports['unrelated']['growth'])
