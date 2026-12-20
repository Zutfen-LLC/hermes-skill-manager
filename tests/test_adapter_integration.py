"""Native integration tests for the optional adapter on pinned Hermes v1.0.2.

These tests require an already provisioned Hermes v1.0.2 checkout and its
dependency environment (optional integration prerequisites):

    HSM_IMPORTS  /path/to/hermes-agent-at-750c82d8
    HSM_PYTHON   /path/to/that-runtime/bin/python

They are separate from the standalone unit tests (tests/standalone) and never
touch a production profile. All profiles are disposable temporary directories.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WORKER = ROOT / "tests" / "integration_worker.py"
PROBES = ROOT / "probes" / "hermes-hooks"
EXPECTED_HERMES_REVISION = "750c82d8c6ea29fe0d431cd71d4baef86692eb64"
HSM_IMPORTS = os.environ.get("HSM_IMPORTS")
HSM_PYTHON = os.environ.get("HSM_PYTHON")


@unittest.skipUnless(
    bool(HSM_IMPORTS and HSM_PYTHON),
    "optional integration prerequisites not set: HSM_IMPORTS and HSM_PYTHON",
)
class AdapterIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        imports = Path(os.path.abspath(HSM_IMPORTS))
        # Do not resolve symlinks: a venv python is often a symlink to its base
        # interpreter, and resolving it drops the venv site-packages.
        python = Path(os.path.abspath(HSM_PYTHON))
        assert imports.is_dir(), f"HSM_IMPORTS is not a directory: {imports}"
        assert python.is_file(), f"HSM_PYTHON is not a file: {python}"
        head = subprocess.run(
            ["git", "-C", str(imports), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30,
        )
        assert head.returncode == 0, head.stderr
        assert head.stdout.strip() == EXPECTED_HERMES_REVISION, (
            f"HSM_IMPORTS must be pinned to {EXPECTED_HERMES_REVISION}, "
            f"found {head.stdout.strip()}"
        )
        cls.hermes_imports = str(imports)
        cls.hermes_python = str(python)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hsm003-integration-"))
        self.profile = self.tmp / "profile"
        self.profile.mkdir()
        # A read-only standard-location view for standalone diagnostics; the native
        # worker still imports directly from HSM_IMPORTS.
        view_root = self.tmp / ".hermes" / "hermes-agent"
        view_root.mkdir(parents=True)
        imports = Path(self.hermes_imports)
        os.symlink(imports / "hermes_cli", view_root / "hermes_cli")
        os.symlink(imports / "hermes_constants.py", view_root / "hermes_constants.py")
        (view_root / "install-stamp.json").write_text(
            json.dumps({"baseVersion": "1.0.2", "commit": EXPECTED_HERMES_REVISION}),
            encoding="utf-8",
        )
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def _write_config(self, *, enabled: bool = False, disabled: bool = False) -> Path:
        if disabled:
            plugins = "plugins:\n  enabled: []\n  disabled:\n    - hermes-skill-manager\n"
        elif enabled:
            plugins = "plugins:\n  enabled:\n    - hermes-skill-manager\n"
        else:
            plugins = "plugins:\n  enabled: []\n"
        path = self.profile / "config.yaml"
        path.write_text(plugins + "skills:\n  creation_nudge_interval: 1\n", encoding="utf-8")
        return path

    def _manager_cli(self, args: list[str]) -> subprocess.CompletedProcess:
        env = {
            "HOME": str(self.tmp),
            "TMPDIR": str(self.tmp),
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(SRC),
            "PYTHONDONTWRITEBYTECODE": "1",
            "LC_ALL": "C.UTF-8",
        }
        return subprocess.run(
            [sys.executable, "-m", "hermes_skill_manager", *args],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=60,
        )

    def _install_adapter(self) -> None:
        result = self._manager_cli(["adapter", "install", "--root", str(self.profile)])
        self.assertEqual(result.returncode, 0, result.stderr)

    def _worker_env(self, mode: str, **extra: str) -> dict[str, str]:
        env = {
            "HOME": str(self.tmp),
            "HERMES_HOME": str(self.profile),
            "TMPDIR": str(self.tmp),
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": self.hermes_imports,
            "HSM_CASE": mode,
            "HERMES_DISABLE_LAZY_INSTALLS": "1",
            "HF_HUB_OFFLINE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LC_ALL": "C.UTF-8",
            "NO_PROXY": "127.0.0.1,localhost",
        }
        env.update(extra)
        return env

    def _run_worker(self, mode: str, timeout: int = 120, **extra: str) -> str:
        result = subprocess.run(
            [self.hermes_python, "-Bs", str(WORKER)],
            cwd=str(self.tmp), env=self._worker_env(mode, **extra),
            capture_output=True, text=True, timeout=timeout,
        )
        if result.returncode != 0:
            self.fail(
                f"worker mode={mode} failed with {result.returncode}\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )
        self.assertIn("HSM_RESULT ", result.stdout)
        for line in result.stdout.splitlines():
            if line.startswith("HSM_RESULT "):
                payload = json.loads(line.removeprefix("HSM_RESULT "))
                self.assertEqual(payload["mode"], mode)
        return result.stdout

    def _doctor(self, *extra_args: str) -> tuple[int, dict]:
        result = self._manager_cli(["doctor", "--root", str(self.profile), "--json", *extra_args])
        report = json.loads(result.stdout)
        return result.returncode, report

    def test_adapter_absent_and_disabled_preserve_native_operations(self) -> None:
        self._write_config()
        self._run_worker("absent", HSM_OPS_NAME="fixture-absent-ops")
        self.assertTrue((self.profile / "skills" / "learn-absent" / "SKILL.md").exists())

        self._install_adapter()
        self._write_config(disabled=True)
        self._run_worker("disabled", HSM_OPS_NAME="fixture-disabled-ops")

    def test_healthy_adapter_observes_without_raw_content_and_preserves_learning(self) -> None:
        self._install_adapter()
        self._write_config(enabled=True)
        code, report = self._doctor()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["adapter"]["state"], "installed_enabled_unverified")
        self.assertEqual(report["adapter"]["runtime_loaded"], "unverified")
        self.assertEqual(report["hermes"]["compatibility"], "supported")

        output = self._run_worker("healthy", HSM_OPS_NAME="fixture-healthy-ops", timeout=180)
        self.assertIn("learn-healthy", output)
        self.assertTrue((self.profile / "skills" / "learn-healthy" / "SKILL.md").exists())
        self.assertTrue(
            (self.profile / "skills" / "learn-healthy" / "references" / "detail.md").exists()
        )

    def test_consumer_exception_and_notification_saturation_are_contained(self) -> None:
        self._install_adapter()
        self._write_config(enabled=True)
        self._run_worker("consumer_error", HSM_OPS_NAME="fixture-consumer-ops", timeout=180)
        self.assertTrue((self.profile / "skills" / "learn-consumer-error" / "SKILL.md").exists())
        self._run_worker("saturation", HSM_OPS_NAME="fixture-saturation-ops")
        self.assertTrue((self.profile / "skills" / "fixture-saturation-ops" / "SKILL.md").exists())

    def test_missing_hook_data_and_invalid_manager_config_do_not_break_native_ops(self) -> None:
        self._install_adapter()
        self._write_config(enabled=True)
        manager_dir = self.profile / "skill-manager"
        manager_dir.mkdir()
        (manager_dir / "config.json").write_text("{broken", encoding="utf-8")

        code, report = self._doctor()
        self.assertEqual(code, 1, report)
        self.assertEqual(report["config"]["status"], "invalid")
        self.assertEqual(report["adapter"]["state"], "installed_enabled_unverified")

        self._run_worker("invalid_manager_config", HSM_OPS_NAME="fixture-invalid-config-ops")
        self._run_worker("missing_hook_data", HSM_OPS_NAME="fixture-missing-hook-ops")
        self.assertTrue((self.profile / "skills" / "fixture-missing-hook-ops" / "SKILL.md").exists())

    def test_lifecycle_enable_disable_remove_reinstall_keeps_native_skills_usable(self) -> None:
        self._install_adapter()
        self._write_config(enabled=True)
        self._run_worker("enabled_basic", HSM_OPS_NAME="fixture-lifecycle-ops")
        self.assertTrue((self.profile / "skills" / "fixture-lifecycle-ops" / "SKILL.md").exists())

        # Disabled adapter: native operations still work.
        self._write_config(disabled=True)
        self._run_worker("disabled", HSM_OPS_NAME="fixture-disabled-ops")
        self.assertTrue((self.profile / "skills" / "fixture-disabled-ops" / "SKILL.md").exists())

        # Re-enabled after restart.
        self._write_config(enabled=True)
        self._run_worker("enabled_basic", HSM_OPS_NAME="fixture-reenabled-ops")

        # Remove using Hermes's native plugin command; it also cleans native config.
        remove_env = self._worker_env("unused")
        remove_env["HSM_IMPORTS"] = self.hermes_imports
        remove = subprocess.run(
            [
                self.hermes_python, "-IB", "-c",
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "from hermes_cli.plugins_cmd import cmd_remove; "
                "cmd_remove('hermes-skill-manager')",
                self.hermes_imports,
            ],
            cwd=str(self.tmp), env=remove_env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(remove.returncode, 0, remove.stderr)
        self.assertFalse((self.profile / "plugins" / "hermes-skill-manager").exists())
        code, report = self._doctor()
        self.assertEqual(report["adapter"]["state"], "not_installed")
        self.assertEqual(report["adapter"]["installed"], False)

        # Existing and new native skills remain usable; autonomous learning still works.
        self._run_worker("removed", HSM_OPS_NAME="fixture-removed-ops", timeout=180)
        self.assertTrue((self.profile / "skills" / "learn-removed" / "SKILL.md").exists())

        # Reinstall and restart: adapter loads again and observes native operations.
        self._install_adapter()
        self._write_config(enabled=True)
        self._run_worker("reinstalled", HSM_OPS_NAME="fixture-reinstalled-ops")
        self.assertTrue((self.profile / "skills" / "fixture-reinstalled-ops" / "SKILL.md").exists())


if __name__ == "__main__":
    unittest.main()
