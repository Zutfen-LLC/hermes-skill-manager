"""Build a wheel and verify a clean standalone installation of the console script."""

from __future__ import annotations

import importlib.util
from hashlib import sha256
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import venv
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support import ROOT  # noqa: E402
from proposal_fixtures import build_body_incident, write_skill  # noqa: E402
from schema_fixtures import create_schema1_database  # noqa: E402

REQUIRE_PACKAGING = os.environ.get("HSM_REQUIRE_PACKAGING") == "1"


class PackagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hsm003-packaging-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def _skip_or_fail(self, reason: str) -> None:
        if REQUIRE_PACKAGING:
            self.fail(reason)
        self.skipTest(reason)

    def test_build_wheel_clean_install_and_console_script(self) -> None:
        try:
            import setuptools  # noqa: F401
            import wheel  # noqa: F401
        except ImportError:
            self._skip_or_fail("setuptools and wheel are required to build the distribution")
        dist = self.tmp / "dist"
        dist.mkdir()
        source = self.tmp / "source"
        source.mkdir()
        shutil.copy2(ROOT / "pyproject.toml", source / "pyproject.toml")
        shutil.copy2(ROOT / "README.md", source / "README.md")
        shutil.copy2(ROOT / "LICENSE", source / "LICENSE")
        shutil.copytree(
            ROOT / "src", source / "src",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
        )
        build_env = dict(os.environ)
        for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "PYTHONSTARTUP"):
            build_env.pop(key, None)
        build_env.update({
            "PIP_NO_INDEX": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        build = subprocess.run(
            [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
             "--wheel-dir", str(dist), str(source)],
            cwd=str(self.tmp), env=build_env, capture_output=True, text=True, timeout=180,
        )
        print(build.stdout)
        if build.returncode != 0:
            print(build.stderr)
        self.assertEqual(build.returncode, 0, "wheel build failed")
        wheels = sorted(dist.glob("hermes_skill_manager-*.whl"))
        self.assertEqual(len(wheels), 1)
        wheel = wheels[0]
        from zipfile import ZipFile
        with ZipFile(wheel) as archive:
            for file in ("__init__.py", "plugin.yaml"):
                self.assertIn(f"hermes_skill_manager/guidance_plugin/{file}", archive.namelist())

        venv_dir = self.tmp / "venv"
        try:
            venv.EnvBuilder(with_pip=True, clear=True).create(venv_dir)
        except (Exception, SystemExit) as exc:  # ensurepip missing on some system pythons
            self._skip_or_fail(f"could not create clean venv with pip: {exc}")
        python = venv_dir / "bin" / "python"
        pip = venv_dir / "bin" / "pip"
        if not python.exists() or not pip.exists():
            self._skip_or_fail("clean venv did not provide python/pip")
        install = subprocess.run(
            [str(pip), "install", "--no-index", "--no-deps", "--disable-pip-version-check",
             str(wheel)],
            cwd=str(self.tmp), env=build_env, capture_output=True, text=True, timeout=120,
        )
        print(install.stdout)
        if install.returncode != 0:
            print(install.stderr)
        self.assertEqual(install.returncode, 0, "clean install failed")

        script = venv_dir / "bin" / "hermes-skill-manager"
        self.assertTrue(script.is_file(), "console script was not installed")
        home = self.tmp / "home"
        home.mkdir()
        env = {
            "HOME": str(home), "TMPDIR": str(home), "PATH": "/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C.UTF-8",
        }
        version = subprocess.run([str(script), "--version"], env=env, capture_output=True,
                                 text=True, timeout=30)
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertEqual(version.stdout.strip(), "hermes-skill-manager 0.1.0")

        help_result = subprocess.run([str(script), "--help"], env=env, capture_output=True,
                                     text=True, timeout=30)
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("doctor", help_result.stdout)

        doctor = subprocess.run([str(script), "doctor", "--json"], env=env, capture_output=True,
                                text=True, timeout=30)
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        report = json.loads(doctor.stdout)
        self.assertEqual(report["manager"]["version"], "0.1.0")
        self.assertEqual(report["hermes"]["presence"], "not_found")
        self.assertEqual(report["status"], "ok")

        profile = home / ".hermes" / "profiles" / "installed"
        profile.mkdir(parents=True)
        # F01: an explicit named root must prove identity even in a clean wheel install.
        refused = subprocess.run(
            [str(script), "adapter", "install", "--root", str(profile)],
            env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertEqual(list(profile.iterdir()), [])
        (profile / "config.yaml").touch()
        (profile / "skills").mkdir()
        (profile / "skills/SKILL.md").write_bytes(b"synthetic\n")
        for action in ("scan", "report"):
            inventory = subprocess.run(
                [str(script), "inventory", action, "--root", str(profile), "--json"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(inventory.returncode, 0, inventory.stderr + inventory.stdout)
            self.assertEqual(json.loads(inventory.stdout)["discovered"], 1)
        main_file = profile / "skills/SKILL.md"
        main_file.write_text("é" * 4500, encoding="utf-8")
        metadata = profile / "skills/.usage.json"
        metadata.write_text("{}", encoding="utf-8")
        hashes = {p: sha256(p.read_bytes()).hexdigest() for p in (main_file, metadata)}

        def preview(action, *args, code=0):
            result = subprocess.run(
                [str(script), "inventory", action, "--root", str(profile), *args],
                env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, code, result.stderr + result.stdout)
            return result.stdout

        preview("reconcile", "--retain-scans", "3")
        report = json.loads(preview("maintenance", "--json"))
        candidate, = report["candidates"]
        self.assertEqual(candidate["body_chars"], 4500)
        self.assertEqual(candidate["band"], "normal")
        self.assertEqual(candidate["growth"]["body_chars"]["delta"], 4490)
        selected = json.loads(preview("maintenance", "--location", candidate["id"], "--json"))
        self.assertEqual(len(selected["history"]), 2)
        self.assertIn("rapid_absolute_growth", preview("maintenance"))
        preview("maintenance", "--body-thresholds", "12000", "12000", "24000", "40000", code=2)
        self.assertEqual(hashes, {p: sha256(p.read_bytes()).hexdigest() for p in hashes})

        # Installed CLI migration from schema 1, then incompatible-schema refusal.
        schema1 = home / "schema1-profile"
        (schema1 / "skills" / "demo").mkdir(parents=True)
        (schema1 / "config.yaml").write_text("skills: {}\n", encoding="utf-8")
        (schema1 / "skills" / "demo" / "SKILL.md").write_text(
            "---\nname: demo\n---\nmigrated body\n", encoding="utf-8")
        create_schema1_database(schema1)
        migrated = subprocess.run(
            [str(script), "inventory", "migrate", "--root", str(schema1), "--json"],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(migrated.returncode, 0, migrated.stderr + migrated.stdout)
        migration = json.loads(migrated.stdout)
        self.assertEqual(migration["status"], "migrated")
        self.assertEqual(migration["storage_schema_after"], 2)
        self.assertTrue(Path(migration["backup_path"]).is_file())
        schema_scan = subprocess.run(
            [str(script), "inventory", "scan", "--root", str(schema1), "--json"],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(schema_scan.returncode, 0, schema_scan.stderr + schema_scan.stdout)
        self.assertEqual(json.loads(schema_scan.stdout)["status"], "complete")
        schema_report = subprocess.run(
            [str(script), "inventory", "report", "--root", str(schema1), "--json"],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(schema_report.returncode, 0, schema_report.stderr + schema_report.stdout)
        self.assertEqual(json.loads(schema_report.stdout)["discovered"], 1)
        schema_db = schema1 / "skill-manager/state/inventory.sqlite3"
        with sqlite3.connect(schema_db) as conn:
            conn.execute("PRAGMA user_version=99")
        refused_schema = subprocess.run(
            [str(script), "inventory", "report", "--root", str(schema1), "--json"],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(refused_schema.returncode, 1)
        self.assertIn("unsupported inventory schema", json.loads(refused_schema.stdout)["error"])
        adapter_install = subprocess.run(
            [str(script), "adapter", "install", "--root", str(profile)],
            env=env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(adapter_install.returncode, 0, adapter_install.stderr)
        installed_files = sorted(
            p.name for p in (profile / "plugins" / "hermes-skill-manager").iterdir()
        )
        self.assertEqual(installed_files, ["__init__.py", "notifications.py", "plugin.yaml"])

        proposal_root = home / "proposal-profile"
        package = write_skill(proposal_root, "demo", "demo", build_body_incident(4000))
        original = (package / "SKILL.md").read_bytes()
        artifact = self.tmp / "review"

        def proposal(action, *args, code=0):
            proc = subprocess.run(
                [str(script), "proposal", action, "--root", str(proposal_root), "--skill", "demo",
                 "--artifact-dir", str(artifact), "--json", *args], cwd=self.tmp, env=env,
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
            return json.loads(proc.stdout)

        self.assertEqual(proposal("generate")["status"], "proposed")
        validated = proposal("validate")
        self.assertEqual(validated["status"], "validated")
        refused = proposal("apply", "--reviewed-digest", validated["review_digest"], code=1)
        self.assertEqual(refused["status"], "unsupported")
        self.assertFalse(refused["persisted"])
        self.assertEqual((package / "SKILL.md").read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
