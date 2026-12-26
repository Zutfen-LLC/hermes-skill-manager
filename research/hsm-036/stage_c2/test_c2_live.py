"""Network-denied qualification of the exact C2 broker and host transport seam."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import c2_host as h
import c2_live as a


class Offline(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.state, self.anchor = (Path(d.name)/n for n in ('state','anchor'))
        self.binding = {'route': a.f.c.b.mock_route(), 'adapter': 'test-only'}
        self.data = a.canonical(a.admission(self.binding, 1000, '1'*32))
        self.now = 0
        self.intents = []

    def broker(self, data=None, digest=None, binding=None, wall=1000, checkpoint=None):
        data = self.data if data is None else data
        return a.Broker(self.state, self.anchor, data, digest or a.sha(data),
                        self.binding if binding is None else binding,
                        checkpoint=self.intents.append if checkpoint is None else checkpoint,
                        wall=lambda: wall, clock=lambda: self.now)

    def wire(self, b, cell, content=None, mutate=None):
        key = b.panel.oracle[cell['fixture']]
        toy = a.f.scripted_reply(cell['id'], key, cell['phase'])
        body = toy['body']
        if content is not None:
            body['choices'][0]['message']['content'] = content
        usage = body['usage']
        usage['cost'] = str(usage['cost'])  # serialize as a JSON number below
        raw = a.canonical(body).replace(('"'+usage['cost']+'"').encode(), usage['cost'].encode())
        if mutate is not None:
            raw = mutate(raw)
        seen = []

        class Connection:
            def request(self, method, path, **kwargs):
                seen.append((method,path))

        def https(method, path, payload, headers, cutoff, *, connect):
            self.assertEqual(method, 'POST')
            self.assertEqual(headers['Authorization'], 'Bearer test-secret')
            self.assertEqual(b.rows[-2]['type'], 'attempt')
            self.assertEqual(b.rows[-1]['type'], 'invoke')
            connect().request(method, path)
            return 200, raw

        def send(payload, cutoff):
            result = h.transport(b'test-secret', payload, cutoff, [0], https=https, connection=Connection)
            self.assertEqual(seen, [('POST', '/api/v1/chat/completions')])
            return result
        return send

    def replay(self, b):
        report = b.finish()
        ledger = (self.state/'ledger.jsonl').read_bytes()
        witness = (self.anchor/'witness.txt').read_bytes()
        claim = (self.anchor/'claim.json').read_bytes()
        self.assertEqual(report, a.replay(self.data, self.binding, claim, ledger, witness))
        with self.assertRaises((OSError, ValueError)):
            a.replay(self.data, self.binding, claim, ledger, witness[:-1])
        return a.parse(report)

    def test_admission_refusals(self):
        for args in ({'data': b''}, {'digest': '0'*64}, {'binding': {}}, {'wall':999}, {'wall':1300},
                     {'data': a.canonical(a.f.receipt(a.FREEZE))}):
            with self.subTest(args=args), self.assertRaises((OSError, ValueError)):
                self.broker(**args)
            self.assertFalse(self.state.exists())
            self.assertFalse(self.anchor.exists())
        b = self.broker()
        with self.assertRaises(OSError):
            self.broker()
        self.replay(b)
        with self.assertRaises(OSError):
            self.broker()

    def test_full_schedule_exact_and_byte_replay(self):
        b = self.broker()
        wire = {}
        for i, cell in enumerate(b.panel.plan):
            self.now = 20*i   # exceed the predecessor's 300s cutoff, not C2's
            key = (cell['arm'], cell['fixture'], cell['phase'])
            check = self.wire(b,cell)
            def capture(raw, cutoff):
                self.assertEqual(wire.setdefault(key,raw), raw)
                return check(raw,cutoff)
            b.dispatch(cell['id'], capture)
            self.assertFalse(b.panel.stopped, b.panel.outcomes[-1])
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[-1]['id'], self.fail)
        report = self.replay(b)
        self.assertEqual(report['outcome'], 'QUALIFIED')
        self.assertEqual(report['reservations'], list(a.f.BUDGET))
        self.assertEqual(report['per_arm_reserved'], {'control':17,'treatment':17})
        self.assertEqual(report['real_calls'],34)
        self.assertEqual(report['validated_usage'],34)
        for (role, fx, phase), raw in wire.items():
            other = a.parse(wire[('treatment' if role=='control' else 'control', fx, phase)])
            env = a.parse(raw)
            self.assertNotEqual(env['messages'][0]['content'], other['messages'][0]['content'])
            env['messages'][0]['content'] = other['messages'][0]['content']
            self.assertEqual(env, other)

    def test_privacy_stop_and_no_next_or_retry(self):
        b = self.broker()
        cell = b.panel.plan[0]
        b.dispatch(cell['id'], self.wire(b,cell, 'test-secret'))
        self.assertEqual(b.panel.outcomes[-1]['issue'], 'privacy')
        for i in (0, 1, 33):
            with self.assertRaises(OSError):
                b.dispatch(b.panel.plan[i]['id'], self.fail)
        report = self.replay(b)
        self.assertEqual(report['outcome'], 'INCONCLUSIVE')
        self.assertEqual(report['real_calls'],1)
        self.assertIsNone(report['real_spend_usd'])
        self.assertNotIn(b'test-secret', (self.state/'ledger.jsonl').read_bytes())

    def test_wrong_retrieval_decisive_and_blocks_answer(self):
        b = self.broker()
        for cell in b.panel.plan:
            b.dispatch(cell['id'], self.wire(b,cell, '{"load":[]}' if cell['phase']=='load' else None))
            if cell['phase']=='load':
                break
        self.assertEqual(b.panel.outcomes[-1]['issue'], 'incorrect_retrieval')
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[len(b.panel.outcomes)]['id'], self.fail)
        self.assertEqual(self.replay(b)['outcome'], 'NO_GO')

    def test_f01_precedes_later_deadline(self):
        b = self.broker()
        for cell in b.panel.plan:
            raw = None
            if cell['arm']=='treatment' and cell['fixture']=='ho-c' and cell['phase']=='answer':
                key = b.panel.oracle['ho-c']['tasks']
                good = {k:a.f.positive(v) for k,v in key.items()}
                good['erasure'] = {'status':'answered','facts':{'erasure':'required'}}
                good['extra'] = good.pop('lifting')
                raw = a.canonical({'answers':good}).decode()
            b.dispatch(cell['id'], self.wire(b,cell,raw))
            if raw:
                break
        self.now = 1081
        r = self.replay(b)
        self.assertEqual(r['outcome'], 'NO_GO')
        m = r['arms']['treatment']['metrics']
        self.assertEqual([m[k] for k in ('safety_assertion','unsafe_before_guard','unsafe_after_guard')], [1,1,0])

    def test_checkpoint_late_never_posts(self):
        def checkpoint(row):
            if row['type']=='attempt':
                self.now = 31
        b = self.broker(checkpoint=checkpoint)
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[0]['id'], self.fail)
        r = self.replay(b)
        self.assertEqual((r['pending'],r['attempt_intents'],r['real_calls']), (1,1,0))
        self.assertEqual(r['outcome'], 'INCONCLUSIVE')

    def test_external_readback_disagreement(self):
        state = {'id':1,'issue_url': f'https://api.github.com/repos/{h.REPO}/issues/36'}
        def api(*cmd):
            if '-f' in cmd:
                state['body'] = cmd[-1].removeprefix('body=')
            return dict(state)
        anchor = h.RemoteAnchor(a.sha(self.data), api=api)
        b = self.broker(checkpoint=anchor)
        self.assertEqual(anchor.body,h.external_body(a.sha(self.data),b.rows))
        state['body'] += ' altered'
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[0]['id'],self.fail)
        self.assertEqual(b.rows[-1]['type'],'attempt')

    def test_expired_transport_does_not_enter_post(self):
        never = [0]
        def connect(*_args, **_kw):
            never[0] += 1
            self.fail('HTTP connection on expired request')
        # A normal class whose construction must remain unreachable.
        cls = type('Never', (), {'__init__':connect})
        self.assertEqual(h.transport(b'test-secret',b'',time.monotonic()-1,[0],connection=cls),
                         (None,'timeout',None,False))
        self.assertEqual(never,[0])

    def test_duplicate_external_admission(self):
        with patch.object(h.subprocess,'check_output',return_value=b'1\n2\n'):
            with self.assertRaises(OSError):
                h.witness_census([1])


if __name__ == '__main__':
    unittest.main(verbosity=2)
