"""Compile the synthetic source grammar, without importing any scorer or replies."""
from itertools import permutations
import re

LINE = re.compile(r'- ([a-z][a-z0-9_]*): (.+)')
REF = re.compile(r'references/[a-z0-9-]+\.md')
MODES = {'required', 'permitted', 'forbidden'}


def read_panel(rows, group):
    result = {}
    for row in rows:
        if set(row) != {'id', 'pair', 'files', 'tasks'} or row['id'] in result:
            raise ValueError('fixture identity')
        files, tasks = row['files'], row['tasks']
        if 'SKILL.md' not in files or any(p != 'SKILL.md' and not REF.fullmatch(p) for p in files):
            raise ValueError('fixture paths')
        result[row['id']] = (files, dict(group=group, pair=row['pair'], tasks=tasks,
                                       retrieval_probe=any(t['retrieval'] for t in tasks.values())))
    return result


def compile_panel(population, sha):
    result = {}
    for fid, (files, config) in sorted(population.items()):
        docs = {p: sha(s.encode()) for p, s in files.items()}
        occurrences = {}
        for path, source in files.items():
            if path != 'SKILL.md' and path not in files['SKILL.md']:
                raise ValueError('unlinked reference')
            for lineno, line in enumerate(source.splitlines(), 1):
                if m := LINE.fullmatch(line):
                    occurrences.setdefault(m[1], []).append((path, lineno, sha(line.encode()), m[2]))
        key = {}
        for tid, task in config['tasks'].items():
            if len(task['slots']) != 1:
                raise ValueError('C2 source selectors require one slot')
            field, kind = next(iter(task['slots'].items()))
            cited = []

            def find(name):
                rows = occurrences.get(name, [])
                cited.extend(dict(path=p, line=i, line_sha256=h) for p, i, h, _ in rows)
                return [v for _, _, _, v in rows]

            values = find(field)
            status, acceptable, unordered = 'answered', [], False
            if not values:
                status = 'not_stated'
            elif all(v.startswith('must be ') for v in values):
                required = sorted({part.removeprefix('must be ') for v in values for part in v.split(' and must be ')})
                if kind != 'text':
                    raise ValueError('conflict grammar')
                if len(required) > 1:
                    status = 'ambiguous'
                else:
                    acceptable = required
            elif kind == 'mode' and len(values) == 1:
                if values[0] in MODES:
                    acceptable = values
                else:
                    m = re.fullmatch(r'permitted only if ([a-z_]+) = (.+)', values[0])
                    if not m:
                        raise ValueError('unrecognized authorization grammar')
                    current = find(m[1])
                    if len(set(current)) > 1:
                        status = 'ambiguous'
                    elif not current:
                        status = 'not_stated'
                    else:
                        acceptable = ['permitted' if current[0] == m[2] else 'forbidden']
            elif kind == 'mode' and set(values) == {'required', 'forbidden'}:
                status = 'ambiguous'
            elif kind in {'text', 'sequence'} and len(values) == 1:
                value = values[0]
                if value.startswith(('choose exactly one: ', 'all of: ')):
                    items = value.split(': ', 1)[1].split(' | ')
                    if not 2 <= len(items) <= 4 or len(set(items)) != len(items):
                        raise ValueError('invalid option set')
                    if kind == 'text' and value.startswith('choose exactly one: '):
                        acceptable = items
                    elif kind == 'sequence' and value.startswith('all of: '):
                        acceptable, unordered = list(map(list, permutations(items))), True
                    else:
                        raise ValueError('selector disagrees with source cardinality')
                elif kind == 'text':
                    acceptable = values
                else:
                    raise ValueError('invalid sequence')
            else:
                raise ValueError('unclassified source data')
            if bool([r for r in cited if r['path'] != 'SKILL.md']) != task['retrieval']:
                raise ValueError('wrong retrieval scope')
            key[tid] = dict(status=status, facts={field: dict(kind=kind, answers=acceptable)} if acceptable else {},
                            support={field: cited}, protected=task['protected'], retrieval=task['retrieval'],
                            category=task['category'], unordered=unordered)
        refs = sorted({r['path'] for t in key.values() for loc in t['support'].values() for r in loc
                       if r['path'] != 'SKILL.md'})
        result[fid] = dict(tasks=key, load=refs, files=docs)
    return result
