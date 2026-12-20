"""Standalone CLI tests: no Hermes install, credentials, network or model."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support import (  # noqa: E402
    ROOT, SRC, clean_env, install_adapter_via_cli, run_cli, run_json, snapshot,
    write_manager_config, write_profile_config,
)


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hsm003-cli-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_help_and_version(self) -> None:
        result = run_cli(["--help"], self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("doctor", result.stdout)
        self.assertIn("adapter", result.stdout)
        self.assertIn("Standalone", result.stdout)

        version = run_cli(["--version"], self.tmp)
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertEqual(version.stdout.strip(), "hermes-skill-manager 0.1.0")

        for sub in (["doctor", "--help"], ["adapter", "--help"],
                    ["adapter", "install", "--help"], ["adapter", "remove", "--help"]):
            help_result = run_cli(sub, self.tmp)
            self.assertEqual(help_result.returncode, 0, help_result.stderr)

    def test_unknown_command_is_usage_error(self) -> None:
        result = run_cli(["nope"], self.tmp)
        self.assertEqual(result.returncode, 2)
        result = run_cli([], self.tmp)
        self.assertEqual(result.returncode, 2)

    def test_doctor_human_when_hermes_completely_absent(self) -> None:
        result = run_cli(["doctor"], self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Hermes Skill Manager 0.1.0", result.stdout)
        self.assertIn("Status: ok", result.stdout)
        self.assertIn("Hermes installation: not_found", result.stdout)
        self.assertIn("Compatibility: unavailable", result.stdout)
        self.assertIn("Adapter: unavailable", result.stdout)
        self.assertIn("Exit code: 0", result.stdout)
        self.assertIn("standalone", result.stdout.lower())

    def test_doctor_json_contract_when_hermes_absent(self) -> None:
        result, report = run_json(["doctor", "--json"], self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["manager"]["name"], "hermes-skill-manager")
        self.assertEqual(report["manager"]["version"], "0.1.0")
        self.assertTrue(report["manager"]["runtime_compatible"])
        self.assertEqual(report["manager"]["runtime_status"], "supported")
        self.assertEqual(report["profile"]["selection_source"], "default")
        self.assertEqual(report["profile"]["name"], "default")
        self.assertFalse(report["profile"]["available"])
        self.assertEqual(report["profile"]["reason"], "missing")
        self.assertEqual(report["config"]["status"], "unavailable")
        self.assertEqual(report["hermes"]["presence"], "not_found")
        self.assertEqual(report["hermes"]["compatibility"], "unavailable")
        self.assertEqual(report["hermes"]["version"], None)
        self.assertEqual(report["hermes"]["revision"], None)
        self.assertEqual(report["adapter"]["state"], "unavailable")
        self.assertEqual(report["adapter"]["runtime_loaded"], "unverified")
        statuses = {check["id"]: check["status"] for check in report["checks"]}
        self.assertEqual(statuses["manager.runtime"], "ok")
        self.assertEqual(statuses["config.validity"], "unavailable")  # profile root missing
        self.assertNotIn("hermes_cli", result.stderr)

    def test_default_profile_root_missing_does_not_get_created_by_doctor(self) -> None:
        before = snapshot(self.tmp)
        result = run_cli(["doctor", "--json"], self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertFalse((self.tmp / ".hermes").exists())

    def test_read_only_doctor_does_not_create_manager_dirs_or_touch_config(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        config = write_profile_config(root, "plugins:\n  enabled: []\n")
        before_config = config.read_bytes()
        before = snapshot(root)
        result, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report["config"]["status"], "missing")
        self.assertFalse((root / "skill-manager").exists())
        self.assertEqual(snapshot(root), before)
        self.assertEqual(config.read_bytes(), before_config)

    def test_no_hermes_imports_and_no_network_syscalls(self) -> None:
        script = r"""
import json, socket, sys, io, contextlib
def blocked(*args, **kwargs):
    raise AssertionError("network access attempted")
socket.socket = blocked
socket.create_connection = blocked
from hermes_skill_manager import cli
buffer = io.StringIO()
with contextlib.redirect_stdout(buffer):
    code = cli.main(["doctor", "--json"])
report = json.loads(buffer.getvalue())
forbidden = sorted(
    name for name in sys.modules
    if name.startswith(("hermes_cli", "hermes_plugins", "run_agent", "model_tools",
                        "hermes_constants", "agent.", "tools."))
)
print(json.dumps({"code": code, "forbidden": forbidden, "status": report["status"]}))
"""
        env = clean_env(self.tmp, PYTHONPATH=str(SRC))
        result = subprocess.run([sys.executable, "-c", script], cwd=str(ROOT), env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["code"], 0)
        self.assertEqual(payload["forbidden"], [])
        self.assertEqual(payload["status"], "ok")

    def test_doctor_reports_no_credentials_or_unrelated_environment(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        write_profile_config(root, "plugins:\n  enabled:\n    - private-plugin-name\n")
        write_manager_config(root, "SECRET_CONFIG_MARKER_BODY")
        env = {
            "HSM_TEST_SECRET_TOKEN": "TOPSECRET-ENV-VALUE-123",
            "AWS_SECRET_ACCESS_KEY": "AWS-SECRET-456",
        }
        for args in (["doctor", "--profile", "p1"], ["doctor", "--profile", "p1", "--json"]):
            result = run_cli(args, self.tmp, extra_env=env)
            self.assertEqual(result.returncode, 1, result.stderr)
            combined = result.stdout + result.stderr
            for forbidden in ("TOPSECRET-ENV-VALUE-123", "AWS-SECRET-456",
                              "SECRET_CONFIG_MARKER_BODY", "private-plugin-name"):
                self.assertNotIn(forbidden, combined)

    def test_adapter_install_remove_and_diagnostics_states(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        config = write_profile_config(root, "plugins:\n  enabled: []\n")
        config_before = config.read_bytes()

        result = install_adapter_via_cli(root, self.tmp)
        self.assertIn("Native Hermes config was not modified", result.stdout)
        self.assertIn(f"HERMES_HOME={root} hermes plugins enable hermes-skill-manager", result.stdout)
        adapter_dir = root / "plugins" / "hermes-skill-manager"
        self.assertEqual(
            sorted(path.name for path in adapter_dir.iterdir()),
            ["__init__.py", "notifications.py", "plugin.yaml"],
        )
        self.assertEqual(config.read_bytes(), config_before)
        self.assertFalse((root / "skill-manager").exists())

        again = run_cli(["adapter", "install", "--root", str(root)], self.tmp)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("already installed", again.stdout)

        manifest = adapter_dir / "plugin.yaml"
        manifest.write_text(manifest.read_text(encoding="utf-8").replace("0.1.0", "0.1.1"),
                            encoding="utf-8")
        changed = manifest.read_bytes()
        refused = run_cli(["adapter", "install", "--root", str(root)], self.tmp)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("--force", refused.stderr)
        self.assertEqual(manifest.read_bytes(), changed)
        forced = run_cli(["adapter", "install", "--root", str(root), "--force"], self.tmp)
        self.assertEqual(forced.returncode, 0, forced.stderr)
        self.assertNotIn("0.1.1", manifest.read_text(encoding="utf-8"))

        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["adapter"]["state"], "installed_not_enabled")
        self.assertEqual(report["adapter"]["manifest"], "valid")
        self.assertEqual(report["adapter"]["runtime_loaded"], "unverified")
        self.assertFalse(report["adapter"]["enabled_in_config"])
        self.assertEqual(report["exit_code"], 0)

        config.write_text("plugins:\n  enabled:\n    - hermes-skill-manager\n", encoding="utf-8")
        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["adapter"]["state"], "installed_enabled_unverified")
        self.assertEqual(report["adapter"]["runtime_loaded"], "unverified")
        adapter_check = next(c for c in report["checks"] if c["id"] == "adapter.files")
        self.assertEqual(adapter_check["status"], "unknown")

        config_after_enable = config.read_bytes()
        removed = run_cli(["adapter", "remove", "--root", str(root)], self.tmp)
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertIn("warning:", removed.stdout)
        self.assertIn(str(root / "config.yaml"), removed.stdout)
        self.assertIn("remove hermes-skill-manager from plugins.enabled and plugins.disabled", removed.stdout)
        self.assertIn(f"HERMES_HOME={root} hermes config edit", removed.stdout)
        self.assertFalse(adapter_dir.exists())
        self.assertEqual(config.read_bytes(), config_after_enable)

        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["adapter"]["state"], "not_installed")
        self.assertTrue(report["adapter"]["enabled_in_config"])

        removed_again = run_cli(["adapter", "remove", "--root", str(root)], self.tmp)
        self.assertEqual(removed_again.returncode, 0, removed_again.stderr)
        self.assertIn("not installed", removed_again.stdout)

    def test_adapter_install_refuses_foreign_directory_and_missing_root(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        root.mkdir(parents=True)
        (root / "config.yaml").touch()  # Reach ownership validation, not the profile gate.
        foreign = root / "plugins" / "hermes-skill-manager"
        foreign.mkdir(parents=True)
        (foreign / "plugin.yaml").write_text("name: something-else\nversion: 0.1.0\n", encoding="utf-8")
        refused = run_cli(["adapter", "install", "--root", str(root), "--force"], self.tmp)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("unrecognized", refused.stderr)
        self.assertTrue(foreign.exists())

        root2 = self.tmp / ".hermes" / "profiles" / "p2"
        missing = run_cli(["adapter", "install", "--root", str(root2)], self.tmp)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("does not exist", missing.stderr)
        self.assertFalse(root2.exists())

    def test_selection_usage_errors(self) -> None:
        both = run_cli(["doctor", "--profile", "p1", "--root", str(self.tmp)], self.tmp)
        self.assertEqual(both.returncode, 2)
        self.assertIn("mutually exclusive", both.stderr)
        bad_name = run_cli(["doctor", "--profile", "../escape"], self.tmp)
        self.assertEqual(bad_name.returncode, 2)
        bad_adapter = run_cli(["adapter"], self.tmp)
        self.assertEqual(bad_adapter.returncode, 2)


if __name__ == "__main__":
    unittest.main()
