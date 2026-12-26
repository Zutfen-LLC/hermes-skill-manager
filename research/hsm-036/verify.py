"""Offline verification only. The predecessor writes reports, so run on a copy."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from contract import MAIN, STYLES, construct, encoded, grade, require
from replay_moves import H, HERE, replay

FROZEN = '774dcec11b67daac274b9ab8c06ca430846f43a83489cc0653e48420be1e159c'


def predecessor():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel in ('src', 'research/hsm-032', 'research/hsm-034'):
            shutil.copytree(HERE.parents[1] / rel, root / rel, symlinks=True,
                            ignore=shutil.ignore_patterns('__pycache__', '.pytest_cache'))
        old = root / 'research/hsm-034'
        require(not any(p.is_symlink() for p in root.rglob('*')), 'linked input')
        require(H.sha((old / 'experiment/FROZEN.sha256').read_text()) == FROZEN, 'freeze')
        subprocess.run([sys.executable, '-B', 'verify.py'], cwd=old, check=True)


def production(files, blocks, moves):
    plan = {b.id: {'action': 'keep'} for b in blocks}
    for bid, ref in moves:
        plan[bid] = {'action': 'relocate', 'reference': ref}
    try:
        H.T.validate_plan(blocks, plan, encoded(files))
    except H.T.ProposalRejected as exc:
        return exc.reason
    return 'accepted' if moves else 'keep only'


def generate():
    rows = ['# Matched relocation-only panel (characters; G/D = generic/descriptive)', '',
            '|Fixture|Original|Main G/D|Refs|Package G/D|Pointer G/D|Moved chars|Moves|Accounted|Structure|Production plan|',
            '|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|']
    packages = {}
    evidence = {}
    for name, fx in H.load_fixtures().items():
        legacy, moves = replay(name, fx)
        files = fx['files']
        _, blocks, _, _, _ = H.parsed(name, files)
        moved = sum(len(b.text) for b in blocks if b.id in dict(moves))
        original = len(files[MAIN])
        variants = {}
        evidence[name] = {'legacy': legacy['status'], 'moves': moves,
                          'unsupported': legacy.get('grade', {}).get('unsupported_edits', [])}
        sizes = []
        for style in STYLES:
            p = construct(name, moves, style)
            ledger = grade(name, moves, style, p)
            require(len(ledger) == len(blocks), 'incomplete ledger')
            evidence[name][style] = ledger
            variants[style] = p
            sizes.append(len(p[MAIN]))
        refs = [{k: v for k, v in p.items() if k != MAIN} for p in variants.values()]
        require(refs[0] == refs[1], 'unmatched references')
        count = sum(map(len, refs[0].values()))
        packages[name] = variants
        g, d = sizes
        rows.append(f'|{name}|{original}|{g}/{d}|{count}|{g+count}/{d+count}|'
                    f'{g-original+moved}/{d-original+moved}|{moved}|{len(moves)}|'
                    f'{len(ledger)}/{len(blocks)}|{"accepted" if moves else "unchanged"}|'
                    f'{production(files, blocks, moves)}|')
    return {'comparison.md': ('\n'.join(rows) + '\n').encode(),
            **{key: (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()
               for key, value in [('packages.json', packages), ('accounting.json', evidence)]}}


def check(expected, actual):
    require(actual == expected, 'evidence differs')


def main():
    predecessor()
    subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v', 'test_stage'], cwd=HERE, check=True)
    expected = generate()
    check(expected, generate())
    directory = HERE / 'results'
    require(not directory.is_symlink(), 'linked results')
    actual = {}
    for path in directory.iterdir():
        require(not path.is_symlink() and path.is_file(), 'invalid evidence')
        actual[path.name] = path.read_bytes()
    check(expected, actual)
    print('Stage A: matched candidates, ledgers and comparison byte-identical.')


if __name__ == '__main__':
    main()
