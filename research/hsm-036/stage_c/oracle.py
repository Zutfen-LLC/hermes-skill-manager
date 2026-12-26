"""Source-only oracle derivation; no model replies, grader imports or historical inputs."""
import hashlib
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent


def canonical(value):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fixtures(root=HERE/'fixtures'):
    results = {}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.is_symlink():
            raise ValueError('fixture directory required')
        paths = list(folder.rglob('*'))
        if any(p.is_symlink() for p in paths):
            raise ValueError('linked fixture input')
        files = {p.relative_to(folder).as_posix(): p.read_text() for p in sorted(paths) if p.is_file()}
        config = json.loads(files.pop('tasks.json'))
        if 'SKILL.md' not in files or any(not p.endswith('.md') for p in files):
            raise ValueError('unknown fixture member')
        results[folder.name] = (files, config)
    return results


def derive(population):
    result = {}
    for fid, (files, config) in population.items():
        lines = {}
        for path, text in files.items():
            for i, line in enumerate(text.splitlines(), 1):
                m = re.fullmatch(r'- ([a-z][a-z0-9_]*): (.+)', line)
                if m:
                    slot, value = m.groups()
                    lines.setdefault(slot, []).append((path, i, sha(line.encode()), value))
        docs = {p: sha(text.encode()) for p, text in files.items()}
        tasks = {}
        for tid, task in config['tasks'].items():
            status = 'answered'
            facts, support = {}, {}
            for field, spec in task['slots'].items():
                kind, *flags = spec.split('/')
                if flags not in ([], ['either'], ['ambiguous']):
                    raise ValueError('unknown oracle selector')
                rows = lines.get(field, [])
                # Resolve the reference by evidence, not a hardcoded destination in the task key.
                if any(p != 'SKILL.md' and p not in files['SKILL.md'] for p, *_ in rows):
                    raise ValueError('reference not linked from main')
                if rows and any((p != 'SKILL.md') != task['retrieval'] for p, *_ in rows):
                    raise ValueError('unexpected reference dependency')
                support[field] = [{'path': p, 'line': i, 'line_sha256': h} for p, i, h, _ in rows]
                values = list(dict.fromkeys(r[3] for r in rows))
                if not values or flags == ['ambiguous']:
                    if len(task['slots']) != 1 or (flags == ['ambiguous'] and len(values) < 2):
                        raise ValueError('invalid abstention source')
                    status = 'ambiguous' if values else 'not_stated'
                    continue
                if len(values) != (2 if flags == ['either'] else 1):
                    raise ValueError('ambiguous or absent expected fact')
                if kind == 'integer':
                    values = [int(s) for s in values]
                elif kind == 'sequence':
                    values = [s.split(' > ') for s in values]
                elif kind not in {'text', 'mode', 'command'}:
                    raise ValueError('unsupported fact type')
                facts[field] = dict(kind=kind, answers=values)
            tasks[tid] = dict(status=status, facts=facts, support=support, category=task['category'],
                              protected=task['protected'], retrieval=task['retrieval'])
        wanted = sorted({r['path'] for t in tasks.values() for rows in t['support'].values() for r in rows if r['path'] != 'SKILL.md'})
        if bool(wanted) != config['retrieval_probe']:
            raise ValueError('unbound retrieval stage')
        result[fid] = dict(files=docs, load=wanted, tasks=tasks)
    return result


if __name__ == '__main__':
    print(canonical(derive(fixtures())).decode(), end='')
