"""Synthetic, offline reference diagnostics regressions."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from support import run_cli
from hermes_skill_manager.reference_diagnostics import diagnose
from hermes_skill_manager.proposal_transform import _references


class ReferenceDiagnosticsTests(unittest.TestCase):
    def test_explicit_package_reports_occurrences_without_excerpts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / 'package'
            package.mkdir()
            (package / 'references').mkdir()
            (package / 'references' / 'present.md').write_text('Synthetic document.\n')
            secret = 'SYNTHETIC_PRIVATE_SENTINEL'
            (package / 'SKILL.md').write_text(
                '---\nname: synthetic\n---\n'
                'Read [details](references/present.md).\n'
                'Example: `references/missing-example.md` ' + secret + '\n'
                'Read [missing](references/absent.md).\n')
            result = run_cli(['references', '--package', str(package), '--json'], root)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertNotIn(secret, result.stdout)
            self.assertEqual(report['status'], 'observed')
            classes = {item['classification'] for item in report['occurrences']}
            self.assertTrue({'resolved_dependency', 'apparent_literal_example',
                             'confirmed_missing_target'} <= classes)
            self.assertEqual(len(report['package_digest']), 64)


    def test_contexts_labels_and_nested_relative_destinations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'references').mkdir()
            (root / 'references' / 'present name.md').write_text('ok\n')
            (root / 'references' / 'nested.md').write_text(
                '[encoded](present%20name.md#section)\n'
                '[up](../SKILL.md)\n[escape](../../outside)\n')
            (root / 'SKILL.md').write_text(
                '---\nname: synthetic\n---\n'
                'Read [label][key] and [label again][key].\n'
                '[key]: references/nested.md\n'
                'Example: `references/example.md`\n'
                '```sh\ncat references/command.md\n```\n'
                '[unknown][missing]\n')
            report = diagnose(root)
            self.assertEqual(report['status'], 'observed')
            rows = report['occurrences']
            self.assertEqual(sum(row['syntax'] == 'markdown_label' for row in rows), 3)
            self.assertTrue(any(row['classification'] == 'ambiguous_unbound_label' for row in rows))
            self.assertTrue(any(row['context'] == 'fenced_code' and row['classification'] == 'apparent_literal_example' for row in rows))
            self.assertTrue(any(row['normalized_target'] == 'references/present name.md' and row['classification'] == 'resolved_dependency' for row in rows))
            self.assertTrue(any(row['classification'] == 'unsafe_path' for row in rows))

    def test_code_indexing_label_shape_is_apparent_literal_not_prose_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_text(
                '---\nname: synthetic\n---\n'
                'Evaluate `matrix[row][column]`.\n'
                'See [guide][unknown].\n')
            rows = [r for r in diagnose(root)['occurrences'] if r['syntax'] == 'markdown_label']
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]['context'], 'inline_code')
            self.assertEqual(rows[0]['classification'], 'apparent_literal_example')
            self.assertTrue(rows[0]['checker_would_reject'])
            self.assertEqual(rows[1]['classification'], 'ambiguous_unbound_label')

    def test_four_support_directory_example_patterns(self):
        for directory in ('references', 'templates', 'assets', 'scripts'):
            with self.subTest(directory=directory), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'SKILL.md').write_text(
                    '---\nname: synthetic\n---\n'
                    f'Example: `{directory}/illustrative-file.md`\n')
                report = diagnose(root)
                row = report['occurrences'][0]
                self.assertEqual(row['classification'], 'apparent_literal_example')
                self.assertTrue(row['checker_would_reject'])
                self.assertIn('do not prove author intent', row['uncertainty'])

    def test_inline_code_reference_can_be_real_dependency(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'references').mkdir()
            (root / 'references' / 'existing.md').write_text('synthetic\n')
            (root / 'SKILL.md').write_text(
                '---\nname: synthetic\n---\n'
                'Read `references/existing.md` before proceeding.\n'
                'Read `references/missing.md` before proceeding.\n'
                'Example path: `references/example.md`.\n')
            rows = {item['normalized_target']: item for item in diagnose(root)['occurrences']}
            self.assertEqual(rows['references/existing.md']['classification'], 'resolved_dependency')
            self.assertEqual(rows['references/missing.md']['classification'], 'confirmed_missing_target')
            self.assertEqual(rows['references/example.md']['classification'], 'apparent_literal_example')

    def test_checker_alignment_for_code_literal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = '---\nname: synthetic\n---\nExample: `references/missing.md`\n'
            (root / 'SKILL.md').write_text(body)
            row = diagnose(root)['occurrences'][0]
            self.assertIn('references/missing.md', _references(body, 'SKILL.md'))
            self.assertEqual(row['classification'], 'apparent_literal_example')
            self.assertTrue(row['checker_would_reject'])
            self.assertIn('intent', row['uncertainty'])

    def test_unsafe_duplicate_external_and_unsupported_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_text(
                '---\nname: synthetic\n---\n'
                '[one][dup] [two][dup] [unbound][unknown]\n'
                '[dup]: references/one.md\n[dup]: references/two.md\n'
                '[external](https://example.invalid/path) [fragment](#part)\n'
                '[invalid](references/%FF.md) [escape](../escape.md)\n'
                '[unsupported](file with spaces.md)\n')
            report = diagnose(root)
            self.assertEqual(report['status'], 'observed')
            classes = [row['classification'] for row in report['occurrences']]
            self.assertGreaterEqual(classes.count('ambiguous_unbound_label'), 3)
            self.assertEqual(classes.count('external_or_fragment'), 2)
            self.assertIn('unsafe_path', classes)
            self.assertIn('unsupported_syntax', classes)
            self.assertEqual(report['checker_document_errors']['SKILL.md'], 'unsupported_reference_syntax')

    def test_physical_selection_does_not_assert_name_uniqueness(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            for name in ('first', 'second'):
                package = parent / name
                package.mkdir()
                (package / 'SKILL.md').write_text('---\nname: duplicate\n---\n')
            first = diagnose(parent / 'first')
            second = diagnose(parent / 'second')
            self.assertEqual(first['status'], 'observed')
            self.assertEqual(second['status'], 'observed')
            self.assertNotEqual(first['physical_identity'], second['physical_identity'])
            self.assertEqual(first['package_digest'], second['package_digest'])
            self.assertIn('does not establish native name uniqueness', ' '.join(first['limitations']))

    def test_lone_cr_and_crlf_line_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_bytes(
                b'---\rname: synthetic\r---\r\n'
                b'Example: `references/missing.md`\r'
                b'[next](absent.md)\r')
            rows = diagnose(root)['occurrences']
            self.assertEqual([r['lines'] for r in rows], [[5, 5], [4, 4]])

    def test_nested_mount_is_refused_before_reading_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_text('---\nname: synthetic\n---\n')
            (root / 'references').mkdir()
            from hermes_skill_manager import reference_diagnostics as module
            import builtins
            import io
            real_open = builtins.open
            mountinfo = f'10 1 0:1 / {root}/references rw - ext4 /dev/test rw\n'
            def fake_open(path, *args, **kwargs):
                if str(path) == '/proc/self/mountinfo':
                    return io.StringIO(mountinfo)
                return real_open(path, *args, **kwargs)
            with patch('builtins.open', side_effect=fake_open):
                result = module.diagnose(root)
            self.assertEqual(result['status'], 'rejected')
            self.assertEqual(result['occurrences'], [])

    def test_mount_change_after_enumeration_is_refused_before_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_text('---\nname: synthetic\n---\n')
            from hermes_skill_manager import reference_diagnostics as module
            with patch.object(module, '_nested_mounts', return_value=False), \
                 patch.object(module, '_mount_id', side_effect=[1, 2]), \
                 patch.object(module.os, 'read', side_effect=AssertionError('unexpected content read')):
                result = module.diagnose(root)
            self.assertEqual(result['status'], 'rejected')
            self.assertEqual(result['occurrences'], [])

    def test_non_package_does_not_read_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'not-a-skill').write_text('SYNTHETIC PRIVATE BYTES')
            from hermes_skill_manager import reference_diagnostics as module
            original = module._read_regular
            reads = []
            def record(fd, name, *args, **kwargs):
                reads.append(name)
                return original(fd, name, *args, **kwargs)
            with patch.object(module, '_read_regular', side_effect=record):
                result = module.diagnose(root)
            self.assertEqual(result['status'], 'rejected')
            self.assertNotIn('not-a-skill', reads)

    def test_digest_includes_hidden_file_and_empty_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_text('---\nname: synthetic\n---\n')
            first = diagnose(root)['package_digest']
            (root / '.hidden').write_text('one')
            second = diagnose(root)['package_digest']
            (root / '.hidden').write_text('two')
            third = diagnose(root)['package_digest']
            (root / 'empty').mkdir()
            fourth = diagnose(root)['package_digest']
            self.assertEqual(len({first, second, third, fourth}), 4)

    def test_same_content_new_physical_root_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root, alternate = parent / 'package', parent / 'alternate'
            root.mkdir()
            alternate.mkdir()
            for package in (root, alternate):
                (package / 'SKILL.md').write_text('---\nname: synthetic\n---\n')
            from hermes_skill_manager import reference_diagnostics as module
            original = module._observe
            calls = 0
            def replace(path, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    root.rename(parent / 'old')
                    alternate.rename(root)
                return original(path, **kwargs)
            with patch.object(module, '_observe', side_effect=replace):
                result = module.diagnose(root)
            self.assertEqual(result['status'], 'rejected')
            self.assertEqual(result['occurrences'], [])

    def test_symlink_escape_and_source_drift_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'package'
            root.mkdir()
            (root / 'SKILL.md').write_text('---\nname: synthetic\n---\n[link](references/outside)\n')
            (root / 'references').mkdir()
            (root / 'references' / 'outside').symlink_to('/etc/passwd')
            report = diagnose(root)
            self.assertEqual(report['status'], 'observed')
            self.assertEqual(report['occurrences'][0]['classification'], 'unsafe_path')
            from hermes_skill_manager import reference_diagnostics as module
            original = module._observe
            calls = 0
            def mutate(path, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    (root / 'SKILL.md').write_text('---\nname: synthetic\n---\nchanged\n')
                return original(path, **kwargs)
            with patch.object(module, '_observe', side_effect=mutate):
                changed = module.diagnose(root)
            self.assertEqual(changed['status'], 'rejected')
            self.assertEqual(changed['occurrences'], [])

    def test_code_delimiters_and_fence_closing_require_the_right_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_text(
                'Example: ``references/literal.md``\n'
                '~~~sh\n~~~ not a closing fence\ncat scripts/in-fence.sh\n~~~\n'
                'Read ``references/required.md`` before continuing.\n\n'
                'Example: ``a multiline\nreferences/wrapped.md``\n\n'
                '    cat scripts/indented.sh\n\n'
                'Example: `references/other.md`. Now read `references/also-required.md`.\n'
                'Read `references/path with spaces.md`.\n')
            rows = {r['normalized_target']: r for r in diagnose(root)['occurrences']}
            for name, context in [('references/literal.md', 'inline_code'),
                                  ('scripts/in-fence.sh', 'fenced_code'),
                                  ('references/wrapped.md', 'inline_code'),
                                  ('scripts/indented.sh', 'indented_code')]:
                with self.subTest(name=name):
                    self.assertEqual(rows[name]['context'], context)
                    self.assertEqual(rows[name]['classification'], 'apparent_literal_example')
            self.assertEqual(rows['references/required.md']['classification'], 'confirmed_missing_target')
            self.assertEqual(rows['references/also-required.md']['classification'], 'confirmed_missing_target')
            self.assertEqual(rows[None]['classification'], 'unsupported_syntax')

    def test_code_definitions_do_not_bind_or_poison_prose_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'present.md').write_text('synthetic\n')
            (root / 'SKILL.md').write_text(
                '[kept]: present.md\n'
                '```md\n[kept]: missing.md\n[fake]: present.md\n```\n'
                '[good][kept]\n[unbound][fake]\n[unknown][never-defined]\n')
            rows = {r['lines'][0]: r for r in diagnose(root)['occurrences'] if r['syntax'] == 'markdown_label'}
            self.assertEqual(rows[6]['classification'], 'resolved_dependency')
            self.assertIsNone(rows[6]['checker_would_reject'])  # parser aborted on different occurrences
            self.assertEqual(rows[7]['classification'], 'ambiguous_unbound_label')
            self.assertIsNone(rows[7]['checker_would_reject'])  # raw checker saw a fenced definition
            self.assertTrue(rows[8]['checker_would_reject'])

    def test_path_components_are_checked_before_folding_parent_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / 'package'
            root.mkdir()
            (root / 'present.md').write_text('synthetic\n')
            (root / 'real').mkdir()
            (parent / 'elsewhere').mkdir()
            (root / 'alias').symlink_to(parent / 'elsewhere', target_is_directory=True)
            (root / 'SKILL.md').write_text(
                '[unsafe](alias/../present.md)\n[encoded](alias/%2e%2e/present.md)\n'
                '[missing-parent](absent/../present.md)\n[ok](real/../present.md)\n')
            rows = {r['lines'][0]: r for r in diagnose(root)['occurrences']}
            for line in (1, 2):
                self.assertEqual(rows[line]['classification'], 'unsafe_path')
                self.assertIsNone(rows[line]['normalized_target'])
                self.assertFalse(rows[line]['checker_would_reject'])
            self.assertEqual(rows[3]['classification'], 'unsupported_syntax')
            self.assertEqual(rows[4]['classification'], 'resolved_dependency')

    def test_identical_same_line_mentions_have_separate_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_bytes(b'\xef\xbb\xbfExample: `references/a.md`, `references/a.md`.\r\n')
            rows = diagnose(root)['occurrences']
            self.assertEqual([r['lines'] for r in rows], [[1, 1], [1, 1]])
            self.assertEqual([r.get('character_range') for r in rows], [[10, 25], [29, 44]])

    def test_undecodable_document_warns_in_human_and_json_and_is_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'SKILL.md').write_text('Read [guide](guide.md).\n')
            (root / 'guide.md').write_bytes(b'\xff PRIVATE_CANARY\n')
            for fmt in ([], ['--json']):
                with self.subTest(fmt=fmt):
                    run = run_cli(['references', '--package', str(root), *fmt], root)
                    self.assertEqual(run.returncode, 3, run.stdout)
                    self.assertIn('guide.md', run.stdout)
                    self.assertIn('unsupported_encoding', run.stdout)
                    self.assertIn('partial', run.stdout)
                    self.assertNotIn('PRIVATE_CANARY', run.stdout)

    def test_moved_child_descriptor_cannot_admit_a_new_out_of_scope_read(self):
        from hermes_skill_manager import reference_diagnostics as module
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / 'package'
            nested = root / 'references'
            nested.mkdir(parents=True)
            (root / 'SKILL.md').write_text('synthetic\n')
            sentinel = b'only read this while still in the package\n'
            (nested / 'guide.md').write_bytes(sentinel)
            original = module._read_regular
            original_read = os.read
            moved = False
            reads = []

            def move_before_read(fd, name, *args):
                nonlocal moved
                if Path(name).name == 'guide.md':
                    nested.rename(parent / 'moved-away')
                    moved = True
                return original(fd, name, *args)

            def record(fd, count):
                chunk = original_read(fd, count)
                if moved:
                    reads.append(chunk)
                return chunk

            with patch.object(module, '_read_regular', side_effect=move_before_read), \
                 patch.object(module.os, 'read', side_effect=record):
                report = module.diagnose(root)
            self.assertTrue(moved)
            self.assertNotIn(sentinel, reads)
            self.assertEqual(report['status'], 'rejected')
            self.assertEqual(report['occurrences'], [])

    def test_final_check_refuses_edit_after_file_was_read_in_second_walk(self):
        from hermes_skill_manager import reference_diagnostics as module
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = root / 'SKILL.md'
            main.write_text('Read [guide](guide.md).\n')
            (root / 'guide.md').write_text('synthetic\n')
            original = module._read_regular
            guide_reads = 0

            def change_already_read_file(fd, name, *args):
                nonlocal guide_reads
                result = original(fd, name, *args)
                if Path(name).name == 'guide.md':
                    guide_reads += 1
                    if guide_reads == 2:
                        st = main.stat()
                        main.write_text('Read [Guide](guide.md).\n')
                        os.utime(main, ns=(st.st_atime_ns, st.st_mtime_ns))
                return result

            with patch.object(module, '_read_regular', side_effect=change_already_read_file):
                report = module.diagnose(root)
            self.assertEqual(guide_reads, 2)
            self.assertEqual(report['status'], 'rejected')
            self.assertNotIn('package_digest', report)

    def test_aliased_regular_file_is_not_read(self):
        from hermes_skill_manager import reference_diagnostics as module
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / 'package'
            root.mkdir()
            outside = parent / 'outside.md'
            outside.write_text('synthetic outside bytes\n')
            (root / 'SKILL.md').hardlink_to(outside)
            with patch.object(module.os, 'read', side_effect=AssertionError('unexpected content read')):
                self.assertEqual(module.diagnose(root)['status'], 'rejected')


if __name__ == '__main__':
    unittest.main()
