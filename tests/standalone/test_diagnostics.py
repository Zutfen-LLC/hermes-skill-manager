"""Diagnostics state and exit-code contract tests."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support import (  # noqa: E402
    fake_hermes_install, install_adapter_via_cli, run_cli, run_json,
    write_manager_config, write_profile_config,
)


class DiagnosticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hsm003-diag-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_supported_hermes_revision_is_verified(self) -> None:
        install = fake_hermes_install(self.tmp)
        root = self.tmp / ".hermes" / "profiles" / "p1"
        write_profile_config(root, "plugins:\n  enabled: []\n")
        result, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report["hermes"]["presence"], "detected")
        self.assertEqual(report["hermes"]["install_root"], str(install))
        self.assertEqual(report["hermes"]["version"], "1.0.2")
        self.assertEqual(report["hermes"]["revision"], "750c82d8c6ea29fe0d431cd71d4baef86692eb64")
        self.assertEqual(report["hermes"]["compatibility"], "supported")
        checks = {c["id"]: c for c in report["checks"]}
        self.assertEqual(checks["hermes.presence"]["status"], "ok")
        self.assertEqual(checks["hermes.compatibility"]["status"], "ok")

    def test_other_version_is_untested_and_missing_stamp_is_unknown(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        write_profile_config(root, "plugins:\n  enabled: []\n")
        fake_hermes_install(self.tmp, version="1.0.3",
                            revision="1111111111111111111111111111111111111111")
        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["hermes"]["presence"], "detected")
        self.assertEqual(report["hermes"]["version"], "1.0.3")
        self.assertEqual(report["hermes"]["compatibility"], "untested")
        checks = {c["id"]: c for c in report["checks"]}
        self.assertEqual(checks["hermes.compatibility"]["status"], "unknown")
        self.assertEqual(report["exit_code"], 0)

        shutil.rmtree(self.tmp / ".hermes" / "hermes-agent")
        fake_hermes_install(self.tmp, stamp=False)
        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["hermes"]["presence"], "detected")
        self.assertIsNone(report["hermes"]["version"])
        self.assertIsNone(report["hermes"]["revision"])
        self.assertEqual(report["hermes"]["stamp_status"], "missing")
        self.assertEqual(report["hermes"]["compatibility"], "unknown")

    def test_custom_hermes_home_resolves_named_profile_and_install(self) -> None:
        custom_root = self.tmp / "team-hermes"
        profile_root = custom_root / "profiles" / "coder"
        write_profile_config(profile_root, "plugins:\n  enabled: []\n")
        fake_hermes_install(self.tmp, install_root=custom_root / "hermes-agent")
        env = {"HERMES_HOME": str(custom_root)}

        result, report = run_json(["doctor", "--profile", "Coder", "--json"], self.tmp, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report["profile"]["root"], str(profile_root))
        self.assertEqual(report["profile"]["name"], "coder")
        self.assertTrue(report["profile"]["named_profile"])
        self.assertEqual(report["profile"]["identity_markers_present"], True)
        self.assertEqual(report["hermes"]["presence"], "detected")
        self.assertEqual(report["hermes"]["install_root"], str(custom_root / "hermes-agent"))
        self.assertEqual(report["hermes"]["compatibility"], "supported")

        result, report = run_json(["doctor", "--json"], self.tmp, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report["profile"]["root"], str(custom_root))
        self.assertEqual(report["profile"]["name"], "default")
        self.assertEqual(report["hermes"]["compatibility"], "supported")

    def test_incompatible_hermes_tree_and_unrecognized_candidate(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        write_profile_config(root, "plugins:\n  enabled: []\n")
        fake_hermes_install(self.tmp, required_files=False)
        result, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report["hermes"]["compatibility"], "incompatible")
        checks = {c["id"]: c for c in report["checks"]}
        self.assertEqual(checks["hermes.compatibility"]["status"], "incompatible")
        self.assertEqual(report["status"], "error")

        shutil.rmtree(self.tmp / ".hermes" / "hermes-agent")
        unrecognized = self.tmp / ".hermes" / "hermes-agent"
        unrecognized.mkdir(parents=True)
        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["hermes"]["presence"], "unknown")
        self.assertEqual(report["hermes"]["compatibility"], "unknown")

    def test_adapter_diagnostic_states_do_not_claim_operational(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        config = write_profile_config(root, "plugins:\n  enabled: []\n")
        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["adapter"]["state"], "not_installed")
        self.assertEqual(report["adapter"]["runtime_loaded"], "unverified")
        self.assertNotIn("healthy", str(report).lower())
        self.assertNotIn("operational", str(report).lower())

        install_adapter_via_cli(root, self.tmp)
        config.write_text(
            "plugins:\n  enabled:\n    - hermes-skill-manager\n  disabled:\n    - hermes-skill-manager\n",
            encoding="utf-8",
        )
        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["adapter"]["state"], "installed_disabled_in_config")
        self.assertTrue(report["adapter"]["enabled_in_config"])
        self.assertTrue(report["adapter"]["disabled_in_config"])
        self.assertEqual(report["adapter"]["runtime_loaded"], "unverified")

        config.write_text("plugins:\n  enabled: {bad: shape}\n", encoding="utf-8")
        _, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(report["adapter"]["state"], "unknown")
        self.assertIsNone(report["adapter"]["enabled_in_config"])

    def test_invalid_adapter_manifest_is_reported_as_incompatible(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        config = write_profile_config(root, "plugins:\n  enabled: [hermes-skill-manager]\n")
        install_adapter_via_cli(root, self.tmp)
        manifest = root / "plugins" / "hermes-skill-manager" / "plugin.yaml"
        manifest.write_text("name: hermes-skill-manager\nversion: 0.1.0\napi_version: 99\n",
                            encoding="utf-8")
        result, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report["adapter"]["state"], "invalid_manifest")
        checks = {c["id"]: c for c in report["checks"]}
        self.assertEqual(checks["adapter.files"]["status"], "incompatible")
        self.assertEqual(config.read_text(encoding="utf-8").count("hermes-skill-manager"), 1)

    def test_invalid_manager_config_exit_code_and_states(self) -> None:
        root = self.tmp / ".hermes" / "profiles" / "p1"
        write_profile_config(root, "plugins:\n  enabled: []\n")
        write_manager_config(root, "{broken")
        result, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report["config"]["status"], "invalid")
        self.assertEqual(report["config"]["valid"], False)
        self.assertEqual(report["status"], "error")
        checks = {c["id"]: c for c in report["checks"]}
        self.assertEqual(checks["config.validity"]["status"], "error")

    def test_unreadable_profile_root_is_an_error(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("permission checks are not meaningful as root")
        root = self.tmp / ".hermes" / "profiles" / "p1"
        write_profile_config(root, "plugins:\n  enabled: []\n")
        os.chmod(root, 0)
        try:
            result, report = run_json(["doctor", "--profile", "p1", "--json"], self.tmp)
        finally:
            os.chmod(root, 0o700)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report["profile"]["reason"], "unreadable")
        self.assertFalse(report["profile"]["readable"])


if __name__ == "__main__":
    unittest.main()
