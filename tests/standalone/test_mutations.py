"""Mutation boundaries, using only synthetic homes."""
import os
import py_compile
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from support import run_cli, snapshot
from hermes_skill_manager import adapter


class MutationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.base = self.home / '.hermes'
        self.root = self.base / 'profiles' / 'demo'
        self.root.mkdir(parents=True)
        self.marker = self.root / 'config.yaml'
        self.marker.touch()
        self.dest = adapter.adapter_install_path(self.root)

    def refused(self, args, env=None):
        before = snapshot(self.home)
        result = run_cli(['adapter', *args], self.home, env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(snapshot(self.home), before)

    def test_profile_routes(self):
        (self.base / 'active_profile').write_text('demo')
        deleted = self.root.parent / '.deleted'
        deleted.mkdir()
        tomb = deleted / 'demo'
        tomb.touch()
        routes = [(['--profile', 'demo'], {}), ([], {}),
                  ([], {'HERMES_HOME': str(self.root)}),
                  (['--root', str(self.root)], {'HERMES_HOME': str(self.home / 'other')})]
        for reason in ('deleted', 'missing', 'indeterminate'):
            if reason == 'missing':
                tomb.unlink()
                self.marker.unlink()
            if reason == 'indeterminate':
                self.marker.touch()
                deleted.rmdir()
                deleted.touch()
            for args, env in routes:
                for op in ('install', 'remove'):
                    with self.subTest(reason=reason, args=args, env=env, op=op):
                        self.refused([op, *args], env)

    def test_relative_named_root(self):
        adapter.install_adapter(self.root)
        self.marker.unlink()
        before = snapshot(self.home)
        with chdir(self.root.parent):
            for operation in (adapter.install_adapter, adapter.remove_adapter):
                with self.subTest(operation=operation.__name__), self.assertRaises(adapter.AdapterOperationError):
                    operation(Path('demo'))
        self.assertEqual(snapshot(self.home), before)

    def test_impostor_cache(self):
        _, path = adapter.install_adapter(self.root)
        py_compile.compile(str(path / '__init__.py'), doraise=True)
        cached, = (path / '__pycache__').iterdir()
        cached.write_bytes(cached.read_bytes()[:16] + b'user data')
        for args in (['install', '--force'], ['remove']):
            with self.subTest(args=args):
                self.refused([*args, '--profile', 'demo'])

    def test_aliases(self):
        adapter.install_adapter(self.root)
        for alias in (self.root.parent / 'alias', self.home / 'alias'):
            alias.symlink_to(self.root)
            for op in ('install', 'remove'):
                with self.subTest(alias=alias, op=op):
                    self.refused([op, '--root', str(alias)])
        self.refused(['install', '--profile', 'alias'])

    def test_valid_roots_and_runtime_cache(self):
        for root in (self.root, self.home / 'custom'):
            root.mkdir(exist_ok=True)
            status, path = adapter.install_adapter(root)
            self.assertEqual(status, 'installed')
            py_compile.compile(str(path / '__init__.py'), doraise=True)
            self.assertEqual(adapter.install_adapter(root)[0], 'already-installed')
            self.assertEqual(adapter.remove_adapter(root)[0], 'removed')
            self.assertFalse(path.exists())

    def test_ambiguous(self):
        for kind in ('foreign', 'name-only', 'extra', 'directory', 'symlink',
                     'modified', 'cache', 'incomplete', 'destination-link'):
            root = self.home / kind
            root.mkdir()
            _, path = adapter.install_adapter(root)
            manifest = path / 'plugin.yaml'
            code = path / 'notifications.py'
            if kind in ('foreign', 'name-only'):
                manifest.write_text('name: ' + ('foreign' if kind == 'foreign' else adapter.ADAPTER_NAME))
                (path / 'notes.txt').write_text('keep')
            elif kind == 'extra':
                (path / 'notes.txt').write_text('keep')
            elif kind == 'directory':
                (path / 'data').mkdir()
            elif kind == 'symlink':
                code.unlink()
                code.symlink_to(self.marker)
            elif kind == 'modified':
                code.write_text('user code')
            elif kind == 'cache':
                (path / '__pycache__').mkdir()
                (path / '__pycache__' / 'notes.pyc').touch()
            elif kind == 'incomplete':
                code.unlink()
            else:
                path.rename(root / 'original')
                path.symlink_to(root / 'original')
            for args in (['install', '--force'], ['remove']):
                with self.subTest(kind=kind, args=args):
                    self.refused([*args, '--root', str(root)])

    def test_recovery(self):
        replace = os.replace
        for failure in ('publish', 'rollback', 'occupied'):
            root = self.home / failure
            root.mkdir()
            _, path = adapter.install_adapter(root)
            manifest = path / 'plugin.yaml'
            manifest.write_text(manifest.read_text().replace('0.1.0', '0.1.1'))
            before = snapshot(path)

            def inject(src, dst):
                if dst == path and ('install-' in src.name or failure == 'rollback'):
                    if failure == 'occupied':
                        path.mkdir()
                        (path / 'notes').write_text('keep')
                    raise OSError('injected')
                return replace(src, dst)

            with patch.object(os, 'replace', inject), self.assertRaises(adapter.AdapterOperationError) as error:
                adapter.install_adapter(root, force=True)
            if failure == 'occupied':
                self.assertEqual((path / 'notes').read_text(), 'keep')
            if failure != 'publish':
                backup, = path.parent.glob('.hsm-adapter-backup-*')
                self.assertIn(str(backup), str(error.exception))
                self.assertEqual(snapshot(backup), before)
            else:
                self.assertEqual(snapshot(path), before)
