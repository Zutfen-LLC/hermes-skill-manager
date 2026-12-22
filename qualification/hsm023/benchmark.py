"""Deterministic ~3,183-file synthetic inventory benchmark for HSM-023.

Runs against any checkout via --src (inserted at sys.path[0]) using only the
public inventory API. Every fixture is a disposable synthetic profile; no real
profile, inventory database or skill content is read.

Examples:
  python3 qualification/hsm023/benchmark.py --src /path/to/base-main/src \
      --workload unchanged --tmp /tmp/hsm023-base-unchanged --out base.json
  python3 qualification/hsm023/benchmark.py --src src \
      --workload unchanged --tmp /tmp/hsm023-new-unchanged --out new.json
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
import random
import shutil
import sqlite3
import sys
import time
from pathlib import Path

DB_REL = Path('skill-manager/state/inventory.sqlite3')


def canonical_detail(detail: dict) -> str:
    copy = dict(detail)
    copy.pop('observed_at', None)
    return json.dumps(copy, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def build_fixture(root: Path, packages: int = 407, active: int = 191,
                  files_total: int = 3183, main_total: int = 7_205_273) -> list[Path]:
    """Create a deterministic ~3,183-file synthetic profile and return package paths."""
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    (root / 'config.yaml').write_text('skills: {}\n', encoding='utf-8')
    skills = root / 'skills'
    skills.mkdir(exist_ok=True)

    support_counts = [0] * packages
    remaining = files_total - packages
    i = 0
    while remaining > 0:
        idx = i % packages
        if support_counts[idx] < 69:
            add = min(1 + (idx * 7 + i // packages) % 6, 69 - support_counts[idx], remaining)
            support_counts[idx] += add
            remaining -= add
        i += 1

    mains = []
    for idx in range(packages):
        if idx < 6:
            length = 95000 + idx * 731
        elif idx < 30:
            length = 30000 + (idx * 1237) % 12000
        else:
            length = 1200 + (idx * 7919) % 12000
        mains.append(length)
    mains[30] = max(100, mains[30] + (main_total - sum(mains)))

    package_paths = []
    usage = {}
    for idx in range(packages):
        archived = idx >= active
        cat = f'category-{idx % 17:02d}'
        name = f'skill-{idx:04d}-' + ('x' * (8 + idx % 17))
        base = skills / ('.archive' if archived else '') / cat / name
        base.mkdir(parents=True, exist_ok=True)
        package_paths.append(base)
        prefix = f'---\nname: {name}\n---\n'
        body_len = max(0, mains[idx] - len(prefix))
        chunks = []
        written = 0
        line_no = 0
        repeated = f'Repeated synthetic paragraph {idx % 13}: ' + ('alpha beta gamma ' * 4)
        while written < body_len:
            if idx % 7 == 0 and line_no in (2, 9):
                line = f'## Incident synthetic {idx}-{line_no}\n'
            elif idx % 5 == 0 and line_no == 4:
                line = repeated + '\n'
            else:
                line = f'Line {idx}-{line_no}: ' + ('z' * 60) + '\n'
            chunks.append(line)
            written += len(line.encode('utf-8'))
            line_no += 1
        body = ''.join(chunks)[:body_len]
        (base / 'SKILL.md').write_text(prefix + body, encoding='utf-8')
        if idx % 3 == 0:
            usage[name] = {'created_by': 'agent' if idx % 2 else 'installed',
                           'locked': idx == 5, 'pinned': idx == 6}
        for k in range(support_counts[idx]):
            if k % 4 == 0:
                directory = base / 'references'
            elif k % 4 == 1:
                directory = base / 'templates'
            elif k % 4 == 2:
                directory = base / 'assets'
            else:
                directory = base / 'scripts'
            if k >= 12 and k % 5 == 0:
                directory = directory / f'nested-{k // 12}'
            directory.mkdir(parents=True, exist_ok=True)
            size = 200 + ((idx * 31 + k * 17) % 14000)
            payload = (f'support {idx} {k}\n' + ('q' * max(0, size - 16))).encode('utf-8')
            (directory / f'file-{k:03d}.txt').write_bytes(payload[:size])
    (skills / '.usage.json').write_text(json.dumps(usage, sort_keys=True), encoding='utf-8')
    (skills / '.bundled_manifest').write_text('\n'.join(
        f'skill-{idx:04d}-{"x" * (8 + idx % 17)}:synthetic'
        for idx in range(0, packages, 9)) + '\n', encoding='utf-8')
    return package_paths


def mutate_sparse(package_paths: list[Path], step: int, rng: random.Random) -> None:
    targets = rng.sample(range(len(package_paths)), min(4, len(package_paths)))
    for index, idx in enumerate(targets):
        package = package_paths[idx]
        if not package.exists():
            continue
        op = (step + index) % 5
        try:
            if op == 0:
                with (package / 'SKILL.md').open('a', encoding='utf-8') as handle:
                    handle.write(f'\nSparse change {step}-{idx}.\n')
            elif op == 1:
                refs = package / 'references'
                refs.mkdir(exist_ok=True)
                (refs / f'change-{step}-{idx}.txt').write_text(f'change {step}\n', encoding='utf-8')
            elif op == 2:
                refs = package / 'references'
                if refs.exists():
                    candidates = sorted(refs.glob('file-*.txt'))
                    if candidates:
                        candidates[0].unlink(missing_ok=True)
            elif op == 3 and step % 20 == 0:
                new = package.with_name(package.name + f'-renamed-{step}')
                package.rename(new)
                package_paths[idx] = new
            else:
                with (package / 'SKILL.md').open('a', encoding='utf-8') as handle:
                    handle.write(f'\nSparse touch {step}-{idx}.\n')
        except OSError:
            pass


def mutate_high_churn(package_paths: list[Path], step: int, rng: random.Random) -> None:
    for idx, package in enumerate(package_paths):
        if package.exists():
            try:
                with (package / 'SKILL.md').open('a', encoding='utf-8') as handle:
                    handle.write(f'\nChurn {step}-{idx}.\n')
            except OSError:
                pass
    if step % 15 == 0:
        candidates = [i for i, package in enumerate(package_paths) if package.exists()]
        if candidates:
            idx = rng.choice(candidates)
            package = package_paths[idx]
            new = package.with_name(package.name + f'-renamed-{step}')
            try:
                package.rename(new)
                package_paths[idx] = new
            except OSError:
                pass


def page_attribution(db: Path) -> dict:
    connection = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        rows = connection.execute(
            'SELECT name, pagetype, sum(pgsize), sum(ncell), count(*) '
            'FROM dbstat GROUP BY name, pagetype').fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        connection.close()
    result = {}
    for name, pagetype, pgsize, cells, pages in rows:
        entry = result.setdefault(name or '(null)', {'pages': 0, 'bytes': 0, 'cells': 0,
                                                     'overflow_pages': 0})
        entry['pages'] += pages
        entry['bytes'] += pgsize
        entry['cells'] += cells or 0
        if pagetype == 'overflow':
            entry['overflow_pages'] += pages
    return result


def db_metrics(db: Path) -> dict:
    stat = db.stat()
    wal = db.with_name(db.name + '-wal')
    shm = db.with_name(db.name + '-shm')
    metrics = {
        'db_file_bytes': stat.st_size,
        'db_allocated_blocks_bytes': stat.st_blocks * 512,
        'wal_bytes': wal.stat().st_size if wal.exists() else 0,
        'shm_bytes': shm.stat().st_size if shm.exists() else 0,
        'sidecars': sorted(p.name for p in db.parent.iterdir() if p.name != db.name),
    }
    connection = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        metrics['page_size'] = connection.execute('PRAGMA page_size').fetchone()[0]
        metrics['page_count'] = connection.execute('PRAGMA page_count').fetchone()[0]
        metrics['freelist_pages'] = connection.execute('PRAGMA freelist_count').fetchone()[0]
        metrics['freelist_bytes'] = metrics['freelist_pages'] * metrics['page_size']
        metrics['user_version'] = connection.execute('PRAGMA user_version').fetchone()[0]
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'")}
        metrics['tables'] = sorted(tables)
        metrics['scans'] = (connection.execute('SELECT count(*) FROM scans').fetchone()[0]
                            if 'scans' in tables else None)
        metrics['packages'] = (connection.execute('SELECT count(*) FROM packages').fetchone()[0]
                               if 'packages' in tables else None)
        metrics['observations'] = (connection.execute('SELECT count(*) FROM observations').fetchone()[0]
                                   if 'observations' in tables else None)
        if 'manifests' in tables:
            metrics['manifests'] = connection.execute('SELECT count(*) FROM manifests').fetchone()[0]
            metrics['manifest_unique_detail_bytes'] = connection.execute(
                'SELECT coalesce(sum(length(cast(detail as blob))),0) FROM manifests').fetchone()[0]
            details = dict(connection.execute(
                'SELECT id, length(cast(detail as blob)) FROM manifests').fetchall())
            obs = connection.execute('SELECT manifest_id FROM observations').fetchall()
            counts = {}
            total_expanded = 0
            for (manifest_id,) in obs:
                counts[manifest_id] = counts.get(manifest_id, 0) + 1
                total_expanded += details.get(manifest_id, 0)
            metrics['expanded_manifest_bytes_across_observations'] = total_expanded
            metrics['unique_manifest_details'] = metrics['manifests']
            metrics['duplicate_manifest_references'] = len(obs) - metrics['manifests']
            metrics['manifest_duplication_ratio'] = (
                round(total_expanded / metrics['manifest_unique_detail_bytes'], 3)
                if metrics['manifest_unique_detail_bytes'] else None)
            metrics['manifest_refs_min'] = min(counts.values()) if counts else 0
            metrics['manifest_refs_max'] = max(counts.values()) if counts else 0
        else:
            metrics['manifests'] = None
            rows = connection.execute('SELECT detail FROM observations').fetchall()
            unique = {}
            expanded = 0
            for (detail,) in rows:
                try:
                    canonical = canonical_detail(json.loads(detail)).encode('utf-8')
                except Exception:
                    canonical = detail.encode('utf-8')
                digest = sha256(canonical).hexdigest()
                unique[digest] = len(canonical)
                expanded += len(canonical)
            metrics['manifest_unique_detail_bytes'] = sum(unique.values())
            metrics['expanded_manifest_bytes_across_observations'] = expanded
            metrics['unique_manifest_details'] = len(unique)
            metrics['duplicate_manifest_references'] = len(rows) - len(unique)
            metrics['manifest_duplication_ratio'] = (
                round(expanded / sum(unique.values()), 3) if unique else None)
        metrics['attribution'] = page_attribution(db)
    finally:
        connection.close()
    return metrics


def optional_vacuum_copy(db: Path, temp: Path) -> dict:
    temp.mkdir(parents=True, exist_ok=True)
    copy = temp / 'vacuum-copy.sqlite3'
    shutil.copy2(db, copy)
    before = copy.stat().st_size
    connection = sqlite3.connect(copy)
    try:
        integrity = connection.execute('PRAGMA integrity_check').fetchone()[0]
        connection.execute('VACUUM')
        connection.commit()
    finally:
        connection.close()
    after = copy.stat().st_size
    shutil.rmtree(temp, ignore_errors=True)
    return {'copy_vacuum_before_bytes': before, 'copy_vacuum_after_bytes': after,
            'copy_vacuum_reclaimed_bytes': before - after, 'integrity_before': integrity,
            'note': 'optional physical reclamation on a disposable copy only; the product never runs VACUUM'}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--src', required=True)
    parser.add_argument('--workload', choices=('unchanged', 'sparse', 'high-churn'), required=True)
    parser.add_argument('--tmp', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--attempts', type=int, default=92)
    parser.add_argument('--retain', type=int, default=90)
    parser.add_argument('--seed', type=int, default=20261222)
    args = parser.parse_args()

    sys.path.insert(0, str(Path(args.src).resolve()))
    from hermes_skill_manager import inventory, inventory_scan
    from hermes_skill_manager.profiles import ProfileSelection

    temp = Path(args.tmp).resolve()
    if temp.exists():
        shutil.rmtree(temp)
    temp.mkdir(parents=True)
    root = temp / 'profile'
    start = time.perf_counter()
    package_paths = build_fixture(root)
    build_seconds = time.perf_counter() - start
    files = sum(len(names) for _, _, names in os.walk(root / 'skills'))

    class FixedClock:
        counter = 0

        @classmethod
        def now(cls):
            cls.counter += 1
            return (f'2026-01-{min(cls.counter, 28):02d}T'
                    f'{(cls.counter // 28) % 24:02d}:{cls.counter % 60:02d}:00+00:00')

    inventory_scan.utcnow = FixedClock.now
    selection = ProfileSelection(None, root, 'synthetic')
    rng = random.Random(args.seed)
    db = root / DB_REL
    scan_times = []
    statuses = []
    failures = []
    db_sizes = []

    for attempt in range(1, args.attempts + 1):
        if attempt > 1:
            if args.workload == 'sparse':
                mutate_sparse(package_paths, attempt, rng)
            elif args.workload == 'high-churn':
                mutate_high_churn(package_paths, attempt, rng)
        partial_link = None
        if attempt == 46:
            outside = temp / 'outside'
            outside.mkdir(exist_ok=True)
            (outside / 'SKILL.md').write_text('outside\n')
            partial_link = root / 'skills' / 'partial-escape'
            partial_link.symlink_to(outside, target_is_directory=True)
        if attempt == 47:
            holder = sqlite3.connect(db)
            holder.execute('BEGIN IMMEDIATE')
            try:
                t0 = time.perf_counter()
                result = inventory.run_inventory(selection, True, retention=args.retain)
                failures.append({'attempt': attempt, 'status': result['status'],
                                 'error': result.get('error'),
                                 'elapsed_s': time.perf_counter() - t0})
                db_sizes.append(db.stat().st_size)
            finally:
                holder.rollback()
                holder.close()
            continue
        try:
            t0 = time.perf_counter()
            result = inventory.run_inventory(selection, True, retention=args.retain)
            elapsed = time.perf_counter() - t0
            scan_times.append(elapsed)
            statuses.append({'attempt': attempt, 'status': result['status'],
                             'expired': result.get('retention', {}).get('expired_observations')})
            db_sizes.append(db.stat().st_size)
        finally:
            if partial_link is not None:
                partial_link.unlink(missing_ok=True)

    report_times = []
    for _ in range(3):
        t0 = time.perf_counter()
        report = inventory.run_inventory(selection, False)
        report_times.append(time.perf_counter() - t0)
    maintenance_times = []
    for _ in range(3):
        t0 = time.perf_counter()
        inventory.run_inventory(selection, False, assessment=True)
        maintenance_times.append(time.perf_counter() - t0)
    location = report['skills'][0]['id'] if report.get('skills') else None
    location_times = []
    if location:
        for _ in range(2):
            t0 = time.perf_counter()
            inventory.run_inventory(selection, False, assessment=True, location=location)
            location_times.append(time.perf_counter() - t0)

    final = db_metrics(db)
    vacuum = optional_vacuum_copy(db, temp / 'vacuum-copy-tmp')
    first_size = next((size for size in db_sizes if size), None)
    last_size = db_sizes[-1] if db_sizes else None
    deltas = [b - a for a, b in zip(db_sizes, db_sizes[1:]) if a and b]
    summary = {
        'workload': args.workload,
        'workload_seed': args.seed,
        'attempts_configured': args.attempts,
        'retain_scans': args.retain,
        'fixture': {'packages': len(package_paths), 'files': files,
                    'build_s': build_seconds, 'root': str(root)},
        'scan_attempts_published': len(scan_times),
        'scan_statuses': {'complete': sum(s['status'] == 'complete' for s in statuses),
                          'partial': sum(s['status'] == 'partial' for s in statuses),
                          'other': sum(s['status'] not in ('complete', 'partial') for s in statuses)},
        'failed_scans': failures,
        'pruned_events': [s for s in statuses if s['expired']],
        'scan_latency_s': {'count': len(scan_times), 'min': min(scan_times),
                           'median': sorted(scan_times)[len(scan_times) // 2],
                           'max': max(scan_times), 'mean': sum(scan_times) / len(scan_times)},
        'report_latency_s': {'n': len(report_times),
                             'median': sorted(report_times)[len(report_times) // 2],
                             'max': max(report_times)},
        'maintenance_latency_s': {'n': len(maintenance_times),
                                  'median': sorted(maintenance_times)[len(maintenance_times) // 2],
                                  'max': max(maintenance_times)},
        'location_history_latency_s': {'n': len(location_times),
                                       'median': sorted(location_times)[len(location_times) // 2] if location_times else None},
        'report_status': report.get('status'),
        'report_scans': final.get('scans'),
        'db_bytes_after_first_published_scan': first_size,
        'db_bytes_after_last_published_scan': last_size,
        'db_bytes_series': db_sizes,
        'mean_bytes_per_additional_published_scan': (
            round((last_size - first_size) / (len(db_sizes) - 1), 1)
            if first_size is not None and last_size is not None and len(db_sizes) > 1 else None),
        'db_byte_delta_per_scan_range': {
            'min': min(deltas) if deltas else None,
            'median': sorted(deltas)[len(deltas) // 2] if deltas else None,
            'max': max(deltas) if deltas else None},
        'db': final,
        'optional_vacuum_on_copy': vacuum,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    print(json.dumps({
        'workload': summary['workload'],
        'published': summary['scan_attempts_published'],
        'statuses': summary['scan_statuses'],
        'failed_scans': summary['failed_scans'],
        'db_file_bytes': final['db_file_bytes'],
        'user_version': final['user_version'],
        'manifests': final.get('manifests'),
        'unique_details': final['unique_manifest_details'],
        'mean_extra_scan_bytes': summary['mean_bytes_per_additional_published_scan'],
    }, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
