"""Execute F03's emitted shell commands via pinned Hermes's actual CLI."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from profile_guidance import ProfileGuidanceCases

EXPECTED = "750c82d8c6ea29fe0d431cd71d4baef86692eb64"


@unittest.skipUnless(os.environ.get("HSM_IMPORTS") and os.environ.get("HSM_PYTHON"),
                     "optional integration prerequisites: HSM_IMPORTS and HSM_PYTHON")
class NativeProfileGuidanceTests(ProfileGuidanceCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.imports = Path(os.environ["HSM_IMPORTS"]).absolute()
        cls.python = Path(os.environ["HSM_PYTHON"]).absolute()
        result = subprocess.run(["git", "-C", str(cls.imports), "rev-parse", "HEAD"],
                                capture_output=True, text=True, check=True)
        assert result.stdout.strip() == EXPECTED, result.stdout

    def setUp(self):
        super().setUp()
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        launcher = bin_dir / "hermes"
        # Use the real console entry point, pre-parser and dispatch. Only source
        # discovery differs from an installed console script (no production launcher).
        entry = (f"import sys; sys.path.insert(0, {str(self.imports)!r}); "
                 "from hermes_cli.main import main; main()")
        launcher.write_text(f"#!/bin/sh\nexec {shlex.quote(str(self.python))} -IB "
                            f"-c {shlex.quote(entry)} \"$@\"\n")
        launcher.chmod(0o700)
        editor_script = self.tmp / "editor.py"
        editor_script.write_text(
            f"import sys; sys.path.insert(0, {str(self.imports)!r})\n"
            "import hermes_yaml as yaml\n"
            "from pathlib import Path\n"
            "path = Path(sys.argv[1])\n"
            "config = yaml.safe_load(path.read_text())\n"
            "plugins = config['plugins']\n"
            "for key in ('enabled', 'disabled'):\n"
            "    plugins[key] = [n for n in plugins.get(key, []) if n != 'hermes-skill-manager']\n"
            "path.write_text(yaml.safe_dump(config))\n")
        editor = bin_dir / "fixture-editor"
        editor.write_text(f"#!/bin/sh\nexec {shlex.quote(str(self.python))} -IB "
                          f"{shlex.quote(str(editor_script))} \"$@\"\n")
        editor.chmod(0o700)
        self.native_env = {**self.env, "PATH": f"{bin_dir}:/usr/bin:/bin",
                           "EDITOR": str(editor),
                           "HERMES_HOME": str(self.custom / "profiles/demo"),
                           "HERMES_RUNTIME_DIR": str(self.tmp / "runtime"),
                           "HERMES_DISABLE_LAZY_INSTALLS": "1", "HF_HUB_OFFLINE": "1"}

    def check_command(self, command, root, action):
        super().check_command(command, root, action)
        before = (root / "config.yaml").read_bytes()
        result = subprocess.run(["/bin/sh", "-c", command], env=self.native_env,
                                cwd=self.tmp, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, f"{command}\n{result.stdout}\n{result.stderr}")
        # Load the resulting YAML with the pinned environment, not a stand-in CLI.
        probe = subprocess.run(
            [str(self.python), "-IB", "-c",
             f"import sys; sys.path.insert(0, {str(self.imports)!r}); "
             "import hermes_yaml as yaml; c=yaml.safe_load(open(sys.argv[1])); "
             "p=c.get('plugins', {}); "
             "assert ('hermes-skill-manager' in p.get('enabled', [])) == (sys.argv[2]=='enable'); "
             "assert 'hermes-skill-manager' not in p.get('disabled', []); "
             "assert 'keep-enabled' in p['enabled']; assert 'keep-disabled' in p['disabled']",
             str(root / "config.yaml"), action], env=self.native_env, cwd=self.tmp,
            capture_output=True, text=True, timeout=30)
        self.assertEqual(probe.returncode, 0, probe.stderr)
        self.assertNotEqual((root / "config.yaml").read_bytes(), before)
        print(f"NATIVE_PROFILE_BOUND action={action} root={root}", flush=True)

    def check_manual_instruction(self, output, root, action):
        super().check_manual_instruction(output, root, action)
        # A literal-$ root cannot safely pass through native CLI normalization.
        # Apply exactly the printed list edits to its literal config path and
        # ask the pinned loader gate to verify disabled -> load eligibility.
        script = f"import sys; sys.path.insert(0, {str(self.imports)!r})\n" + '''
from pathlib import Path
import hermes_yaml as yaml
from hermes_cli.plugins_manifest import parse_manifest_file
from hermes_cli.plugins_discovery import gate_manifest
root, action = Path(sys.argv[1]), sys.argv[2]
path = root / 'config.yaml'
config = yaml.safe_load(path.read_text())
p = config['plugins']
name = 'hermes-skill-manager'
if action == 'enable':
    plugin = root / 'plugins' / name
    manifest = parse_manifest_file(plugin / 'plugin.yaml', plugin, 'user', '')
    assert manifest is not None
    assert gate_manifest(manifest, set(p['disabled']), set(p['enabled'])).error == 'disabled via config'
    p['enabled'].append(name)
    p['disabled'].remove(name)
    assert gate_manifest(manifest, set(p['disabled']), set(p['enabled'])).action == 'load'
else:
    for key in ('enabled', 'disabled'):
        p[key] = [n for n in p.get(key, []) if n != name]
assert 'keep-enabled' in p['enabled'] and 'keep-disabled' in p['disabled']
assert name not in p['disabled']
assert (name in p['enabled']) == (action == 'enable')
path.write_text(yaml.safe_dump(config))
'''
        result = subprocess.run([str(self.python), "-IB", "-c", script, str(root), action],
                                env=self.native_env, cwd=self.tmp, capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(f"NATIVE_MANUAL_BOUND action={action} root={root}", flush=True)
