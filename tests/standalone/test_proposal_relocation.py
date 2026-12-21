"""F06: heading context does not grant permission to move instructions."""

from hashlib import sha256
from unittest.mock import patch

from support import snapshot
from test_proposals import ProposalTestBase
from hermes_skill_manager.proposal_provider import FakeProvider, ProviderConfig
from hermes_skill_manager.proposals import run_proposal


REPORTED = 'Every deployment begins by running `preflight`. Abort immediately if it returns a nonzero exit code.'
CASES = (
    ('Deployment details', REPORTED),
    ('Notes', 'The deployment entry point is `preflight` for every invocation of the release workflow.'),
    ('Advanced', 'The dashboard displays the active release. Drain all workers ahead of promotion.'),
    ('Troubleshooting', 'The dashboard shows the queue depth. Halt the rollout if the queue remains saturated.'),
    ('Platform-specific notes', 'Access to a signed release manifest is a condition of opening the deployment window.'),
    ('Optional diagnostics', 'Every production rollout begins with a complete inventory of the target hosts.'),
    ('Provider-specific appendix', 'Initialization precedes registration, and registration precedes traffic admission for all deployments.'),
    ('FAQ', 'At the first sign of a timeout, abandon the attempt and leave the original workload in place.'),
    ('Incident history', '2026-11-02: Session incident #12: the worker stalled during rollout. Freeze traffic until it settles.'),
    ('Background', 'The dashboard contains the current rollout totals. Quiesce the service ahead of migration.'),
)
HISTORY = ('2026-11-02: Session incident #13: the worker stalled during the isolated test ' 
           'and the operator restarted the worker.')


class F06RelocationTests(ProposalTestBase):
    def test_exact_reported_reproduction_has_no_changes(self):
        self.write('demo', body=f'## Deployment details\n\n{REPORTED}\n')
        before = snapshot(self.root)
        out = self.tmp / 'out'
        report = run_proposal(self.root, 'demo', artifact_dir=out)
        item = report['proposal']['mapping'][1]
        self.assertEqual((report['status'], item['classification'], item['destination']['file']),
                         ('no_changes', 'keep', 'SKILL.md'), item)
        self.assertFalse(out.exists())
        self.assertEqual(snapshot(self.root), before)

    def test_instructions_keep_verbatim_main_body_context(self):
        for index, (heading, text) in enumerate(CASES):
            with self.subTest(heading=heading, text=text):
                context = f'## {heading}\n\n{text}\n'.encode()
                package = self.write('demo', body=context.decode() + f'\n## Changelog\n\n{HISTORY}\n')
                before = snapshot(self.root)
                out = self.tmp / f'out-{index}'
                report = run_proposal(self.root, 'demo', artifact_dir=out)
                self.assertEqual(report['status'], 'proposed', report.get('reason'))
                main = (out / 'candidate' / 'SKILL.md').read_bytes()
                self.assertEqual(main.count(context), 1)
                self.assertNotIn(HISTORY.encode(), main)
                item = next(row for row in report['proposal']['mapping']
                            if row['sha256'] == sha256((text + '\n').encode()).hexdigest())
                self.assertEqual(item['classification'], 'keep')
                self.assertEqual(item['destination']['file'], 'SKILL.md')
                self.assertTrue(report['proposal']['verification']['protected_occurrences_preserved'])
                self.assertEqual(snapshot(self.root), before)
                self.assertEqual(report['native_source_preserved']['before']['SKILL.md'],
                                 sha256((package / 'SKILL.md').read_bytes()).hexdigest())

    def test_fake_provider_cannot_relocate_the_same_instructions(self):
        original = FakeProvider.generate

        def relocate(provider, request):
            plan = original(provider, request)
            plan.dispositions['b0002'] = {'action': 'relocate', 'reference': 'references/unsafe.md'}
            return plan

        for index, (heading, text) in enumerate(CASES):
            with self.subTest(heading=heading, text=text):
                self.write('demo', body=f'## {heading}\n\n{text}\n')
                before = snapshot(self.root)
                out = self.tmp / f'out-{index}'
                with patch.object(FakeProvider, 'generate', relocate):
                    report = run_proposal(self.root, 'demo', artifact_dir=out,
                                          provider_config=ProviderConfig(name='fake', max_cost_usd=1))
                self.assertEqual((report['status'], report.get('reason')),
                                 ('rejected', 'plan_violates_preservation'))
                self.assertFalse(out.exists())
                self.assertEqual(snapshot(self.root), before)
