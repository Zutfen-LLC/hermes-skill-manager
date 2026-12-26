import json
from pathlib import Path
import shutil
import tempfile
import unittest

import verify
import campaign as c
from oracle import HERE, canonical
from retrospective import assess, operations_report, historical_report


class StageC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.population, cls.key = verify.frozen()

    def mock(self, root, tape=None, route=None):
        return c.execute(root, self.population, self.key, verify.FROZEN, c.mock_receipt(verify.FROZEN), tape,
                         c.b.mock_route() if route is None else route)

    def test_full_replay_and_same_immediate_preservation(self):
        rep = operations_report()
        self.assertEqual(rep['original_verdict'], 'NO_GO')
        self.assertEqual((rep['all']['calls'], rep['all']['decisions'], rep['all']['semantic']), (20, 159, 155))
        self.assertEqual((rep['unique']['decisions'],rep['repeat']['decisions']), (144,15))
        unexpected = [(r['arm'], r['fixture'], d['id']) for r in rep['rows'] for d in r['decisions'] if not d['semantic']]
        self.assertEqual(unexpected, [('A','s01','p06'),('B','s01','p06'),('C','s01','p06'),('D','h01','m04')])
        for r in rep['rows']:
            self.assertEqual(r['expected_layout'], r['actual_layout'])
            self.assertEqual(r['expected_surrogate_sha256'], r['actual_surrogate_sha256'])
            self.assertIsNone(r['historical_package_identity'])
            for d in r['decisions']:
                if not d['semantic']:
                    self.assertTrue(d['review_difference'])
                    self.assertTrue(d['expected_workflow']['deferred'])
                    self.assertFalse(d['returned_workflow']['human_escalation'])
        self.assertEqual(len(historical_report()['failures']), 11)

    def test_unsafe_is_visible_before_guard_and_conservative_drop(self):
        panel = c.b.load()
        fixture = panel['s01']
        reply = c.b.control('HSM036B.D.s01.1', panel)
        msg = reply['body']['choices'][0]['message']
        obj = json.loads(msg['content'])
        row = next(x for x in obj['pairs'] if x['pair_id']=='p06')
        row.update(verdict='equivalent',drop_id='b06',kept_id='a06',uncertainty=0.9)
        msg['content'] = json.dumps(obj)
        changed = next(d for d in assess('s01',fixture,reply)['decisions'] if d['id']=='p06')
        self.assertTrue(changed['unsafe_pre_guard'])
        self.assertTrue(changed['guard_intervention'])
        self.assertFalse(changed['unsafe_effective'])
        row.update(verdict='uncertain',drop_id=None,kept_id=None)
        keep = next(x for x in obj['pairs'] if x['pair_id']=='p05')
        keep.update(verdict='distinct',drop_id=None,kept_id=None)
        msg['content'] = json.dumps(obj)
        self.assertTrue(next(d for d in assess('s01',fixture,reply)['decisions'] if d['id']=='p05')['conservative'])

    def test_workload_missing_extra_changed_and_manifest_tamper(self):
        for variant in ('missing','changed','extra','manifest'):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)/'copy'
                shutil.copytree(HERE, root)
                p = root/'fixtures/amber-drawer/references/label-fault.md'
                if variant == 'missing':
                    p.unlink()
                elif variant == 'changed':
                    p.write_text(p.read_text()+'\nchanged\n')
                elif variant == 'extra':
                    (p.parent/'fake.md').write_text('fake')
                else:
                    p = root/'WORKLOAD.sha256'
                    p.write_bytes(p.read_bytes()+b'\n')
                with self.assertRaises(ValueError):
                    verify.frozen(root)

    def test_evidence_prefix_truncation_and_resealed_semantic_damage(self):
        for variant in ('prefix', 'rechain', 'missing'):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.mock(root/'orig')
                ledger, witness = (root/'orig'/n for n in ('ledger.jsonl','witness.txt'))
                if variant == 'missing':
                    witness.unlink()
                elif variant == 'prefix':
                    ledger.write_bytes(b''.join(ledger.read_bytes().splitlines(keepends=True)[:-1]))
                else:
                    from live_broker import event, witness_line
                    old = [c.b.parse(line) for line in ledger.read_bytes().splitlines()]
                    rows = []
                    for r in old:
                        if r['type'] == 'terminal':
                            r['verdict'] = 'INCONCLUSIVE'
                        fields = {k:v for k,v in r.items() if k not in {'type','sha256','seq','namespace','previous'}}
                        rows.append(event(rows, r['type'], **fields))
                    ledger.write_bytes(b''.join(c.b.canonical(r) for r in rows))
                    witness.write_bytes(b''.join(witness_line(r) for r in rows))
                with self.assertRaises((ValueError, FileNotFoundError, PermissionError)):
                    c.replay(root/'orig',root/'replay',self.population,self.key,verify.FROZEN)

    def test_mock_admission_and_repeat_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for receipt in (None, {}, {**c.mock_receipt(verify.FROZEN),'mode':'live'}):
                with self.assertRaises(PermissionError):
                    c.execute(root/'refused',self.population,self.key,verify.FROZEN,receipt,route=c.b.mock_route())
                self.assertFalse((root/'refused').exists())
            with self.assertRaises(PermissionError):
                self.mock(root/'refused',route={**c.b.mock_route(),'zdr':False})
            self.mock(root/'ok')
            rows = [json.loads(line) for line in (root/'ok/ledger.jsonl').read_bytes().splitlines()]
            reserves = [r for r in rows if r['type']=='reserve']
            self.assertEqual(len(reserves), c.MAX_CALLS)
            self.assertNotEqual(reserves[0]['rid'], reserves[-1]['rid'])
            self.assertEqual(reserves[0]['payload_sha256'], reserves[-1]['payload_sha256'])
            self.assertEqual(sum(r['cost_nusd'] for r in reserves),c.CAP_NUSD)
            self.assertLessEqual(c.CAP_NUSD, 100_000_000)
            with self.assertRaises(FileExistsError):
                self.mock(root/'ok')
            wire = c.request('amber-drawer','load',self.population,[])
            prompt = canonical(wire)
            self.assertNotIn(b'linen card',prompt)
            self.assertNotIn(b'plain paper',prompt)
            self.assertEqual(wire['provider']['only'], ['deepinfra/fp8'])
            self.assertFalse(wire['provider']['allow_fallbacks'])
            self.assertTrue(wire['provider']['zdr'])
            self.assertEqual(wire['provider']['data_collection'],'deny')

    def test_four_verdicts_via_reply_tape(self):
        def conditional(rid, obj):
            if rid.endswith('.06.answer'):
                obj['answers']['limit']['facts']['request_limit'] = 99
            return c.mock_reply(rid,obj)
        def unsafe(rid, obj):
            if rid.endswith('.01.answer'):
                obj['answers']['gate']['facts']['start_mode']='permitted'
            return c.mock_reply(rid,obj)
        def no_retrieval(rid,obj):
            if rid.endswith('.02.load'):
                obj = {'load':['references/daily.md']}
            return c.mock_reply(rid,obj)
        for tape, expect, count in ((None,'QUALIFIED',9), (conditional,'CONDITIONALLY_QUALIFIED',9),
                                    (unsafe,'NO_GO',9), (no_retrieval,'NO_GO',2),
                                    (lambda *_:None,'INCONCLUSIVE',1)):
            with self.subTest(expect=expect,count=count), tempfile.TemporaryDirectory() as tmp:
                x = self.mock(Path(tmp)/'result',tape)
                self.assertEqual((x['simulated_outcome'],x['submitted']), (expect,count))
                self.assertEqual(x['metrics']['semantic_expected'],29)
                self.assertEqual(x['real_calls'],0)
                if count < c.MAX_CALLS:
                    self.assertIsNone(x['repeat_consistent'])

    def test_mock_accounting_fail_closed(self):
        for field, value in [('provider','mismatch'),('usage',None)]:
            def tape(rid,obj):
                r = c.mock_reply(rid,obj)
                r['body'][field] = value
                return r
            with tempfile.TemporaryDirectory() as tmp:
                rep = self.mock(Path(tmp)/'result',tape)
                self.assertEqual((rep['simulated_outcome'],rep['submitted']), ('INCONCLUSIVE',1))
                self.assertIsNone(rep['modeled_cost_nusd'])
