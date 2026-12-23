"""SQLite storage schemas and compact immutable inventory manifests.

Schema 1 stores a complete observation JSON document for every package in
every retained scan. Schema 2 keeps the same document once per distinct
observation state in a row-oriented ``manifests`` table, keyed by a
content-derived digest, and stores only small integer references in
``observations``. Scan timestamps stay in ``scans`` (or in the manifest only
when a legacy row carried a different timestamp), so unchanged packages
share one manifest across any number of retained attempts.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

DB = 'inventory.sqlite3'
SCHEMA_V1 = 1
SCHEMA_V2 = 2
SUPPORTED_SCHEMAS = (SCHEMA_V1, SCHEMA_V2)
SCAN_TIME_SENTINEL = '<scan>'
METRICS = ('body_chars', 'main_bytes', 'supporting_count', 'supporting_bytes', 'package_bytes')


class InventoryError(ValueError):
    pass


def schema_version(conn):
    return conn.execute('PRAGMA user_version').fetchone()[0]


def _check_binding(conn, binding):
    if conn.execute('SELECT binding FROM profile').fetchall() != [(binding,)]:
        raise InventoryError('inventory database belongs to a different profile binding')


def _create_v2_tables(conn):
    conn.execute(
        'CREATE TABLE packages (key INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, '
        'path TEXT NOT NULL UNIQUE)')
    conn.execute(
        'CREATE TABLE manifests (id INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE, '
        'detail TEXT NOT NULL)')
    conn.execute(
        'CREATE TABLE observations (scan_id INTEGER NOT NULL REFERENCES scans(id), '
        'package_key INTEGER NOT NULL REFERENCES packages(key) ON DELETE RESTRICT, '
        'manifest_id INTEGER NOT NULL REFERENCES manifests(id) ON DELETE RESTRICT, '
        'PRIMARY KEY (scan_id, package_key)) WITHOUT ROWID')
    conn.execute('CREATE INDEX observations_manifest ON observations(manifest_id)')
    conn.execute('CREATE INDEX observations_package ON observations(package_key)')


def _create_v2(conn, binding):
    conn.execute('CREATE TABLE profile (binding TEXT PRIMARY KEY NOT NULL)')
    conn.execute('INSERT INTO profile VALUES (?)', (binding,))
    conn.execute(
        'CREATE TABLE scans (id INTEGER PRIMARY KEY, observed_at TEXT NOT NULL, '
        'status TEXT NOT NULL, coverage TEXT NOT NULL, summary TEXT NOT NULL)')
    _create_v2_tables(conn)
    conn.execute('PRAGMA user_version=2')


def initialize(conn, binding, initialize_new):
    """Create a new schema-2 database or accept a compatible existing schema."""
    version = schema_version(conn)
    if version == 0 and not conn.execute('SELECT name FROM sqlite_schema').fetchone():
        if not initialize_new:
            raise InventoryError('unsupported inventory schema; preserve the database for recovery')
        _create_v2(conn, binding)
        return SCHEMA_V2
    if version not in SUPPORTED_SCHEMAS:
        raise InventoryError('unsupported inventory schema; preserve the database for recovery')
    _check_binding(conn, binding)
    return version


def _totals(skills, coverage):
    return {metric: {'observed_sum': sum(row[metric] for row in skills
                                        if row[metric] is not None),
                     'complete': coverage == 'complete' and all(row[metric] is not None for row in skills)}
            for metric in METRICS}


def _finish_load(conn, scan_id):
    row = conn.execute('SELECT summary,status,coverage,observed_at FROM scans WHERE id=?',
                       (scan_id,)).fetchone()
    if row is None:
        raise InventoryError('inconsistent inventory snapshot; preserve the database for recovery')
    return row


def _validate(result, row, skills):
    result['skills'] = skills
    observed = sum(skill['readability'] == 'observed' for skill in skills)
    if (result['discovered'] != len(skills) or result['observed'] != observed
            or result['unobservable'] != len(skills) - observed
            or result['totals'] != _totals(skills, result['coverage'])
            or (result['status'], result['coverage'], result['observed_at']) != row[1:]
            or (result['status'] == 'complete' and
                (result['coverage'] != 'complete' or result['errors'] or
                 any(skill[m] is None for skill in result['skills'] for m in METRICS)))):
        raise InventoryError('inconsistent inventory snapshot; preserve the database for recovery')
    return result


def load_v1(conn, scan_id):
    row = _finish_load(conn, scan_id)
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
    return _validate(result, row, skills)


def canonical_manifest(detail, scan_observed_at):
    """Return (digest, canonical_text) for one observation document.

    The per-scan observation timestamp is replaced with a sentinel so an
    unchanged package produces identical bytes across scans. An unusual
    legacy timestamp that differs from its scan timestamp is preserved
    verbatim and therefore stays bound to that exact observation.
    """
    if not isinstance(detail, dict):
        raise InventoryError('inconsistent inventory snapshot; preserve the database for recovery')
    content = {}
    for key, value in detail.items():
        if key == 'observed_at' and value == scan_observed_at:
            value = SCAN_TIME_SENTINEL
        content[key] = value
    text = json.dumps(content, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(text.encode('utf-8')).hexdigest(), text


def decode_manifest(detail, digest, scan_observed_at):
    if hashlib.sha256(detail.encode('utf-8')).hexdigest() != digest:
        raise InventoryError('inconsistent manifest content; preserve the database for recovery')
    try:
        skill = json.loads(detail)
    except (ValueError, TypeError):
        raise InventoryError('inconsistent manifest content; preserve the database for recovery')
    if not isinstance(skill, dict):
        raise InventoryError('inconsistent manifest content; preserve the database for recovery')
    if skill.get('observed_at') == SCAN_TIME_SENTINEL:
        skill['observed_at'] = scan_observed_at
    return skill


def load_v2(conn, scan_id):
    row = _finish_load(conn, scan_id)
    result = json.loads(row[0])
    result['scan_id'] = scan_id
    skills = []
    for package_key, package_id, path, manifest_id, digest, detail in conn.execute(
            'SELECT o.package_key, p.id, p.path, o.manifest_id, m.digest, m.detail '
            'FROM observations o '
            'LEFT JOIN packages p ON p.key=o.package_key '
            'LEFT JOIN manifests m ON m.id=o.manifest_id '
            'WHERE o.scan_id=? ORDER BY p.path, p.id, o.package_key', (scan_id,)):
        if (package_key is None or package_id is None or path is None
                or manifest_id is None or digest is None or detail is None):
            raise InventoryError('inconsistent package identity; preserve the database for recovery')
        skill = decode_manifest(detail, digest, row[3])
        if skill['id'] != package_id or skill['path'] != json.loads(path):
            raise InventoryError('inconsistent package identity; preserve the database for recovery')
        skills.append(skill)
    return _validate(result, row, skills)


def load(conn, scan_id):
    return load_v1(conn, scan_id) if schema_version(conn) == SCHEMA_V1 else load_v2(conn, scan_id)


def publish_v1(conn, scan_id, skills):
    for row in skills:
        conn.execute('INSERT INTO packages VALUES(?,?) ON CONFLICT(id) DO NOTHING',
                     (row['id'], json.dumps(row['path'])))
        conn.execute('INSERT INTO observations VALUES(?,?,?)',
                     (scan_id, row['id'], json.dumps(row)))
    return {'packages': len(skills)}


def publish_v2(conn, scan_id, observed_at, skills):
    package_keys = dict(conn.execute('SELECT id,key FROM packages'))
    manifest_cache = {}
    for row in skills:
        package_id = row['id']
        key = package_keys.get(package_id)
        if key is None:
            cursor = conn.execute(
                'INSERT INTO packages(id,path) VALUES(?,?) ON CONFLICT(id) DO NOTHING',
                (package_id, json.dumps(row['path'])))
            if cursor.rowcount:
                key = cursor.lastrowid
            else:
                found = conn.execute('SELECT key FROM packages WHERE id=?', (package_id,)).fetchone()
                if found is None:
                    raise InventoryError('inconsistent package identity; preserve the database for recovery')
                key = found[0]
            package_keys[package_id] = key
        digest, detail = canonical_manifest(row, observed_at)
        manifest_id = manifest_cache.get(digest)
        if manifest_id is None:
            found = conn.execute('SELECT id FROM manifests WHERE digest=?', (digest,)).fetchone()
            if found is None:
                manifest_id = conn.execute(
                    'INSERT INTO manifests(digest,detail) VALUES(?,?)', (digest, detail)).lastrowid
            else:
                manifest_id = found[0]
            manifest_cache[digest] = manifest_id
        conn.execute(
            'INSERT INTO observations(scan_id,package_key,manifest_id) VALUES(?,?,?)',
            (scan_id, key, manifest_id))
    return {'packages': len(package_keys), 'manifests': len(manifest_cache)}


def _expired_sql():
    # Keep two complete observations even through a long run of partial scans.
    return """SELECT id FROM scans WHERE id NOT IN (SELECT id FROM scans ORDER BY id DESC LIMIT ?)
        AND id NOT IN (SELECT id FROM scans WHERE status='complete' ORDER BY id DESC LIMIT 2)"""


def retain_v1(conn, limit):
    expired = _expired_sql()
    conn.execute(f'DELETE FROM observations WHERE scan_id IN ({expired})', (limit,))
    count = conn.execute(f'DELETE FROM scans WHERE id IN ({expired})', (limit,)).rowcount
    conn.execute('DELETE FROM packages WHERE id NOT IN (SELECT package_id FROM observations)')
    return count


def retain_v2(conn, limit):
    expired = _expired_sql()
    conn.execute(f'DELETE FROM observations WHERE scan_id IN ({expired})', (limit,))
    count = conn.execute(f'DELETE FROM scans WHERE id IN ({expired})', (limit,)).rowcount
    conn.execute('DELETE FROM packages WHERE NOT EXISTS '
                 '(SELECT 1 FROM observations o WHERE o.package_key=packages.key)')
    conn.execute('DELETE FROM manifests WHERE NOT EXISTS '
                 '(SELECT 1 FROM observations o WHERE o.manifest_id=manifests.id)')
    return count


def retain(conn, limit, version):
    return retain_v1(conn, limit) if version == SCHEMA_V1 else retain_v2(conn, limit)


def migrate_v1_to_v2(conn):
    """Transform a schema-1 database in the caller's transaction.

    Table copies and drops are transactional in SQLite; the caller commits
    only after semantic and integrity verification succeeds. Existing file
    ownership, mode and inode are preserved because the database is updated
    in place rather than replaced.
    """
    if schema_version(conn) != SCHEMA_V1:
        raise InventoryError('migration requires a schema-1 inventory database')
    conn.execute('ALTER TABLE observations RENAME TO observations_v1')
    conn.execute('ALTER TABLE packages RENAME TO packages_v1')
    _create_v2_tables(conn)

    old_packages = conn.execute('SELECT id, path FROM packages_v1 ORDER BY rowid').fetchall()
    key_by_id = {}
    for key, (package_id, path) in enumerate(old_packages, 1):
        conn.execute('INSERT INTO packages(key,id,path) VALUES(?,?,?)', (key, package_id, path))
        key_by_id[package_id] = key

    scan_times = dict(conn.execute('SELECT id, observed_at FROM scans'))
    manifest_ids = {}
    next_manifest = 1
    cursor = conn.execute(
        'SELECT scan_id, package_id, detail FROM observations_v1 ORDER BY scan_id, package_id')
    observations = 0
    while True:
        batch = cursor.fetchmany(2000)
        if not batch:
            break
        for scan_id, package_id, detail_text in batch:
            if scan_id not in scan_times or package_id not in key_by_id:
                raise InventoryError('inconsistent package identity; preserve the database for recovery')
            try:
                detail = json.loads(detail_text)
            except (ValueError, TypeError):
                raise InventoryError('inconsistent inventory snapshot; preserve the database for recovery')
            digest, canonical = canonical_manifest(detail, scan_times[scan_id])
            manifest_id = manifest_ids.get(digest)
            if manifest_id is None:
                manifest_id = next_manifest
                next_manifest += 1
                conn.execute('INSERT INTO manifests(id,digest,detail) VALUES(?,?,?)',
                             (manifest_id, digest, canonical))
                manifest_ids[digest] = manifest_id
            conn.execute('INSERT INTO observations(scan_id,package_key,manifest_id) VALUES(?,?,?)',
                         (scan_id, key_by_id[package_id], manifest_id))
            observations += 1

    conn.execute('DROP TABLE observations_v1')
    conn.execute('DROP TABLE packages_v1')
    violations = conn.execute('PRAGMA foreign_key_check').fetchall()
    if violations:
        raise InventoryError('migration foreign-key verification failed; preserve the database for recovery')
    conn.execute('PRAGMA user_version=2')
    return {'packages': len(old_packages), 'manifests': len(manifest_ids), 'observations': observations}
