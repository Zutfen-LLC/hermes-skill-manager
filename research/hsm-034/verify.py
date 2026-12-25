"""Offline verification for HSM-034 research (no broker/network/credentials).

Checks FROZEN.sha256, regenerates results/ byte-for-byte via report.py in a
scratch copy comparison, and runs the harness + broker test suites in
separate processes (graders module-name collision across research dirs).

F01: hsm-034 suites run under the additive offline guard
(``experiment/offline_guard.py``, installed via sitecustomize with
``HSM034_OFFLINE_GUARD=1``). Live transport is denied in every receipt
state; the committed AUTHORIZATION.json is never renamed or mutated.
The predecessor #32 suite keeps its own unguarded invocation.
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


def run_suite(argv: list[str], cwd: Path, pythonpath: str | None = None,
              guarded: bool = False) -> list[str]:
    import os
    env = {**os.environ}
    if pythonpath is not None:
        env["PYTHONPATH"] = pythonpath
    if guarded:
        exp = str(EXP)
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = exp + (os.pathsep + existing if existing else "")
        env["HSM034_OFFLINE_GUARD"] = "1"
    result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        return [f"suite failed ({' '.join(argv[1:3])}... in {cwd}):\n{result.stdout[-1200:]}\n{result.stderr[-1200:]}"]
    return []


def check_rec01() -> list[str]:
    # Completion is a fact of this revision, not inferred from mutable files.
    # ff33e62 evidence plus reviewed 5dcd636 reporting; no Git history needed.
    manifest = HERE / 'REC01.sha256'
    try:
        data = manifest.read_bytes()
        if sha(data) != 'af1ff51054919e15194386f8773b0947bf49e252ec6a11c23e19397ce53d3fcb':
            return ['REC01 manifest differs']
        for line in data.decode().splitlines():
            digest, rel = line.split('  ', 1)
            path = HERE / rel
            if path.resolve() != path or not path.is_file() or sha(path.read_bytes()) != digest:
                return [f'REC01 missing or modified: {rel}']
    except OSError as exc:
        return [f'REC01 archive unavailable: {exc}']
    problems = run_suite([sys.executable, 'replay.py', '--raw', 'raw_rec01',
                          '--out', 'results_rec01', '--request-prefix', 'REC01.'], EXP, guarded=True)
    problems += run_suite([sys.executable, str(HERE / 'audit_rec01.py')], EXP, guarded=True)
    if problems:
        return ['REC01 verification failed', *problems]
    print('REC01 offline replay and evidence reconciliation passed (16 calls retained).')
    return []


def main() -> int:
    problems: list[str] = []
    problems += check_rec01()
    if problems:
        print('HSM-034 verification FAILED:', *problems, sep='\n')
        return 1
    problems += check_frozen()
    problems += check_report_replay()
    # F01: the offline guard denies live transport before any marker in
    # every receipt state (present, absent, invalid). The committed
    # receipt is never renamed/hidden/mutated. Receipt cases are
    # covered by test_offline_guard fixtures in temporary dirs.
    problems += run_suite([sys.executable, "-m", "pytest", "test_harness.py", "-q"], EXP, guarded=True)
    problems += run_suite([sys.executable, "-m", "unittest", "test_execute"], EXP, guarded=True)
    problems += run_suite([sys.executable, "-m", "unittest", "test_offline_guard"], EXP, guarded=True)
    problems += run_suite([sys.executable, "-m", "unittest", "test_recovery_admission"], EXP, guarded=True)
    problems += run_suite([sys.executable, "-m", "unittest", "test_broker034"], HERE / "isolation", guarded=True)
    problems += run_suite([sys.executable, "-m", "unittest", "test_arming034"], HERE / "isolation", guarded=True)
    problems += run_suite([sys.executable, '-m', 'unittest', 'test_rec01'], HERE, guarded=True)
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
          "offline-guard and recovery/admission tests, broker + arming tests, "
          "#32 corrected tests, E/F replay when present).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
