"""HSM-023-FIX2: backup directory durability on retry and post-link documentation."""
from __future__ import annotations

from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from support import ROOT
from schema_fixtures import create_schema1_database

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


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Fix2Case(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.root = self.base / "profile"
        self.skills = self.root / "skills"
        self.skills.mkdir(parents=True)
        self.manager = self.root / "skill-manager"
        self.db = self.manager / "state/inventory.sqlite3"
        self.backups = self.manager / "backups"
        self.selection = ProfileSelection(None, self.root, "test")

    def write(self, name, body):
        package = self.skills / name
        package.mkdir(parents=True, exist_ok=True)
        (package / "SKILL.md").write_text(
            f"---\nname: {name}\n---\n{body}\n", encoding="utf-8")
        return package

    def make_schema1(self):
        return create_schema1_database(self.root)

    def scan(self, timestamp):
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=timestamp):
            return run_inventory(self.selection, True)

    def report(self):
        return run_inventory(self.selection, False)

    def migrate(self):
        return run_migration(self.selection)

    def query(self, sql, params=()):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql, params).fetchall()

    def db_bytes(self):
        return _sha256(self.db.read_bytes())

    def digest(self, path=None):
        with closing(sqlite3.connect(f"file:{path or self.db}?mode=ro", uri=True)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            return _semantic_digest(conn)[0]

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

    def simple_schema1(self):
        self.write("a", "body " * 100)
        self.write("b", "body two " * 100)
        self.make_schema1()
        for timestamp in (T1, T2):
            self.assertEqual(self.scan(timestamp)["status"], "complete")
        return self.report()

    def parent_failure(self, manager_stat, failures):
        real_fsync = os.fsync

        def fail(fd):
            info = os.fstat(fd)
            if (stat.S_ISDIR(info.st_mode)
                    and (info.st_dev, info.st_ino) ==
                    (manager_stat.st_dev, manager_stat.st_ino)):
                failures.append("parent-fsync")
                raise OSError("synthetic parent directory fsync failure")
            return real_fsync(fd)

        return fail

    def fsync_recorder(self, manager_stat, events):
        real_fsync = os.fsync

        def record(fd):
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode):
                label = ("parent-directory"
                         if (info.st_dev, info.st_ino) ==
                         (manager_stat.st_dev, manager_stat.st_ino)
                         else "backup-directory")
            else:
                label = "staged-file"
            events.append(("fsync", label))
            return real_fsync(fd)

        return record


class BackupDirectoryDurability(Fix2Case):
    def test_parent_fsync_failure_after_mkdir_then_retry_syncs_existing_directory(self):
        pre_report = self.simple_schema1()
        pre_digest = self.digest()
        before = self.db_bytes()
        manager_stat = os.stat(self.manager)
        failures = []
        with patch.object(inventory.os, "fsync",
                          side_effect=self.parent_failure(manager_stat, failures)):
            first = self.migrate()
        self.assertEqual(len(failures), 1)
        self.assertEqual(first["status"], "error", first)
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version"), [(1,)])
        # mkdir succeeded before the parent fsync failure; retry must fsync
        # the manager directory again even though backups already exists.
        self.assertTrue(self.backups.is_dir())
        self.assertEqual(stat.S_IMODE(self.backups.stat().st_mode), 0o700)
        self.assertEqual(list(self.backups.iterdir()), [])
        verified, staging = self.backup_names()
        self.assertEqual((verified, staging), ([], []))

        events = []
        original_migrate = storage.migrate_v1_to_v2

        def record_mutation(conn):
            events.append(("mutation", None))
            return original_migrate(conn)

        with patch.object(inventory.os, "fsync",
                          side_effect=self.fsync_recorder(manager_stat, events)), \
                patch.object(storage, "migrate_v1_to_v2", side_effect=record_mutation):
            retry = self.migrate()
        self.assertEqual(retry["status"], "migrated", retry)
        mutations = [index for index, event in enumerate(events) if event[0] == "mutation"]
        self.assertEqual(len(mutations), 1)
        before_mutation = events[:mutations[0]]
        for role in ("parent-directory", "staged-file", "backup-directory"):
            self.assertIn(("fsync", role), before_mutation)
        self.assertLess(before_mutation.index(("fsync", "parent-directory")),
                        before_mutation.index(("fsync", "staged-file")))
        self.assertLess(before_mutation.index(("fsync", "staged-file")),
                        before_mutation.index(("fsync", "backup-directory")))
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version"), [(2,)])
        verified, staging = self.backup_names()
        self.assertEqual(len(verified), 1)
        self.assertEqual(staging, [])
        backup = self.backups / verified[0]
        self.assertEqual(self.digest(backup), pre_digest)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)

    def test_persistent_parent_fsync_failure_prevents_migration_mutation(self):
        pre_report = self.simple_schema1()
        before = self.db_bytes()
        manager_stat = os.stat(self.manager)
        failures = []
        with patch.object(inventory.os, "fsync",
                          side_effect=self.parent_failure(manager_stat, failures)):
            first = self.migrate()
        self.assertEqual(first["status"], "error", first)
        self.assertTrue(self.backups.is_dir())
        self.assertTrue(failures)

        mutations = []
        original_migrate = storage.migrate_v1_to_v2

        def record_mutation(conn):
            mutations.append(conn)
            return original_migrate(conn)

        with patch.object(inventory.os, "fsync",
                          side_effect=self.parent_failure(manager_stat, failures)), \
                patch.object(storage, "migrate_v1_to_v2", side_effect=record_mutation):
            second = self.migrate()
        self.assertEqual(second["status"], "error", second)
        self.assertEqual(mutations, [])
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version"), [(1,)])
        verified, staging = self.backup_names()
        self.assertEqual((verified, staging), ([], []))
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_parent_staged_file_and_backup_directory_fsyncs_precede_mutation(self):
        pre_report = self.simple_schema1()
        manager_stat = os.stat(self.manager)
        events = []
        original_migrate = storage.migrate_v1_to_v2

        def record_mutation(conn):
            events.append(("mutation", None))
            return original_migrate(conn)

        with patch.object(inventory.os, "fsync",
                          side_effect=self.fsync_recorder(manager_stat, events)), \
                patch.object(storage, "migrate_v1_to_v2", side_effect=record_mutation):
            result = self.migrate()
        self.assertEqual(result["status"], "migrated", result)
        self.assertEqual(self.report(), pre_report)
        mutations = [index for index, event in enumerate(events) if event[0] == "mutation"]
        self.assertEqual(len(mutations), 1)
        before = events[:mutations[0]]
        self.assertIn(("fsync", "parent-directory"), before)
        self.assertIn(("fsync", "staged-file"), before)
        self.assertIn(("fsync", "backup-directory"), before)
        self.assertGreaterEqual(before.count(("fsync", "backup-directory")), 2)
        self.assertLess(before.index(("fsync", "parent-directory")),
                        before.index(("fsync", "staged-file")))
        self.assertLess(before.index(("fsync", "staged-file")),
                        before.index(("fsync", "backup-directory")))
        verified, staging = self.backup_names()
        self.assertEqual((len(verified), staging), (1, []))

    def test_unsafe_existing_backup_directory_is_refused_without_mutation(self):
        pre_report = self.simple_schema1()
        before = self.db_bytes()
        self.backups.mkdir(mode=0o755)
        self.backups.chmod(0o755)
        mutations = []
        original_migrate = storage.migrate_v1_to_v2

        def record_mutation(conn):
            mutations.append(conn)
            return original_migrate(conn)

        with patch.object(storage, "migrate_v1_to_v2", side_effect=record_mutation):
            result = self.migrate()
        self.assertEqual(result["status"], "error", result)
        self.assertIn("backup directory must be private", result["error"])
        self.assertEqual(mutations, [])
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version"), [(1,)])
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_symlink_backup_directory_is_refused_without_mutation(self):
        pre_report = self.simple_schema1()
        before = self.db_bytes()
        target = self.base / "outside-backups"
        target.mkdir(mode=0o700)
        target.chmod(0o700)
        self.backups.symlink_to(target, target_is_directory=True)
        mutations = []
        original_migrate = storage.migrate_v1_to_v2

        def record_mutation(conn):
            mutations.append(conn)
            return original_migrate(conn)

        with patch.object(storage, "migrate_v1_to_v2", side_effect=record_mutation):
            result = self.migrate()
        self.assertEqual(result["status"], "error", result)
        self.assertEqual(mutations, [])
        self.assertEqual(self.db_bytes(), before)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.query("PRAGMA user_version"), [(1,)])
        self.assertEqual(list(target.iterdir()), [])


class DocumentationContracts(Fix2Case):
    def test_backup_documentation_distinguishes_pre_link_and_post_link_interruption(self):
        text = (ROOT / "docs/inventory.md").read_text(encoding="utf-8")
        lower = text.lower()
        for phrase in ("unverified", ".partial", "atomic", "non-overwriting",
                       "durably", "staging", "do not overwrite", "sidecar",
                       "displaced", "clean state", "semantic digest",
                       "comparison baseline", "profile binding", "0600", "0700"):
            self.assertIn(phrase, lower, f"backup documentation missing {phrase!r}")
        self.assertIn(
            "if creation, copying, verification or publication fails or is "
            "interrupted before the link completes", lower)
        self.assertIn("after the link completes", lower)
        self.assertIn("hard-link alias", lower)
        self.assertIn("verified recovery backup", lower)
        self.assertIn("manager directory", lower)


if __name__ == "__main__":
    unittest.main()
