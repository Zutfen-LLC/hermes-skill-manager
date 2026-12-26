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

    def run_mock(self, overrides=None):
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
