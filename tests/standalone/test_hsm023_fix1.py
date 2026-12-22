"""HSM-023-FIX1: safe backup recovery/publication and connection hardening regressions."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime as real_datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from support import ROOT, clean_env
from schema_fixtures import create_schema1_database

sys.path.insert(0, str(ROOT / "src"))
from hermes_skill_manager import inventory
from hermes_skill_manager import inventory_storage as storage
from hermes_skill_manager.inventory import (
    _semantic_digest,
    run_inventory,
    run_migration,
)
from hermes_skill_manager.profiles import ProfileSelection

T1 = "2026-01-01T00:00:00+00:00"
T2 = "2026-01-02T00:00:00+00:00"
T3 = "2026-01-03T00:00:00+00:00"
T4 = "2026-01-04T00:00:00+00:00"
T5 = "2026-01-05T00:00:00+00:00"
T6 = "2026-01-06T00:00:00+00:00"
T7 = "2026-01-07T00:00:00+00:00"
T8 = "2026-01-08T00:00:00+00:00"
T9 = "2026-01-09T00:00:00+00:00"
T10 = "2026-01-10T00:00:00+00:00"

STATE_SIDECARS = ("inventory.sqlite3-journal", "inventory.sqlite3-wal",
                  "inventory.sqlite3-shm")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class FixedDatetime(real_datetime):
    @classmethod
    def now(cls, tz=None):
        return real_datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=timezone.utc)


class RecordingConnection:
    """Proxy recording effective connection settings just before close."""

    def __init__(self, conn, records, uri):
        self._conn = conn
        self._records = records
        self._uri = uri
        self._recorded = False

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._conn.__exit__(exc_type, exc, tb)

    def execute(self, sql, *args, **kwargs):
        return self._conn.execute(sql, *args, **kwargs)

    def executemany(self, sql, *args, **kwargs):
        return self._conn.executemany(sql, *args, **kwargs)

    def backup(self, target, *args, **kwargs):
        real_target = getattr(target, "_conn", target)
        return self._conn.backup(real_target, *args, **kwargs)

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def close(self):
        if not self._recorded:
            self._recorded = True
            try:
                settings = (
                    self._conn.execute("PRAGMA trusted_schema").fetchone()[0],
                    self._conn.execute("PRAGMA foreign_keys").fetchone()[0],
                    self._conn.execute("PRAGMA journal_mode").fetchone()[0],
                )
            except sqlite3.Error:
                settings = ("closed", "closed", "closed")
            self._records.append((self._uri, settings))
        return self._conn.close()


class FailingBackupConnection:
    """Proxy making the SQLite backup copy fail after the source opens."""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._conn.__exit__(exc_type, exc, tb)

    def backup(self, target, *args, **kwargs):
        raise sqlite3.OperationalError("synthetic backup copy failure")

    def close(self):
        return self._conn.close()


class Fix1Case(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.root = self.base / "profile"
        self.skills = self.root / "skills"
        self.skills.mkdir(parents=True)
        self.db = self.root / "skill-manager/state/inventory.sqlite3"
        self.backups = self.root / "skill-manager/backups"
        self.selection = ProfileSelection(None, self.root, "test")

    def write(self, name, body, extra=None):
        package = self.skills / name
        package.mkdir(parents=True, exist_ok=True)
        (package / "SKILL.md").write_text(
            f"---\nname: {name}\n---\n{body}\n", encoding="utf-8")
        for rel, content in (extra or {}).items():
            path = package / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return package

    def make_partial(self):
        outside = self.base / "outside"
        outside.mkdir(exist_ok=True)
        (outside / "SKILL.md").write_text("outside\n", encoding="utf-8")
        link = self.skills / "partial-escape"
        link.symlink_to(outside, target_is_directory=True)
        return link

    def make_schema1(self):
        return create_schema1_database(self.root)

    def scan(self, timestamp, retention=90, scan=True, assessment=False, location=None):
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=timestamp):
            return run_inventory(self.selection, scan, retention=retention,
                                 assessment=assessment, location=location)

    def report(self, timestamp=T1, assessment=False, location=None):
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=timestamp):
            return run_inventory(self.selection, False, assessment=assessment,
                                 location=location)

    def migrate(self):
        return run_migration(self.selection)

    def query(self, sql, params=(), db=None):
        with closing(sqlite3.connect(db or self.db)) as conn:
            return conn.execute(sql, params).fetchall()

    def db_bytes(self, path=None):
        return _sha256((path or self.db).read_bytes())

    def digest(self, path=None):
        with closing(sqlite3.connect(f"file:{path or self.db}?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            return _semantic_digest(conn)[0]

    def normalized(self, value):
        value = json.loads(json.dumps(value))
        for key in ("latest_attempt", "last_complete", "comparison_base"):
            if isinstance(value, dict) and value.get(key):
                value[key].pop("age_seconds", None)
        return value

    def backup_names(self):
        if not self.backups.exists():
            return [], []
        names = sorted(path.name for path in self.backups.iterdir())
        verified = [name for name in names
                    if name.startswith("inventory.v1-") and name.endswith(".sqlite3")
                    and "unverified" not in name and "partial" not in name]
        staging = [name for name in names
                   if "unverified" in name or "partial" in name]
        return verified, staging

    def populate_schema1(self):
        self.write("a", "alpha " * 200, {"references/note.txt": "note"})
        self.write("b", "same " * 200)
        (self.root / "config.yaml").write_text("skills: {}\n", encoding="utf-8")
        (self.skills / ".usage.json").write_text(
            json.dumps({"a": {"created_by": "agent", "locked": False,
                              "pinned": False}}) + "\n", encoding="utf-8")
        self.make_schema1()
        for timestamp in (T1, T2):
            self.assertEqual(self.scan(timestamp)["status"], "complete")
        self.write("a", "alpha changed " * 200)
        self.assertEqual(self.scan(T3)["status"], "complete")
        link = self.make_partial()
        self.assertEqual(self.scan(T4)["status"], "partial")
        link.unlink()
        self.write("c", "same " * 200, {"scripts/run.txt": "run"})
        self.assertEqual(self.scan(T5)["status"], "complete")
        link = self.make_partial()
        self.assertEqual(self.scan(T6)["status"], "partial")
        link.unlink()
        return self.report(), self.scan(T7, scan=False, assessment=True)

    def simple_schema1(self):
        self.write("a", "body " * 100)
        self.write("b", "body two " * 100)
        self.make_schema1()
        for timestamp in (T1, T2):
            self.assertEqual(self.scan(timestamp)["status"], "complete")
        return self.report()

    def run_child(self, body, timeout=90):
        env = clean_env(self.base)
        return subprocess.run([sys.executable, "-c", body], cwd=str(ROOT),
                              env=env, capture_output=True, text=True, timeout=timeout)

    def killed_scan(self, timestamp, retention=90):
        worker = f"""
import os, signal, sqlite3, sys
from pathlib import Path
from unittest.mock import patch
REPO_ROOT = Path({str(ROOT)!r})
root = Path({str(self.root)!r})
timestamp = {timestamp!r}
retention = {retention!r}
sys.path.insert(0, str(REPO_ROOT / "src"))
from hermes_skill_manager.inventory import run_inventory
from hermes_skill_manager.profiles import ProfileSelection
real_connect = sqlite3.connect
def small_cache_connect(*args, **kwargs):
    conn = real_connect(*args, **kwargs)
    conn.execute("PRAGMA cache_size=1")
    return conn
sqlite3.connect = small_cache_connect
source = (REPO_ROOT / "src/hermes_skill_manager/inventory_storage.py").read_text(encoding="utf-8").splitlines()
inside = False
target = None
for number, line in enumerate(source, 1):
    if line.startswith("def publish_v1("):
        inside = True
        continue
    if inside and "return {{'packages': len(skills)}}" in line:
        target = number
        break
assert target is not None
def trace(frame, event, arg):
    if event == "line" and frame.f_code.co_name == "publish_v1" and frame.f_lineno == target:
        os.kill(os.getpid(), signal.SIGKILL)
    return trace
sys.settrace(trace)
with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=timestamp):
    run_inventory(ProfileSelection(None, root, "test"), True, retention=retention)
"""
        return self.run_child(worker)

    def migration_worker(self, extra_code):
        return f"""
import os, signal, sqlite3, sys
from pathlib import Path
REPO_ROOT = Path({str(ROOT)!r})
root = Path({str(self.root)!r})
sys.path.insert(0, str(REPO_ROOT / "src"))
source_path = REPO_ROOT / "src/hermes_skill_manager/inventory.py"
source_lines = source_path.read_text(encoding="utf-8").splitlines()
{extra_code}
from hermes_skill_manager.inventory import run_migration
from hermes_skill_manager.profiles import ProfileSelection
run_migration(ProfileSelection(None, root, "test"))
"""

    def targeted_kill_worker(self, substring):
        return self.migration_worker(f"""
targets = [number for number, line in enumerate(source_lines, 1) if {substring!r} in line]
assert targets, "line not found: " + {substring!r}
target = targets[0]
def trace(frame, event, arg):
    if (event == "line" and frame.f_code.co_filename.endswith("hermes_skill_manager/inventory.py")
            and frame.f_lineno == target):
        os.kill(os.getpid(), signal.SIGKILL)
    return trace
sys.settrace(trace)
""")


class DocumentationContracts(Fix1Case):
    def test_recovery_documentation_forbids_sidecar_overwrite_and_requires_clean_restore(self):
        text = (ROOT / "docs/inventory.md").read_text(encoding="utf-8").lower()
        self.assertNotIn("copy the verified backup over", text)
        for phrase in ("do not overwrite", "sidecar", "displaced", "clean state",
                       "semantic digest", "comparison baseline", "profile binding",
                       "0600", "0700"):
            self.assertIn(phrase, text, f"recovery documentation missing {phrase!r}")

    def test_backup_documentation_distinguishes_unverified_artifacts_and_publication(self):
        text = (ROOT / "docs/inventory.md").read_text(encoding="utf-8").lower()
        for phrase in ("unverified", ".partial", "atomic", "non-overwriting",
                       "durably", "staging"):
            self.assertIn(phrase, text, f"backup documentation missing {phrase!r}")


class SafeRecovery(Fix1Case):
    def test_reviewed_overwrite_with_hot_journal_replays_stale_pages(self):
        for i in range(5):
            self.write(f"p{i}", ("alpha-%d\n" % i) * 300)
        self.make_schema1()
        self.assertEqual(self.scan(T1, retention=2)["status"], "complete")
        self.assertEqual(self.scan(T2, retention=2)["status"], "complete")
        older = self.base / "older-verified.sqlite3"
        shutil.copyfile(self.db, older)
        older.chmod(0o600)
        digest_older = self.digest(older)
        older_hash = _sha256(older.read_bytes())
        scans_older = [row[0] for row in self.query("SELECT id FROM scans ORDER BY id", db=older)]
        obs_older = self.query("SELECT count(*) FROM observations", db=older)[0][0]
        for j in range(2):
            for i in range(5):
                self.write(f"p{i}", (f"beta-{i}-{j}\n") * 300)
            if j % 2 == 0:
                self.write(f"new{j}", "new-body\n" * 300)
            self.assertEqual(self.scan((T3, T4)[j], retention=2)["status"], "complete")
        done = self.killed_scan(T5, retention=2)
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        journal = self.db.parent / "inventory.sqlite3-journal"
        self.assertTrue(journal.is_file() and journal.stat().st_size > 0)
        # The reviewed instruction: copy the verified backup over the database
        # while retaining the existing sidecars.
        shutil.copyfile(older, self.db)
        self.db.chmod(0o600)
        self.assertTrue(journal.exists())
        integrity = None
        integrity_error = None
        version = None
        scans = None
        observations = None
        with closing(sqlite3.connect(f"file:{self.db}?mode=rw", uri=True)) as conn:
            try:
                integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            except sqlite3.DatabaseError as exc:
                integrity_error = str(exc)
            try:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                scans = [row[0] for row in conn.execute("SELECT id FROM scans ORDER BY id")]
                observations = conn.execute("SELECT count(*) FROM observations").fetchone()[0]
            except sqlite3.DatabaseError:
                pass
        # Stale pages from the newer state were replayed into the older backup.
        self.assertNotEqual(self.db_bytes(), older_hash)
        if integrity_error is not None:
            # Older SQLite builds can instead reject the mixed image as
            # malformed; either shape proves stale replay into the backup.
            self.assertTrue(integrity_error)
        else:
            # On the qualification SQLite build this passed integrity_check
            # while the history was not the backup's.
            self.assertEqual(integrity, "ok")
            self.assertEqual(version, 1)
            self.assertNotEqual(scans, scans_older)
            self.assertNotEqual(observations, obs_older)
            try:
                replayed_digest = self.digest()
            except (storage.InventoryError, sqlite3.DatabaseError):
                replayed_digest = None
            self.assertNotEqual(replayed_digest, digest_older)

    def test_corrected_recovery_preserves_backup_digest_snapshots_and_baselines(self):
        pre_report, pre_maintenance = self.populate_schema1()
        location = pre_report["skills"][0]["id"]
        pre_location = self.scan(T7, scan=False, assessment=True, location=location)
        pre_digest = self.digest()
        before = self.db_bytes()
        # Produce a real product-verified schema-1 backup, then fail the migration
        # transaction after backup publication so schema 1 remains live.
        with patch.object(storage, "migrate_v1_to_v2",
                          side_effect=sqlite3.OperationalError("synthetic failure")):
            failed = self.migrate()
        self.assertEqual(failed["status"], "error")
        self.assertEqual(self.db_bytes(), before)
        verified, staging = self.backup_names()
        self.assertEqual(len(verified), 1)
        self.assertEqual(staging, [])
        backup_path = self.backups / verified[0]
        self.assertEqual(backup_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.digest(backup_path), pre_digest)
        backup_bytes = backup_path.read_bytes()
        # Advance schema 1 and crash a later scan after dirty-page spill.
        self.write("a", "alpha changed again " * 200)
        self.write("d", "delta " * 200)
        self.assertEqual(self.scan(T8)["status"], "complete")
        self.write("e", "epsilon " * 200)
        self.assertEqual(self.scan(T9)["status"], "complete")
        done = self.killed_scan(T10)
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        state_dir = self.db.parent
        journal = state_dir / "inventory.sqlite3-journal"
        self.assertTrue(journal.is_file() and journal.stat().st_size > 0)
        displaced_names = sorted(name for name in
                                 ("inventory.sqlite3",) + STATE_SIDECARS
                                 if (state_dir / name).exists())
        self.assertIn("inventory.sqlite3", displaced_names)
        self.assertIn("inventory.sqlite3-journal", displaced_names)
        displaced_hashes = {name: _sha256((state_dir / name).read_bytes())
                            for name in displaced_names}
        # Corrected procedure: stop writers, displace the entire database/sidecar
        # set together, then restore the verified backup into clean state.
        displaced = self.root / "skill-manager" / "displaced-recovery-test"
        displaced.mkdir(mode=0o700)
        for name in displaced_names:
            os.replace(state_dir / name, displaced / name)
        self.assertEqual([p.name for p in state_dir.iterdir()], [])
        temporary = state_dir / ".inventory.restore.tmp"
        raw = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(raw, "wb") as target:
            target.write(backup_bytes)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, self.db)
        dir_fd = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        self.assertEqual([p.name for p in state_dir.iterdir()], ["inventory.sqlite3"])
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        self.assertEqual(state_dir.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.db.parent.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(displaced.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sorted(p.name for p in displaced.iterdir()), displaced_names)
        for name, digest in displaced_hashes.items():
            self.assertEqual(_sha256((displaced / name).read_bytes()), digest)
        self.assertEqual(backup_path.read_bytes(), backup_bytes)
        # Exact backup semantic digest, all retained snapshots and comparison baselines.
        self.assertEqual(self.digest(), pre_digest)
        with closing(sqlite3.connect(f"file:{self.db}?mode=ro", uri=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
            binding = json.dumps([str(self.root), os.stat(self.root).st_dev,
                                  os.stat(self.root).st_ino], ensure_ascii=True)
            self.assertEqual(storage.initialize(conn, binding, False), 1)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.normalized(self.scan(T7, scan=False, assessment=True)),
                         self.normalized(pre_maintenance))
        self.assertEqual(self.normalized(self.scan(T7, scan=False, assessment=True,
                                                   location=location)),
                         self.normalized(pre_location))
        other = self.base / "other-profile"
        (other / "skills").mkdir(parents=True)
        shutil.copytree(self.root / "skill-manager", other / "skill-manager")
        refused = run_inventory(ProfileSelection(None, other, "other"), False)
        self.assertEqual(refused["status"], "error")
        self.assertIn("different profile binding", refused["error"])
        repeated = self.migrate()
        self.assertEqual(repeated["status"], "migrated", repeated)
        self.assertEqual(repeated["semantic_digest"], pre_digest)


class BackupPublication(Fix1Case):
    def test_backup_verification_failure_leaves_only_unverified_staging(self):
        pre_report, _ = self.populate_schema1()
        before = self.db_bytes()
        calls = {"n": 0}
        original = inventory._semantic_digest

        def fail_second(conn):
            calls["n"] += 1
            if calls["n"] == 2:
                raise inventory.InventoryError("synthetic backup verification failure")
            return original(conn)

        with patch("hermes_skill_manager.inventory._semantic_digest", side_effect=fail_second):
            result = self.migrate()
        self.assertEqual(result["status"], "error")
        self.assertIn("synthetic backup verification failure", result["error"])
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        verified, staging = self.backup_names()
        self.assertEqual(verified, [])
        self.assertTrue(staging)
        self.assertTrue(all(".unverified.partial" in name for name in staging))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 1)

    def test_backup_creation_failure_preserves_database_and_retry_succeeds(self):
        pre_report, _ = self.populate_schema1()
        before = self.db_bytes()
        real_open = os.open

        def deny_backup_open(path, *args, **kwargs):
            if (isinstance(path, str) and path.startswith("inventory.v1-")
                    and (path.endswith(".sqlite3") or path.endswith(".unverified.partial"))):
                raise PermissionError("synthetic backup creation failure")
            return real_open(path, *args, **kwargs)

        with patch.object(inventory.os, "open", side_effect=deny_backup_open):
            result = self.migrate()
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        verified, staging = self.backup_names()
        self.assertEqual(verified, [])
        self.assertEqual(staging, [])
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 1)

    def test_backup_copy_failure_leaves_only_unverified_staging(self):
        pre_report, _ = self.populate_schema1()
        before = self.db_bytes()
        real_connect = sqlite3.connect
        factory = lambda *args, **kwargs: FailingBackupConnection(real_connect(*args, **kwargs))
        with patch.object(sqlite3, "connect", side_effect=factory):
            result = self.migrate()
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        verified, staging = self.backup_names()
        self.assertEqual(verified, [])
        self.assertTrue(staging)
        self.assertTrue(all(".unverified.partial" in name for name in staging))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 1)

    def test_backup_publish_failure_leaves_no_final_and_retry_succeeds(self):
        pre_report, _ = self.populate_schema1()
        before = self.db_bytes()
        with patch.object(inventory.os, "link",
                          side_effect=OSError("synthetic publish failure")):
            result = self.migrate()
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        verified, staging = self.backup_names()
        self.assertEqual(verified, [])
        self.assertTrue(staging)
        self.assertTrue(all(".unverified.partial" in name for name in staging))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 1)

    def test_publication_does_not_overwrite_existing_verified_backup(self):
        pre_report, _ = self.populate_schema1()
        original_db = self.db.read_bytes()
        with patch.object(inventory, "datetime", FixedDatetime):
            first = self.migrate()
        self.assertEqual(first["status"], "migrated", first)
        name = "inventory.v1-20260101T000000.123456Z.sqlite3"
        backup = self.backups / name
        self.assertTrue(backup.is_file())
        backup_bytes = backup.read_bytes()
        self.db.write_bytes(original_db)
        self.db.chmod(0o600)
        self.assertEqual(self.report(), pre_report)
        with patch.object(inventory, "datetime", FixedDatetime):
            second = self.migrate()
        self.assertEqual(second["status"], "error")
        self.assertEqual(backup.read_bytes(), backup_bytes)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version")[0][0], 1)
        verified, _ = self.backup_names()
        self.assertEqual(verified, [name])
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 2)
        self.assertEqual(backup.read_bytes(), backup_bytes)
        self.assertEqual(self.report(), pre_report)

    def test_backup_file_and_directory_are_fsynced_before_migration_mutation(self):
        pre_report, _ = self.populate_schema1()
        events = []
        real_fsync = os.fsync
        original_migrate = storage.migrate_v1_to_v2

        def record_fsync(fd):
            info = os.fstat(fd)
            events.append(("fsync", "directory" if stat.S_ISDIR(info.st_mode) else "file"))
            return real_fsync(fd)

        def record_mutation(conn):
            events.append(("mutation", None))
            return original_migrate(conn)

        with patch.object(inventory.os, "fsync", side_effect=record_fsync), \
                patch.object(storage, "migrate_v1_to_v2", side_effect=record_mutation):
            result = self.migrate()
        self.assertEqual(result["status"], "migrated", result)
        self.assertEqual(self.report(), pre_report)
        mutations = [index for index, event in enumerate(events) if event[0] == "mutation"]
        self.assertEqual(len(mutations), 1)
        before = events[:mutations[0]]
        self.assertIn(("fsync", "file"), before)
        self.assertIn(("fsync", "directory"), before)

    def test_sigkill_during_backup_creation_leaves_no_final_and_retry_succeeds(self):
        pre_report = self.simple_schema1()
        before = self.db_bytes()
        done = self.run_child(self.targeted_kill_worker("os.close(raw)"))
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version")[0][0], 1)
        verified, staging = self.backup_names()
        self.assertEqual(verified, [])
        self.assertTrue(staging)
        self.assertTrue(any(".unverified.partial" in name for name in staging))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 1)

    def test_sigkill_during_backup_copy_leaves_no_final_and_retry_succeeds(self):
        pre_report = self.simple_schema1()
        before = self.db_bytes()
        worker = self.migration_worker("""
class Proxy:
    def __init__(self, conn):
        self._conn = conn
    def __getattr__(self, name):
        return getattr(self._conn, name)
    def close(self):
        return self._conn.close()
    def backup(self, target, *args, **kwargs):
        real_target = getattr(target, "_conn", target)
        def progress(status, remaining, total):
            os.kill(os.getpid(), signal.SIGKILL)
        return self._conn.backup(real_target, pages=1, progress=progress)
real_connect = sqlite3.connect
sqlite3.connect = lambda *args, **kwargs: Proxy(real_connect(*args, **kwargs))
""")
        done = self.run_child(worker)
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version")[0][0], 1)
        verified, staging = self.backup_names()
        self.assertEqual(verified, [])
        self.assertTrue(staging)
        self.assertTrue(any(".unverified.partial" in name for name in staging))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 1)

    def test_sigkill_during_backup_verification_leaves_no_final_and_retry_succeeds(self):
        pre_report = self.simple_schema1()
        before = self.db_bytes()
        done = self.run_child(self.targeted_kill_worker("_semantic_digest(check)"))
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version")[0][0], 1)
        verified, staging = self.backup_names()
        self.assertEqual(verified, [])
        self.assertTrue(staging)
        self.assertTrue(any(".unverified.partial" in name for name in staging))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 1)

    def test_sigkill_during_backup_publication_before_link_leaves_no_final(self):
        pre_report = self.simple_schema1()
        before = self.db_bytes()
        done = self.run_child(self.targeted_kill_worker("os.link("))
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version")[0][0], 1)
        verified, staging = self.backup_names()
        self.assertEqual(verified, [])
        self.assertTrue(staging)
        self.assertTrue(any(".unverified.partial" in name for name in staging))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 1)

    def test_sigkill_during_publication_after_link_preserves_verified_backup(self):
        pre_report = self.simple_schema1()
        pre_digest = self.digest()
        before = self.db_bytes()
        done = self.run_child(self.targeted_kill_worker("os.unlink(stage_name"))
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version")[0][0], 1)
        verified, staging = self.backup_names()
        self.assertEqual(len(verified), 1)
        first_backup = self.backups / verified[0]
        first_bytes = first_backup.read_bytes()
        self.assertEqual(self.digest(first_backup), pre_digest)
        self.assertTrue(staging)
        self.assertTrue(any(".unverified.partial" in name for name in staging))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 2)
        self.assertEqual(first_backup.read_bytes(), first_bytes)

    def test_failed_migration_transaction_preserves_verified_backup(self):
        pre_report, _ = self.populate_schema1()
        pre_digest = self.digest()
        before = self.db_bytes()
        with patch.object(storage, "migrate_v1_to_v2",
                          side_effect=sqlite3.OperationalError("synthetic migration failure")):
            failed = self.migrate()
        self.assertEqual(failed["status"], "error")
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version")[0][0], 1)
        verified, staging = self.backup_names()
        self.assertEqual(len(verified), 1)
        self.assertEqual(staging, [])
        backup = self.backups / verified[0]
        original_bytes = backup.read_bytes()
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.backups.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.digest(backup), pre_digest)
        with closing(sqlite3.connect(f"file:{backup}?mode=ro", uri=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
        retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        self.assertEqual(self.report(), pre_report)
        verified, _ = self.backup_names()
        self.assertEqual(len(verified), 2)
        self.assertEqual(backup.read_bytes(), original_bytes)


class ConnectionHardening(Fix1Case):
    def record_settings(self, callable_):
        records = []
        real_connect = sqlite3.connect

        def factory(*args, **kwargs):
            uri = args[0] if args else kwargs.get("database", "")
            return RecordingConnection(real_connect(*args, **kwargs), records, str(uri))

        with patch.object(sqlite3, "connect", side_effect=factory):
            result = callable_()
        return result, records

    def assertHardened(self, records, minimum):
        self.assertGreaterEqual(len(records), minimum, records)
        for uri, settings in records:
            self.assertEqual(settings, (0, 1, "delete"),
                             f"connection {uri!r} had {settings!r}")

    def test_effective_hardening_on_schema1_and_schema2_connections(self):
        self.write("a", "body")
        result, records = self.record_settings(lambda: self.scan(T1))
        self.assertEqual(result["status"], "complete")
        self.assertHardened(records, 1)
        result, records = self.record_settings(lambda: self.report())
        self.assertEqual(result["status"], "complete")
        self.assertHardened(records, 1)
        # Schema-1 compatibility on an old database.
        other = self.base / "schema1-profile"
        other_skills = other / "skills"
        other_skills.mkdir(parents=True)
        (other_skills / "x").mkdir()
        (other_skills / "x/SKILL.md").write_text("---\nname: x\n---\nlegacy\n",
                                                  encoding="utf-8")
        create_schema1_database(other)
        selection = ProfileSelection(None, other, "legacy")
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=T1):
            result, records = self.record_settings(lambda: run_inventory(selection, True))
        self.assertEqual(result["status"], "complete")
        self.assertHardened(records, 1)
        result, records = self.record_settings(
            lambda: run_inventory(selection, False))
        self.assertEqual(result["status"], "complete")
        self.assertHardened(records, 1)
        # Migrate schema 1 to schema 2 with hardened main and backup connections.
        result, records = self.record_settings(
            lambda: run_migration(selection))
        self.assertEqual(result["status"], "migrated", result)
        self.assertHardened(records, 4)
        result, records = self.record_settings(lambda: run_inventory(selection, False))
        self.assertEqual(result["status"], "complete")
        self.assertHardened(records, 1)
        result, records = self.record_settings(lambda: run_migration(selection))
        self.assertEqual(result["status"], "already-current", result)
        self.assertHardened(records, 1)

    def test_journal_mode_restriction_remains_enforced(self):
        self.write("a", "body")
        self.assertEqual(self.scan(T1)["status"], "complete")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        result = self.report()
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
