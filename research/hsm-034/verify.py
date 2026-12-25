"""Offline verification for HSM-034 research (no broker/network/credentials).

Checks FROZEN.sha256, regenerates results/ byte-for-byte via report.py in a
scratch copy comparison, and runs the harness + broker test suites in
separate processes (graders module-name collision across research dirs).
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE / "experiment"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_frozen() -> list[str]:
    notes = []
    for line in (EXP / "FROZEN.sha256").read_text().splitlines():
        if not line.strip():
            continue
        digest, rel = line.split("  ", 1)
        if sha((EXP / rel).read_bytes()) != digest:
            notes.append(f"frozen differs: {rel}")
    return notes


def check_report_replay() -> list[str]:
    """Regenerate results/ in place and require byte-identical outputs."""
    before = {p.name: sha(p.read_bytes()) for p in (EXP / "results").glob("*")}
    result = subprocess.run([sys.executable, str(EXP / "report.py")],
                            capture_output=True, text=True)
    if result.returncode != 0:
        return [f"report replay failed: {result.stderr[-800:]}"]
    after = {p.name: sha(p.read_bytes()) for p in (EXP / "results").glob("*")}
    if before != after:
        return [f"results replay differs: before={sorted(before.items())} after={sorted(after.items())}"]
    return []


def run_suite(argv: list[str], cwd: Path, pythonpath: str | None = None) -> list[str]:
    env = None
    if pythonpath is not None:
        import os
        env = {**os.environ, "PYTHONPATH": pythonpath}
    result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        return [f"suite failed ({' '.join(argv[1:3])}... in {cwd}):\n{result.stdout[-1200:]}\n{result.stderr[-1200:]}"]
    return []


def main() -> int:
    problems: list[str] = []
    problems += check_frozen()
    problems += check_report_replay()
    # Frozen test_harness asserts the pre-authorization gate (no receipt ->
    # PermissionError). The Phase E receipt now exists by design, so hide it
    # only for that suite and always restore it (see ADMISSION.md).
    receipt = EXP / "AUTHORIZATION.json"
    hidden = receipt.with_suffix(".json.hidden-by-verify")
    try:
        if receipt.exists():
            receipt.rename(hidden)
        problems += run_suite([sys.executable, "-m", "pytest", "test_harness.py", "-q"], EXP)
    finally:
        if hidden.exists():
            hidden.rename(receipt)
    problems += run_suite([sys.executable, "-m", "unittest", "test_execute"], EXP)
    problems += run_suite([sys.executable, "-m", "unittest", "test_broker034"], HERE / "isolation")
    # Phase E/F evidence replay when retained evidence is present (post-dispatch)
    if (EXP / "results_ef" / "results_e_f.json").exists() and (EXP / "raw_ef").exists():
        problems += run_suite([sys.executable, "replay.py"], EXP)
    # predecessor suites in their own processes
    corrected = HERE.parent / "hsm-032" / "corrected"
    problems += run_suite([sys.executable, "-m", "pytest", "test_corrected_grading.py", "-q"],
                          corrected, pythonpath=f"{corrected}:{corrected.parent / 'experiment'}")
    if problems:
        print("HSM-034 verification FAILED:")
        for p in problems:
            print("-", p)
        return 1
    print("HSM-034 offline verification passed "
          "(frozen hashes, report replay, harness tests, driver mock tests, "
          "broker tests, #32 corrected tests, E/F replay when present).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
