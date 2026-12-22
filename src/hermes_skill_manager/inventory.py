"""Profile-bound inventory history and CLI presentation."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
import sqlite3
import stat

from .config import MANAGER_DIR_NAME, MANAGER_STATE_NAME
from .inventory_scan import DIR, observe, open_dir
from . import maintenance
from . import inventory_storage as storage
from .inventory_storage import DB, InventoryError, METRICS
from .profiles import profile_eligibility

VERSION = 1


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
    return storage.initialize(conn, binding, initialize)


def _harden_connection(conn):
    """Apply the same schema and foreign-key hardening to every connection."""
    conn.execute('PRAGMA trusted_schema=OFF')
    conn.execute('PRAGMA foreign_keys=ON')


def _totals(skills, coverage):
    return {metric: {'observed_sum': sum(row[metric] for row in skills
                                        if row[metric] is not None),
                     'complete': coverage == 'complete' and all(row[metric] is not None for row in skills)}
            for metric in METRICS}


def _load(conn, scan_id):
    return storage.load(conn, scan_id)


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


def _publish(conn, root, profile_fd, version):
    report = observe(root, profile_fd)
    skills = report.pop('skills')
    report['totals'] = _totals(skills, report['coverage'])
    scan_id = conn.execute('INSERT INTO scans(observed_at,status,coverage,summary) VALUES(?,?,?,?)',
                           (report['observed_at'], report['status'], report['coverage'],
                            json.dumps(report))).lastrowid
    if version == storage.SCHEMA_V1:
        storage.publish_v1(conn, scan_id, skills)
    else:
        storage.publish_v2(conn, scan_id, report['observed_at'], skills)
    return scan_id, report


def _retain(conn, limit, version=None):
    if version is None:
        version = storage.schema_version(conn)
    return storage.retain(conn, limit, version)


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
                _harden_connection(conn)
                if conn.execute('PRAGMA journal_mode').fetchone() != ('delete',):
                    raise InventoryError('unsupported inventory journal mode')
                conn.execute('BEGIN IMMEDIATE' if scan else 'BEGIN')
                version = _schema(conn, binding, scan)
                if scan:
                    _report(conn)  # Do not prune past a malformed established baseline.
                    scan_id, summary = _publish(conn, root, profile_fd, version)
                    expired = _retain(conn, retention, version)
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


def _semantic_state(conn):
    scans = [storage.load(conn, scan_id) for (scan_id,) in
             conn.execute('SELECT id FROM scans ORDER BY id')]
    report = _report(conn)
    report = json.loads(json.dumps(report))
    maintenance_report = None
    if 'skills' in report:
        maintenance_report = _maintenance(conn, report, None, maintenance.THRESHOLDS,
                                          maintenance.ABS_RATE, maintenance.PCT_RATE)
        maintenance_report = json.loads(json.dumps(maintenance_report))
        for key in ('latest_attempt', 'last_complete', 'comparison_base'):
            if maintenance_report.get(key):
                maintenance_report[key].pop('age_seconds', None)
    return {'scans': scans, 'report': report, 'maintenance': maintenance_report}


def _semantic_digest(conn):
    state = _semantic_state(conn)
    encoded = json.dumps(state, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest(), state


def _storage_counts(conn):
    counts = {
        'scans': conn.execute('SELECT count(*) FROM scans').fetchone()[0],
        'packages': conn.execute('SELECT count(*) FROM packages').fetchone()[0],
        'observations': conn.execute('SELECT count(*) FROM observations').fetchone()[0],
        'manifests': None,
    }
    if storage.schema_version(conn) == storage.SCHEMA_V2:
        counts['manifests'] = conn.execute('SELECT count(*) FROM manifests').fetchone()[0]
    return counts


def _open_backup_directory(profile_fd):
    manager_fd = os.open(MANAGER_DIR_NAME, DIR, dir_fd=profile_fd)
    try:
        if not _private(os.fstat(manager_fd), directory=True):
            raise InventoryError('manager directory must be private and owned by this user')
        try:
            os.mkdir('backups', 0o700, dir_fd=manager_fd)
            os.fsync(manager_fd)
        except FileExistsError:
            pass
        backup_fd = os.open('backups', DIR, dir_fd=manager_fd)
        if not _private(os.fstat(backup_fd), directory=True):
            os.close(backup_fd)
            raise InventoryError('backup directory must be private and owned by this user')
        return backup_fd
    finally:
        os.close(manager_fd)


def _copy_backup_database(source, dest):
    # The writer connection holds BEGIN IMMEDIATE (RESERVED), so no other
    # writer can commit while this read snapshot is copied and verified.
    # SQLite's backup API cannot read from the same connection that holds
    # the write transaction, so source is a second read-only connection.
    source.backup(dest)


def _verify_backup_file(backup_fd, stage_name, binding, expected_digest):
    with closing(sqlite3.connect(
            f'file:/proc/self/fd/{backup_fd}/{stage_name}?mode=ro',
            uri=True, timeout=0.5)) as check:
        _harden_connection(check)
        if check.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise InventoryError('backup integrity check failed; preserve the database for recovery')
        if storage.initialize(check, binding, False) != storage.SCHEMA_V1:
            raise InventoryError('backup schema is incompatible; preserve the database for recovery')
        digest, _ = _semantic_digest(check)
    if digest != expected_digest:
        raise InventoryError('backup semantic verification failed; preserve the database for recovery')
    return digest


def _publish_backup(backup_fd, stage_name, final_name):
    try:
        os.link(stage_name, final_name, src_dir_fd=backup_fd, dst_dir_fd=backup_fd)
    except FileExistsError:
        raise InventoryError('verified backup destination already exists; preserve the database for recovery')
    os.fsync(backup_fd)
    os.unlink(stage_name, dir_fd=backup_fd)
    os.fsync(backup_fd)


def _create_verified_backup(profile_fd, root, state_fd, binding, expected_digest):
    backup_fd = _open_backup_directory(profile_fd)
    try:
        timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        final_name = f'inventory.v1-{timestamp}.sqlite3'
        stage_name = f'inventory.v1-{timestamp}.{os.urandom(4).hex()}.unverified.partial'
        raw = os.open(stage_name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                      0o600, dir_fd=backup_fd)
        os.close(raw)
        target = f'file:/proc/self/fd/{backup_fd}/{stage_name}?mode=rw'
        with closing(sqlite3.connect(f'file:/proc/self/fd/{state_fd}/{DB}?mode=ro',
                                     uri=True, timeout=0.5)) as source, \
                closing(sqlite3.connect(target, uri=True, timeout=0.5)) as dest:
            _harden_connection(source)
            _harden_connection(dest)
            _copy_backup_database(source, dest)
            dest.commit()
        durability_fd = os.open(stage_name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=backup_fd)
        try:
            os.fsync(durability_fd)
        finally:
            os.close(durability_fd)
        info = os.stat(stage_name, dir_fd=backup_fd, follow_symlinks=False)
        if not _private(info):
            raise InventoryError('backup file is not private; preserve the database for recovery')
        digest = _verify_backup_file(backup_fd, stage_name, binding, expected_digest)
        _publish_backup(backup_fd, stage_name, final_name)
        return str(root / MANAGER_DIR_NAME / 'backups' / final_name), digest
    finally:
        os.close(backup_fd)


def run_migration(selection):
    root = selection.root
    result = {'schema_version': VERSION, 'profile': {'root': str(root) if root else None,
                                                       'name': selection.name}}
    try:
        if selection.error or root is None:
            raise InventoryError(selection.error or 'profile unavailable')
        eligibility = profile_eligibility(root)
        if eligibility.reason:
            raise InventoryError('profile unavailable: ' + eligibility.reason)
        with _state(root, False) as (fd, profile_fd, binding):
            exists = _check_files(fd)
            if not exists:
                return {**result, 'status': 'unavailable'}
            with closing(sqlite3.connect(f'file:/proc/self/fd/{fd}/{DB}?mode=rw',
                                         uri=True, timeout=0.5)) as conn:
                if _check_files(fd) != exists:
                    raise InventoryError('inventory database changed during open')
                _harden_connection(conn)
                if conn.execute('PRAGMA journal_mode').fetchone() != ('delete',):
                    raise InventoryError('unsupported inventory journal mode')
                conn.execute('BEGIN IMMEDIATE')
                committed = False
                try:
                    version = storage.schema_version(conn)
                    if version == storage.SCHEMA_V2:
                        storage.initialize(conn, binding, False)
                        report = _report(conn)
                        counts = _storage_counts(conn)
                        conn.rollback()
                        committed = True
                        result.update(status='already-current', storage_schema_before=2,
                                      storage_schema_after=2, changed=False,
                                      backup_path=None, rows_after=counts,
                                      report_status=report.get('status'))
                        return result
                    if version != storage.SCHEMA_V1:
                        raise InventoryError('unsupported inventory schema; preserve the database for recovery')
                    storage.initialize(conn, binding, False)
                    pre_digest, _ = _semantic_digest(conn)
                    before_counts = _storage_counts(conn)
                    before_stat = os.stat(DB, dir_fd=fd, follow_symlinks=False)
                    backup_path, backup_digest = _create_verified_backup(
                        profile_fd, root, fd, binding, pre_digest)
                    if backup_digest != pre_digest:
                        raise InventoryError('verified backup semantic mismatch; preserve the database for recovery')
                    migrated = storage.migrate_v1_to_v2(conn)
                    post_digest, _ = _semantic_digest(conn)
                    if post_digest != pre_digest:
                        raise InventoryError('migration semantic verification failed; preserve the database for recovery')
                    if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                        raise InventoryError('migration integrity check failed; preserve the database for recovery')
                    after_stat = os.stat(DB, dir_fd=fd, follow_symlinks=False)
                    if ((before_stat.st_dev, before_stat.st_ino, before_stat.st_uid,
                         before_stat.st_gid, before_stat.st_mode) !=
                            (after_stat.st_dev, after_stat.st_ino, after_stat.st_uid,
                             after_stat.st_gid, after_stat.st_mode)):
                        raise InventoryError('inventory database identity or permissions changed during migration')
                    if _check_files(fd) != exists:
                        raise InventoryError('inventory database changed during migration')
                    self_check = _storage_counts(conn)
                    if (self_check['scans'] != before_counts['scans']
                            or self_check['observations'] != before_counts['observations']
                            or self_check['packages'] != before_counts['packages']
                            or self_check['manifests'] != migrated['manifests']):
                        raise InventoryError('migration row-count verification failed; preserve the database for recovery')
                    with _state(root, False) as (current_state, _, current_binding):
                        if (current_binding != binding or not os.path.samestat(os.fstat(fd), os.fstat(current_state))
                                or _check_files(current_state) != exists):
                            raise InventoryError('profile or inventory storage moved during migration')
                    conn.commit()
                    committed = True
                    result.update(status='migrated', storage_schema_before=1, storage_schema_after=2,
                                  changed=True, backup_path=backup_path,
                                  backup_semantic_digest=backup_digest,
                                  semantic_digest=post_digest,
                                  rows_before=before_counts, rows_after=self_check)
                finally:
                    if not committed:
                        try:
                            conn.rollback()
                        except sqlite3.Error:
                            pass
    except FileNotFoundError:
        result['status'] = 'unavailable'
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


def render_migration(result):
    lines = [f"Profile {ascii(result['profile']['name'])}: {ascii(result['profile']['root'])}",
             f"Migration: {result['status']}"]
    if 'error' in result:
        lines.append(result['error'])
    if 'storage_schema_before' in result:
        lines.append(f"Storage schema: {result['storage_schema_before']} -> {result['storage_schema_after']}")
    if result.get('backup_path'):
        lines.append(f"Verified backup: {ascii(result['backup_path'])}")
    if result.get('semantic_digest'):
        lines.append(f"Semantic digest: {result['semantic_digest']}")
    if result.get('rows_after'):
        rows = result['rows_after']
        lines.append(f"Rows: scans={rows['scans']}, packages={rows['packages']}, "
                     f"observations={rows['observations']}, manifests={rows['manifests']}")
    return '\n'.join(lines)
