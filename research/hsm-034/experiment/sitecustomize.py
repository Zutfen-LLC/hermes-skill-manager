"""Auto-install the F01 offline guard in verification subprocesses.

Active only when ``HSM034_OFFLINE_GUARD=1`` is set (verify.py sets it
for hsm-034 suites). Import failure is fatal on purpose: a suite must
never run unguarded because the guard failed to load.
"""
import os
import sys
from pathlib import Path

if os.environ.get("HSM034_OFFLINE_GUARD") == "1":
    _here = str(Path(__file__).resolve().parent)
    if _here not in sys.path:
        sys.path.insert(0, _here)
    import offline_guard

    offline_guard.install_from_env()
