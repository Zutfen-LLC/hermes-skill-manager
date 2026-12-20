from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from support import ROOT

sys.path.insert(0, str(ROOT / 'src'))
from hermes_skill_manager.inventory import run_inventory
from hermes_skill_manager.inventory_scan import observe, read_file
from hermes_skill_manager.profiles import ProfileSelection


class InventoryCLI(unittest.TestCase):
    def test_history_and_physical_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def run(action, code=0):
                env = {'HOME': directory, 'PATH': '/usr/bin:/bin',
                       'PYTHONPATH': str(ROOT / 'src')}
                result = subprocess.run([sys.executable, '-B', '-m', 'hermes_skill_manager',
                    'inventory', action, '--root', directory, '--json'],
                    env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
                return json.loads(result.stdout)

            self.assertEqual(run('report', 1)['status'], 'unavailable')
            for name in ('a', 'b'):
                package = root / 'skills' / 'category' / name
                package.mkdir(parents=True)
                (package / 'SKILL.md').write_text('---\nname: same\n---\né\n', encoding='utf-8')
            (root / 'skills' / 'alias').symlink_to('category/a', target_is_directory=True)
            original = run('scan')
            self.assertEqual(original['discovered'], 2)
            a, b = original['skills']
            self.assertNotEqual(a['id'], b['id'])
            self.assertEqual(a['package_digest'], b['package_digest'])
            self.assertEqual(a['body_chars'], 2)
            self.assertEqual(len(a['aliases']), 1)
            target = root / 'skills/category/a/SKILL.md'
            target.write_text('edited', encoding='utf-8')
            new = run('scan')['skills'][0]
            self.assertEqual(new['id'], a['id'])
            self.assertNotEqual(new['package_digest'], a['package_digest'])
            target.unlink()
            (root / 'skills/alias').unlink()
            self.assertEqual(run('scan')['discovered'], 1)
            self.assertEqual(run('report')['skills'][0]['id'], b['id'])


class InventoryState(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / 'profile'
        self.main = self.root / 'skills/nested/example/SKILL.md'
        self.main.parent.mkdir(parents=True)
        self.main.write_bytes(b'---\nname: example\n---\n')
        self.db = self.root / 'skill-manager/state/inventory.sqlite3'

    def run_scan(self, scan=True, root=None):
        return run_inventory(ProfileSelection(None, root or self.root, 'test'), scan)

    def test_standalone_scan_and_report_without_native_imports_or_sockets(self):
        script = '''
import sys
def guard(event, args):
    if event.startswith('socket.') or event == 'subprocess.Popen':
        raise AssertionError(event)
    if event == 'import' and args[0].split('.')[0] in {
        'hermes', 'hermes_cli', 'hermes_constants', 'agent', 'tools', 'model_tools', 'openai'
    }:
        raise AssertionError(args[0])
sys.addaudithook(guard)
sys.path.insert(0, sys.argv.pop(1))
from hermes_skill_manager.cli import main
assert main(['inventory', 'scan', '--root', sys.argv[1], '--json']) == 0
assert main(['inventory', 'report', '--root', sys.argv[1], '--json']) == 0
assert main(['inventory', 'reconcile', '--root', sys.argv[1], '--json']) == 0
assert main(['inventory', 'maintenance', '--root', sys.argv[1], '--json']) == 0
'''
        process = subprocess.run([sys.executable, '-IB', '-c', script, str(ROOT / 'src'),
                                  str(self.root)], capture_output=True, text=True,
                                 env={'HOME': str(self.base), 'PATH': '/usr/bin:/bin'})
        self.assertEqual(process.returncode, 0, process.stderr + process.stdout)

    def test_support_archive_external_and_native_metadata(self):
        support = self.main.parent / 'references' / 'SKILL.md'
        support.parent.mkdir()
        support.write_bytes(b'\xff')
        external = self.base / 'external'
        external.mkdir()
        (external / 'SKILL.md').write_bytes(b'')
        config = self.root / 'config.yaml'
        config.write_text(f'skills:\n  external_dirs:\n  - {external}\n')
        archive = self.root / 'skills/.archive/old'
        archive.mkdir(parents=True)
        (archive / 'SKILL.md').write_bytes(b'old')
        usage = self.root / 'skills/.usage.json'
        usage.write_text('{"example":{"locked":true,"pinned":false,"created_by":"agent"}}')
        manifest = self.root / 'skills/.bundled_manifest'
        manifest.write_text('example:synthetic\n')
        before = {p: p.read_bytes() for p in (usage, config, self.main, support, manifest)}
        result = self.run_scan()
        self.assertEqual(result['status'], 'complete', result)
        rows = {s['source']: s for s in result['skills']}
        self.assertEqual(set(rows), {'archive', 'external', 'profile'})
        self.assertEqual(rows['profile']['supporting_count'], 1)
        self.assertEqual(rows['profile']['supporting_bytes'], 1)
        self.assertEqual(rows['profile']['body_chars'], 0)
        self.assertEqual(rows['profile']['ownership'], 'conflicting')
        self.assertIs(rows['profile']['locked'], True)
        self.assertIs(rows['profile']['pinned'], False)
        self.assertIsNone(rows['archive']['locked'])
        self.assertEqual(rows['external']['main_bytes'], 0)
        self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_partial_retains_baseline_without_following_links_or_fifo(self):
        baseline = self.run_scan()
        outside = self.base / 'outside'
        outside.mkdir()
        (outside / 'SKILL.md').write_bytes(b'outside secret')
        skills = self.root / 'skills'
        (skills / 'escape').symlink_to(outside)
        (skills / 'cycle').symlink_to('.')
        os.mkfifo(self.main.parent / 'pipe')
        self.main.write_bytes(b'\xff')
        partial = self.run_scan()
        self.assertEqual(partial['status'], 'partial')
        self.assertEqual(partial['discovered'], 1)
        self.assertEqual(partial['skills'][0]['parse_status'], 'invalid_utf8')
        self.assertIsNone(partial['skills'][0]['package_bytes'])
        self.assertEqual(partial['last_complete']['skills'], baseline['skills'])
        self.assertNotIn('outside secret', json.dumps(partial))
        skills.rename(self.root / 'moved')
        self.assertEqual(self.run_scan(False), partial)
        self.assertEqual(self.run_scan()['last_complete_scan_id'], baseline['scan_id'])

    def test_atomic_replacement_during_observation_and_location_continuity(self):
        baseline = self.run_scan()

        def replace(fd, name, *args, **kwargs):
            result = read_file(fd, name, *args, **kwargs)
            if name == 'SKILL.md':
                new = self.main.with_suffix('.tmp')
                new.write_bytes(b'replacement')
                new.replace(self.main)
            return result

        with patch('hermes_skill_manager.inventory_scan.read_file', side_effect=replace):
            result = self.run_scan()
        self.assertEqual(result['coverage'], 'partial')
        self.assertIsNone(result['skills'][0]['package_digest'])
        replacement = self.run_scan()['skills'][0]
        self.assertEqual(replacement['id'], baseline['skills'][0]['id'])
        self.assertEqual(replacement['continuity'], 'location-only')
        self.main.parent.rename(self.main.parent.with_name('moved'))
        self.assertNotEqual(self.run_scan()['skills'][0]['id'], replacement['id'])

    def test_transaction_contention_rollback_and_permissions(self):
        baseline = self.run_scan()
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.db.parent.stat().st_mode & 0o777, 0o700)
        with closing(sqlite3.connect(self.db)) as writer, writer:
            writer.execute('BEGIN IMMEDIATE')
            writer.execute('UPDATE scans SET status=?', ('partial',))
            journal = self.db.with_name(self.db.name + '-journal')
            self.assertEqual(journal.stat().st_mode & 0o077, 0)
            self.assertEqual(self.run_scan()['status'], 'error')
            self.assertEqual(self.run_scan(False), baseline)
            writer.rollback()
        with closing(sqlite3.connect(self.db)) as writer, writer:
            writer.execute("CREATE TRIGGER stop BEFORE INSERT ON observations "
                           "BEGIN SELECT RAISE(ABORT, 'synthetic'); END")
        self.assertEqual(self.run_scan()['status'], 'error')
        self.assertEqual(self.run_scan(False), baseline)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM scans').fetchone(), (1,))
        with patch('hermes_skill_manager.inventory.observe', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_scan()
        self.assertEqual(self.run_scan(False), baseline)

    def test_cross_profile_and_unsafe_or_unsupported_storage(self):
        self.run_scan()
        other = self.base / 'other'
        other.mkdir()
        (other / 'skill-manager').symlink_to(self.db.parent.parent)
        self.assertEqual(self.run_scan(root=other)['status'], 'error')
        (other / 'skill-manager').unlink()
        shutil.copytree(self.db.parent.parent, other / 'skill-manager')
        self.assertIn('different profile binding', self.run_scan(False, other)['error'])
        with closing(sqlite3.connect(self.db)) as writer, writer:
            writer.execute('PRAGMA user_version=99')
        self.assertIn('unsupported', self.run_scan()['error'])
        self.db.write_bytes(b'not SQLite')
        self.assertEqual(self.run_scan()['status'], 'error')
        self.assertEqual(self.db.read_bytes(), b'not SQLite')

    def test_moved_profile_during_scan_rolls_back(self):
        initial = self.run_scan()
        moved = self.base / 'moved'

        def swap(root, fd):
            root.rename(moved)
            (root / 'skills').mkdir(parents=True)
            (root / 'skills/SKILL.md').write_bytes(b'other profile')
            actual = observe(root, fd)
            self.assertEqual(actual['skills'][0]['main_digest'], initial['skills'][0]['main_digest'])
            return actual

        with patch('hermes_skill_manager.inventory.observe', side_effect=swap):
            self.assertEqual(self.run_scan()['status'], 'error')
        with closing(sqlite3.connect(moved / self.db.relative_to(self.root))) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM scans').fetchone(), (1,))

    def test_damaged_inventory_not_an_established_baseline(self):
        self.run_scan()
        with closing(sqlite3.connect(self.db)) as writer, writer:
            writer.execute('DELETE FROM observations')
        self.assertIn('inconsistent', self.run_scan(False)['error'])

    def test_corrupt_totals_and_orphan_observations_are_rejected(self):
        self.run_scan()
        with closing(sqlite3.connect(self.db)) as writer, writer:
            original, = writer.execute('SELECT summary FROM scans').fetchone()
            modified = json.loads(original)
            modified['totals']['main_bytes']['observed_sum'] += 1
            writer.execute('UPDATE scans SET summary=?', (json.dumps(modified),))
        self.assertIn('inconsistent inventory', self.run_scan(False)['error'])
        with closing(sqlite3.connect(self.db)) as writer, writer:
            writer.execute('UPDATE scans SET summary=?', (original,))
            writer.execute("INSERT INTO observations VALUES(1,'orphan','{}')")
        self.assertIn('inconsistent package', self.run_scan(False)['error'])

    def test_config_disappearing_after_lookup_is_partial(self):
        config = self.root / 'config.yaml'
        config.write_text('skills: {}\n')

        def vanish(fd, name, *args, **kwargs):
            config.unlink()
            return read_file(fd, name, *args, **kwargs)

        with patch('hermes_skill_manager.inventory_roots.read_file', side_effect=vanish):
            result = self.run_scan()
        self.assertEqual(result['coverage'], 'partial')
        self.assertIn('configured_roots_not_established', {e['reason'] for e in result['errors']})

    def test_unsupported_roots_and_uncertain_protection(self):
        (self.root / 'config.yaml').write_text("'skills':\n  'external_dirs': [/srv/synthetic]\n")
        skills = self.root / 'skills'
        (skills / 'uncertain').symlink_to('missing')
        (skills / '.usage.json').write_text('{"example":{"locked":false,"pinned":false}}')
        result = self.run_scan()
        self.assertEqual(result['coverage'], 'partial')
        self.assertIn('configured_roots_not_established', {e['reason'] for e in result['errors']})
        self.assertIsNone(result['skills'][0]['locked'])
        self.assertIsNone(result['skills'][0]['pinned'])

    def test_malformed_and_oversized_records(self):
        self.main.write_bytes(b'---\nname: demo\n')
        result = observe(self.root)['skills'][0]
        self.assertEqual(result['parse_status'], 'unterminated_frontmatter')
        self.assertIsNone(result['body_chars'])
        self.assertEqual(result['main_bytes'], len(self.main.read_bytes()))
        with self.main.open('wb') as handle:
            handle.truncate(10**8)
        result = observe(self.root)['skills'][0]
        self.assertEqual(result['readability'], 'incomplete')
        self.assertIsNone(result['main_bytes'])
