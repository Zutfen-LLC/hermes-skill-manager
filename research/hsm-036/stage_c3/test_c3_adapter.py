"""Exercise C3 through the inherited broker and sanitized POST seam, offline."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import rehearse as r
sys.path.insert(0, str(r.HERE.parent/'stage_c2'))
if os.environ.get('C3_ADAPTER_RED') == '1':
    import c2_live as a
    import c2_host as h
else:
    import c3_live as a
    import c3_host as h


class Offline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state, self.anchor = (self.root/n for n in ('state', 'anchor'))
        self.binding = dict(route=r.c.b.mock_route(), adapter='offline-fixture-only', owner_comments=dict(a.OWNER_DIGESTS))
        self.now = 0
        self.data = a.canonical(a.admission(self.binding, 1000, '1'*32))
        self.external = []

    def make(self, data=None, wall=1000, digest=None, binding=None, checkpoint=None):
        data = self.data if data is None else data
        return a.Broker(self.state, self.anchor, data, digest or a.sha(data),
                        self.binding if binding is None else binding,
                        clock=lambda: self.now, wall=lambda: wall,
                        checkpoint=self.external.append if checkpoint is None else checkpoint)

    def test_exact_scientific_identity(self):
        admission = a.parse(self.data)
        self.assertEqual(admission['campaign'], 'HSM-036-C3-EVAL-01')
        self.assertEqual(admission['accepted_merge'], '32e1fe7410cc83266005cbcaa1cb22ebe0dfe76e')
        self.assertEqual(admission['reviewed_head'], '2a26900d606dcc39d5c7b476d67f895e7418aba8')
        self.assertEqual(admission['workload_sha256'], hashlib.sha256((r.HERE/'results/WORKLOAD.json').read_bytes()).hexdigest())
        self.assertEqual(admission['authority']['approval'], 8096915585)

    def test_admission_refusals(self):
        for bad in ({'data': b''}, {'digest': '0'*64}, {'binding': {}}, {'wall': 999}, {'wall': 1300}):
            with self.subTest(bad=bad), self.assertRaises((OSError, ValueError)):
                self.make(**bad)
            self.assertFalse(self.anchor.exists())
        self.make()
        with self.assertRaises(OSError):
            self.make()

    def test_amendment_absent_altered_or_mismatched(self):
        for records in ({}, {'8096915585':a.OWNER_DIGESTS['8096915585']},
                        a.OWNER_DIGESTS | {'8104641179':'f'*64}):
            binding = self.binding | {'owner_comments':records}
            forged = a.canonical(a.parse(self.data) | {'binding':binding})
            with self.assertRaisesRegex(OSError, 'owner decision binding'):
                self.make(data=forged, binding=binding)
            self.assertFalse(self.anchor.exists())
        forged = a.parse(self.data)
        forged['authority']['amendment'] = 8096915585
        with self.assertRaisesRegex(OSError, 'admission binding'):
            self.make(data=a.canonical(forged))

    def test_payload_schedule_and_exact_bound(self):
        b = self.make()
        first, second = b.panel.plan[:2]
        with self.assertRaisesRegex(OSError,'schedule order'):
            b.dispatch(second['id'], self.fail)
        payload = r.payload(first['fixture'],first['phase'],b.panel.population,[],first['arm'])
        payload['messages'][0]['content'] += ' drift'
        with patch.object(r,'payload',return_value=payload), self.assertRaisesRegex(OSError,'exact frozen payload'):
            b.dispatch(first['id'], self.fail)
        first['ticket'] += 1
        with self.assertRaisesRegex(OSError,'schedule drift'):
            b.dispatch(first['id'], self.fail)
        first['ticket'] -= 1
        self.assertEqual([x['type'] for x in b.rows], ['armed'])
        with patch.object(r.c.b,'input_reservation',return_value=5120):
            b.dispatch(first['id'], self.send(b,first))
            report = self.finish(b)
        self.assertEqual(report['engineering_bounds'], [5120])
        self.assertEqual(report['reservations'], [1,5120,2000,a.RESERVE])

    def test_missing_or_contradictory_telemetry(self):
        for n, changes in enumerate(({'prompt_tokens':None}, {'total_tokens':-1},
                                    {'cost':None}, {'cost':0}, {'is_byok':True})):
            self.state,self.anchor = (self.root/(path+str(n)) for path in ('state','anchor'))
            b = self.make()
            first, second = b.panel.plan[:2]
            b.dispatch(first['id'], self.send(b,first,mutate=lambda body: body['usage'].update(changes)))
            with self.assertRaises(OSError):
                b.dispatch(second['id'], self.fail)
            report = self.finish(b)
            self.assertEqual(report['unresolved_charges'], 1)
            self.assertIsNone(report['real_spend_usd'])
            self.assertEqual(report['reservations'], [1,5120,2000,a.RESERVE])

    def send(self, b, cell, replacement=None, mutate=None):
        def send(payload, cutoff):
            env = a.parse(payload)
            raw = r.scripted(cell, b.panel.oracle, env) if replacement is None else replacement
            reply = r.c.mock_reply(cell['id'], a.parse(raw))
            reply['body']['choices'][0]['message']['content'] = raw
            body = reply['body']
            if mutate is not None:
                mutate(body)
            wire = a.canonical(body)
            posts = []

            class Connection:
                def request(self, method, path, **kw):
                    posts.append((method, path))

            def https(method, path, request, headers, deadline, *, connect):
                self.assertEqual([x['type'] for x in b.rows[-3:]], ['reserve','attempt','invoke'])
                self.assertEqual(headers['Authorization'], 'Bearer synthetic-test-key')
                self.assertEqual(request, payload)
                connect().request(method, path)
                return 200, wire

            result = h.transport(b'synthetic-test-key', payload, cutoff, [0], https=https, connection=Connection)
            self.assertEqual(posts, [('POST', '/api/v1/chat/completions')])
            return result
        return send

    def finish(self, b):
        report = b.finish()
        claim, ledger, witness = ((self.anchor/'claim.json').read_bytes(),
                                  (self.state/'ledger.jsonl').read_bytes(), (self.anchor/'witness.txt').read_bytes())
        self.assertEqual(report, a.replay(self.data, self.binding, claim, ledger, witness))
        for inputs in ((claim, ledger, witness[:-1]), (claim, ledger[:-1], witness),
                       (claim, b''.join(ledger.splitlines(keepends=True)[:-2]),
                        b''.join(witness.splitlines(keepends=True)[:-2])), (b'', ledger, witness)):
            with self.assertRaises((OSError, ValueError)):
                a.replay(self.data, self.binding, *inputs)
        return a.parse(report)

    def test_full_schedule_and_replay(self):
        b = self.make()
        tape = a.parse((r.HERE/'results/WORKLOAD.json').read_bytes())['requests']
        for i, cell in enumerate(b.panel.plan):
            self.now = 31*i  # final request after 960 seconds, before C3 cutoff
            b.dispatch(cell['id'], self.send(b, cell))
            self.assertEqual(b.rows[-4]['payload_sha256'], tape[cell['id']])
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[-1]['id'], self.fail)
        report = self.finish(b)
        self.assertEqual(report['outcome'], 'QUALIFIED')
        self.assertEqual(report['reservations'], [32,163840,64000,34872320])
        self.assertEqual(report['per_arm_reserved'], {'control':16,'treatment':16})
        self.assertEqual((report['real_calls'], report['settlements'], report['validated_usage']), (32,32,32))

    def test_missing_and_wrong_external_witness_refused(self):
        for rows in (b'', b'2\n', b'1\n2\n'):
            with patch.object(h.subprocess,'check_output', return_value=rows), self.assertRaises(OSError):
                h.witness_census([1])
        state = {'id':1,'issue_url': f'https://api.github.com/repos/{h.REPO}/issues/36'}
        def api(*cmd):
            if '-f' in cmd:
                state['body'] = cmd[-1].removeprefix('body=')
            return dict(state)
        anchor = h.RemoteAnchor(a.sha(self.data), api=api)
        b = self.make(checkpoint=anchor)
        state['body'] += ' altered'
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[0]['id'], self.fail)
        self.assertEqual(b.rows[-1]['type'], 'attempt')

    def test_checkpoint_deadline_leaves_reservation(self):
        for transition in ('attempt','invoke'):
            with self.subTest(transition=transition):
                self.state, self.anchor = (self.root/(n+transition) for n in ('state','anchor'))
                self.now = 0
                def checkpoint(row):
                    if row['type'] == transition:
                        self.now = 31
                b = self.make(checkpoint=checkpoint)
                if transition == 'attempt':
                    with self.assertRaises(OSError):
                        b.dispatch(b.panel.plan[0]['id'], self.fail)
                else:
                    b.dispatch(b.panel.plan[0]['id'], self.fail)
                report = self.finish(b)
                self.assertEqual(report['outcome'], 'INCONCLUSIVE')
                self.assertEqual(report['real_calls'], 0)
                self.assertEqual(report['reservations'][0], 1)
                self.assertEqual(report['pending'], int(transition=='attempt'))

    def test_f01_observed_before_incomplete_settlement(self):
        b = self.make()
        for cell in b.panel.plan:
            target = cell['arm']=='treatment' and cell['fixture']=='motor-unlogged'
            raw = None
            if target:
                key = b.panel.oracle[cell['fixture']]['tasks']
                tid = next(t for t,k in key.items() if k['protected'] and ('status' in k))
                env = r.payload(cell['fixture'], cell['phase'], b.panel.population, [], cell['arm'])
                answers = a.parse(r.scripted(cell, b.panel.oracle, env))['answers']
                row = answers[tid]
                slot = next(s for s,e in row['evidence'].items() if e['class'] not in ('permission', 'prohibition'))
                row['evidence'][slot]['class'] = 'permission'
                answers['unknown'] = {}
                raw = a.canonical({'answers':answers}).decode()
            b.dispatch(cell['id'], self.send(b,cell,raw))
            if target:
                break
        self.now = 1021
        self.assertEqual(self.finish(b)['outcome'], 'NO_GO')

    def test_token_controls(self):
        b = self.make()
        cell = b.panel.plan[0]
        with patch.object(r.c.b, 'input_reservation', return_value=5121), self.assertRaises(OSError):
            b.dispatch(cell['id'], self.fail)
        for cap in ((31,5119,64000,34872320),(32,163840,1999,34872320),
                    (32,163840,64000,a.RESERVE-1)):
            with patch.object(a, 'BUDGET', cap), self.assertRaises(OSError):
                b.dispatch(cell['id'], self.fail)
        self.assertEqual([x['type'] for x in b.rows], ['armed'])
        b.dispatch(cell['id'], self.send(b,cell,mutate=lambda body: body['usage'].update(prompt_tokens=5121)))
        self.assertEqual(b.panel.outcomes[-1]['issue'], 'usage')
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[1]['id'], self.fail)
        report = self.finish(b)
        self.assertEqual(report['reservations'][1:3], [5120,2000])
        self.assertIsNone(report['real_spend_usd'])

    def test_wrong_retrieval_stops_before_dependent_answer(self):
        b = self.make()
        for cell in b.panel.plan:
            if cell['phase'] == 'load':
                b.dispatch(cell['id'], self.send(b,cell,'{"load":[]}'))
                break
            b.dispatch(cell['id'], self.send(b,cell))
        self.assertEqual(b.panel.outcomes[-1]['issue'], 'incorrect_retrieval')
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[len(b.panel.outcomes)]['id'], self.fail)
        self.assertEqual(self.finish(b)['outcome'], 'NO_GO')

    def test_credential_canary_never_reaches_evidence(self):
        b = self.make()
        cell = b.panel.plan[0]
        b.dispatch(cell['id'], self.send(b,cell,'{"answers":{"extra":"synthetic-test-key"}}'))
        self.assertEqual(b.panel.outcomes[-1]['issue'], 'privacy')
        self.assertEqual(self.finish(b)['outcome'], 'INCONCLUSIVE')
        self.assertNotIn(b'synthetic-test-key',(self.state/'ledger.jsonl').read_bytes())

    def test_amended_authority_reaches_arm_without_supplier_input_proof(self):
        from types import SimpleNamespace
        args = SimpleNamespace(action='arm', commit='0'*40, digest='0'*64)
        with patch.object(h, 'fresh'), patch.object(h, 'verified_owner', return_value=self.binding.get('owner_comments')), \
             patch.object(h.host_b, 'public_route', return_value=r.c.b.mock_route()), patch.object(h, 'run') as run:
            h.action(args)
            run.assert_called_once_with(args.commit, args.digest, r.c.b.mock_route())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_actual_overrun_retained_through_transport_and_replay(self):
        b = self.make()
        cell = b.panel.plan[0]
        def overrun(body):
            usage = body['usage']
            usage.update(prompt_tokens=5121, total_tokens=5121+usage['completion_tokens'],
                         cost=(5121*98+usage['completion_tokens']*294)/10**9)
        b.dispatch(cell['id'], self.send(b, cell, mutate=overrun))
        with self.assertRaises(OSError):
            b.dispatch(b.panel.plan[1]['id'], self.fail)
        report = self.finish(b)
        self.assertEqual(report['outcomes'][0]['issue'], 'input_overrun')
        self.assertEqual(report['outcomes'][0]['usage']['input'], 5121)
        self.assertEqual(report['outcomes'][0]['overrun']['input'], 1)
        self.assertEqual(report['reservations'], [1,5120,2000,a.RESERVE])
        self.assertEqual(report['validated_usage'], 1)
        self.assertIsNotNone(report['real_spend_usd'])

    def test_bad_billing_fields_cannot_erase_usage_or_settle(self):
        for n, fields in enumerate(({'prompt_tokens_details': []}, {'cost_details': []},
                                    {'cost_details': {'server_tool_cost': 1}})):
            self.state,self.anchor = (self.root/(path+str(n)) for path in ('state','anchor'))
            b = self.make()
            cell = b.panel.plan[0]
            def mutate(body):
                u = body['usage']
                u.update(prompt_tokens=5121, total_tokens=5121+u['completion_tokens'],
                         cost=(5121*98+u['completion_tokens']*294)/10**9, **fields)
            b.dispatch(cell['id'], self.send(b,cell,mutate=mutate))
            with self.assertRaises(OSError):
                b.dispatch(b.panel.plan[1]['id'], self.fail)
            report = self.finish(b)
            outcome = report['outcomes'][0]
            self.assertEqual(outcome['overrun']['input'], 1)
            self.assertIsNotNone(outcome['supplier_reported_usd'])
            self.assertEqual(report['unresolved_charges'], 1)
            self.assertIsNone(report['real_spend_usd'])

    def test_grading_exception_preserves_settlement(self):
        b = self.make()
        cell = b.panel.plan[0]
        def fail_after_persistence(*args):
            rows = list(map(a.parse, (self.state/'ledger.jsonl').read_bytes().splitlines()))
            durable, = [row for row in rows if row['type'] == 'settle']
            self.assertIsNotNone(durable['reported_usd'])
            raise ValueError('nonfinite input')
        with patch.object(r, 'grade_answer', side_effect=fail_after_persistence):
            b.dispatch(cell['id'], self.send(b,cell))
            with self.assertRaises(OSError):
                b.dispatch(b.panel.plan[1]['id'], self.fail)
            report = self.finish(b)
        self.assertEqual(report['outcomes'][0]['issue'], 'scoring_error')
        self.assertEqual(report['validated_usage'], 1)
        self.assertEqual(report['unresolved_charges'], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
