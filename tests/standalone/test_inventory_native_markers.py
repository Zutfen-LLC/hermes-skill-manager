import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from support import ROOT

sys.path.insert(0, str(ROOT / 'src'))
from hermes_skill_manager.inventory_scan import observe


class InventoryNativeMarkers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'profile'
        self.skills = self.root / 'skills'
        self.skills.mkdir(parents=True)

    def package(self, path, name=None, *, text=None):
        directory = self.skills / path
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'SKILL.md').write_text(
            text if text is not None else f'---\nname: {name}\n---\nbody\n')

    def rows(self, usage, manifest=''):
        (self.skills / '.usage.json').write_text(json.dumps(usage))
        (self.skills / '.bundled_manifest').write_text(manifest)
        before = {p: hashlib.sha256(p.read_bytes()).digest() for p in
                  self.root.parent.rglob('*') if p.is_file() and not p.is_symlink()}
        result = observe(self.root)
        self.assertEqual(result['status'], 'complete', result['errors'])
        self.assertEqual({p: hashlib.sha256(p.read_bytes()).digest() for p in
                          self.root.parent.rglob('*') if p.is_file() and not p.is_symlink()}, before)
        return {str(Path(row['path']).relative_to(self.root.parent)): row for row in result['skills']}

    def markers(self, row, locked, pinned, ownership):
        self.assertIs(row['locked'], locked)
        self.assertIs(row['pinned'], pinned)
        self.assertEqual(row['ownership'], ownership)

    def test_reported_divergent_name(self):
        self.package('folder', 'real-skill')
        row = self.rows({'folder': dict(locked=False, pinned=False, created_by='agent'),
                         'real-skill': dict(locked=True, pinned=True, created_by='installed')})['profile/skills/folder']
        self.assertEqual(row['declared_name'], 'real-skill')
        self.markers(row, True, True, 'installed')

    def test_matching_name_explicit_false_and_absence(self):
        self.package('example', 'example')
        key = 'profile/skills/example'
        self.markers(self.rows({'example': dict(locked=False, pinned=False, created_by='agent')})[key],
                     False, False, 'agent-managed')
        self.markers(self.rows({'example': dict(locked=0)})[key], None, None, 'unknown')

    def test_declared_only_and_unrelated_basename_negatives(self):
        self.package('folder', 'real-skill')
        key = 'profile/skills/folder'
        self.markers(self.rows({'real-skill': dict(locked=False, pinned=True)})[key], False, True, 'unknown')
        self.markers(self.rows({'folder': dict(locked=False, pinned=False, created_by='agent')})[key],
                     None, None, 'unknown')

    def test_uniquely_bound_alternate_positive_cannot_be_erased(self):
        self.package('category/folder', 'real-skill')
        row = self.rows({'real-skill': dict(locked=False, pinned=False),
                         'folder': dict(locked=True, pinned=False),
                         'category/folder': dict(pinned=True)})['profile/skills/category/folder']
        self.markers(row, True, True, 'unknown')

    def test_duplicate_declared_name(self):
        self.package('a', 'a')
        self.package('b', 'a')
        for row in self.rows({'a': dict(locked=True, pinned=False, created_by='agent')}, 'a:hash\n').values():
            self.markers(row, None, None, 'unknown')

    def test_duplicate_basename_in_categories(self):
        self.package('one/folder', 'first')
        self.package('two/folder', 'second')
        rows = self.rows({'folder': dict(locked=True, pinned=True),
                          'first': dict(locked=False, pinned=False),
                          'two/folder': dict(pinned=True)})
        self.markers(rows['profile/skills/one/folder'], None, None, 'unknown')
        self.markers(rows['profile/skills/two/folder'], None, True, 'unknown')

    def test_alias_shadows_declared_name(self):
        self.package('folder', 'alias')
        self.package('target', 'target')
        (self.skills / 'alias').symlink_to('target', target_is_directory=True)
        rows = self.rows({'alias': dict(locked=True, pinned=True, created_by='agent')}, 'alias:hash\n')
        self.assertEqual(rows['profile/skills/target']['aliases'], ['alias'])
        for row in rows.values():
            self.markers(row, None, None, 'unknown')
        self.markers(self.rows({'target': dict(locked=True, pinned=False)})['profile/skills/target'],
                     True, None, 'unknown')

    def test_manifest_uses_declared_name_not_lookup_alias(self):
        self.package('folder', 'real-skill')
        key = 'profile/skills/folder'
        self.markers(self.rows({}, 'real-skill:hash\n')[key], None, None, 'bundled')
        self.markers(self.rows({}, 'folder:hash\n')[key], None, None, 'unknown')

    def test_unique_alias_supplies_only_positive_protection(self):
        self.package('folder', 'real-skill')
        (self.skills / 'alias').symlink_to('folder', target_is_directory=True)
        row = self.rows({'alias': dict(locked=True, pinned=False, created_by='agent')})['profile/skills/folder']
        self.markers(row, True, None, 'unknown')

    def test_missing_malformed_or_unsupported_names_do_not_bind(self):
        for text in (
            'body\n', '---\nname: [example]\n---\n',
            '---\nname: first\nname: second\n---\n',
            '---\nname: late\n' + '# filler\n' * 500 + '---\n',
            '---\n name: other\nname: shadowed\n---\n',
            '---\nname: shadowed\n  continuation\n---\n',
            '---\ndescription: |\n  ---\nname: shadowed\n---\n',
        ):
            with self.subTest(text=text[:80]):
                self.package('item', text=text)
                usage = {key: dict(locked=False, pinned=True, created_by='agent')
                         for key in ('item', 'late', 'shadowed')}
                self.markers(self.rows(usage)['profile/skills/item'], None, None, 'unknown')

    def test_quoted_numeric_name_is_a_string_not_an_unsupported_peer(self):
        self.package('folder', '"123"')
        self.package('example', 'example')
        rows = self.rows({'example': dict(locked=True), '123': dict(pinned=True, created_by='installed')})
        self.markers(rows['profile/skills/example'], True, None, 'unknown')
        self.markers(rows['profile/skills/folder'], None, True, 'installed')

    def test_unsupported_peer_could_hide_a_native_claim(self):
        self.package('example', 'example')
        self.package('other', text='---\n name: example\n---\n')
        row = self.rows({'example': dict(locked=True, pinned=False, created_by='installed')})['profile/skills/example']
        self.markers(row, None, None, 'unknown')

    def test_archive_and_configured_external_do_not_consume_local_records(self):
        self.package('example', 'example')
        self.package('.archive/example', 'example')
        external = self.root.parent / 'external' / 'example'
        external.mkdir(parents=True)
        (external / 'SKILL.md').write_text('---\nname: example\n---\n')
        (self.root / 'config.yaml').write_text(f'skills:\n  external_dirs:\n  - {external.parent}\n')
        rows = self.rows({'example': dict(locked=True, pinned=False, created_by='installed')})
        self.markers(rows['profile/skills/example'], True, False, 'installed')
        self.markers(rows['profile/skills/.archive/example'], None, None, 'unknown')
        self.markers(rows['external/example'], None, None, 'externally-managed')
