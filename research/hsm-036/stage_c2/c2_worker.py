"""Stage C2 ID-only sandbox peer. No imports from the host checkout."""
import re
import sys

from runpy import run_path

probe = run_path('/app/isolation_probe.py')['probe']

sys.stdout.buffer.write(probe())
sys.stdout.buffer.flush()
for row in iter(lambda: sys.stdin.buffer.readline(128), b''):
    if row == b'STOP\n':
        break
    if not re.fullmatch(rb'HSM-036-C2-EVAL-01\.(?:0[1-9]|1[0-4])\.(?:control|treatment)\.(?:answer|load)\n', row):
        raise SystemExit(2)
    sys.stdout.buffer.write(b'/experiment/chat ' + row)
    sys.stdout.buffer.flush()