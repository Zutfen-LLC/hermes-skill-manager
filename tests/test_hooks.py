"""Launch only disposable profiles with an explicit import path."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROBE = Path(__file__).resolve().parents[1] / "probes/hermes-hooks"


class Smoke(unittest.TestCase):
    def test_native(self):
        with tempfile.TemporaryDirectory(prefix="hsm002-") as tmp:
            home = Path(tmp) / "profile"
            plugin = home / "plugins/hsm-probe"
            shutil.copytree(PROBE / plugin.name, plugin)
            for mode in ("off", "healthy", "restart", "stage", "stage-error", "error", "directory",
                         "database", "slow", "policy-error", "policy-slow", "disabled", "removed"):
                if mode == "removed":
                    shutil.rmtree(plugin)
                enabled = mode not in ("off", "disabled", "removed")
                (home / "config.yaml").write_text(
                    "plugins:\n  hook_callback_timeout: 0.05\n  "
                    + ("enabled" if enabled else "disabled") + ": [hsm-probe]\n"
                    + f"skills:\n  creation_nudge_interval: 1\n  write_approval: {str(mode.startswith('stage')).lower()}\n")
                env = dict(HOME=tmp, HERMES_HOME=str(home), TMPDIR=tmp, HSM_CASE=mode,
                           PATH="/usr/bin:/bin", HERMES_DISABLE_LAZY_INSTALLS="1",
                           PYTHONPATH=os.environ["HSM_IMPORTS"], HF_HUB_OFFLINE="1")
                run = subprocess.run([sys.executable, "-Bs", PROBE / "worker.py"],
                                     env=env, cwd=tmp, capture_output=True, text=True, timeout=75)
                print(run.stdout.replace(tmp, "<temp>"), end="")
                for line in run.stderr.splitlines():
                    if line.startswith("Hook '"):
                        print(line.split(" (plugin")[0], "fault" if "raised" in line else "timeout/skip")
                self.assertEqual(run.returncode, 0, f"{mode} failed; inspect locally with capture_output=False")
                if mode in ("error", "directory", "database", "stage-error", "policy-error"):
                    self.assertIn("raised:", run.stderr)
                if mode.endswith("slow"):
                    self.assertIn("timed out", run.stderr)
        self.assertFalse(Path(tmp).exists())
