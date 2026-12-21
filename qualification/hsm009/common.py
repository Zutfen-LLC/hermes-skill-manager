"""Shared measurement helpers (standard library only)."""

from __future__ import annotations

import hashlib
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional, Sequence

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
PIN = "750c82d8c6ea29fe0d431cd71d4baef86692eb64"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree_hashes(root: Path, *, skip: Sequence[str] = ()) -> dict[str, str]:
    """Relative path -> sha256 of every regular file (no-follow), sorted."""
    out: dict[str, str] = {}
    if not root.exists():
        return out
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            path = Path(current) / name
            rel = path.relative_to(root).as_posix()
            if any(rel == s or rel.startswith(s.rstrip("/") + "/") for s in skip):
                continue
            if path.is_symlink():
                out[rel] = "symlink:" + os.readlink(path)
            else:
                out[rel] = sha256_bytes(path.read_bytes())
    return out


def tree_digest(hashes: dict[str, str]) -> str:
    return sha256_bytes(json.dumps(sorted(hashes.items()), separators=(",", ":")).encode())


# The child is run through a minimal isolated launcher so that its CPU time and peak RSS come from the kernel's
# per-child accounting (RUSAGE_CHILDREN) instead of being polluted by the caller's own (possibly large) memory.
_LAUNCH = ("import resource,subprocess,sys,time;t=time.monotonic();p=subprocess.run(sys.argv[1:]);"
           "u=resource.getrusage(resource.RUSAGE_CHILDREN);"
           "sys.stderr.write('\\n@@HSM-RUSAGE %f %d %f\\n'%(u.ru_utime+u.ru_stime,u.ru_maxrss,time.monotonic()-t));"
           "sys.exit(p.returncode)")
_MARK = "@@HSM-RUSAGE "


def run_measured_wait4(cmd: Sequence[str], *, env: Optional[dict[str, str]] = None, cwd: Optional[str] = None,
                       timeout: float = 300.0) -> dict[str, Any]:
    """Run a child; return stdout/stderr, rc, wall seconds, child CPU seconds and peak RSS KiB (child only)."""
    started = time.monotonic()
    try:
        proc = subprocess.run([sys.executable, "-I", "-S", "-c", _LAUNCH, *cmd], env=env, cwd=cwd,
                              capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        return {"rc": -9, "timeout": True, "stdout": (exc.stdout or b"").decode("utf-8", "replace"),
                "stderr": "", "wall_s": time.monotonic() - started, "cpu_s": None, "peak_rss_kib": None}
    stderr = proc.stderr.decode("utf-8", "replace")
    cpu = rss = None
    wall = time.monotonic() - started
    index = stderr.rfind(_MARK)
    if index != -1:
        fields = stderr[index + len(_MARK):].split()
        cpu, rss, wall = float(fields[0]), int(fields[1]), float(fields[2])
        stderr = stderr[:index].rstrip("\n")
    return {"rc": proc.returncode, "timeout": False, "stdout": proc.stdout.decode("utf-8", "replace"),
            "stderr": stderr, "wall_s": wall, "cpu_s": cpu, "peak_rss_kib": rss}


def manager_cmd(manager: Optional[str]) -> list[str]:
    """Command prefix for the manager: an installed executable, or this checkout's module."""
    if manager:
        return [manager]
    return [sys.executable, "-B", "-m", "hermes_skill_manager"]


def manager_env(home: Path, manager: Optional[str]) -> dict[str, str]:
    env = {"HOME": str(home), "TMPDIR": str(home), "PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8",
           "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}
    if not manager:
        env["PYTHONPATH"] = str(SRC)
    return env


def run_manager(args: Sequence[str], home: Path, manager: Optional[str] = None, timeout: float = 300.0):
    """Run a manager CLI command (measured); returns the measurement dict plus parsed JSON when present."""
    result = run_measured_wait4(manager_cmd(manager) + list(args), env=manager_env(home, manager),
                                cwd=str(home), timeout=timeout)
    try:
        result["json"] = json.loads(result["stdout"])
    except ValueError:
        result["json"] = None
    return result


def percentile(values: Sequence[float], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def summarize(values: Sequence[float]) -> dict[str, Any]:
    vals = [v for v in values if v is not None]
    if not vals:
        return {"n": 0}
    return {"n": len(vals), "min": min(vals), "median": percentile(vals, 0.5), "p95": percentile(vals, 0.95),
            "max": max(vals), "total": sum(vals)}


def dump_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
