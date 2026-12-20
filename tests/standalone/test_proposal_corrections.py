"""HSM-007-FIX1 regressions; fixtures and transports are strictly synthetic."""
from dataclasses import replace
import json
import os
from pathlib import Path
import unittest.mock

from test_proposals import ProposalTestBase
from support import snapshot
from hermes_skill_manager import proposals
from hermes_skill_manager.proposal_provider import (
    FakeProvider, OpenAICompatibleProvider, ProviderConfig, ProviderError,
)

PROSE = 'The synthetic catalog contains one row for each sample collected during the previous lab run.'
APPROVAL = 'Obtain maintainer approval before submitting any change to the synthetic catalog.'
INCIDENT = '2026-11-02: Session incident #12: the synthetic worker restarted after the queue drained in the isolated lab.'


class F01Costs(ProposalTestBase):
    config = ProviderConfig(name='openai-compatible', allow_skill_transmission=True,
                            model='synthetic-byte-v1', endpoint='https://example.invalid/v1',
                            usd_per_1k_tokens=1.0, max_output_tokens=9, max_cost_usd=10.0)

    def request(self, text):
        return {'skill_name': 'demo', 'package_digest': 'digest', 'supporting_files': [{'path': 'assets/a.txt', 'bytes': 42}],
                'blocks': [{'id': 'b0001', 'kind': 'paragraph', 'text': text}]}

    def response(self, usage):
        return {'choices': [{'message': {'content': '{"plan":{"b0001":{"action":"keep"}}}'}}],
                'usage': usage}

    def test_complete_request_exact_boundary_and_zero_dispatch_below_it(self):
        for text in ('e\u0301新🛰️' * 65, 'Q7=X,;0' * 91, ''):
            with self.subTest(text=text[:12]):
                request = self.request(text)
                transport = unittest.mock.Mock(return_value=self.response(
                    {'prompt_tokens': 20, 'completion_tokens': 9, 'total_tokens': 29}))
                probe = OpenAICompatibleProvider(self.config, transport=transport)
                payload = {'model': self.config.model, 'messages': probe._prompt(request),
                           'max_tokens': 9, 'temperature': 0}
                wire = json.dumps(payload, ensure_ascii=True).encode('utf-8')
                # Independent synthetic endpoint specification: one token per wire byte
                # and 64 tokens of server framing; all 9 possible output tokens billed.
                for insufficient in (len(wire) + 9, len(wire) + 64 + 8):
                    guard = OpenAICompatibleProvider(replace(self.config, max_cost_usd=insufficient / 1000), transport=transport)
                    error = None
                    try:
                        guard.generate(request)
                    except ProviderError as exc:
                        error = exc.reason
                    transport.assert_not_called()
                    self.assertEqual(error, 'cost_limit_exceeded')
                guard = OpenAICompatibleProvider(replace(self.config, max_cost_usd=(len(wire) + 64 + 9) / 1000), transport=transport)
                plan = guard.generate(request)
                transport.assert_called_once_with(payload)
                self.assertEqual(plan.estimated_cost_usd, 0.029)

    def test_unknown_endpoint_or_model_never_dispatches(self):
        for config in (replace(self.config, model='unbounded'), replace(self.config, endpoint='https://other.invalid/v1')):
            with self.subTest(config=config):
                transport = unittest.mock.Mock(return_value=self.response({'prompt_tokens': 20, 'completion_tokens': 0, 'total_tokens': 20}))
                reason = None
                try:
                    OpenAICompatibleProvider(config, transport=transport).generate(self.request(PROSE))
                except ProviderError as exc:
                    reason = exc.reason
                transport.assert_not_called()
                self.assertEqual(reason, 'provider_bound_unavailable')

    def test_invalid_pricing_rejected_without_dispatch(self):
        for price in (True, -1, 0, float('nan'), float('inf'), 0.01):
            with self.subTest(price=price):
                transport = unittest.mock.Mock(return_value=self.response({'prompt_tokens': 1, 'completion_tokens': 0, 'total_tokens': 1}))
                with self.assertRaises(ProviderError):
                    OpenAICompatibleProvider(replace(self.config, usd_per_1k_tokens=price), transport=transport).generate(self.request(PROSE))
                transport.assert_not_called()

    def test_invalid_usage_is_not_a_cost_receipt(self):
        valid = {'prompt_tokens': 20, 'completion_tokens': 2, 'total_tokens': 22}
        for usage in (None, [], {}, *({**valid, 'prompt_tokens': n} for n in (True, -20, float('nan'), float('inf'), 20.0, '20', 9999)),
                      {**valid, 'completion_tokens': 10, 'total_tokens': 30}, {**valid, 'total_tokens': 21}):
            with self.subTest(usage=usage):
                transport = unittest.mock.Mock(return_value=self.response(usage))
                with self.assertRaises(ProviderError) as caught:
                    OpenAICompatibleProvider(self.config, transport=transport).generate(self.request(PROSE))
                self.assertEqual(caught.exception.reason, 'invalid_provider_usage')
                self.assertNotIn(' USD', str(caught.exception))
                transport.assert_called_once()


class F02Identity(ProposalTestBase):
    refusal_attempt = 0

    def refuse(self, selector='cat/demo', reason=None):
        before = snapshot(self.root)
        self.refusal_attempt += 1
        out = self.tmp / f'artifacts-{self.refusal_attempt}'
        existing = set(self.tmp.iterdir())
        transmit = unittest.mock.Mock()
        report = proposals.run_proposal(self.root, selector, artifact_dir=out,
                                       provider_config=ProviderConfig(name='fake', max_cost_usd=1, on_call=transmit))
        transmit.assert_not_called()
        self.assertEqual(report['status'], 'rejected', report)
        if reason:
            self.assertEqual(report['reason'], reason)
        self.assertFalse(out.exists())
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(set(self.tmp.iterdir()), existing)

    def test_declared_collision_with_other_basename(self):
        self.write('cat/demo', 'declared')
        self.write('other/declared', 'different')
        self.refuse()
        self.refuse('declared', 'ambiguous_selection')

    def test_basename_collision_with_other_declared(self):
        self.write('cat/demo', 'declared')
        self.write('other/peer', 'demo')
        self.refuse()
        self.refuse('demo', 'ambiguous_selection')

    def test_alias_collision_and_chain(self):
        self.write('cat/demo', 'declared')
        self.write('other/peer', 'peer')
        path = self.root / 'skills' / 'cat' / 'peer'
        path.symlink_to('demo')
        self.refuse()
        path.unlink()
        path.symlink_to('../shortcut')
        (self.root / 'skills' / 'shortcut').symlink_to('cat/demo')
        self.refuse()

    def test_alternate_positive_wins_and_absent_protection_is_native_false(self):
        self.write('cat/demo', 'declared', usage={'created_by': 'agent'})
        path = self.root / 'skills' / 'cat' / 'shortcut'
        path.symlink_to('demo')
        for key in ('cat/shortcut', 'shortcut', 'cat/demo', 'demo'):
            for field in ('locked', 'pinned'):
                with self.subTest(key=key, field=field):
                    self.set_usage({'declared': {'created_by': 'agent', field: False}, key: {field: True}})
                    self.refuse(reason=field)
        self.set_usage({'declared': {'created_by': 'agent'}})
        report = proposals.run_proposal(self.root, 'cat/demo')
        self.assertTrue(report['eligibility']['eligible'])
        self.assertIs(report['eligibility']['protection']['locked'], False)
        self.assertIs(report['eligibility']['protection']['pinned'], False)

    def test_malformed_fields_and_ambiguous_ownership(self):
        self.write('cat/demo', 'declared')
        for record in (None, {'locked': 'false'}, {'pinned': 0}, {'locked': None},
                       {'created_by': []}, {'agent_created': 'yes'}, {'created_by': 'installed'},
                       {'created_by': 'learn'}, {'agent_created': False}):
            with self.subTest(record=record):
                self.set_usage({'declared': {'created_by': 'agent'}, 'demo': record})
                self.refuse()

    def test_unsupported_peer_blocks_uniqueness(self):
        self.write('cat/demo', 'declared')
        self.write('other/peer', 'peer', frontmatter_name='not supported')
        self.refuse()

    def test_fresh_index_blocks_collision_before_publish(self):
        self.write('cat/demo', 'declared')
        out = self.tmp / 'out'
        source = snapshot(self.root / 'skills' / 'cat' / 'demo')
        wrote_peer = []

        def add_peer():
            self.write('other/peer', 'demo')
            wrote_peer.append(snapshot(self.root))

        report = proposals.run_proposal(self.root, 'cat/demo', artifact_dir=out,
                                       provider_config=ProviderConfig(name='fake', max_cost_usd=1, on_call=add_peer))
        self.assertEqual(report.get('reason'), 'protection_changed')
        self.assertFalse(out.exists())
        self.assertEqual(snapshot(self.root), wrote_peer[0])
        self.assertEqual(snapshot(self.root / 'skills' / 'cat' / 'demo'), source)


class F03Occurrences(ProposalTestBase):
    def test_scoped_and_protected_duplicates_kept_and_distinct(self):
        recovery = 'Restore the recorded snapshot and run the integrity check after the service recovers.'
        conditional = 'Capture the queue state and attach the recorded evidence to the synthetic run report.'
        cases = {
            'procedures': f'## First procedure\n\n{APPROVAL}\n\n## Second procedure\n\n{APPROVAL}\n',
            'recovery': f'## Early recovery\n\n{recovery}\n\n## Late recovery\n\n{recovery}\n',
            'conditions': f'## Cold start\n\nIf the service is stopped:\n\n{conditional}\n\nIf the service is paused:\n\n{conditional}\n',
            'indentation': f'## Background\n\n    {PROSE}\n\n{PROSE}\n',
            'same section': f'## Deploy\n\n{APPROVAL}\n\n{APPROVAL}\n',
        }
        for label, body in cases.items():
            with self.subTest(label=label):
                self.write('demo', body=body)
                before = snapshot(self.root)
                report = proposals.run_proposal(self.root, 'demo')
                self.assertIn('proposal', report, report.get('reason'))
                result = report['proposal']
                self.assertEqual(result['plan']['actions']['deduplicate'], 0)
                self.assertTrue(any('duplicate' in row['code'] for row in result['warnings']))
                destinations = [tuple(row['destination']['lines']) for row in result['mapping']
                                if row['destination']['file'] == 'SKILL.md']
                self.assertEqual(len(destinations), len(set(destinations)))
                self.assertTrue(result['verification']['protected_occurrences_preserved'])
                self.assertEqual(snapshot(self.root), before)

    def test_safe_adjacent_plain_prose_can_be_deduplicated(self):
        self.write('demo', body=f'## Catalog\n\n{PROSE}\n\n{PROSE}\n')
        report = proposals.run_proposal(self.root, 'demo')
        self.assertEqual(report['proposal']['plan']['actions']['deduplicate'], 1)

    def test_declarative_obligation_is_not_plain_description(self):
        instruction = 'The reviewer is to obtain written sign-off from the change owner and log the outcome.'
        self.write('demo', body=f'## Procedure\n\n{instruction}\n\n{instruction}\n')
        report = proposals.run_proposal(self.root, 'demo')
        self.assertEqual(report['status'], 'no_changes')
        self.assertEqual(report['proposal']['plan']['actions']['deduplicate'], 0)
        self.assertEqual(report['proposal']['verification']['protected_occurrence_count'], 3)

    def test_fence_length_and_setext_trigger_are_protected_contexts(self):
        body = (f'When to Use\n===========\n\n{PROSE}\n\n{PROSE}\n\n'
                f'## Examples\n\n````text\n```\n\n{PROSE}\n\n{PROSE}\n````\n')
        self.write('demo', body=body)
        report = proposals.run_proposal(self.root, 'demo')
        self.assertEqual(report['status'], 'no_changes')
        mapping = report['proposal']['mapping']
        self.assertEqual([item['kind'] for item in mapping], ['heading', 'paragraph', 'paragraph', 'heading', 'code'])
        self.assertTrue(report['proposal']['verification']['protected_occurrences_preserved'])

    def test_fake_cannot_remove_protected_occurrence(self):
        self.write('demo', body=f'## Procedure\n\n{APPROVAL}\n\n{APPROVAL}\n')
        before = snapshot(self.root)
        out = self.tmp / 'out'
        config = ProviderConfig(name='fake', max_cost_usd=1)
        orig = FakeProvider.generate

        def tamper(provider, request):
            plan = orig(provider, request)
            plan.dispositions['b0003'] = {'action': 'deduplicate'}
            return plan

        with unittest.mock.patch.object(FakeProvider, 'generate', tamper):
            report = proposals.run_proposal(self.root, 'demo', artifact_dir=out, provider_config=config)
        self.assertEqual(report.get('reason'), 'plan_violates_preservation')
        self.assertFalse(out.exists())
        self.assertEqual(snapshot(self.root), before)


class F04Capacity(ProposalTestBase):
    def test_original_patch_and_exact_submission_boundaries(self):
        main = self.write('demo', body='## Overview\n\nCafe\u0301 🛰\n') / 'SKILL.md'
        base = main.read_bytes().decode('utf-8').replace('---\nname', '---\r\nname', 1).replace('Overview\n', 'Overview\r', 1)
        for target in (99_999, 100_000, 100_001):
            with self.subTest(target=target):
                raw = ('\ufeff' + base + 'x' * (target - len(base) - 1)).encode('utf-8')
                main.write_bytes(raw)
                before = snapshot(self.root)
                report = proposals.run_proposal(self.root, 'demo')
                self.assertEqual(report['status'], 'no_changes', report)
                result = report['proposal']
                capacity = result['native_capacity']
                expected_patch = raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
                self.assertEqual(capacity['before']['content_chars'], len(expected_patch))
                self.assertEqual(capacity['after']['content_chars'], target)
                self.assertEqual(capacity['after']['remaining_chars'], max(0, 100_000 - target))
                self.assertEqual(capacity['after']['over_limit_chars'], max(0, target - 100_000))
                self.assertIs(capacity['candidate_within_size_limit'], target <= 100_000)
                self.assertNotIn('writable_after', capacity)
                self.assertEqual(result['metrics']['main_bytes']['after'], len(raw))
                self.assertEqual(result['metrics']['body_chars']['after'], len(base.split('---\n')[-1]) + target - len(base) - 1)
                self.assertEqual(snapshot(self.root), before)


class AdditionalReview(ProposalTestBase):
    def test_artifacts_refuse_overlap_native_stores(self):
        self.write('demo')
        external = self.tmp / 'external'
        external.mkdir()
        create = self.tmp / 'not-yet-created'
        (self.root / 'config.yaml').write_text(f'skills:\n  external_dirs: [{external}]\n  create_dir: {create}\n')
        before = snapshot(self.root)
        transmit = unittest.mock.Mock()
        config = ProviderConfig(name='fake', max_cost_usd=1, on_call=transmit)
        for out in (external / 'artifact', create):
            with self.subTest(out=out):
                report = proposals.run_proposal(self.root, 'demo', artifact_dir=out, provider_config=config)
                self.assertEqual(report.get('reason'), 'artifact_inside_native_skills')
                self.assertFalse(out.exists())
        transmit.assert_not_called()
        self.assertEqual(snapshot(self.root), before)

    def test_artifacts_refuse_resolved_alias_and_recheck_store_after_provider(self):
        self.write('demo')
        external = self.tmp / 'external'
        external.mkdir()
        alias = self.tmp / 'alias'
        alias.symlink_to(external, target_is_directory=True)
        conf = self.root / 'config.yaml'
        conf.write_text(f'skills:\n  external_dirs:\n  - {external}\n')
        rejected = proposals.run_proposal(self.root, 'demo', artifact_dir=alias / 'out')
        self.assertEqual(rejected.get('reason'), 'artifact_inside_native_skills')
        self.assertFalse((external / 'out').exists())
        out = self.tmp / 'out'
        calls = []

        def change_store():
            conf.write_text(f'skills:\n  create_dir: {out}\n')
            calls.append(snapshot(self.root))

        report = proposals.run_proposal(self.root, 'demo', artifact_dir=out,
                                       provider_config=ProviderConfig(name='fake', max_cost_usd=1, on_call=change_store))
        self.assertEqual(report.get('reason'), 'artifact_inside_native_skills')
        self.assertFalse(out.exists())
        self.assertEqual(len(calls), 1)
        self.assertEqual(snapshot(self.root), calls[0])

    def test_unresolved_reference_in_existing_support_blocks_validation(self):
        self.write('demo', extra_files={'references/notes.md': b'[record](record.md)\n'})
        out = self.tmp / 'out'
        report = proposals.run_proposal(self.root, 'demo', artifact_dir=out)
        self.assertEqual(report.get('reason'), 'unresolved_reference')
        self.assertFalse(out.exists())

    def test_unresolved_existing_reference_never_published(self):
        self.write('demo', body=f'## Incident log\n\n{INCIDENT} The record is in references/missing.md.\n')
        before = snapshot(self.root)
        out = self.tmp / 'out'
        transmit = unittest.mock.Mock()
        report = proposals.run_proposal(self.root, 'demo', artifact_dir=out,
                                       provider_config=ProviderConfig(name='fake', max_cost_usd=1, on_call=transmit))
        self.assertNotEqual(report['status'], 'proposed')
        self.assertFalse(report.get('proposal', {}).get('verification', {}).get('references_resolved'))
        transmit.assert_not_called()
        self.assertFalse(out.exists())
        self.assertEqual(snapshot(self.root), before)

    def test_relocated_block_reference_is_a_candidate_dependency(self):
        self.write('demo', body=f'## Incident log\n\n{INCIDENT} The record is in references/record.md.\n',
                   extra_files={'references/record.md': b'Existing source record.\n'})
        report = proposals.run_proposal(self.root, 'demo')
        self.assertEqual(report['status'], 'proposed')
        self.assertIn('references/record.md', report['proposal']['references']['mentions'])
        self.assertTrue(report['proposal']['verification']['references_resolved'])

    def test_stamp_cannot_assert_linter_is_pinned(self):
        fake = self.tmp / 'fake'
        (fake / 'tools').mkdir(parents=True)
        (fake / 'tools' / 'skill_linter.py').write_text('raise RuntimeError("must never import")\n')
        self.write('demo')
        (fake / 'install-stamp.json').write_text(json.dumps({'commit': proposals.PINNED_HERMES_REVISION}))
        report = proposals.run_proposal(self.root, 'demo', native_hermes=fake)
        self.assertEqual(report['reason'], 'native_lint_unavailable')
        self.assertIn('checkout', report['detail'])
