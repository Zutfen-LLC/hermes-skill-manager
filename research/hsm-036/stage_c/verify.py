"""Verify public synthetic Stage C and mandatory predecessor replay, with no live path."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

import campaign as c
from grader_controls import test_controls
from oracle import HERE, canonical, derive, fixtures, sha
from retrospective import historical_report, operations_report

ROOT = HERE.parents[2]
FROZEN = '333331c1e49eb117deff902125ce0610e28d12624dd9fcb87017a95b66e32d58'
PREDECESSOR = 'c6dd92d94b50c0925d09cb0824cfd8c236446285241df86a5406138f70fd4f66'


def check_manifest(root, manifest, digest, census=None):
    if manifest.is_symlink() or sha(manifest.read_bytes()) != digest:
        raise ValueError('manifest identity mismatch')
    seen = set()
    for entry in manifest.read_text().splitlines():
        expected, rel = entry.split('  ', 1)
        p = root / rel
        if (rel in seen or p.resolve() != p or not p.is_relative_to(root) or '..' in Path(rel).parts or
                not p.is_file() or sha(p.read_bytes()) != expected):
            raise ValueError(f'evidence member mismatch: {rel}')
        seen.add(rel)
    if census is not None and seen != census:
        raise ValueError('evidence member census')


def current_census(root):
    return {p.relative_to(root).as_posix() for p in (root/'fixtures').rglob('*') if p.is_file() or p.is_symlink()}


def frozen(root=HERE):
    members = current_census(root) | {'campaign.py','grader.py','oracle.py','grader_controls.py','ORACLE.json','PREREGISTRATION.md'}
    check_manifest(root, root/'WORKLOAD.sha256', FROZEN, members)
    population = fixtures(root/'fixtures')
    key = derive(population)
    if canonical(key) != (root/'ORACLE.json').read_bytes():
        raise ValueError('source-only oracle differs from freeze')
    return population, key


def predecessors():
    manifest = HERE/'PREDECESSORS.sha256'
    scopes = [ROOT / rel for rel in ('src', 'research/hsm-032', 'research/hsm-034', 'research/hsm-036')]
    files = {p.relative_to(ROOT).as_posix() for top in scopes for p in top.rglob('*')
             if not p.is_relative_to(HERE) and (p.is_file() or p.is_symlink())}
    check_manifest(ROOT, manifest, PREDECESSOR, files)
    for runner in (HERE.parent/'verify.py', HERE.parent/'stage_b/verify.py'):
        subprocess.run([sys.executable, '-B', str(runner)], check=True)
    print('Stage C: mandatory Stage A, Stage B and HSM-034 REC01 verified.')


def generate(population, key, freeze):
    controls = test_controls(key)
    valid = {'references/a.md', 'references/b.md'}
    for name, raw, expected in (
        ('correct_reference_selection', '{"load":["references/a.md"]}', True),
        ('wrong_reference_selection', '{"load":["references/b.md"]}', False),
        ('missing_reference', '{"load":[]}', False),
        ('extra_reference', '{"load":["references/a.md","references/b.md"]}', False),
        ('reference_traversal', '{"load":["../secret.md"]}', False),
    ):
        observed, _ = c.load_choice(raw, valid, ['references/a.md'])
        controls.append(dict(id=name, expected_accept=expected, accepted=observed, reason='retrieval_selection'))
    counts = dict(positive=sum(x['expected_accept'] for x in controls), negative=sum(not x['expected_accept'] for x in controls),
                  false_acceptance=sum(not x['expected_accept'] and x['accepted'] for x in controls),
                  false_rejection=sum(x['expected_accept'] and not x['accepted'] for x in controls))
    if counts['false_acceptance'] or counts['false_rejection']:
        raise ValueError('grader control failure')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        observed = c.execute(root/'mock', population, key, freeze, c.mock_receipt(freeze), route=c.b.mock_route())
        replayed = c.replay(root/'mock', root/'mock-replay', population, key, freeze)
        if canonical(observed) != canonical(replayed) or observed['simulated_outcome'] != 'QUALIFIED':
            raise ValueError('mock qualification or replay failure')
        return {'operations.json': canonical(operations_report()), 'rec01-diagnosis.json': canonical(historical_report()),
                'grader-controls.json': canonical(dict(counts=counts, rows=controls)), 'mock-report.json': canonical(observed),
                'mock-ledger.jsonl': (root/'mock/ledger.jsonl').read_bytes(), 'mock-witness.txt': (root/'mock/witness.txt').read_bytes()}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--generate-to', type=Path, help='new external directory; does not modify retained results')
    args = cli.parse_args()
    population, key = frozen()
    predecessors()
    subprocess.run([sys.executable, '-B', str(HERE/'live_evidence.py')], check=True)
    generated = generate(population, key, FROZEN)
    if args.generate_to:
        output = args.generate_to.resolve()
        if output.is_relative_to(ROOT):
            raise ValueError('generation must not write the checkout')
        output.mkdir(mode=0o700)
        for name, data in generated.items():
            (output/name).write_bytes(data)
    else:
        repo = HERE/'results'
        if {p.name for p in repo.iterdir()} != set(generated):
            raise ValueError('retained report census')
        for name, data in generated.items():
            path = repo/name
            if path.is_symlink() or path.read_bytes() != data:
                raise ValueError(f'retained report differs: {name}')
        subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v', 'test_stage_c', 'test_live_adapter'], cwd=HERE, check=True)
    print('Stage C: source-only oracle, exploratory replay, diagnosis, grader controls and mock reports verified byte-for-byte. Zero inference.')


if __name__ == '__main__':
    main()
