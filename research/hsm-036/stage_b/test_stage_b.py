import json
from pathlib import Path
import tempfile
import unittest

import stage_b as b


class Qualification(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'stage-b.jsonl'
        self.frozen = b.load()
        self.rid = 'HSM036B.A.s01.1'
        self.reply = b.control(self.rid, self.frozen)

    def score(self):
        return b.score(self.reply, self.frozen['s01'])

    def test_layers(self):
        self.assertEqual(self.score()['stage'], 'usable')
        for modification, stage in [('truncated', 'completion'), ('exhausted', 'completion'),
                                    ('malformed', 'schema'), ('missing', 'coverage'),
                                    ('duplicate', 'coverage'), ('unknown', 'coverage'),
                                    ('uncertainty', 'schema'), ('reference', 'structure'),
                                    ('no_evidence', 'schema'), ('semantic', 'semantic')]:
            with self.subTest(modification=modification):
                self.reply = b.control(self.rid, self.frozen, modification)
                self.assertEqual(self.score()['stage'], stage)

    def test_extra_bad_fields_and_conflicting_operations(self):
        rid = 'HSM036B.C.s01.1'
        reply = b.control(rid, self.frozen)
        choice = reply['body']['choices'][0]['message']
        d = json.loads(choice['content'])
        row = next(r for r in d['movable'] if r['block_id'] == 'b01')
        row.update(verdict='relocate', reference=self.frozen['s01']['movable']['b01'])
        choice['content'] = json.dumps(d)
        self.assertEqual(b.score(reply, self.frozen['s01'])['stage'], 'structure')
        choice['content'] = '{"pairs":[],"pairs":[],"movable":[]}'
        self.assertEqual(b.score(reply, self.frozen['s01'])['stage'], 'schema')

    def test_no_dispatch_in_any_state(self):
        for receipt in (None, {}, b.mock_receipt()):
            for route in ('/experiment/chat', '/anthropic/v1/messages', '/status'):
                broker = b.Broker(self.path, {self.rid: self.reply}, receipt)
                with self.assertRaises(PermissionError):
                    broker.dispatch(route, self.rid)
        self.assertFalse(self.path.exists())

    def test_admission_and_frozen_parameters(self):
        request = b.request(self.rid, self.frozen)
        for receipt in (None, {}, {**b.mock_receipt(), 'mode': 'live'}):
            with self.assertRaises(PermissionError):
                b.Broker(self.path, {self.rid: self.reply}, receipt).simulate(self.rid, request)
        self.assertFalse(self.path.exists())
        for overlay in ({'reasoning': {'max_tokens': 128}}, {'max_tokens': 4096}, {'model': 'muse'},
                        {'provider': {'only': ['other']}}, {'response_format': {'type': 'text'}}):
            with self.assertRaises(PermissionError):
                b.Broker(self.path, {self.rid: self.reply}, b.mock_receipt()).simulate(self.rid, request | overlay)
        self.assertFalse(self.path.exists())

    def test_budget_restart_no_retry(self):
        self.assertEqual(b.Broker(self.path, {self.rid: self.reply}, b.mock_receipt()).simulate(self.rid)['stage'], 'usable')
        original = self.path.read_bytes()
        broker = b.Broker(self.path, {self.rid: self.reply}, b.mock_receipt())
        with self.assertRaises(PermissionError):
            broker.simulate(self.rid)
        self.assertEqual(self.path.read_bytes(), original)
        rid = 'HSM036B.B.s01.1'
        with self.assertRaises(PermissionError):
            b.Broker(self.path, {rid: b.control(rid, self.frozen)}, b.mock_receipt(), budget=1).simulate(rid)
        self.assertEqual(b.events(self.path)[-1]['type'], 'halt')
        with self.assertRaises(PermissionError):
            broker.simulate(rid)

    def test_provider_usage_and_interruption_persist(self):
        for variant in ('provider', 'usage', 'transport', 'missing_reply', 'none_ignored'):
            with self.subTest(variant=variant):
                path = self.path.with_name(variant)
                rid = 'HSM036B.D.s01.1' if variant == 'none_ignored' else self.rid
                tape = {} if variant == 'missing_reply' else {rid: b.control(rid, self.frozen, variant)}
                broker = b.Broker(path, tape, b.mock_receipt())
                self.assertNotEqual(broker.simulate(rid)['stage'], 'usable')
                self.assertEqual([e['type'] for e in b.events(path)], ['reserve', 'settle', 'halt'])
                with self.assertRaises(PermissionError):
                    b.Broker(path, tape, b.mock_receipt()).simulate(rid)

    def test_evidence_and_replay(self):
        b.verify_replay()
        b.Broker(self.path, {self.rid: self.reply}, b.mock_receipt()).simulate(self.rid)
        for corrupt in (self.path.read_bytes()[:-1], self.path.read_bytes().replace(b'usable', b'broken')):
            self.path.write_bytes(corrupt)
            with self.assertRaises(ValueError):
                b.events(self.path)
        with self.assertRaises(ValueError):
            b.load({'schema.json': b'{}'})

    def test_interrupted_reservation_and_terminal_settlement(self):
        broker = b.Broker(self.path, {self.rid: b.control(self.rid, self.frozen, 'provider')}, b.mock_receipt())
        broker.simulate(self.rid)
        lines = self.path.read_bytes().splitlines(keepends=True)
        for n in (1, 2):
            self.path.write_bytes(b''.join(lines[:n]))
            original = self.path.read_bytes()
            with self.assertRaises(PermissionError):
                broker.simulate('HSM036B.B.s01.1')
            self.assertEqual(self.path.read_bytes(), original)

    def test_outcome_rules(self):
        ids = b.screen_ids() + [r for a in b.ARMS for r in b.validation_ids(a)]
        for variant, bad_case, expected in [('exhausted', 'holdout', 'CONDITIONALLY_QUALIFIED'),
                                            ('semantic', 'repeat', 'NO_GO'), ('missing', 'screen', 'NO_GO'),
                                            ('transport', 'screen', 'INCONCLUSIVE')]:
            with self.subTest(variant=variant, case=bad_case):
                bad = {'holdout': 'HSM036B.A.h02.1', 'repeat': 'HSM036B.A.s02.2'}
                tape = {rid: b.control(rid, self.frozen, variant if (rid == bad.get(bad_case) or
                        (bad_case == 'screen' and '.s01.' in rid)) else None) for rid in ids}
                broker = b.Broker(self.path.with_name(variant), tape, b.mock_receipt())
                self.assertEqual(b.study(broker)['outcome'], expected)

    def test_schedule_and_bounds(self):
        screen = b.screen_ids()
        self.assertEqual(len(screen), 16)
        self.assertEqual(len(set(screen)), len(screen))
        for arm in b.ARMS:
            self.assertEqual(len(b.validation_ids(arm)), 4)
        self.assertLess(b.max_reservation(), 100_000_000)
        for fixture in self.frozen:
            payload = b.request(f'HSM036B.B.{fixture}.1', self.frozen)
            self.assertNotIn('expected', payload['messages'][1]['content'])
            self.assertLessEqual(b.input_reservation(payload), b.INPUT)


if __name__ == '__main__':
    unittest.main()
