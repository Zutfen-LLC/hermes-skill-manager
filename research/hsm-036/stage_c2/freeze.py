"""Verify the historical development freeze and the corrected workload separately."""
from hashlib import sha256
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
DEVELOPMENT = {'PREREGISTRATION.md','c2.py','challenge.json','controls.py','decision.py',
               'development.json','source_keys.py','treatment.txt'}
# The original manifest still names decision.py as it existed before holdouts.
# Its historical bytes are archived, not replaced with the corrected scorer.
HISTORICAL = {'decision.py': 'pre-holdout/decision.py'}
DEVELOPMENT_DIGEST = '489b66e9e1b0d9b9ed551bf08b5f2890eeca2d5a226e64c99352272177ce7bfd'
MEMBERS = DEVELOPMENT | {'DEVELOPMENT.sha256','holdout.json','freeze.py',
                         'SCORING-CORRECTION.md', *HISTORICAL.values()}


def verify_manifest(name, allowed, *, archived=None):
    manifest=HERE/name
    if manifest.is_symlink():
        raise ValueError('linked manifest')
    data=manifest.read_bytes()
    seen=set()
    for line in data.decode('ascii').splitlines():
        digest, sep, member=line.partition('  ')
        if not sep or not re.fullmatch('[0-9a-f]{64}',digest) or member not in allowed or member in seen:
            raise ValueError(f'unexpected manifest member {member}')
        seen.add(member)
        path=HERE/(archived or {}).get(member, member)
        if path.is_symlink() or sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError(f'scientific input mismatch: {member}')
    if seen!=allowed:
        raise ValueError('scientific census')
    return sha256(data).hexdigest()


def check():
    if verify_manifest('DEVELOPMENT.sha256',DEVELOPMENT,archived=HISTORICAL) != DEVELOPMENT_DIGEST:
        raise ValueError('historical development manifest mismatch')
    return verify_manifest('WORKLOAD.sha256',MEMBERS)
