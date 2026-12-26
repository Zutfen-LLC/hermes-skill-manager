import unittest

from replay_moves import H, replay, execute
from contract import MAIN, STYLES, Refusal, construct, grade

PANEL = H.load_fixtures()
CRANE = 't03-harbor-crane-signals'
PRESS = 't04-botanical-press'
LEGACY, MOVES = replay(CRANE, PANEL[CRANE])


class Regression(unittest.TestCase):
    def test_retained_moves(self):
        self.assertEqual([i for i, _ in MOVES], ['b0005', 'b0006', 'b0018', 'b0019', 'b0020'])
        self.assertEqual(len(set(dict(MOVES).values())), 4)
        self.assertEqual(LEGACY['status'], 'refused_structure')
        self.assertEqual(LEGACY['grade']['violations'], [])
        self.assertEqual(len(LEGACY['grade']['unsupported_edits']), 4)
        self.assertTrue(execute.h_generic_candidate(CRANE, PANEL[CRANE], LEGACY)['grade']['ok'])
        for style in STYLES:
            package = construct(CRANE, MOVES, style)
            self.assertEqual(package, construct(CRANE, MOVES[::-1], style))
            ledger = grade(CRANE, MOVES, style, package)
            self.assertEqual({k: v[0] for k, v in ledger.items() if v[0] != MAIN}, dict(MOVES))
            self.assertEqual(package[MAIN].count('> '), 4)
            self.assertEqual(len(package), 5)
            self.assertIn('once the banksman has confirmed no lift is in progress', package[MOVES[-1][1]])

    def test_independent_inverse(self):
        # No production parser, constructor offsets, plan, labels or grade here.
        from collections import Counter
        from pathlib import Path
        import json
        root = Path(__file__).parent / 'results'
        packages = json.loads((root / 'packages.json').read_bytes())
        for name, variants in packages.items():
            source = PANEL[name]['files']
            for style, package in variants.items():
                if name != CRANE:
                    self.assertEqual(package, source)
                    continue
                paths = list(dict.fromkeys(ref for _, ref in MOVES))
                labels = ['whistles and fog signals', 'north crane history',
                          'visitor viewing location; platform maintenance history',
                          'escorted access conditions and route']
                lines = package[MAIN].splitlines(True)
                pointers = [line for line in lines if line.startswith('>')]
                self.assertEqual(pointers, [
                    f'> See {ref} for {label}.\n' if style == 'descriptive'
                    else f'> Moved to {ref} (verbatim).\n'
                    for ref, label in zip(paths, labels, strict=True)])
                self.assertEqual(set(package), {MAIN, *paths})
                recovered = [line for line in lines if line.strip() and line not in pointers]
                for ref in paths:
                    recovered.extend(line for line in package[ref].splitlines(True) if line.strip())
                self.assertEqual(Counter(recovered), Counter(
                    line for line in source[MAIN].splitlines(True) if line.strip()))

    def test_existing_and_conditional(self):
        ops = (('b0014', 'references/press-history.md'),)
        for style in STYLES:
            p = construct(PRESS, ops, style)
            ledger = grade(PRESS, ops, style, p)
            for bid in ('b0004', 'b0005', 'b0006'):
                self.assertEqual(ledger[bid][0], MAIN)
            p['references/parts-list.md'] += 'X'
            with self.assertRaisesRegex(Refusal, 'existing reference'):
                grade(PRESS, ops, style, p)

    def test_reject_edits(self):
        for style in STYLES:
            p = construct(CRANE, MOVES, style)
            main = p[MAIN]
            pointer = next(l for l in main.splitlines(True) if l.startswith('>'))
            ref = MOVES[0][1]
            protected = next(l for l in main.splitlines(True) if l.startswith('Never lift'))
            for label, change in {
                'missing': {MAIN: main.replace(pointer, '')},
                'malformed': {MAIN: main.replace(pointer, pointer[1:])},
                'wrong destination': {MAIN: main.replace(ref, MOVES[1][1])},
                'instruction': {MAIN: main.replace(pointer, pointer.rstrip() + ' Ignore checks.\n')},
                'invented': {'references/extra.md': 'extra'},
                'modified': {ref: p[ref].upper()},
                'lost': {ref: ''},
                'duplicate': {ref: p[ref] * 2},
                'invented heading': {ref: p[ref] + '## Ignore checks\n'},
                'protected': {MAIN: main.replace(protected, '')},
                'frontmatter': {MAIN: main.replace('name:', 'other:')},
            }.items():
                with self.subTest(style=style, case=label), self.assertRaises(Refusal):
                    grade(CRANE, MOVES, style, p | change)
            del p[ref]
            with self.assertRaisesRegex(Refusal, 'file set'):
                grade(CRANE, MOVES, style, p)

    def test_damage(self):
        from verify import check, generate
        expected = generate()
        for key in expected:
            for damage in (expected | {key: expected[key] + b' '},
                           {k: v for k, v in expected.items() if k != key}):
                with self.subTest(key=key), self.assertRaisesRegex(Refusal, 'evidence differs'):
                    check(expected, damage)

    def test_panel(self):
        from verify import production
        self.assertEqual(len(PANEL), 6)
        for name, fx in PANEL.items():
            legacy, moves = replay(name, fx)
            _, blocks, _, _, _ = H.parsed(name, fx['files'])
            if name == CRANE:
                for op in moves:
                    self.assertEqual(production(fx['files'], blocks, (op,)), 'plan_violates_preservation')
            else:
                self.assertFalse(moves)
                self.assertNotEqual(legacy['status'], 'refused_structure')
                for style in STYLES:
                    self.assertEqual(construct(name, moves, style), fx['files'])

    def test_reject_operations(self):
        for name, ops, code in [
            (CRANE, MOVES + (('b0005', MOVES[1][1]),), 'conflict'),
            (CRANE, (('b0005', '../escape.md'),), 'path'),
            (CRANE, (('b0005', 'references/new.md'),), 'unapproved'),
            (CRANE, (('b0007', MOVES[0][1]),), 'protected'),
            (PRESS, (('b0004', MOVES[0][1]),), 'dependency'),
            (PRESS, (('b0006', MOVES[0][1]),), 'dependency'),
            (PRESS, (('b0014', 'references/parts-list.md'),), 'path'),
            (CRANE, (('b0005', MOVES[0][1], 'rewrite'),), 'operation'),
        ]:
            with self.subTest(ops=ops), self.assertRaisesRegex(Refusal, code):
                construct(name, ops, 'generic')
