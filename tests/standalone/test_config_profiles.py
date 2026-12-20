"""Profile resolution, configuration validation and profile isolation tests."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support import (  # noqa: E402
    install_adapter_via_cli, run_cli, run_json, snapshot, write_manager_config,
    write_profile_config,
)

from hermes_skill_manager.config import (  # noqa: E402
    inspect_manager_config, manager_config_path, manager_state_dir,
)
from hermes_skill_manager.hermes import inspect_hermes_config, parse_plugin_lists  # noqa: E402
from hermes_skill_manager.profiles import (  # noqa: E402
    ProfileSelectionError, default_hermes_base, hermes_base_root, normalize_profile_name,
    resolve_profile, validate_profile_name,
)


class ProfileResolutionTests(unittest.TestCase):
    def test_precedence_explicit_root_then_profile_then_env_then_active_then_default(self) -> None:
        env = {"HOME": "/home/fixture", "HERMES_HOME": "/srv/env-home"}

        root_selected = resolve_profile(root="/tmp/custom-root", env=env)
        self.assertEqual(root_selected.root, Path("/tmp/custom-root"))
        self.assertEqual(root_selected.source, "explicit-root")
        self.assertTrue(root_selected.requested)

        profile_selected = resolve_profile(profile="coder", env=env)
        self.assertEqual(profile_selected.root, Path("/srv/env-home/profiles/coder"))
        self.assertEqual(profile_selected.name, "coder")
        self.assertEqual(profile_selected.source, "explicit-profile")
        self.assertTrue(profile_selected.named)

        default_profile = resolve_profile(profile="default", env=env)
        self.assertEqual(default_profile.root, Path("/srv/env-home"))
        self.assertEqual(default_profile.name, "default")
        self.assertFalse(default_profile.named)

        env_selected = resolve_profile(env=env)
        self.assertEqual(env_selected.root, Path("/srv/env-home"))
        self.assertEqual(env_selected.name, "default")
        self.assertEqual(env_selected.source, "hermes_home")

        # Mixed-case input normalizes like Hermes.
        cased = resolve_profile(profile="Coder", env={"HOME": "/home/fixture"})
        self.assertEqual(cased.name, "coder")
        self.assertEqual(cased.root, Path("/home/fixture/.hermes/profiles/coder"))
        default_cased = resolve_profile(profile="Default", env={"HOME": "/home/fixture"})
        self.assertEqual(default_cased.name, "default")
        self.assertEqual(default_cased.root, Path("/home/fixture/.hermes"))

        with tempfile.TemporaryDirectory(prefix="hsm003-profiles-") as tmp:
            home = Path(tmp)
            base = home / ".hermes"
            (base / "profiles" / "sticky").mkdir(parents=True)
            (base / "active_profile").write_text("sticky\n", encoding="utf-8")
            sticky = resolve_profile(env={"HOME": str(home)})
            self.assertEqual(sticky.source, "active_profile")
            self.assertEqual(sticky.name, "sticky")
            self.assertEqual(sticky.root, base / "profiles" / "sticky")
            self.assertTrue(sticky.requested)
            self.assertTrue(sticky.named)

            (base / "active_profile").write_text("Default\n", encoding="utf-8")
            normalized = resolve_profile(env={"HOME": str(home)})
            self.assertEqual(normalized.name, "default")
            self.assertEqual(normalized.root, base)

            (base / "active_profile").unlink()
            default = resolve_profile(env={"HOME": str(home)})
            self.assertEqual(default.source, "default")
            self.assertEqual(default.name, "default")
            self.assertEqual(default.root, base)
            self.assertFalse(default.requested)

    def test_custom_hermes_home_root_and_profile_shaped_value(self) -> None:
        env = {"HOME": "/home/fixture", "HERMES_HOME": "/srv/team-hermes"}
        self.assertEqual(hermes_base_root(env), Path("/srv/team-hermes"))
        self.assertEqual(
            resolve_profile(profile="coder", env=env).root,
            Path("/srv/team-hermes/profiles/coder"),
        )
        self.assertEqual(resolve_profile(profile="default", env=env).root, Path("/srv/team-hermes"))

        profile_env = {"HOME": "/home/fixture",
                       "HERMES_HOME": "/srv/team-hermes/profiles/coder"}
        self.assertEqual(hermes_base_root(profile_env), Path("/srv/team-hermes"))
        self.assertEqual(
            resolve_profile(profile="coder", env=profile_env).root,
            Path("/srv/team-hermes/profiles/coder"),
        )
        self.assertEqual(
            resolve_profile(profile="default", env=profile_env).root,
            Path("/srv/team-hermes"),
        )
        selected = resolve_profile(env=profile_env)
        self.assertEqual(selected.root, Path("/srv/team-hermes/profiles/coder"))
        self.assertEqual(selected.name, "coder")
        self.assertTrue(selected.named)

        # HERMES_HOME under the native home keeps the native root (profile mode).
        native_profile_env = {"HOME": "/home/fixture",
                              "HERMES_HOME": "/home/fixture/.hermes/profiles/coder"}
        self.assertEqual(hermes_base_root(native_profile_env), Path("/home/fixture/.hermes"))
        self.assertEqual(
            resolve_profile(profile="coder", env=native_profile_env).root,
            Path("/home/fixture/.hermes/profiles/coder"),
        )

    def test_root_name_derivation(self) -> None:
        env = {"HOME": "/home/fixture"}
        self.assertEqual(resolve_profile(root="/home/fixture/.hermes", env=env).name, "default")
        self.assertEqual(
            resolve_profile(root="/home/fixture/.hermes/profiles/p1", env=env).name, "p1"
        )
        self.assertIsNone(resolve_profile(root="/tmp/elsewhere", env=env).name)

    def test_invalid_selection_errors(self) -> None:
        with self.assertRaises(ProfileSelectionError):
            resolve_profile(profile="p1", root="/tmp/x", env={"HOME": "/tmp/h"})
        self.assertEqual(normalize_profile_name(" Coder "), "coder")
        self.assertEqual(validate_profile_name(" Default "), "default")
        self.assertEqual(validate_profile_name("Coder"), "coder")
        for bad in ("", "   ", ".", "..", "../escape", "a/b", "a\\b", "-leading",
                    "x" * 65, "a b", "a.b", "root", "hermes", "test", "tmp", "sudo"):
            with self.assertRaises(ProfileSelectionError, msg=bad):
                validate_profile_name(bad)
        with self.assertRaises(ProfileSelectionError):
            resolve_profile(profile="bad name", env={"HOME": "/tmp/h"})
        relative = resolve_profile(env={"HOME": "/tmp/h", "HERMES_HOME": "relative/path"})
        self.assertIsNotNone(relative.error)
        self.assertEqual(relative.source, "hermes_home")

    def test_invalid_active_profile_file_is_reported(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hsm003-profiles-") as tmp:
            home = Path(tmp)
            base = home / ".hermes"
            base.mkdir()
            (base / "active_profile").write_text("../escape\n", encoding="utf-8")
            selection = resolve_profile(env={"HOME": str(home)})
            self.assertIsNotNone(selection.error)
            self.assertEqual(selection.source, "active_profile")
            self.assertTrue(selection.requested)

            (base / "active_profile").write_text("", encoding="utf-8")
            selection = resolve_profile(env={"HOME": str(home)})
            self.assertIsNone(selection.error)
            self.assertEqual(selection.source, "default")

    def test_missing_explicit_profile_exits_one_but_default_missing_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hsm003-profiles-") as tmp:
            home = Path(tmp)
            result, report = run_json(["doctor", "--profile", "absent", "--json"], home)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(report["profile"]["requested"], True)
            self.assertEqual(report["profile"]["reason"], "missing")
            self.assertEqual(report["status"], "error")
            profile_check = next(c for c in report["checks"] if c["id"] == "profile.filesystem")
            self.assertEqual(profile_check["status"], "error")

            result, report = run_json(["doctor", "--json"], home)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(report["profile"]["requested"], False)
            profile_check = next(c for c in report["checks"] if c["id"] == "profile.filesystem")
            self.assertEqual(profile_check["status"], "unavailable")

    def test_named_profile_must_carry_hermes_identity_markers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hsm003-profiles-") as tmp:
            home = Path(tmp)
            root = home / ".hermes" / "profiles" / "ghost"
            root.mkdir(parents=True)
            result, report = run_json(["doctor", "--profile", "ghost", "--json"], home)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(report["profile"]["available"], False)
            self.assertEqual(report["profile"]["reason"], "missing_identity_markers")
            self.assertEqual(report["profile"]["identity_markers_present"], False)
            self.assertEqual(report["adapter"]["state"], "unavailable")

            (root / "SOUL.md").write_text("# synthetic\n", encoding="utf-8")
            result, report = run_json(["doctor", "--profile", "ghost", "--json"], home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(report["profile"]["available"], True)
            self.assertEqual(report["profile"]["identity_markers_present"], True)

            tombstone = home / ".hermes" / "profiles" / ".deleted"
            tombstone.mkdir()
            (tombstone / "ghost").write_text("deleted\n", encoding="utf-8")
            result, report = run_json(["doctor", "--profile", "ghost", "--json"], home)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(report["profile"]["reason"], "tombstoned")
            self.assertTrue(report["profile"]["tombstoned"])

    def test_root_that_is_a_file_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hsm003-profiles-") as tmp:
            home = Path(tmp)
            path = home / "not-a-dir"
            path.write_text("x", encoding="utf-8")
            result, report = run_json(["doctor", "--root", str(path), "--json"], home)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(report["profile"]["reason"], "not_a_directory")


class ManagerConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hsm003-config-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_missing_config_is_valid_defaults(self) -> None:
        report = inspect_manager_config(self.tmp)
        self.assertEqual(report.status, "missing")
        self.assertTrue(report.valid)
        self.assertIsNone(report.schema_version)
        self.assertFalse((self.tmp / "skill-manager").exists())

    def test_valid_config(self) -> None:
        write_manager_config(self.tmp, {"schema_version": 1})
        report = inspect_manager_config(self.tmp)
        self.assertEqual(report.status, "valid")
        self.assertTrue(report.valid)
        self.assertEqual(report.schema_version, 1)

    def test_invalid_config_shapes(self) -> None:
        cases = [
            ("not json", "invalid JSON"),
            ("[]", "JSON object"),
            ({"schema_version": True}, "integer"),
            ({"schema_version": "1"}, "integer"),
            ({"schema_version": 2}, "unsupported"),
            ({}, "missing schema_version"),
            ({"schema_version": 1, "future_setting": True}, "unknown configuration keys"),
        ]
        for content, expected in cases:
            write_manager_config(self.tmp, content)
            report = inspect_manager_config(self.tmp)
            self.assertEqual(report.status, "invalid", (content, report))
            self.assertFalse(report.valid)
            self.assertIn(expected, report.detail or "")

    def test_symlink_oversize_and_unreadable_config(self) -> None:
        root = self.tmp / "symlink-root"
        (root / "skill-manager").mkdir(parents=True)
        target = self.tmp / "outside.json"
        target.write_text('{"schema_version": 1}', encoding="utf-8")
        os.symlink(target, root / "skill-manager" / "config.json")
        report = inspect_manager_config(root)
        self.assertEqual(report.status, "invalid")
        self.assertIn("symlink", report.detail or "")

        big_root = self.tmp / "big-root"
        (big_root / "skill-manager").mkdir(parents=True)
        (big_root / "skill-manager" / "config.json").write_bytes(b" " * 70000)
        report = inspect_manager_config(big_root)
        self.assertEqual(report.status, "invalid")
        self.assertIn("too large", report.detail or "")

        unreadable_root = self.tmp / "unreadable-root"
        path = write_manager_config(unreadable_root, {"schema_version": 1})
        os.chmod(path, 0)
        try:
            if os.geteuid() != 0:
                report = inspect_manager_config(unreadable_root)
                self.assertEqual(report.status, "unreadable")
                self.assertFalse(report.valid)
        finally:
            os.chmod(path, 0o600)

    def test_config_and_state_paths_are_separate(self) -> None:
        self.assertEqual(manager_config_path(self.tmp), self.tmp / "skill-manager" / "config.json")
        self.assertEqual(manager_state_dir(self.tmp), self.tmp / "skill-manager" / "state")
        write_manager_config(self.tmp, {"schema_version": 1})
        self.assertFalse(manager_state_dir(self.tmp).exists())

    def test_profile_isolation_between_configs_and_adapters(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hsm003-iso-") as tmp:
            home = Path(tmp)
            p1 = home / ".hermes" / "profiles" / "p1"
            p2 = home / ".hermes" / "profiles" / "p2"
            write_profile_config(p1, "plugins:\n  enabled: []\n")
            write_profile_config(p2, "plugins:\n  enabled: []\n")
            write_manager_config(p1, {"schema_version": 1})
            install_adapter_via_cli(p1, home)

            _, r1 = run_json(["doctor", "--profile", "p1", "--json"], home)
            _, r2 = run_json(["doctor", "--profile", "p2", "--json"], home)
            self.assertEqual(r1["config"]["status"], "valid")
            self.assertEqual(r1["adapter"]["state"], "installed_not_enabled")
            self.assertEqual(r2["config"]["status"], "missing")
            self.assertEqual(r2["adapter"]["state"], "not_installed")
            self.assertEqual(r1["profile"]["root"], str(p1))
            self.assertEqual(r2["profile"]["root"], str(p2))
            self.assertEqual(r1["config"]["path"], str(manager_config_path(p1)))
            self.assertEqual(r2["config"]["path"], str(manager_config_path(p2)))

            # An explicit root selects exactly that tree even while HERMES_HOME points elsewhere.
            env = {"HERMES_HOME": str(p2)}
            result, explicit = run_json(["doctor", "--root", str(p1), "--json"], home, env)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(explicit["profile"]["selection_source"], "explicit-root")
            self.assertEqual(explicit["profile"]["root"], str(p1))
            self.assertEqual(explicit["adapter"]["state"], "installed_not_enabled")

    def test_doctor_does_not_modify_existing_profile(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hsm003-ro-") as tmp:
            home = Path(tmp)
            root = home / ".hermes" / "profiles" / "p1"
            write_profile_config(root, "plugins:\n  enabled: []\n")
            write_manager_config(root, {"schema_version": 1})
            before = snapshot(root)
            result, report = run_json(["doctor", "--profile", "p1", "--json"], home)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(report["config"]["status"], "valid")
            self.assertEqual(snapshot(root), before)


class HermesConfigParserTests(unittest.TestCase):
    def test_inline_and_block_lists(self) -> None:
        text = """
plugins:
  enabled: [alpha, "beta", 'gamma']
  disabled: []
other:
  enabled:
    - not-a-plugin-list
"""
        self.assertEqual(parse_plugin_lists(text), ({"alpha", "beta", "gamma"}, set()))

        block = """
plugins:
  hermes-memory-store:
    auto_extract: 'true'
  disabled:
    - noisy
  enabled:
    - hermes-skill-manager
    - other
  entries:
    other:
      enabled: true
"""
        self.assertEqual(parse_plugin_lists(block), ({"hermes-skill-manager", "other"}, {"noisy"}))

        compact = """
plugins:
  disabled:
  - noisy
  enabled:
  - hermes-skill-manager
"""
        self.assertEqual(parse_plugin_lists(compact), ({"hermes-skill-manager"}, {"noisy"}))

    def test_missing_or_empty_plugins_block(self) -> None:
        self.assertEqual(parse_plugin_lists("skills:\n  x: 1\n"), (set(), set()))
        self.assertEqual(parse_plugin_lists("plugins: {}\n"), (set(), set()))
        self.assertEqual(parse_plugin_lists("plugins:\n"), (set(), set()))

    def test_unverifiable_shapes_are_unknown(self) -> None:
        from hermes_skill_manager.hermes import _UnknownYaml
        for text in (
            "plugins:\n  enabled: {a: b}\n",
            "plugins:\n  enabled:\n    key: value\n",
            "plugins:\n  enabled: [unclosed\n",
            "plugins:\n  enabled:\n",
            "plugins:\n  enabled: [a]\n  enabled: [b]\n",
        ):
            with self.assertRaises(_UnknownYaml, msg=text):
                parse_plugin_lists(text)

    def test_hermes_config_report_states(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hsm003-yaml-") as tmp:
            root = Path(tmp)
            self.assertEqual(inspect_hermes_config(root).status, "missing")
            (root / "config.yaml").write_text("plugins:\n  enabled: [hermes-skill-manager]\n",
                                              encoding="utf-8")
            report = inspect_hermes_config(root)
            self.assertEqual(report.status, "readable")
            self.assertTrue(report.lists_known)
            self.assertEqual(report.enabled_names, ["hermes-skill-manager"])
            self.assertNotIn("enabled_names", report.to_dict())
            (root / "config.yaml").write_text("plugins:\n  enabled: {bad: shape}\n", encoding="utf-8")
            unknown = inspect_hermes_config(root)
            self.assertEqual(unknown.status, "unknown")
            self.assertFalse(unknown.lists_known)


if __name__ == "__main__":
    unittest.main()
