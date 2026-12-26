import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import live_adapter as a
from c_live_host import RemoteAnchor, host_b
from oracle import canonical, sha


class LiveAdapter(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        root = Path(self.tmp)
        self.state, self.anchor = root/'state', root/'anchor'
        self.now = 0
        commit, hashes = 'a'*40, {'synthetic-test': 'b'*64}
        self.receipt = a.admission(commit, hashes, a.c.b.mock_route(), a.isolation_record(commit, hashes),
                                   {'sha': commit, 'jobs': dict.fromkeys(('offline-verification','standalone','hermes-integration'), 'success'), 'runs': [1, 2]})
        self.data = canonical(self.receipt)
        self.sent = []

    def start(self, data=None):
        return a.Broker(self.state, self.anchor, self.data if data is None else data, sha(self.data),
                        self.receipt, clock=lambda: self.now)

    def reply(self, broker, rid, payload, deadline):
        self.sent.append(payload)
        _, fx, phase = next(x for x in broker.panel.order if x[0] == rid)
        oracle = broker.panel.oracle[fx]
        ans = {'load':oracle['load']} if phase == 'load' else {'answers':{k:a.c.answer(v) for k,v in oracle['tasks'].items()}}
        self.assertLessEqual(deadline-self.now, 30)
        self.now += 2
        return a.c.mock_reply(rid, ans)

    def dispatch(self, broker, index=0, modify=lambda r: r):
        rid = broker.panel.order[index][0]
        broker.dispatch(rid, lambda p,d: (modify(self.reply(broker, rid, p, d)),None))

    def retained(self):
        return [(self.anchor/'claim.json').read_bytes(), (self.state/'ledger.jsonl').read_bytes(),
                (self.anchor/'witness.txt').read_bytes()]

    def test_full_panel_repeat_and_replay(self):
        b = self.start()
        for i in range(9):
            self.dispatch(b, i)
        self.assertEqual(self.sent[0], self.sent[-1])
        report = b.finish()
        self.assertEqual(a.replay(self.data, self.receipt, *self.retained()), report)
        self.assertEqual(a.c.b.parse(report)['outcome'], 'QUALIFIED')
        self.assertEqual(a.c.b.parse(report)['remaining_nusd'], 0)
        with self.assertRaises(PermissionError):
            self.dispatch(b, 8)

    def test_fresh_admission_and_drift(self):
        for bad in (b'', b'{', b'{}'):
            with self.assertRaises(PermissionError):
                self.start(bad)
        for k, val in [('authority',None),('freeze','c'*64),('campaign','past'),('route',{})]:
            bad = self.receipt | {k:val}
            with self.assertRaises(PermissionError):
                self.start(canonical(bad))
        for k, val in [('authenticated_readback',True),('supplier_containment_waived',False),('supplier_overrun_risk_accepted',False)]:
            with self.assertRaises(PermissionError):
                self.start(canonical(self.receipt | {'authority':a.AUTHORITY | {k:val}}))
        self.assertFalse(self.anchor.exists())
        self.start()

    def test_order_budget_reasoning_and_campaign_deadline(self):
        b = self.start()
        with self.assertRaises(PermissionError):
            self.dispatch(b, 1)
        self.receipt['budget'] = a.BUDGET | {'ceiling_nusd':0}
        with self.assertRaises(PermissionError):
            self.dispatch(b)
        self.receipt['budget'] = a.BUDGET
        orig = a.c.request
        with patch.object(a.c, 'request', side_effect=lambda *p: orig(*p)|{'reasoning':{'effort':'low'}}):
            with self.assertRaises(PermissionError):
                self.dispatch(b)
        self.dispatch(b)
        with self.assertRaises(PermissionError):
            self.dispatch(b)
        self.now = 300
        with self.assertRaises(PermissionError):
            self.dispatch(b, 1)
        self.assertEqual(len(self.sent), 1)

    def test_interrupted_reservation_and_restart(self):
        b = self.start()
        def interrupted(*_):
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            b.dispatch(b.panel.order[0][0], interrupted)
        with self.assertRaises(PermissionError):
            self.dispatch(b)
        report = b.finish()
        self.assertEqual(a.replay(self.data, self.receipt, *self.retained()), report)
        self.assertIsNone(a.c.b.parse(report)['real_spend_usd'])
        self.assertEqual(a.c.b.parse(report)['pending'], 1)
        self.state.rename(self.state.with_name('hidden-state'))
        with self.assertRaises(PermissionError):
            self.start()

    def test_transport_usage_and_reasoning_faults(self):
        panel = a.Panel(self.receipt)
        rid, _, _ = panel.order[0]
        payload, _ = panel.reserve(rid, 0)
        src = self.reply(panel_holder(panel), rid, payload, 30)
        cases = [('identity',lambda r:r['body'].update(provider='Other')),
                 ('identity',lambda r:r['body'].update(model='Other')),
                 ('usage',lambda r:r['body'].update(usage=None)),
                 ('usage',lambda r:r['body']['usage'].update(total_tokens=1)),
                 ('price_or_reservation_overrun',lambda r:r.update(reported_usd='0.99')),
                 ('reasoning_setting',lambda r:r['body']['usage']['completion_tokens_details'].update(reasoning_tokens=1)),
                 ('deadline',lambda r:r.update(latency_s=31))]
        for want, mutate in cases:
            r = copy.deepcopy(src)
            mutate(r)
            self.assertEqual(a.inspect(self.receipt, a.c.b.parse(payload), r, None, 0, set())[0], want)
        self.assertEqual(a.inspect(self.receipt, a.c.b.parse(payload), None, 'timeout', 30000, set())[0], 'timeout')
        # Cached input is counted in full before the send but charged at the published exact rate.
        r = copy.deepcopy(src)
        r['body']['usage']['prompt_tokens_details'] = {'cached_tokens':256,'cache_write':False}
        usd = (244*98+250*294 + a.Decimal('2.9')*256)/10**9
        r['body']['usage']['cost'] = float(usd)
        r['reported_usd'] = str(usd)
        self.assertEqual(a.inspect(self.receipt, a.c.b.parse(payload), r, None, 0, set())[3], str(usd))

    def test_bad_answer_scored_and_invalid_load_stops(self):
        b = self.start()
        def content(r, text):
            r['body']['choices'][0]['message']['content'] = text
            return r
        self.dispatch(b, modify=lambda r:content(r, '{"answers":{},"answers":{}}'))
        self.assertEqual({v[1] for v in b.panel.outcomes[0]['grades'].values()}, {'invalid_json'})
        self.dispatch(b, 1, lambda r:content(r, '{"load":["../private"]}'))
        self.assertTrue(b.panel.stopped)
        with self.assertRaises(PermissionError):
            self.dispatch(b, 2)
        self.assertEqual(a.c.b.parse(b.finish())['outcome'], 'NO_GO')

    def test_late_settlement_with_low_transport_latency(self):
        b = self.start()
        rid = b.panel.order[0][0]

        def response(p, d):
            good = self.reply(b, rid, p, d)
            self.now = 31.001
            return good, None

        b.dispatch(rid, response)
        self.assertEqual(b.panel.outcomes[0]['issue'], 'deadline')
        self.assertNotIn('grades', b.panel.outcomes[0])
        report = b.finish()
        self.assertEqual(a.replay(self.data, self.receipt, *self.retained()), report)

    def test_sanitizer_usage_disposition_is_settled(self):
        b = self.start()
        rid = b.panel.order[0][0]
        wire = canonical({'usage': {'cost_details': {'server_tool_cost': 1}}})
        b.dispatch(rid, lambda *_: host_b.clean_response(200, wire, 0.1, b'not-a-real-key'))
        self.assertEqual(b.panel.outcomes[0]['issue'], 'usage')
        report = b.finish()
        self.assertEqual(a.replay(self.data, self.receipt, *self.retained()), report)
        self.assertEqual(a.c.b.parse(report)['pending'], 0)

    def test_remote_anchor_fails_closed_on_contradictory_readback(self):
        def fake(*args):
            if '-f' in args:
                remote['body'] = args[-1][5:]
            return remote.copy()

        remote = dict(id=2, body='', issue_url='https://api.github.com/repos/Zutfen-LLC/hermes-skill-manager/issues/36')
        witness = RemoteAnchor(sha(self.data), api=fake)
        b = a.Broker(self.state, self.anchor, self.data, sha(self.data), self.receipt,
                     clock=lambda: self.now, checkpoint=witness)
        original = witness.api
        witness.api = lambda *args: original(*args) | {'body': 'different'}
        with self.assertRaises(PermissionError):
            self.dispatch(b)
        self.assertEqual(self.sent, [])
        self.assertNotIn('attempt', remote['body'])

    def test_late_anchored_intent_does_not_count_as_transport(self):
        b = self.start()
        def late(event):
            if event['type'] == 'attempt':
                self.now = 31
        b.checkpoint = late
        with self.assertRaises(PermissionError):
            self.dispatch(b)
        self.assertEqual(self.sent, [])
        report = b.finish()
        r = a.c.b.parse(report)
        self.assertEqual((r['attempt_intents'], r['invocation_intents'], r['real_calls']), (1, 0, 0))
        self.assertEqual(a.replay(self.data, self.receipt, *self.retained()), report)

    def test_http_error_response_is_distinct_from_usage(self):
        b = self.start()
        rid = b.panel.order[0][0]
        b.dispatch(rid, lambda *_: (None, 'transport', 503))
        r = a.c.b.parse(b.finish())
        self.assertEqual((r['real_calls'], r['transport_responses'], r['validated_usage']), (1, 1, 0))

    def test_late_local_termination_invalidates_completed_panel(self):
        b = self.start()
        for i in range(9):
            self.dispatch(b, i)
        self.now = 299.75
        def flush(event):
            if event['type'] == 'sealed':
                self.now = 300.25
        b.checkpoint = flush
        report = b.finish()
        self.assertEqual(a.c.b.parse(report)['outcome'], 'INCONCLUSIVE')
        self.assertEqual(a.c.b.parse(report)['terminal'], 'campaign_deadline')
        self.assertEqual(a.replay(self.data, self.receipt, *self.retained()), report)

    def test_local_invoke_flush_crosses_cutoff_without_post(self):
        b = self.start()
        def flush(event):
            if event['type'] == 'invoke':
                self.now = 30.25
        b.checkpoint = flush
        self.dispatch(b)
        self.assertEqual(self.sent, [])
        report = b.finish()
        r = a.c.b.parse(report)
        self.assertEqual((r['attempt_intents'], r['invocation_intents'], r['real_calls'], r['real_spend_usd']), (1, 1, 0, '0'))
        self.assertEqual(r['outcome'], 'INCONCLUSIVE')
        self.assertEqual(a.replay(self.data, self.receipt, *self.retained()), report)

    def test_single_preinvoke_clock_sample_is_replayable_at_boundary(self):
        b = self.start()
        self.dispatch(b)
        readings = iter((2.0, 2.0, 31.999, 32.0, 32.001, 32.002))
        b.clock = lambda: next(readings)
        self.dispatch(b, 1)
        self.assertEqual(len(self.sent), 1)
        report = b.finish()
        self.assertEqual(a.replay(self.data, self.receipt, *self.retained()), report)

    def test_evidence_corruption_and_resealed_contradiction(self):
        b = self.start()
        self.dispatch(b)
        b.finish()
        claim, ledger, witness = self.retained()
        for bad in ((claim, ledger[:-1], witness), (claim, ledger, b''), (b'', ledger, witness)):
            with self.assertRaises((PermissionError, ValueError)):
                a.replay(self.data, self.receipt, *bad)
        fake = []
        for original in map(a.c.b.parse, ledger.splitlines()):
            if original['type'] == 'settle':
                original['verdict']['issue'] = 'invented'
            fake.append(a.row(fake, original['type'], {k:v for k,v in original.items() if k not in ('namespace','type','seq','previous','sha256')}))
        with self.assertRaises(PermissionError):
            a.replay(self.data, self.receipt, claim, b''.join(map(canonical, fake)), b''.join(map(a.witness_line, fake)))


def panel_holder(panel):
    class Holder:
        pass
    b = Holder()
    b.panel = panel
    return b
