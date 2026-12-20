"""Profile-bound inventory history and CLI presentation."""
from contextlib import closing, contextmanager
import json
import os
import sqlite3
import stat

from .config import MANAGER_DIR_NAME, MANAGER_STATE_NAME
from .inventory_scan import DIR, observe, open_dir
from . import maintenance
from .profiles import profile_eligibility

DB = 'inventory.sqlite3'
VERSION = 1
METRICS = ('body_chars', 'main_bytes', 'supporting_count', 'supporting_bytes', 'package_bytes')


class InventoryError(ValueError):
    pass


def _private(st, directory=False):
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    return (kind(st.st_mode) and st.st_uid == os.geteuid()
            and not st.st_mode & (0o077 if directory else 0o177)
            and (directory or st.st_nlink == 1))


@contextmanager
def _state(root, create):
    profile_fd = open_dir(root)
    fd = os.dup(profile_fd)
    try:
        binding = os.fstat(profile_fd)
        for name in (MANAGER_DIR_NAME, MANAGER_STATE_NAME):
            if create:
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(name, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
            if not _private(os.fstat(fd), directory=True):
                raise InventoryError('manager and state directories must be private and owned by this user')
        yield fd, profile_fd, json.dumps([str(root), binding.st_dev, binding.st_ino], ensure_ascii=True)
    finally:
        os.close(fd)
        os.close(profile_fd)


def _check_files(fd):
    present = set()
    for name in (DB, DB + '-journal', DB + '-wal', DB + '-shm'):
        try:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if not _private(info):
            raise InventoryError('unsafe inventory database or sidecar; preserve it for inspection')
        present.add(name)
    if present - {DB, DB + '-journal'} or (DB not in present and present):
        raise InventoryError('unexpected inventory sidecars; preserve the database and sidecars together')
    if DB in present:
        st = os.stat(DB, dir_fd=fd, follow_symlinks=False)
        if not _private(st):
            raise InventoryError('unsafe inventory database')
        return st.st_dev, st.st_ino
    return None


def _schema(conn, binding, initialize):
    conn.execute('PRAGMA trusted_schema=OFF')
    conn.execute('PRAGMA foreign_keys=ON')
    version, = conn.execute('PRAGMA user_version').fetchone()
    if initialize and version == 0 and not conn.execute('SELECT name FROM sqlite_schema').fetchone():
        conn.execute('CREATE TABLE profile (binding TEXT PRIMARY KEY NOT NULL)')
        conn.execute('INSERT INTO profile VALUES (?)', (binding,))
        conn.execute('CREATE TABLE scans (id INTEGER PRIMARY KEY, observed_at TEXT NOT NULL, '
                     'status TEXT NOT NULL, coverage TEXT NOT NULL, summary TEXT NOT NULL)')
        conn.execute('CREATE TABLE packages (id TEXT PRIMARY KEY NOT NULL, path TEXT NOT NULL UNIQUE)')
        conn.execute('CREATE TABLE observations (scan_id INTEGER REFERENCES scans(id), '
                     'package_id TEXT REFERENCES packages(id), detail TEXT NOT NULL, '
                     'PRIMARY KEY (scan_id, package_id)) WITHOUT ROWID')
        conn.execute('PRAGMA user_version=1')
    elif version != VERSION:
        raise InventoryError('unsupported inventory schema; preserve the database for recovery')
    if conn.execute('SELECT binding FROM profile').fetchall() != [(binding,)]:
        raise InventoryError('inventory database belongs to a different profile binding')


def _totals(skills, coverage):
    return {metric: {'observed_sum': sum(row[metric] for row in skills
                                        if row[metric] is not None),
                     'complete': coverage == 'complete' and all(row[metric] is not None for row in skills)}
            for metric in METRICS}


def _load(conn, scan_id):
    row = conn.execute('SELECT summary,status,coverage,observed_at FROM scans WHERE id=?',
                       (scan_id,)).fetchone()
    result = json.loads(row[0])
    result['scan_id'] = scan_id
    skills = []
    for package_id, path, detail in conn.execute(
            'SELECT o.package_id, p.path, o.detail FROM observations o '
            'LEFT JOIN packages p ON p.id=o.package_id '
            'WHERE o.scan_id=? ORDER BY p.path, o.package_id', (scan_id,)):
        skill = json.loads(detail)
        if path is None or skill['id'] != package_id or skill['path'] != json.loads(path):
            raise InventoryError('inconsistent package identity; preserve the database for recovery')
        skills.append(skill)
    result['skills'] = skills
    observed = sum(skill['readability'] == 'observed' for skill in result['skills'])
    if (result['discovered'] != len(result['skills']) or result['observed'] != observed
            or result['unobservable'] != len(result['skills']) - observed
            or result['totals'] != _totals(skills, result['coverage'])
            or (result['status'], result['coverage'], result['observed_at']) != row[1:]
            or (result['status'] == 'complete' and
                (result['coverage'] != 'complete' or result['errors'] or
                 any(skill[m] is None for skill in result['skills'] for m in METRICS)))):
        raise InventoryError('inconsistent inventory snapshot; preserve the database for recovery')
    return result


def _report(conn):
    latest, = conn.execute('SELECT max(id) FROM scans').fetchone()
    if latest is None:
        return {'status': 'unavailable'}
    result = _load(conn, latest)
    established, = conn.execute("SELECT max(id) FROM scans WHERE status='complete'").fetchone()
    result['last_complete_scan_id'] = established
    result['last_complete'] = (_load(conn, established)
                               if established is not None and latest != established else None)
    return result


def _publish(conn, root, profile_fd):
    report = observe(root, profile_fd)
    skills = report.pop('skills')
    report['totals'] = _totals(skills, report['coverage'])
    scan_id = conn.execute('INSERT INTO scans(observed_at,status,coverage,summary) VALUES(?,?,?,?)',
                           (report['observed_at'], report['status'], report['coverage'],
                            json.dumps(report))).lastrowid
    for row in skills:
        conn.execute('INSERT INTO packages VALUES(?,?) ON CONFLICT(id) DO NOTHING',
                     (row['id'], json.dumps(row['path'])))
        conn.execute('INSERT INTO observations VALUES(?,?,?)',
                     (scan_id, row['id'], json.dumps(row)))
    return scan_id, report


def _retain(conn, limit):
    # Keep two complete observations even through a long run of partial scans.
    expired = """SELECT id FROM scans WHERE id NOT IN (SELECT id FROM scans ORDER BY id DESC LIMIT ?)
        AND id NOT IN (SELECT id FROM scans WHERE status='complete' ORDER BY id DESC LIMIT 2)"""
    conn.execute(f'DELETE FROM observations WHERE scan_id IN ({expired})', (limit,))
    count = conn.execute(f'DELETE FROM scans WHERE id IN ({expired})', (limit,)).rowcount
    conn.execute('DELETE FROM packages WHERE id NOT IN (SELECT package_id FROM observations)')
    return count


def _maintenance(conn, latest, location, thresholds, absolute, proportional):
    prior_id, = conn.execute("SELECT max(id) FROM scans WHERE status='complete' AND id<?",
                             (latest['scan_id'],)).fetchone()
    previous = _load(conn, prior_id) if prior_id is not None else None
    history = []
    verified = {scan['scan_id']: scan for scan in (latest, previous) if scan is not None}
    for scan_id, observed_at, status, coverage in conn.execute(
            'SELECT id,observed_at,status,coverage FROM scans ORDER BY id DESC'):
        entry = dict(scan_id=scan_id, observed_at=observed_at, status=status, coverage=coverage)
        if location is not None:
            # A missing join row could be corruption rather than observed absence.
            # Validate one snapshot at a time so old package lists do not accumulate.
            snapshot = verified.get(scan_id) or _load(conn, scan_id)
            row = next((skill for skill in snapshot['skills'] if skill['id'] == location), None)
            if row is not None:
                entry['location'] = row
            else:
                entry['membership'] = ('not_observed' if status == 'complete' and
                                       maintenance.compatible(latest, snapshot) else 'unknown')
        history.append(entry)
    report = maintenance.build(latest, previous, history, thresholds, absolute, proportional)
    if location is not None:
        for key in ('locations', 'candidates', 'no_longer_observed'):
            report[key] = [row for row in report[key] if row['id'] == location]
        report['location_filter'] = location
    return report


def run_inventory(selection, scan, *, retention=maintenance.RETENTION, assessment=False,
                  location=None, thresholds=maintenance.THRESHOLDS,
                  absolute=maintenance.ABS_RATE, proportional=maintenance.PCT_RATE):
    root = selection.root
    result = {'schema_version': VERSION, 'profile': {'root': str(root) if root else None,
                                                       'name': selection.name}}
    try:
        maintenance.validate_policy(retention, thresholds, absolute, proportional)
        if selection.error or root is None:
            raise InventoryError(selection.error or 'profile unavailable')
        eligibility = profile_eligibility(root)
        if eligibility.reason:
            raise InventoryError('profile unavailable: ' + eligibility.reason)
        with _state(root, scan) as (fd, profile_fd, binding):
            exists = _check_files(fd)
            if scan and not exists:
                try:
                    os.close(os.open(DB, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                                     0o600, dir_fd=fd))
                except FileExistsError:
                    pass
                exists = _check_files(fd)
            if not exists:
                return {**result, 'status': 'unavailable'}
            # Linux descriptor path anchors the private state directory. SQLite
            # rollback journals inherit the database's restrictive mode.
            mode = 'rw' if scan else 'ro'
            with closing(sqlite3.connect(f'file:/proc/self/fd/{fd}/{DB}?mode={mode}',
                                         uri=True, timeout=0.5)) as conn, conn:
                if _check_files(fd) != exists:
                    raise InventoryError('inventory database changed during open')
                if conn.execute('PRAGMA journal_mode').fetchone() != ('delete',):
                    raise InventoryError('unsupported inventory journal mode')
                conn.execute('PRAGMA foreign_keys=ON')
                conn.execute('BEGIN IMMEDIATE' if scan else 'BEGIN')
                _schema(conn, binding, scan)
                if scan:
                    _report(conn)  # Do not prune past a malformed established baseline.
                    scan_id, summary = _publish(conn, root, profile_fd)
                    expired = _retain(conn, retention)
                    summary['retention'] = {'recent_limit': retention, 'expired_observations': expired}
                    conn.execute('UPDATE scans SET summary=? WHERE id=?', (json.dumps(summary), scan_id))
                    with _state(root, False) as (current_state, _, current_binding):
                        if (current_binding != binding or not os.path.samestat(os.fstat(fd), os.fstat(current_state))
                                or _check_files(current_state) != exists):
                            raise InventoryError('profile or inventory storage moved during scan')
                report = _report(conn)
                if assessment and 'skills' in report:
                    report = _maintenance(conn, report, location, thresholds, absolute, proportional)
                result.update(report)
    except FileNotFoundError:
        result['status'] = 'error' if scan else 'unavailable'
        if scan:
            result['error'] = 'inventory state path disappeared'
    except InventoryError as exc:
        result.update(status='error', error=str(exc))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, IndexError, RecursionError) as exc:
        result = {key: result[key] for key in ('schema_version', 'profile')}
        reason = getattr(exc, 'sqlite_errorname', 'unavailable or malformed')
        result.update(status='error', error=f'inventory storage {reason}; preserve database and sidecars')
    return result


def render_inventory(result):
    lines = [f"Profile {ascii(result['profile']['name'])}: {ascii(result['profile']['root'])}",
             f"Inventory: {result['status']}"]
    if 'error' in result:
        lines.append(result['error'])
    if 'skills' in result:
        if 'retention' in result and result['retention']['expired_observations']:
            lines.append(f"Expired stored observations: {result['retention']['expired_observations']}")
        lines.append(f"Scan {result['scan_id']} at {result['observed_at']}; "
                     f"coverage: {result['coverage']} ({result['scope']}; not native coverage)")
        lines.append(f"Discovered {result['discovered']}; measured {result['observed']}; "
                     f"unobservable {result['unobservable']}")
        for metric, total in result['totals'].items():
            label = 'complete' if total['complete'] else 'partial observed sum'
            lines.append(f"  {metric}: {total['observed_sum']} ({label})")
        for row in result['skills']:
            measures = ', '.join(f'{m}={row[m] if row[m] is not None else "unknown"}' for m in METRICS)
            lines.append(f"  {ascii(row['relative_path'])}: {measures}; {row['readability']}, "
                         f"{row['parse_status']}, {row['ownership']}; "
                         f"locked={row['locked']}, pinned={row['pinned']}")
        for issue in result['errors']:
            lines.append(f"  {ascii(issue['path'])}: {issue['reason']}")
        if result['last_complete']:
            baseline = result['last_complete']
            lines.append(f"Last complete inventory (historical): scan {baseline['scan_id']} "
                         f"at {baseline['observed_at']}; {baseline['discovered']} packages")
    return '\n'.join(lines)
