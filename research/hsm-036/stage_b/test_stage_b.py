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
                prefix = b.screen_ids()[:3] if variant == 'none_ignored' else []
                tape.update({r: b.control(r, self.frozen) for r in prefix})
                broker = b.Broker(path, tape, b.mock_receipt())
                for r in prefix:
                    broker.simulate(r)
                self.assertNotEqual(broker.simulate(rid)['stage'], 'usable')
                self.assertEqual([e['type'] for e in b.events(path)][-3:], ['reserve', 'settle', 'halt'])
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
        anchors = b.witness(self.path).read_bytes().splitlines(keepends=True)
        for n in (0, 1, 2):
            self.path.write_bytes(b''.join(lines[:n]))
            original = self.path.read_bytes()
            with self.assertRaises(ValueError):
                broker.simulate('HSM036B.B.s01.1')
            self.assertEqual(self.path.read_bytes(), original)
        for n in (1, 2):  # valid prefixes left by a crash before starting the next append
            self.path.write_bytes(b''.join(lines[:n]))
            b.witness(self.path).write_bytes(b''.join(anchors[:n]))
            with self.assertRaises(PermissionError):
                broker.simulate('HSM036B.B.s01.1')
        b.witness(self.path).unlink()
        self.assertEqual(b.study(broker)['reason'], 'unverified_evidence')

    def test_schedule_cannot_be_bypassed(self):
        tape = {rid: b.control(rid, self.frozen) for rid in b.screen_ids()}
        broker = b.Broker(self.path, tape, b.mock_receipt())
        for rid in ('HSM036B.A.h01.1', 'HSM036B.B.s01.1', 'HSM036B.A.s02.2'):
            with self.assertRaises(PermissionError):
                broker.simulate(rid)
        self.assertFalse(self.path.exists())
        for rid in b.screen_ids():
            broker.simulate(rid)
        with self.assertRaises(PermissionError):
            broker.simulate('HSM036B.C.h01.1')

    def test_route_and_deadline_global_stops(self):
        for field, value in (('zdr', False), ('price_in', b.PRICE_IN + 1), ('endpoint', 'alternate')):
            path = self.path.with_name(field)
            broker = b.Broker(path, {self.rid: self.reply}, b.mock_receipt(), route=b.mock_route() | {field: value})
            with self.assertRaises(PermissionError):
                broker.simulate(self.rid)
            self.assertEqual([r['type'] for r in b.events(path)], ['halt'])
            with self.assertRaises(PermissionError):
                b.Broker(path, {self.rid: self.reply}, b.mock_receipt()).simulate(self.rid)
        for clock in ({'latency_s': 61}, {'campaign_elapsed_s': 1201}):
            with self.subTest(clock=clock):
                path = self.path.with_name(next(iter(clock)))
                score = b.Broker(path, {self.rid: self.reply | clock}, b.mock_receipt()).simulate(self.rid)
                self.assertEqual(score['stage'], 'deadline')
                self.assertEqual(b.events(path)[-1]['type'], 'halt')

    def test_accounting_unknown_or_separately_observed(self):
        broker = b.Broker(self.path, {self.rid: self.reply}, b.mock_receipt())
        broker.simulate(self.rid)
        rows = b.events(self.path)
        self.assertIsNone(b.metrics(rows[:1])['cost_nusd'])
        self.assertIsNone(b.metrics([])['cost_nusd'])
        other = self.path.with_name('identity')
        wrong = b.control(self.rid, self.frozen, 'provider')
        result = b.Broker(other, {self.rid: wrong}, b.mock_receipt()).simulate(self.rid)
        self.assertEqual(result['stage'], 'identity')
        self.assertTrue(result['complete'])
        self.assertIsNone(b.metrics(b.events(other))['cost_nusd'])
        self.assertEqual(b.metrics(b.events(other))['schema_unassessed'], 1)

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

    def test_null_transport_and_usage_settle_and_stop(self):
        for name, reply, reason in [('null-response', None, 'transport'),
                                    ('null-usage', self.reply | {'body': self.reply['body'] | {'usage': None}}, 'usage'),
                                    ('null-cost-details', self.reply | {'body': self.reply['body'] | {'usage':
                                      self.reply['body']['usage'] | {'cost_details': []}}}, 'usage')]:
            with self.subTest(name=name):
                path = self.path.with_name(name)
                broker = b.Broker(path, {self.rid: reply}, b.mock_receipt())
                self.assertEqual(b.study(broker)['outcome'], 'INCONCLUSIVE')
                rows = b.events(path)
                self.assertEqual([r['type'] for r in rows], ['reserve', 'settle', 'halt'])
                self.assertEqual(rows[1]['result']['stage'], reason)
                self.assertIsNone(rows[1]['usage'])
                self.assertEqual(rows[1]['result']['complete'], reply is not None)
                with self.assertRaises(PermissionError):
                    broker.simulate('HSM036B.B.s01.1')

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
