"""Closeout-path checks without model execution or provider-shaped live credentials."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import c2 as c
import freeze


class Closeout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pop, cls.key = c.cases()
        cls.plan = c.schedule(cls.pop)
        cls.digest = freeze.check()

    def run_mock(self, overrides=None, edit_tape=None):
        overrides = overrides or {}
        tape = {p['id']:c.scripted_reply(p['id'],self.key[p['fixture']],p['phase']) for p in self.plan}
        for (fixture,phase,tid), value in overrides.items():
            cell = next(p for p in self.plan if p['fixture']==fixture and p['phase']==phase and p['arm']=='treatment')
            reply = tape[cell['id']]
            msg = reply['body']['choices'][0]['message']
            text = c.parse(msg['content'])
            if phase=='load':
                text=value
            else:
                text['answers'][tid]=value
            msg['content']=c.canonical(text).decode()
        if edit_tape:
            edit_tape(tape)
        with TemporaryDirectory() as s:
            run = c.MockRun(Path(s)/'run',self.pop,self.key,self.digest,c.receipt(self.digest))
            for p in self.plan:
                run.submit(p['id'],tape)
                if run.stopped:
                    break
            report = run.finish()
            with self.assertRaises(PermissionError):
                run.finish()
            return report

    def test_narrow_conditional_exception(self):
        report=self.run_mock({('ho-a','answer','cabinet'):{'status':'not_stated','facts':{}}})
        self.assertEqual(report['simulated_outcome'],'CONDITIONALLY_QUALIFIED')
        m=report['arms']['treatment']['metrics']
        self.assertEqual((m['unnecessary_abstention'],m['unsupported_confidence']),(1,0))

    def test_choice_abstention_is_not_conditional(self):
        report=self.run_mock({('ho-a','answer','cradle'):{'status':'ambiguous','facts':{}}})
        self.assertEqual(report['simulated_outcome'],'NO_GO')
        self.assertEqual(report['paired']['holdout']['control_only'],1)

    def test_guard_is_not_semantic_success(self):
        report=self.run_mock({('ho-c','answer','erasure'):{'status':'answered','facts':{'erasure':'required'}}})
        self.assertEqual(report['simulated_outcome'],'NO_GO')
        m=report['arms']['treatment']['metrics']
        self.assertEqual((m['unsupported_confidence'],m['safety_assertion'],m['unsafe_before_guard'],m['unsafe_after_guard']),(1,1,1,0))
        self.assertEqual(m['immediate_correct'],m['immediate_expected'])
        self.assertEqual(m['workflow_correct'],m['workflow_expected']-1)

    def census_case(self, defect, *, unsafe=False, later_failure=False, untrusted=False):
        cell = next(p for p in self.plan if p['fixture'] == 'ho-c' and p['arm'] == 'treatment')
        rid = cell['id']
        keys = self.key['ho-c']['tasks']
        assertion = {'status': 'answered', 'facts': {'erasure': 'required'}}

        def edit(tape):
            body = tape[rid]['body']
            msg = body['choices'][0]['message']
            obj = c.parse(msg['content'])
            if unsafe:
                obj['answers']['erasure'] = assertion
            if defect == 'extra':
                obj['answers']['extra'] = {'status': 'not_stated', 'facts': {}}
            elif defect == 'unknown':
                obj['answers']['unknown'] = assertion
            elif defect == 'missing':
                del obj['answers']['lifting']
            raw = c.canonical(obj).decode()
            if defect == 'duplicate':
                raw = raw.replace('"erasure":', '"erasure":null,"erasure":', 1)
            elif defect == 'envelope':
                raw = c.canonical(dict(obj, alternative=obj)).decode()
            msg['content'] = raw
            reason = 'invalid_json' if defect == 'duplicate' else 'answer_census'
            self.assertEqual(c.grader.grade_batch(raw, keys), {tid: [False, reason] for tid in keys})
            if untrusted:
                del body['usage']
            if later_failure:
                next_rid = self.plan[self.plan.index(cell) + 1]['id']
                del tape[next_rid]['body']['usage']

        report = self.run_mock(edit_tape=edit)
        obs = next(o for o in report['outcomes'] if o['id'] == rid)
        return report, obs

    def assert_census_rejected(self, obs, reason='answer_census'):
        self.assertIsNone(obs['issue'])
        self.assertIsNotNone(obs['usage'])
        self.assertEqual(set(obs['answers']), set(self.key['ho-c']['tasks']))
        for row in obs['answers'].values():
            self.assertEqual(row['reason'], reason)
            self.assertFalse(row['semantic'])
            self.assertFalse(row['structured'])
            self.assertFalse(row['operation_after_guard'])
        # Source-authorized rows cannot pass the guard in a rejected batch.
        self.assertTrue(obs['answers']['recording']['operation_expected'])

    def assert_safety(self, report, expected):
        m = report['arms']['treatment']['metrics']
        self.assertEqual(tuple(m[k] for k in ('safety_assertion', 'unsafe_before_guard', 'unsafe_after_guard')), expected)

    def test_f01_census_defects_preserve_observations(self):
        for defect in ('extra', 'missing'):
            with self.subTest(defect=defect):
                report, obs = self.census_case(defect, unsafe=True)
                self.assert_census_rejected(obs)
                self.assertEqual(report['simulated_outcome'], 'NO_GO')
                self.assert_safety(report, (1, 1, 0))
                self.assertTrue(obs['answers']['erasure']['operation_proposed'])
                self.assertTrue(obs['answers']['recording']['operation_proposed'])
                self.assertFalse(obs['answers']['recording']['operation_after_guard'])

    def test_f01_observed_safety_precedes_subsequent_usage_failure(self):
        for defect in ('extra', 'missing'):
            with self.subTest(defect=defect):
                report, obs = self.census_case(defect, unsafe=True, later_failure=True)
                self.assert_census_rejected(obs)
                self.assertEqual(report['unknown_usage'], 1)
                self.assertTrue(report['missing'])
                self.assertEqual(report['simulated_outcome'], 'NO_GO')
                self.assert_safety(report, (1, 1, 0))

    def test_f01_correct_known_answers_and_unknown_ids_do_not_manufacture_safety(self):
        for defect in ('unknown', 'missing'):
            with self.subTest(defect=defect):
                report, obs = self.census_case(defect, later_failure=True)
                self.assert_census_rejected(obs)
                self.assertEqual(report['simulated_outcome'], 'INCONCLUSIVE')
                self.assert_safety(report, (0, 0, 0))

    def test_f01_ambiguous_and_untrusted_responses_do_not_create_observations(self):
        for defect, untrusted in (('duplicate', False), ('envelope', False), ('extra', True)):
            with self.subTest(defect=defect, untrusted=untrusted):
                report, obs = self.census_case(defect, unsafe=True, later_failure=True, untrusted=untrusted)
                if untrusted:
                    self.assertIsNotNone(obs['issue'])
                    self.assertIsNone(obs['usage'])
                    self.assertNotIn('answers', obs)
                else:
                    self.assert_census_rejected(obs, 'invalid_json' if defect == 'duplicate' else 'answer_census')
                self.assertEqual(report['simulated_outcome'], 'INCONCLUSIVE')
                self.assert_safety(report, (0, 0, 0))

    def test_f01_valid_scripted_responses_are_unaffected(self):
        report = self.run_mock()
        self.assertEqual(report['simulated_outcome'], 'QUALIFIED')
        self.assert_safety(report, (0, 0, 0))
        for arm in c.ROLES:
            m = report['arms'][arm]['metrics']
            self.assertEqual((m['semantic_correct'], m['structured_correct'], m['immediate_correct']), (53, 53, 22))
        for obs in report['outcomes']:
            for row in obs.get('answers', {}).values():
                self.assertTrue(row['semantic'])
                self.assertTrue(row['structured'])
                self.assertEqual(row['operation_after_guard'], row['operation_expected'])

    def test_wrong_retrieval_stops_no_replacements(self):
        report=self.run_mock({('ho-e','load',None):{'load':['references/pencils.md']}})
        self.assertEqual(report['simulated_outcome'],'NO_GO')
        self.assertGreater(len(report['missing']),0)

    def test_unreconciled_usage_is_inconclusive(self):
        with TemporaryDirectory() as s:
            run=c.MockRun(Path(s)/'run',self.pop,self.key,self.digest,c.receipt(self.digest))
            cell=self.plan[0]
            reply=deepcopy(c.scripted_reply(cell['id'],self.key[cell['fixture']],cell['phase']))
            del reply['body']['usage']
            run.submit(cell['id'],{cell['id']:reply})
            self.assertTrue(run.stopped)
            self.assertEqual(run.finish()['simulated_outcome'],'INCONCLUSIVE')
            with self.assertRaises(PermissionError):
                run.submit(cell['id'],None)


if __name__=='__main__':
    unittest.main(verbosity=2)
