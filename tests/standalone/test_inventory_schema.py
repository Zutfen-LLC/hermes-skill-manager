"""HSM-023: compact manifest schema 2, transactional schema-1 migration and faults."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from support import ROOT
from schema_fixtures import create_schema1_database

sys.path.insert(0, str(ROOT / "src"))
from hermes_skill_manager.inventory import run_inventory, run_migration
from hermes_skill_manager.profiles import ProfileSelection

T1 = "2026-01-01T00:00:00+00:00"
T2 = "2026-01-02T00:00:00+00:00"
T3 = "2026-01-03T00:00:00+00:00"
T4 = "2026-01-04T00:00:00+00:00"
T5 = "2026-01-05T00:00:00+00:00"
T6 = "2026-01-06T00:00:00+00:00"
T7 = "2026-01-07T00:00:00+00:00"


class InventoryCase(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.root = self.base / "profile"
        self.skills = self.root / "skills"
        self.skills.mkdir(parents=True)
        self.db = self.root / "skill-manager/state/inventory.sqlite3"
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

    def scan(self, timestamp, retention=90, scan=True, assessment=False, location=None):
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=timestamp):
            return run_inventory(self.selection, scan, retention=retention,
                                 assessment=assessment, location=location)

    def report(self, timestamp=T1, assessment=False, location=None):
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=timestamp):
            return run_inventory(self.selection, False, assessment=assessment, location=location)

    def migrate(self):
        return run_migration(self.selection)

    def query(self, sql, params=(), db=None):
        with closing(sqlite3.connect(db or self.db)) as conn:
            return conn.execute(sql, params).fetchall()

    def counts(self, db=None):
        db = db or self.db
        with closing(sqlite3.connect(db)) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            out = {"version": version}
            for table in ("scans", "packages", "observations", "manifests"):
                try:
                    out[table] = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                except sqlite3.Error:
                    out[table] = None
            return out

    def tree(self):
        result = {}
        for path in sorted(self.root.rglob("*")):
            if "skill-manager" in path.relative_to(self.root).parts:
                continue
            st = path.lstat()
            if path.is_symlink():
                result[str(path.relative_to(self.root))] = ("link", os.readlink(path))
            elif path.is_dir():
                result[str(path.relative_to(self.root))] = ("dir", st.st_mode & 0o777)
            elif path.is_file():
                result[str(path.relative_to(self.root))] = (
                    "file", st.st_mode & 0o777, hashlib.sha256(path.read_bytes()).hexdigest())
        return result

    def make_partial(self):
        outside = self.base / "outside"
        outside.mkdir(exist_ok=True)
        (outside / "SKILL.md").write_text("outside\n", encoding="utf-8")
        link = self.skills / "partial-escape"
        link.symlink_to(outside, target_is_directory=True)
        return link

    def normalized(self, value):
        value = json.loads(json.dumps(value))
        for key in ("latest_attempt", "last_complete", "comparison_base"):
            if isinstance(value, dict) and value.get(key):
                value[key].pop("age_seconds", None)
        return value

    def make_schema1(self):
        return create_schema1_database(self.root)

    def db_bytes(self):
        return hashlib.sha256(self.db.read_bytes()).hexdigest()


class Schema2Storage(InventoryCase):
    def test_unchanged_manifests_deduplicate_and_preserve_locations_and_timestamps(self):
        for name in ("a", "b"):
            package = self.skills / name
            package.mkdir()
            (package / "SKILL.md").write_text("---\nname: same\n---\nbody\n", encoding="utf-8")
        first = self.scan(T1)
        self.assertEqual(first["status"], "complete")
        self.assertEqual(self.counts(), {"version": 2, "scans": 1, "packages": 2,
                                         "observations": 2, "manifests": 2})
        ids = {row["relative_path"]: row for row in first["skills"]}
        self.assertNotEqual(ids["skills/a"]["id"], ids["skills/b"]["id"])
        self.assertEqual(ids["skills/a"]["package_digest"], ids["skills/b"]["package_digest"])
        self.assertEqual(self.scan(T2)["status"], "complete")
        self.assertEqual(self.scan(T3)["status"], "complete")
        self.assertEqual(self.counts(), {"version": 2, "scans": 3, "packages": 2,
                                         "observations": 6, "manifests": 2})
        latest = self.report()
        self.assertEqual(latest["status"], "complete")
        for row in latest["skills"]:
            self.assertEqual(row["observed_at"], T3)
        for key in ("a", "b"):
            relative = f"skills/{key}"
            location = ids[relative]["id"]
            history = self.report(assessment=True, location=location)
            self.assertEqual([h["scan_id"] for h in history["history"]], [3, 2, 1])
            self.assertEqual([h["location"]["observed_at"] for h in history["history"]],
                             [T3, T2, T1])
            self.assertEqual([h["location"]["package_digest"] for h in history["history"]],
                             [ids[relative]["package_digest"]] * 3)
        # No manifest row is duplicated and observation rows stay tiny geometric references.
        with closing(sqlite3.connect(self.db)) as conn:
            total, = conn.execute("SELECT sum(length(cast(detail as blob))) FROM manifests").fetchone()
            self.assertLess(total, 3000)
            self.assertEqual(conn.execute("SELECT count(DISTINCT manifest_id) FROM observations").fetchone()[0], 2)

    def test_sparse_add_remove_rename_and_membership_history(self):
        self.write("a", "alpha one")
        self.write("b", "beta one")
        first = self.scan(T1)
        first_ids = {r["relative_path"]: r["id"] for r in first["skills"]}
        self.write("b", "beta changed")
        self.write("c", "gamma new", {"references/note.txt": "support"})
        self.scan(T2)
        second = self.scan(T2, scan=False, assessment=True)
        by_path = {r["relative_path"]: r for r in second["locations"]}
        c_id = by_path["skills/c"]["id"]
        self.assertEqual(by_path["skills/b"]["change"], "changed")
        self.assertEqual(by_path["skills/c"]["change"], "newly_observed")
        self.assertEqual(by_path["skills/a"]["change"], "unchanged")
        self.assertEqual(self.counts()["manifests"], 4)
        self.assertEqual(self.counts()["observations"], 5)
        shutil.rmtree(self.skills / "a")
        self.scan(T3)
        third = self.scan(T3, scan=False, assessment=True)
        self.assertEqual(third["status"], "complete")
        gone = {r["relative_path"] for r in third["no_longer_observed"]}
        self.assertIn("skills/a", gone)
        self.assertEqual(self.counts()["manifests"], 4)
        (self.skills / "c").rename(self.skills / "renamed-c")
        self.scan(T4)
        fourth = self.scan(T4, scan=False, assessment=True)
        by_path = {r["relative_path"]: r for r in fourth["locations"]}
        self.assertEqual(by_path["skills/renamed-c"]["change"], "newly_observed")
        self.assertNotEqual(by_path["skills/renamed-c"]["id"], c_id)
        gone = {r["relative_path"] for r in fourth["no_longer_observed"]}
        self.assertIn("skills/c", gone)
        self.assertGreaterEqual(self.counts()["manifests"], 5)
        old_history = self.report(assessment=True, location=first_ids["skills/a"])
        self.assertEqual(old_history["history"][0]["membership"], "not_observed")
        self.assertTrue(any("location" in entry for entry in old_history["history"]))

    def test_retention_prunes_manifests_packages_and_orphans_atomically(self):
        self.write("a", "v1")
        self.scan(T1, retention=2)
        self.write("a", "v2")
        self.scan(T2, retention=2)
        self.write("a", "v3")
        self.scan(T3, retention=2)
        state = self.counts()
        self.assertEqual((state["scans"], state["packages"], state["manifests"]), (2, 1, 2))
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO packages(key,id,path) VALUES(?,?,?)",
                         (999, "orphan-id", json.dumps("orphan-path")))
            conn.execute("INSERT INTO manifests(id,digest,detail) VALUES(?,?,?)",
                         (999, "orphan-digest", "{}"))
        self.write("a", "v4")
        self.scan(T4, retention=2)
        rows = self.query("SELECT key,id FROM packages")
        self.assertNotIn((999, "orphan-id"), rows)
        self.assertEqual(self.query("SELECT id FROM manifests WHERE id=999"), [])
        self.assertEqual(self.counts()["manifests"], 2)
        # Direct deletion of a referenced manifest or package is refused by the schema.
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("PRAGMA foreign_keys=ON")
            manifest_id = conn.execute("SELECT manifest_id FROM observations LIMIT 1").fetchone()[0]
            package_key = conn.execute("SELECT package_key FROM observations LIMIT 1").fetchone()[0]
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM manifests WHERE id=?", (manifest_id,))
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM packages WHERE key=?", (package_key,))

    def test_explicit_complete_baselines_survive_many_partial_attempts(self):
        self.write("a", "baseline one")
        self.scan(T1, retention=2)
        self.write("a", "baseline two")
        self.scan(T2, retention=2)
        baseline_manifest_ids = self.query("SELECT manifest_id FROM observations WHERE scan_id=2 ORDER BY manifest_id")
        link = self.make_partial()
        try:
            for timestamp in (T3, T4, T5, T6, T7):
                result = self.scan(timestamp, retention=2)
                self.assertEqual(result["status"], "partial")
        finally:
            link.unlink()
        self.assertEqual([row[0] for row in self.query("SELECT id FROM scans ORDER BY id")],
                         [1, 2, 6, 7])
        self.assertEqual(self.query("SELECT id FROM scans WHERE status='complete' ORDER BY id"),
                         [(1,), (2,)])
        self.assertTrue(set(baseline_manifest_ids).issubset(
            {tuple(row) for row in self.query("SELECT id FROM manifests")}))
        report = self.report()
        self.assertEqual(report["last_complete"]["scan_id"], 2)
        self.assertEqual(report["last_complete_scan_id"], 2)
        self.assertEqual(report["last_complete"]["skills"][0]["body_chars"], len("baseline two\n"))

    def test_scan_and_prune_transaction_faults_roll_back_including_manifest_inserts(self):
        self.write("a", "v1")
        baseline = self.scan(T1, retention=2)
        self.write("a", "v2")
        self.scan(T2, retention=2)
        self.write("a", "v3")
        before = self.report()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("CREATE TRIGGER stop_observations BEFORE INSERT ON observations "
                         "BEGIN SELECT RAISE(ABORT, 'synthetic'); END")
        self.assertEqual(self.scan(T3, retention=2)["status"], "error")
        self.assertEqual(self.report(), before)
        self.assertEqual(self.counts()["manifests"], 2)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("DROP TRIGGER stop_observations")
        # Prune deletion failure rolls back the new scan and all earlier retained state.
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("CREATE TRIGGER stop_manifests BEFORE DELETE ON manifests "
                         "BEGIN SELECT RAISE(ABORT, 'synthetic'); END")
        self.assertEqual(self.scan(T3, retention=2)["status"], "error")
        self.assertEqual(self.report(), before)
        self.assertEqual([row[0] for row in self.query("SELECT id FROM scans ORDER BY id")], [1, 2])
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("DROP TRIGGER stop_manifests")
        with patch("hermes_skill_manager.inventory.observe", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.scan(T3, retention=2)
        self.assertEqual(self.report(), before)
        self.assertEqual(self.scan(T3, retention=2)["status"], "complete")

    def test_corrupt_manifest_and_missing_reference_fail_closed(self):
        self.write("a", "body")
        self.scan(T1)
        baseline = self.report()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            original, = conn.execute("SELECT detail FROM manifests").fetchone()
            conn.execute("UPDATE manifests SET detail=?", (original + " ",))
        result = self.report()
        self.assertEqual(result["status"], "error")
        self.assertIn("inconsistent manifest content", result["error"])
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE manifests SET detail=?", (original,))
            conn.execute("PRAGMA foreign_keys=OFF")
            manifest_id, = conn.execute("SELECT id FROM manifests").fetchone()
            conn.execute("DELETE FROM manifests WHERE id=?", (manifest_id,))
        result = self.report()
        self.assertEqual(result["status"], "error")
        self.assertIn("inconsistent package identity", result["error"])
        self.assertEqual(baseline["status"], "complete")

    def test_corrupt_locked_readonly_and_unsupported_databases(self):
        self.write("a", "body")
        self.scan(T1)
        baseline = self.report()
        # Locked writer: scan fails safely, report still reads the committed baseline.
        holder = sqlite3.connect(self.db)
        try:
            holder.execute("BEGIN IMMEDIATE")
            busy = self.scan(T2)
            self.assertEqual(busy["status"], "error")
            self.assertIn("SQLITE_BUSY", busy["error"])
            self.assertEqual(self.report(), baseline)
        finally:
            holder.rollback()
            holder.close()
        # Read-only database: scan fails without changing bytes or mode.
        mode = self.db.stat().st_mode & 0o777
        digest = self.db_bytes()
        self.db.chmod(0o400)
        try:
            failed = self.scan(T2)
            self.assertEqual(failed["status"], "error")
            self.assertEqual(self.db_bytes(), digest)
        finally:
            self.db.chmod(mode)
        # Unsupported schema version.
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("PRAGMA user_version=99")
        unsupported = self.report()
        self.assertEqual(unsupported["status"], "error")
        self.assertIn("unsupported inventory schema", unsupported["error"])
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("PRAGMA user_version=2")
        # Corrupt bytes.
        self.db.write_bytes(b"not a sqlite database")
        corrupt = self.report()
        self.assertEqual(corrupt["status"], "error")
        self.assertEqual(self.db.read_bytes(), b"not a sqlite database")

    def test_concurrent_reader_blocks_scan_commit_and_rolls_back(self):
        self.write("a", "body")
        self.scan(T1)
        baseline = self.report()
        reader = sqlite3.connect(self.db)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM scans").fetchone()
            result = self.scan(T2)
            self.assertEqual(result["status"], "error")
            self.assertIn("busy", result["error"].lower())
        finally:
            reader.rollback()
            reader.close()
        self.assertEqual(self.report(), baseline)
        self.assertEqual(self.scan(T2)["status"], "complete")

    def test_sigkill_during_scan_rolls_back_to_baseline(self):
        self.write("a", "body")
        self.write("b", "body two")
        self.scan(T1)
        baseline = self.report()
        target = None
        source = (ROOT / "src/hermes_skill_manager/inventory_storage.py").read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(source, 1):
            if "return {'packages': len(package_keys)" in line:
                target = number
        self.assertIsNotNone(target)
        worker = f"""
import os, signal, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, {str(ROOT / 'src')!r})
from hermes_skill_manager.inventory import run_inventory
from hermes_skill_manager.profiles import ProfileSelection
source = open({str(ROOT / 'src/hermes_skill_manager/inventory_storage.py')!r}, encoding='utf-8').read().splitlines()
target = next(i for i, line in enumerate(source, 1) if "return {{'packages': len(package_keys)" in line)
def trace(frame, event, arg):
    if event == 'line' and frame.f_code.co_name == 'publish_v2' and frame.f_lineno == target:
        os.kill(os.getpid(), signal.SIGKILL)
    return trace
sys.settrace(trace)
with patch('hermes_skill_manager.inventory_scan.utcnow', return_value={T2!r}):
    run_inventory(ProfileSelection(None, Path({str(self.root)!r}), 'test'), True)
"""
        env = {"HOME": str(self.base), "TMPDIR": str(self.base), "PATH": "/usr/bin:/bin",
               "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(ROOT / "src")}
        done = subprocess.run([sys.executable, "-c", worker], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        # A writable connection performs hot-journal recovery; the committed baseline is intact.
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(self.counts(), {"version": 2, "scans": 1, "packages": 2,
                                         "observations": 2, "manifests": 2})
        self.assertEqual(self.report(), baseline)

    def test_incompatible_older_reader_refuses_schema2_and_new_reader_accepts_schema1(self):
        self.write("a", "body")
        self.scan(T1)
        digest = self.db_bytes()
        old_reader = """
import sqlite3, sys
conn = sqlite3.connect('file:' + sys.argv[1] + '?mode=rw', uri=True)
try:
    conn.execute('PRAGMA trusted_schema=OFF')
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('BEGIN IMMEDIATE')
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    if version != 1:
        raise RuntimeError('unsupported inventory schema; preserve the database for recovery')
    conn.rollback()
finally:
    conn.close()
"""
        done = subprocess.run([sys.executable, "-c", old_reader, str(self.db)], capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("unsupported inventory schema", done.stderr)
        self.assertEqual(self.db_bytes(), digest)
        self.assertEqual(sorted(p.name for p in self.db.parent.iterdir()), ["inventory.sqlite3"])
        # New reader continues to read and write schema-1 databases without silent migration.
        other = self.base / "schema1-profile"
        other_skills = other / "skills"
        other_skills.mkdir(parents=True)
        (other_skills / "x").mkdir()
        (other_skills / "x/SKILL.md").write_text("---\nname: x\n---\nlegacy\n", encoding="utf-8")
        create_schema1_database(other)
        selection = ProfileSelection(None, other, "legacy")
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=T1):
            result = run_inventory(selection, True)
        self.assertEqual(result["status"], "complete")
        with closing(sqlite3.connect(other / "skill-manager/state/inventory.sqlite3")) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(conn.execute("SELECT count(*) FROM observations").fetchone(), (1,))


class Migration(InventoryCase):
    def populate_schema1(self):
        self.write("a", "alpha", {"references/note.txt": "note"})
        self.write("b", "same")
        (self.root / "config.yaml").write_text("skills: {}\n", encoding="utf-8")
        (self.skills / ".usage.json").write_text(
            json.dumps({"a": {"created_by": "agent", "locked": False, "pinned": False}}) + "\n",
            encoding="utf-8")
        self.make_schema1()
        for timestamp in (T1, T2):
            self.assertEqual(self.scan(timestamp)["status"], "complete")
        self.write("a", "alpha changed")
        self.assertEqual(self.scan(T3)["status"], "complete")
        link = self.make_partial()
        self.assertEqual(self.scan(T4)["status"], "partial")
        link.unlink()
        self.write("c", "same", {"scripts/run.txt": "run"})
        self.assertEqual(self.scan(T5)["status"], "complete")
        link = self.make_partial()
        self.assertEqual(self.scan(T6)["status"], "partial")
        link.unlink()
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE observations SET detail=json_remove(detail, '$.analysis') WHERE scan_id=1")
        return self.report(), self.scan(T7, scan=False, assessment=True)

    def test_migration_preserves_exact_semantics_identity_permissions_and_backup(self):
        pre_report, pre_maintenance = self.populate_schema1()
        location = pre_report["skills"][0]["id"]
        pre_location = self.scan(T7, scan=False, assessment=True, location=location)
        pre_labels = self.scan(T7, scan=False, assessment=True)
        tree_before = self.tree()
        stat_before = self.db.stat()
        counts_before = self.counts()
        self.assertEqual(counts_before["version"], 1)
        self.assertGreater(counts_before["observations"], counts_before["packages"])
        result = self.migrate()
        self.assertEqual(result["status"], "migrated", result)
        self.assertEqual((result["storage_schema_before"], result["storage_schema_after"]), (1, 2))
        self.assertTrue(result["changed"])
        backup = Path(result["backup_path"])
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(backup.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(backup.stat().st_uid, os.geteuid())
        self.assertEqual(result["semantic_digest"], result["backup_semantic_digest"])
        stat_after = self.db.stat()
        self.assertEqual((stat_before.st_dev, stat_before.st_ino, stat_before.st_uid,
                          stat_before.st_gid, stat_before.st_mode),
                         (stat_after.st_dev, stat_after.st_ino, stat_after.st_uid,
                          stat_after.st_gid, stat_after.st_mode))
        self.assertEqual(self.tree(), tree_before)
        counts_after = self.counts()
        self.assertEqual(counts_after["version"], 2)
        self.assertEqual((counts_after["scans"], counts_after["packages"], counts_after["observations"]),
                         (counts_before["scans"], counts_before["packages"], counts_before["observations"]))
        self.assertLess(counts_after["manifests"], counts_after["observations"])
        # Exact semantic equivalence of stored observations, reports, ranking, history and baselines.
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.normalized(self.scan(T7, scan=False, assessment=True)),
                         self.normalized(pre_maintenance))
        self.assertEqual(self.normalized(self.scan(T7, scan=False, assessment=True, location=location)),
                         self.normalized(pre_location))
        self.assertEqual(self.normalized(self.scan(T7, scan=False, assessment=True)),
                         self.normalized(pre_labels))
        self.assertEqual(self.report()["last_complete_scan_id"], 5)
        self.assertEqual(self.report()["last_complete"]["skills"][0]["body_chars"],
                         pre_report["last_complete"]["skills"][0]["body_chars"])
        # Backup itself is independently readable schema-1 with identical semantics.
        from hermes_skill_manager import inventory_storage as storage
        with closing(sqlite3.connect(f"file:{backup}?mode=ro", uri=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(storage.load_v1(conn, pre_report["scan_id"])["skills"],
                             pre_report["skills"])
        # Binding remains enforced after migration.
        other = self.base / "other-profile"
        other.mkdir()
        shutil.copytree(self.root / "skill-manager", other / "skill-manager")
        refused = run_inventory(ProfileSelection(None, other, "other"), False)
        self.assertEqual(refused["status"], "error")
        self.assertIn("different profile binding", refused["error"])
        # Second migration is an explicit idempotent no-op, with no additional backup.
        backups_before = sorted(p.name for p in backup.parent.iterdir())
        again = self.migrate()
        self.assertEqual(again["status"], "already-current")
        self.assertFalse(again["changed"])
        self.assertIsNone(again["backup_path"])
        self.assertEqual(sorted(p.name for p in backup.parent.iterdir()), backups_before)
        self.assertEqual(self.db.stat().st_ino, stat_before.st_ino)
        # New operations use schema 2 and remain equivalent for old and new scans.
        self.write("a", "alpha changed again")
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=T7):
            scanned = run_inventory(self.selection, True)
        self.assertEqual(scanned["status"], "complete")
        cur = self.scan(T7, scan=False, assessment=True)
        self.assertEqual(cur["locations"][0]["change"], "changed")
        history = self.report(assessment=True, location=location)
        self.assertEqual(len(history["history"]), 7)
        self.assertEqual(self.counts()["scans"], 7)

    def test_backup_restore_round_trip_and_repeated_migration(self):
        pre_report, pre_maintenance = self.populate_schema1()
        first = self.migrate()
        self.assertEqual(first["status"], "migrated")
        backup = Path(first["backup_path"])
        # Simulated operator recovery: stop writers, copy verified backup over state DB.
        shutil.copyfile(backup, self.db)
        self.db.chmod(0o600)
        restored = self.report()
        self.assertEqual(restored, pre_report)
        self.assertEqual(self.normalized(self.scan(T7, scan=False, assessment=True)),
                         self.normalized(pre_maintenance))
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
        second = self.migrate()
        self.assertEqual(second["status"], "migrated")
        self.assertEqual(second["semantic_digest"], first["semantic_digest"])

    def test_interrupted_migration_rolls_back_and_rerun_succeeds(self):
        pre_report, _ = self.populate_schema1()
        from hermes_skill_manager import inventory_storage as storage
        original = storage.canonical_manifest
        calls = {"n": 0}

        def interrupt(detail, observed_at):
            calls["n"] += 1
            if calls["n"] >= 3:
                raise sqlite3.OperationalError("synthetic migration interruption")
            return original(detail, observed_at)

        with patch("hermes_skill_manager.inventory_storage.canonical_manifest", side_effect=interrupt):
            failed = self.migrate()
        self.assertEqual(failed["status"], "error", failed)
        self.assertGreaterEqual(calls["n"], 3)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.counts()["version"], 1)
        self.assertEqual(sorted(p.name for p in self.db.parent.iterdir()), ["inventory.sqlite3"])
        backups = list((self.root / "skill-manager/backups").iterdir())
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(f"file:{backups[0]}?mode=ro", uri=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
        rerun = self.migrate()
        self.assertEqual(rerun["status"], "migrated")
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(self.counts()["version"], 2)

    def test_backup_verification_failure_prevents_mutation(self):
        pre_report, _ = self.populate_schema1()
        with patch("hermes_skill_manager.inventory._create_verified_backup",
                   return_value=("/nonexistent/backup", "0" * 64)):
            result = self.migrate()
        self.assertEqual(result["status"], "error")
        self.assertIn("verified backup semantic mismatch", result["error"])
        self.assertEqual(self.counts()["version"], 1)
        self.assertEqual(self.report(), pre_report)
        with patch("hermes_skill_manager.inventory._create_verified_backup",
                   side_effect=RuntimeError("backup failed")):
            with self.assertRaises(RuntimeError):
                self.migrate()
        self.assertEqual(self.counts()["version"], 1)
        self.assertEqual(self.report(), pre_report)

    def test_sigkill_during_migration_recovers_from_journal_and_backup(self):
        pre_report, _ = self.populate_schema1()
        target_line = None
        source = (ROOT / "src/hermes_skill_manager/inventory_storage.py").read_text(encoding="utf-8").splitlines()
        inside = False
        for number, line in enumerate(source, 1):
            if line.startswith("def migrate_v1_to_v2"):
                inside = True
                continue
            if inside and "conn.execute('PRAGMA user_version=2')" in line:
                target_line = number
                break
        self.assertIsNotNone(target_line)
        worker = f"""
import os, signal, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT / 'src')!r})
from hermes_skill_manager.inventory import run_migration
from hermes_skill_manager.profiles import ProfileSelection
source = open({str(ROOT / 'src/hermes_skill_manager/inventory_storage.py')!r}, encoding='utf-8').read().splitlines()
inside = False
target = None
for number, line in enumerate(source, 1):
    if line.startswith('def migrate_v1_to_v2'):
        inside = True
        continue
    if inside and "conn.execute('PRAGMA user_version=2')" in line:
        target = number
        break
def trace(frame, event, arg):
    if event == 'line' and frame.f_code.co_name == 'migrate_v1_to_v2' and frame.f_lineno == target:
        os.kill(os.getpid(), signal.SIGKILL)
    return trace
sys.settrace(trace)
run_migration(ProfileSelection(None, Path({str(self.root)!r}), 'test'))
"""
        env = {"HOME": str(self.base), "TMPDIR": str(self.base), "PATH": "/usr/bin:/bin",
               "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(ROOT / "src")}
        done = subprocess.run([sys.executable, "-c", worker], env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        # The rolled-back schema and committed data remain readable before any new write.
        self.assertIn("inventory.sqlite3-journal", [p.name for p in self.db.parent.iterdir()])
        self.assertEqual(self.report(), pre_report)
        backups = list((self.root / "skill-manager/backups").iterdir())
        self.assertEqual(len(backups), 1)
        rerun = self.migrate()
        self.assertEqual(rerun["status"], "migrated", rerun)
        self.assertEqual(self.report(), pre_report)
        self.assertEqual(sorted(p.name for p in self.db.parent.iterdir()), ["inventory.sqlite3"])
        self.assertEqual(self.counts()["version"], 2)

    def test_migration_contention_corrupt_readonly_and_future_schema(self):
        self.write("a", "atomic")
        self.make_schema1()
        self.scan(T1)
        pre = self.report()
        baseline = self.db_bytes()
        # Other writer prevents migration before backup/mutation.
        holder = sqlite3.connect(self.db)
        try:
            holder.execute("BEGIN IMMEDIATE")
            busy = self.migrate()
            self.assertEqual(busy["status"], "error")
            self.assertIn("SQLITE_BUSY", busy["error"])
            self.assertEqual(self.db_bytes(), baseline)
        finally:
            holder.rollback()
            holder.close()
        # A reader holding SHARED blocks migration commit; rollback leaves schema 1 intact.
        reader = sqlite3.connect(self.db)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM scans").fetchone()
            blocked = self.migrate()
            self.assertEqual(blocked["status"], "error")
            self.assertEqual(self.counts()["version"], 1)
            self.assertEqual(self.db_bytes(), baseline)
        finally:
            reader.rollback()
            reader.close()
        # Read-only database fails safely and unchanged.
        mode = self.db.stat().st_mode & 0o777
        self.db.chmod(0o400)
        try:
            readonly = self.migrate()
            self.assertEqual(readonly["status"], "error")
            self.assertEqual(self.db_bytes(), baseline)
        finally:
            self.db.chmod(mode)
        # Unsupported future schema refuses without migration.
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("PRAGMA user_version=99")
        future = self.migrate()
        self.assertEqual(future["status"], "error")
        self.assertIn("unsupported inventory schema", future["error"])
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (99,))
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("PRAGMA user_version=1")
        # Corrupt non-SQLite bytes refuse safely.
        self.db.write_bytes(b"not sqlite")
        corrupt = self.migrate()
        self.assertEqual(corrupt["status"], "error")
        self.assertEqual(self.db.read_bytes(), b"not sqlite")

    def test_migration_corrupt_manifest_in_schema1_refuses_and_preserves(self):
        self.write("a", "one")
        self.make_schema1()
        self.scan(T1)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE observations SET detail=?", ("{broken",))
        digest = self.db_bytes()
        result = self.migrate()
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.db_bytes(), digest)
        self.assertEqual(self.counts()["version"], 1)


class MigrationCLI(InventoryCase):
    def test_cli_migrate_requires_explicit_selection_and_reports_json_and_text(self):
        from support import clean_env
        from hermes_skill_manager.inventory import run_inventory
        self.write("a", "cli body")
        self.make_schema1()
        with patch("hermes_skill_manager.inventory_scan.utcnow", return_value=T1):
            run_inventory(self.selection, True)
        env = clean_env(self.base)
        missing = subprocess.run(
            [sys.executable, "-m", "hermes_skill_manager", "inventory", "migrate"],
            cwd=str(ROOT), env=env, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("requires --profile or --root", missing.stderr)
        migrated = subprocess.run(
            [sys.executable, "-m", "hermes_skill_manager", "inventory", "migrate",
             "--root", str(self.root), "--json"],
            cwd=str(ROOT), env=env, capture_output=True, text=True)
        self.assertEqual(migrated.returncode, 0, migrated.stderr + migrated.stdout)
        payload = json.loads(migrated.stdout)
        self.assertEqual(payload["status"], "migrated")
        self.assertEqual(payload["storage_schema_after"], 2)
        self.assertTrue(Path(payload["backup_path"]).is_file())
        again = subprocess.run(
            [sys.executable, "-m", "hermes_skill_manager", "inventory", "migrate",
             "--root", str(self.root), "--json"],
            cwd=str(ROOT), env=env, capture_output=True, text=True)
        self.assertEqual(again.returncode, 0)
        self.assertEqual(json.loads(again.stdout)["status"], "already-current")
        text = subprocess.run(
            [sys.executable, "-m", "hermes_skill_manager", "inventory", "migrate",
             "--root", str(self.root)],
            cwd=str(ROOT), env=env, capture_output=True, text=True)
        self.assertEqual(text.returncode, 0)
        self.assertIn("Migration: already-current", text.stdout)
        self.assertIn("Storage schema: 2 -> 2", text.stdout)
        scan = subprocess.run(
            [sys.executable, "-m", "hermes_skill_manager", "inventory", "report",
             "--root", str(self.root), "--json"],
            cwd=str(ROOT), env=env, capture_output=True, text=True)
        self.assertEqual(scan.returncode, 0)
        self.assertEqual(json.loads(scan.stdout)["discovered"], 1)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("PRAGMA user_version=99")
        refused = subprocess.run(
            [sys.executable, "-m", "hermes_skill_manager", "inventory", "migrate",
             "--root", str(self.root), "--json"],
            cwd=str(ROOT), env=env, capture_output=True, text=True)
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(json.loads(refused.stdout)["status"], "error")


if __name__ == "__main__":
    unittest.main()
