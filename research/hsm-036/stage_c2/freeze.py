"""Verify scientific membership and the pre-holdout development freeze."""
from hashlib import sha256
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
DEVELOPMENT = {'PREREGISTRATION.md','c2.py','challenge.json','controls.py','decision.py',
               'development.json','source_keys.py','treatment.txt'}
MEMBERS = DEVELOPMENT | {'DEVELOPMENT.sha256','holdout.json','freeze.py'}


def verify_manifest(name, allowed):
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
        path=HERE/member
        if path.is_symlink() or sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError(f'scientific input mismatch: {member}')
    if seen!=allowed:
        raise ValueError('scientific census')
    return sha256(data).hexdigest()


def check():
    verify_manifest('DEVELOPMENT.sha256',DEVELOPMENT)
    return verify_manifest('WORKLOAD.sha256',MEMBERS)
