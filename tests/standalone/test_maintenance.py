from contextlib import closing
from hashlib import sha256
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from support import ROOT

from schema_fixtures import create_schema1_database

sys.path.insert(0, str(ROOT / 'src'))
from hermes_skill_manager import maintenance as m
from hermes_skill_manager.adapter_plugin.notifications import Notification, NotificationBoundary
from hermes_skill_manager.inventory import run_inventory
from hermes_skill_manager.profiles import ProfileSelection


class Assessment(unittest.TestCase):
    def test_boundaries_and_configuration(self):
        _, growth = m.comparison({}, {}, None, None, 'insufficient_history')
        for i, limit in enumerate(m.THRESHOLDS):
            self.assertEqual(m.assess({'body_chars': limit - 1}, growth, m.THRESHOLDS, 1, 1)['band'], m.BANDS[i])
            self.assertEqual(m.assess({'body_chars': limit}, growth, m.THRESHOLDS, 1, 1)['band'], m.BANDS[i + 1])
        for values in ((2, (1, 2, 2, 3), 1, 1), (1, m.THRESHOLDS, 1, 1),
                       (2, m.THRESHOLDS, float('nan'), 1), (2, m.THRESHOLDS, 0, 1)):
            with self.assertRaises(ValueError):
                m.validate_policy(*values)

    def test_rates_zero_baseline_and_clock(self):
        before = '2026-01-01T00:00:00+00:00'
        days, growth = m.comparison({'body_chars': 4500, 'supporting_bytes': 4},
                                    {'body_chars': 1500, 'supporting_bytes': 0},
                                    before, '2026-01-02T12:00:00+00:00')
        self.assertEqual(days, 1.5)
        self.assertEqual(growth['body_chars']['percent'], 200)
        self.assertEqual(growth['body_chars']['per_day'], 2000)
        self.assertEqual(growth['supporting_bytes']['reason'], 'zero_baseline')
        self.assertEqual(growth['supporting_bytes']['per_day'], 4 / 1.5)
        self.assertIsNone(growth['supporting_bytes']['percent'])
        self.assertEqual(growth['main_bytes']['reason'], 'unknown_measurement')
        _, growth = m.comparison({'body_chars': 2}, {'body_chars': 1}, before, before)
        self.assertEqual(growth['body_chars']['delta'], 1)
        self.assertIsNone(growth['body_chars']['per_day'])
        self.assertEqual(growth['body_chars']['rate_reason'], 'nonpositive_elapsed')

    def test_heuristic_limits_and_normalization(self):
        paragraph = 'This is a distinctive procedural paragraph for maintainers.'
        summary = m.analyze(paragraph + '\n\n' + paragraph.upper().replace(' ', '  ') +
                            '\n\n### Incident report\n' + 'x' * m.ANALYSIS_LIMIT + '\n### Session report\n')
        self.assertEqual(summary, dict(repeated_paragraphs=1, incident_like_lines=1,
                                      sample_chars=m.ANALYSIS_LIMIT, truncated=True))


class StoredPreview(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.skills = self.root / 'skills'
        self.skills.mkdir()
        self.db = self.root / 'skill-manager/state/inventory.sqlite3'

    def write(self, name, body):
        path = self.skills / name / 'SKILL.md'
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(body.encode() if isinstance(body, str) else body)
        return path

    def scan(self, day, limit=90):
        with patch('hermes_skill_manager.inventory_scan.utcnow', return_value=f'2026-01-{day:02}T00:00:00+00:00'):
            return run_inventory(ProfileSelection(None, self.root, 'test'), True, retention=limit)

    def report(self, location=None):
        with patch('hermes_skill_manager.inventory.observe', side_effect=AssertionError('report scanned')):
            return run_inventory(ProfileSelection(None, self.root, 'test'), False, assessment=True, location=location)

    def hashes(self):
        return {p.relative_to(self.root): sha256(p.read_bytes()).hexdigest()
                for p in self.skills.rglob('*') if p.is_file()}

    def test_preview_below_first_band_native_hashes_and_privacy(self):
        secret = 'Synthetic sensitive procedural prose not permitted in SQLite.'
        self.write('rapid', 'é' * 1000)
        self.write('tie-b', 'b' * 16000)
        self.write('tie-a', 'a' * 16000)
        (self.skills / '.usage.json').write_text('{}')
        before = self.hashes()
        self.assertEqual(self.scan(1)['status'], 'complete')
        self.assertEqual(self.report()['comparison_limit'], 'insufficient_history')
        self.assertEqual(before, self.hashes())
        path = self.write('rapid', (secret + '\n\n') * 2 + '## Incident synthetic\n' + 'é' * 4000)
        before = self.hashes()
        self.assertEqual(self.scan(3)['status'], 'complete')
        report = self.report()
        self.assertEqual([Path(r['path']).name for r in report['candidates']], ['tie-a', 'tie-b', 'rapid'])
        rapid = report['candidates'][-1]
        self.assertEqual(rapid['band'], 'normal')
        self.assertEqual(rapid['change'], 'changed')
        self.assertEqual(report['candidates'][0]['change'], 'unchanged')
        self.assertEqual(rapid['growth']['body_chars']['per_day'], (rapid['body_chars'] - 1000) / 2)
        self.assertEqual({f['code'] for f in rapid['flags']}, {'rapid_absolute_growth',
                         'rapid_proportional_growth', 'repeated_paragraphs', 'incident_like_lines', 'main_dominates_growth'})
        self.assertEqual(len(self.report(rapid['id'])['history']), 2)
        self.assertEqual(before, self.hashes())
        self.assertNotIn(secret.encode(), self.db.read_bytes())
        self.assertNotIn(b'Incident synthetic', self.db.read_bytes())
        (path.parent / 'support.txt').write_bytes(b'x' * 10000)
        self.write('rapid', path.read_text() + 'x' * 1500)
        self.scan(4)
        changed = self.report(rapid['id'])['locations'][0]
        self.assertNotIn('main_dominates_growth', {f['code'] for f in changed['flags']})

    def test_partial_scope_bounded_retention_and_location_reuse(self):
        path = self.write('a', 'test')
        self.scan(1, 2)
        original = self.report()['locations'][0]['id']
        self.scan(2, 2)
        path.unlink()
        self.write('bad', b'\xff')
        for day in range(3, 7):
            self.assertEqual(self.scan(day, 2)['status'], 'partial')
        report = self.report()
        self.assertEqual(report['last_complete']['scan_id'], 2)
        self.assertEqual(report['comparison_limit'], 'incomplete_observation')
        self.assertEqual(report['no_longer_observed'], [])
        self.assertIsNone(report['locations'][0]['analysis'])
        self.assertEqual([r['scan_id'] for r in report['history']], [6, 5, 2, 1])
        shutil.rmtree(self.skills)
        self.assertEqual(self.scan(7, 2)['status'], 'partial')
        self.skills.mkdir()
        self.scan(8, 2)
        self.assertEqual(self.report()['no_longer_observed'][0]['id'], original)
        self.write('a', 'different occupant')
        self.scan(9, 2)
        row = self.report()['locations'][0]
        self.assertEqual((row['id'], row['change']), (original, 'newly_observed'))
        self.assertIsNone(row['growth']['body_chars']['delta'])
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('SELECT id FROM packages').fetchall(), [(original,)])

    def test_incompatible_roots_do_not_imply_disappearance(self):
        self.write('first', 'hi')
        self.scan(1)
        with tempfile.TemporaryDirectory() as external:
            (self.root / 'config.yaml').write_text(f'skills:\n  external_dirs: [{external}]\n')
            (self.skills / 'first/SKILL.md').unlink()
            self.assertEqual(self.scan(2)['status'], 'complete')
            report = self.report()
            self.assertEqual(report['comparison_limit'], 'incompatible_scope')
            self.assertEqual(report['no_longer_observed'], [])

    def test_busy_and_rollback_while_lossy_adapter_is_active(self):
        self.write('a', 'one')
        self.scan(1, 2)
        self.scan(2, 2)
        hint = Notification(kind='skill_lifecycle', action='patched')
        def fail(_):
            raise RuntimeError('synthetic adapter failure')
        boundary = NotificationBoundary(2, fail)
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            # Replays, duplicates, out-of-order success and overflow have no storage effect.
            for event in (hint, Notification(kind='tool_activity', status='success'), hint, hint):
                boundary.emit(event)
            self.assertEqual(boundary.stats()['dropped'], 2)
            self.assertEqual(boundary.stats()['consumer_errors'], 4)
            self.assertEqual(self.scan(3, 2)['status'], 'error')
            writer.rollback()
            writer.execute("CREATE TRIGGER abort_prune BEFORE DELETE ON scans "
                           "BEGIN SELECT RAISE(ABORT, 'synthetic'); END")
            writer.commit()
        self.assertEqual(self.scan(4, 2)['status'], 'error')
        self.assertEqual([r['scan_id'] for r in self.report()['history']], [2, 1])
        self.assertEqual(self.report()['locations'][0]['change'], 'unchanged')

    def test_old_version_one_rows_need_no_rewrite(self):
        self.write('a', 'legacy')
        create_schema1_database(self.root)
        self.scan(1)
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("UPDATE observations SET detail=json_remove(detail, '$.analysis')")
        old_hash = sha256(self.db.read_bytes()).digest()
        legacy = self.report()
        self.assertNotIn('analysis', legacy['locations'][0])
        self.assertEqual(old_hash, sha256(self.db.read_bytes()).digest())
        self.write('a', 'legacy and new')
        self.scan(2)
        report = self.report()
        self.assertEqual(report['schema_version'], 1)
        self.assertEqual(report['locations'][0]['growth']['body_chars']['delta'], 8)
        self.assertEqual(len(report['history']), 2)
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone(), (1,))

    def test_staged_success_approval_replay_and_invisible_changes(self):
        self.write('a', 'before')
        self.scan(1)
        staged = self.root / 'approval-staging.md'
        staged.write_text('persist only after approval')
        queue = NotificationBoundary(1)
        queue.emit(Notification(kind='tool_activity', status='success'))
        self.scan(2)
        self.assertEqual(self.report()['locations'][0]['change'], 'unchanged')
        self.write('a', staged.read_text())
        approval = Notification(kind='skill_lifecycle', action='patched')
        queue.emit(approval)
        queue.emit(approval)
        self.scan(3)
        self.assertEqual(self.report()['locations'][0]['change'], 'changed')
        self.scan(4)
        self.assertEqual(self.report()['locations'][0]['change'], 'unchanged')
        # Restart loses hints; archive/move has no semantic join to the old ID.
        self.assertEqual(len(NotificationBoundary(1).recent()), 0)
        (self.skills / '.archive').mkdir()
        (self.skills / 'a').rename(self.skills / '.archive/a')
        self.scan(5)
        current = self.report()
        self.assertEqual(current['locations'][0]['change'], 'newly_observed')
        self.assertNotEqual(current['locations'][0]['id'], current['no_longer_observed'][0]['id'])

    def test_inconsistent_older_history_cannot_establish_absence(self):
        self.write('a', 'test')
        for day in (1, 2, 3):
            self.assertEqual(self.scan(day)['status'], 'complete')
        location = self.report()['locations'][0]['id']
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('DELETE FROM observations WHERE scan_id=1')
        report = self.report(location)
        self.assertEqual(report['status'], 'error')
        self.assertIn('inconsistent inventory snapshot', report['error'])
