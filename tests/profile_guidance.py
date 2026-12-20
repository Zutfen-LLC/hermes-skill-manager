"""Shared F03 cases: standalone command contract and real native execution."""
from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class ProfileGuidanceCases:
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hsm-f03-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.native = self.home / ".hermes"
        self.custom = self.tmp / "custom"
        self.roots = [self.native, self.native / "profiles/demo",
                      self.custom, self.custom / "profiles/demo"]
        for root in self.roots:
            root.mkdir(parents=True, exist_ok=True)
            (root / "config.yaml").write_text(
                "# untouched sentinel\nplugins:\n  enabled: [keep-enabled]\n  disabled: [keep-disabled]\n")
        for base in (self.native, self.custom):
            (base / "active_profile").write_text("demo\n")
        self.env = {"HOME": str(self.home), "TMPDIR": str(self.tmp),
                    "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8",
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def manager(self, action, args, extra):
        return subprocess.run(
            [sys.executable, "-B", "-m", "hermes_skill_manager", "adapter", action, *args],
            env={**self.env, "PYTHONPATH": str(SRC), **extra}, cwd=self.tmp,
            capture_output=True, text=True, timeout=60)

    def check_command(self, command, root, action):
        # The shell contract is literal; native subclasses execute these exact bytes.
        parts = shlex.split(command)
        self.assertEqual(parts[0], f"HERMES_HOME={root}")
        flags = [] if root.parent.name == "profiles" else ["-p", "default"]
        tail = ["plugins", "enable", "hermes-skill-manager"] if action == "enable" else ["config", "edit"]
        self.assertEqual(parts[1:], ["hermes", *flags, *tail])

    def check_manual_instruction(self, output, root, action):
        self.assertIn(str(root / "config.yaml"), output)
        if action == "enable":
            self.assertIn("add hermes-skill-manager to plugins.enabled", output)
            self.assertIn("remove it from plugins.disabled", output)
        else:
            self.assertIn("remove hermes-skill-manager from plugins.enabled and plugins.disabled", output)

    def exercise(self, root, args, extra=None, fallback=False, reference="enabled"):
        extra = extra or {}
        if root not in self.roots:
            root.mkdir(parents=True, exist_ok=True)
            (root / "config.yaml").write_text(
                "plugins:\n  enabled: [keep-enabled]\n  disabled: [keep-disabled]\n")
            self.roots.append(root)
        for manager_action, native_action in (("install", "enable"), ("remove", "remove")):
            with self.subTest(manager_action=manager_action):
                if fallback and manager_action == "install":
                    config = root / "config.yaml"
                    config.write_text(config.read_text().replace(
                        "keep-disabled]", "keep-disabled, hermes-skill-manager]"))
                if manager_action == "remove":
                    (root / "config.yaml").write_text(
                        "plugins:\n  enabled: [keep-enabled]\n  disabled: [keep-disabled]\n"
                        .replace(f"keep-{reference}", f"keep-{reference}, hermes-skill-manager"))
                before = {r: (r / "config.yaml").read_bytes() for r in self.roots}
                result = self.manager(manager_action, args, extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual({r: (r / "config.yaml").read_bytes() for r in self.roots}, before,
                                 "manager must never edit native config")
                if fallback:
                    self.assertNotIn("`hermes", result.stdout)
                    self.assertNotIn("`HERMES_HOME=", result.stdout)
                    self.assertIn(str(root / "config.yaml"), result.stdout)
                    self.assertIn("cannot reliably", result.stdout)
                    self.check_manual_instruction(result.stdout, root, native_action)
                else:
                    commands = re.findall(r"`([^`]+(?: plugins enable hermes-skill-manager| config edit))`", result.stdout)
                    self.assertEqual(len(commands), 1, result.stdout)
                    self.check_command(commands[0], root, native_action)
                for other in self.roots:
                    if other != root:
                        self.assertEqual((other / "config.yaml").read_bytes(), before[other])
                self.assertEqual((self.native / "active_profile").read_text(), "demo\n")
                self.assertEqual((self.custom / "active_profile").read_text(), "demo\n")

    def test_same_name_profiles_under_different_bases(self):
        self.exercise(self.custom / "profiles/demo", ["--root", str(self.custom / "profiles/demo")])

    def test_explicit_default_overrides_sticky_profile(self):
        self.exercise(self.native, ["--profile", "default"])

    def test_disabled_reference_cleanup(self):
        self.exercise(self.custom, ["--root", str(self.custom)], reference="disabled")

    def test_ordinary_named_profile(self):
        self.exercise(self.native / "profiles/demo", ["--profile", "demo"])

    def test_custom_environment_base_and_named_home(self):
        for selection, args, env_home in (
            (self.custom, ["--profile", "default"], self.custom / "profiles/demo"),
            (self.custom / "profiles/demo", ["--profile", "demo"], self.custom),
            (self.custom / "profiles/demo", [], self.custom / "profiles/demo"),
            (self.custom, [], self.custom),
        ):
            with self.subTest(selection=selection, args=args, env_home=env_home):
                self.exercise(selection, args, {"HERMES_HOME": str(env_home)})

    def test_explicit_root_overrides_ambient_and_sticky_selection(self):
        self.exercise(self.native, ["--root", str(self.native)],
                      {"HERMES_HOME": str(self.custom / "profiles/demo")})
        self.exercise(self.native / "nested", ["--root", str(self.native / "nested")])
        self.exercise(self.native / "profiles/demo", [])  # sticky selection

    def test_shell_quoted_roots(self):
        for suffix in ("", "profiles/demo"):
            root = self.tmp / "space ' quote ; & (shell)" / suffix
            with self.subTest(root=root):
                self.exercise(root, ["--root", str(root)])
        self.assertFalse((self.tmp / "shell").exists())

    def test_native_expansion_unsafe_path_gets_explicit_instructions(self):
        # Hermes itself expands $NAME after shell quoting. Do not offer a command
        # whose meaning changes with the user's environment.
        root = self.tmp / "$HOME literal" / "profiles/demo"
        self.exercise(root, ["--root", str(root)], fallback=True)
