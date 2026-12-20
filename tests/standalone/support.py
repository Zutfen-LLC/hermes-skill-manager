"""Shared helpers for standalone tests (stdlib only)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def clean_env(home: Path, **extra: str) -> dict[str, str]:
    env = {
        "HOME": str(home),
        "TMPDIR": str(home),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PYTHONPATH": str(SRC),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    env.update(extra)
    return env


def run_cli(args: list[str], home: Path, extra_env: dict[str, str] | None = None,
            timeout: int = 30) -> subprocess.CompletedProcess:
    env = clean_env(home)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-m", "hermes_skill_manager", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def run_json(args: list[str], home: Path, extra_env: dict[str, str] | None = None):
    result = run_cli(args, home, extra_env=extra_env)
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"output was not JSON: {result.stdout!r}\nstderr: {result.stderr!r}") from exc
    return result, report


def snapshot(path: Path) -> dict:
    result = {}
    if not path.exists():
        return result
    for current, dirnames, filenames in os.walk(path):
        dirnames.sort()
        filenames.sort()
        base = Path(current)
        for dirname in dirnames:
            item = base / dirname
            rel = str(item.relative_to(path))
            result[rel] = ("dir", item.stat().st_mode, None)
        for filename in filenames:
            item = base / filename
            rel = str(item.relative_to(path))
            stat = item.stat()
            try:
                digest = hashlib.sha256(item.read_bytes()).hexdigest()
            except OSError:
                digest = None
            result[rel] = ("file", stat.st_mode, digest)
    return result


def write_profile_config(root: Path, text: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def write_manager_config(root: Path, content) -> Path:
    manager = root / "skill-manager"
    manager.mkdir(parents=True, exist_ok=True)
    path = manager / "config.json"
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_text(json.dumps(content), encoding="utf-8")
    return path


def fake_hermes_install(home: Path, *, version: str | None = "1.0.2",
                        revision: str | None = "750c82d8c6ea29fe0d431cd71d4baef86692eb64",
                        required_files: bool = True, stamp: bool = True,
                        install_root: Path | None = None) -> Path:
    install = install_root if install_root is not None else home / ".hermes" / "hermes-agent"
    (install / "hermes_cli").mkdir(parents=True, exist_ok=True)
    (install / "hermes_cli" / "plugins_manifest.py").write_text("# fixture\n", encoding="utf-8")
    (install / "hermes_constants.py").write_text("# fixture\n", encoding="utf-8")
    if required_files:
        (install / "hermes_cli" / "plugins.py").write_text("# fixture\n", encoding="utf-8")
    if stamp:
        data = {}
        if version is not None:
            data["baseVersion"] = version
        if revision is not None:
            data["commit"] = revision
        (install / "install-stamp.json").write_text(json.dumps(data), encoding="utf-8")
    return install


def install_adapter_via_cli(root: Path, home: Path, expect: int = 0) -> subprocess.CompletedProcess:
    result = run_cli(["adapter", "install", "--root", str(root)], home)
    if result.returncode != expect:
        raise AssertionError(
            f"adapter install exited {result.returncode}, expected {expect}\n"
            f"stdout={result.stdout!r}\nstderr={result.stderr!r}"
        )
    return result
