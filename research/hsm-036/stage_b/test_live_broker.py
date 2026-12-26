"""Synthetic tests: no real key, socket path, binding or inference."""
import concurrent.futures
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import live_broker as g
import live_host as h
import stage_b as b

COMMIT = '1' * 40
HASHES = {k: '2' * 64 for k in g.FILES} | {g.OWNER_DECISION_FILE: g.OWNER_DECISION_SHA256}
NOW = 300
ID = b.screen_ids()[0]
KEY = b'synthetic-test-canary-not-a-key'


def preflight(mode='mock'):
    pf = {'route': b.mock_route(), 'account': dict.fromkeys(g.ACCOUNT, True), 'mode': mode,
          'isolation_evidence_sha256': '4' * 64, 'ci_evidence_sha256': '5' * 64, 'observed_at_s': NOW,
          'account_provenance': {'classification': ('synthetic_control' if mode == 'mock' else
                                 'authenticated_account_readback'), 'independently_verified': mode == 'live',
                                 'owner_decision_sha256': None}}
    return pf | {'account_evidence_sha256': b.sha(b.canonical(g.account_record(pf)))}


class Trial:
    def __init__(self, tmp, variant=None):
        self.t = 5.0
        self.state, self.anchor = Path(tmp) / 'disposable', Path(tmp) / 'independent'
        for d in (self.state, self.anchor):
            d.mkdir()
        self.broker = g.Broker(self.state, self.anchor, clock=lambda: self.t)
        self.receipt = g.initial_evidence(COMMIT, HASHES, preflight(), NOW, mock=True)
        self.panel = b.load()
        self.sent = []
        self.variant = variant
        self.rid = ID

    def start(self):
        data = b.canonical(self.receipt)
        self.broker.start(data, b.sha(data), COMMIT, HASHES, NOW, mock=True)

    def reply(self, payload, deadline):
        self.sent.append((self.rid, payload))
        if b.parse(payload) != b.request(self.rid, self.panel):
            raise AssertionError('nonfrozen payload')
        rows = self.broker.rows()
        if rows[-1]['type'] != 'reserve' or rows[-1]['request_id'] != self.rid:
            raise AssertionError('send before reservation')
        if self.variant == 'interrupt':
            raise KeyboardInterrupt
        if self.variant == 'timeout':
            self.t = deadline + 1
        else:
            self.t += 1
        if self.variant == 'transport':
            return None, 'transport'
        reply = b.control(self.rid, self.panel, self.variant)
        u = reply['body']['usage']
        reply['reported_usd'] = str(u['cost']) if 'cost' in u else None
        if self.variant == 'model':
            reply['body']['model'] = 'other-model'
        if self.variant == 'missing_usage':
            del reply['body']['usage']
        if self.variant == 'bad_usage':
            reply['body']['usage']['completion_tokens_details'] = None
        if self.variant == 'price':
            reply['reported_usd'] = '0.000000001'  # Lower than quote is also unexplained.
        if self.variant == 'overrun':
            u['completion_tokens'] = 9000
            u['total_tokens'] = 9800
        return reply, None

    def run(self, rid, variant=None):
        self.rid, self.variant = rid, variant
        return self.broker.dispatch('/experiment/chat', rid, self.reply)

    def report(self):
        return g.replay(self.broker.ledger.read_bytes(), self.broker.witness.read_bytes(), self.receipt,
                        (self.anchor / 'claim.json').read_bytes())


class AccountProvenance(unittest.TestCase):
    ATTESTATION = ('92f29df7925c3d271c2c4e5814d7abcd1466c100674edbca2aac2704f8e30e6c')
    OWNER = {'classification': 'owner_attestation', 'independently_verified': False,
             'owner_decision_sha256': ATTESTATION}
    READBACK = {'classification': 'authenticated_account_readback', 'independently_verified': True,
                'owner_decision_sha256': None}

    def inputs(self, root, provenance, *, change_record=None):
        pf = preflight(mode='live')
        pf['account_provenance'] = provenance
        account = {'provenance': provenance, 'checked_at_s': NOW, 'model': b.MODEL,
                   'provider': b.TAG, 'checks': pf['account']}
        if change_record is not None:
            account = account | change_record
        records = {'account': account, 'isolation': h.isolation_record(COMMIT, HASHES),
                   'ci': {'head_sha': COMMIT, 'jobs': dict.fromkeys(
                       ('offline-verification', 'standalone', 'hermes-integration'), 'success')}}
        for kind, record in records.items():
            raw = b.canonical(record)
            g.immutable(root / h.MAP[kind], raw)
            pf[kind + '_evidence_sha256'] = b.sha(raw)
        return pf

    def test_owner_attestation_admits_and_replays_without_readback_claim(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            t = Trial(root)
            pf = self.inputs(root, self.OWNER)
            receipt = g.initial_evidence(COMMIT, HASHES, pf, NOW, mock=False)
            h.validate_reads(receipt, root)
            raw = b.canonical(receipt)
            t.broker.start(raw, b.sha(raw), COMMIT, HASHES, NOW)
            self.assertIsNotNone(t.run(ID))  # deliberately injected in-process transport only
            wire = b.parse(t.sent[0][1])
            self.assertEqual(wire['model'], b.MODEL)
            self.assertEqual({k: wire['provider'][k] for k in ('only', 'quantizations', 'allow_fallbacks',
                             'data_collection', 'zdr', 'require_parameters')},
                             {'only': [b.TAG], 'quantizations': ['fp8'], 'allow_fallbacks': False,
                              'data_collection': 'deny', 'zdr': True, 'require_parameters': True})
            self.assertEqual(receipt['authority'], g.AUTHORITY)
            self.assertEqual(receipt['limits'], {'calls': 20, 'input': 163840, 'output': 97920,
                             'price_in_nusd': 98, 'price_out_nusd': 294, 'reservation_nusd': 44_844_800,
                             'local_expenditure_nusd': 100_000_000, 'call_seconds': 60, 'campaign_seconds': 1200})
            with self.assertRaises(PermissionError):
                t.run(ID)
            t.broker.mark_terminal('interrupted')
            t.receipt = receipt
            self.assertEqual(b.parse(t.report())['account_provenance'], self.OWNER)
            with self.assertRaises(PermissionError):
                g.Broker(t.state, t.anchor).start(raw, b.sha(raw), COMMIT, HASHES, NOW)
            t.receipt = receipt | {'preflight': pf | {'account_provenance': self.READBACK}}
            with self.assertRaisesRegex(PermissionError, 'conflicts with admission'):
                t.report()

    def test_authenticated_readback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pf = self.inputs(root, self.READBACK)
            receipt = g.initial_evidence(COMMIT, HASHES, pf, NOW, mock=False)
            h.validate_reads(receipt, root)
            self.assertEqual(receipt['preflight']['account_provenance'], self.READBACK)

    def test_missing_malformed_or_unauthorized_provenance(self):
        pf = preflight(mode='live')
        absent = {k: v for k, v in pf.items() if k != 'account_provenance'}
        self.assertRaises(PermissionError, g.initial_evidence, COMMIT, HASHES, absent, NOW, mock=False)
        for value in (None, {}, [], self.OWNER | {'classification': []},
                      self.OWNER | {'classification': 'synthetic_control'},
                      self.OWNER | {'owner_decision_sha256': '0' * 64},
                      self.OWNER | {'independently_verified': 0},
                      self.OWNER | {'independently_verified': True},
                      self.READBACK | {'independently_verified': False},
                      self.READBACK | {'owner_decision_sha256': self.ATTESTATION}):
            with self.subTest(value=value):
                bad = pf | {'account_provenance': value}
                bad['account_evidence_sha256'] = b.sha(b.canonical(g.account_record(bad)))
                self.assertRaises(PermissionError, g.initial_evidence, COMMIT, HASHES, bad, NOW, mock=False)

    def test_conflicting_account_artifact_and_changed_owner_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pf = self.inputs(root, self.OWNER, change_record={'provenance': self.READBACK})
            with self.assertRaisesRegex(PermissionError, 'conflicts with admission'):
                g.initial_evidence(COMMIT, HASHES, pf, NOW, mock=False)
            pf['account_evidence_sha256'] = b.sha(b.canonical(g.account_record(pf)))
            receipt = g.initial_evidence(COMMIT, HASHES, pf, NOW, mock=False)
            with self.assertRaisesRegex(PermissionError, 'artifact drift'):
                h.validate_reads(receipt, root)
            with self.assertRaisesRegex(PermissionError, 'owner decision record drift'):
                g.initial_evidence(COMMIT, HASHES | {g.OWNER_DECISION_FILE: '0' * 64}, pf, NOW, mock=False)

    def test_owner_provenance_does_not_waive_policy_or_route(self):
        with tempfile.TemporaryDirectory() as temp:
            pf = self.inputs(Path(temp), self.OWNER)
            for key in g.ACCOUNT:
                bad = pf | {'account': pf['account'] | {key: False}}
                bad['account_evidence_sha256'] = b.sha(b.canonical(g.account_record(bad)))
                with self.assertRaisesRegex(PermissionError, 'effective account policy'):
                    g.initial_evidence(COMMIT, HASHES, bad, NOW, mock=False)
            for key, value in (('zdr', False), ('data_collection', 'allow'), ('safety_retention', True),
                               ('endpoint', 'deepinfra/fp8/priority')):
                with self.assertRaisesRegex(PermissionError, 'route, ZDR or price ceiling'):
                    g.initial_evidence(COMMIT, HASHES, pf | {'route': pf['route'] | {key: value}}, NOW, mock=False)


class LiveQualification(unittest.TestCase):
    def trial(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Trial(tmp.name)

    def test_admission_fail_closed(self):
        t = self.trial()
        with self.assertRaises(PermissionError):
            t.run(ID)
        for value in (None, b'{', b'{}', b.canonical(t.receipt)):
            with self.subTest(value=value):
                raw = value or b''
                with self.assertRaises((ValueError, PermissionError)):
                    t.broker.start(raw, b.sha(raw), COMMIT, HASHES, NOW)
        for field, value in [('frozen_sha256', '0' * 64), ('preparation_sha', '0' * 40),
                             ('arms', {}), ('limits', {}), ('namespace', 'other'), ('authority', 'other'),
                             ('provider', 'different'), ('model', 'different')]:
            with self.subTest(field=field):
                raw = b.canonical(t.receipt | {field: value})
                with self.assertRaises(PermissionError):
                    t.broker.start(raw, b.sha(raw), COMMIT, HASHES, NOW, mock=True)
        raw = b.canonical(t.receipt)
        for kwargs in [(NOW + 301, HASHES), (NOW, HASHES | {'live_broker.py': 'a' * 64})]:
            with self.assertRaises(PermissionError):
                t.broker.start(raw, b.sha(raw), COMMIT, kwargs[1], kwargs[0], mock=True)
        pf = preflight(mode='live')
        pf['account']['logging_off'] = False
        with self.assertRaises(PermissionError):
            g.initial_evidence(COMMIT, HASHES, pf, NOW, mock=False)
        self.assertEqual(t.sent, [])
        self.assertFalse(t.broker.ledger.exists())
        t.start()
        self.assertEqual(t.broker.phase, 'AUTHORIZED_DISPATCH')

    def test_route_order_and_duplicate(self):
        t = self.trial()
        t.start()
        for path in ('/anthropic/v1/messages', '/v1/chat/completions', '/experiment/status', '/other'):
            with self.assertRaises(PermissionError):
                t.broker.dispatch(path, ID, t.reply)
        for rid in (b.screen_ids()[1], b.validation_ids('A')[0], 'arbitrary'):
            with self.assertRaises(PermissionError):
                t.run(rid)
        self.assertEqual(t.sent, [])
        t.run(ID)
        with self.assertRaises(PermissionError):
            t.run(ID)
        self.assertEqual(len(t.sent), 1)

    def test_concurrent_reservation_boundary(self):
        t = self.trial()
        t.start()
        def try_id():
            try:
                t.run(ID)
                return True
            except PermissionError:
                return False
        with patch.dict(g.BUDGET, {'calls': 1}), concurrent.futures.ThreadPoolExecutor() as pool:
            self.assertEqual(sum(pool.map(lambda _: try_id(), range(8))), 1)
            with self.assertRaisesRegex(PermissionError, 'reservation limit'):
                t.run(b.screen_ids()[1])
        self.assertEqual(len(t.sent), 1)
        self.assertEqual([r['type'] for r in t.broker.rows()], ['armed', 'reserve', 'settle'])

    def test_interrupted_and_no_recreation_after_state_loss(self):
        t = self.trial()
        t.start()
        with self.assertRaises(KeyboardInterrupt):
            t.run(ID, 'interrupt')
        self.assertEqual(t.broker.rows()[-1]['type'], 'reserve')
        self.assertEqual(b.parse(t.report())['outcome'], 'INCONCLUSIVE')
        with self.assertRaises(PermissionError):
            t.run(ID)
        t.broker.mark_terminal('interrupted')
        self.assertEqual(t.broker.rows()[-1]['type'], 'halted')
        t.broker.ledger.unlink()  # owned temporary offline fixture only
        t.broker.witness.unlink()
        t.broker = g.Broker(t.state, t.anchor)
        with self.assertRaises(FileExistsError):  # independent one-use claim survives
            t.start()
        self.assertEqual(len(t.sent), 1)

    def test_stop_faults_and_preserve_reservations(self):
        for variant, expected in [('transport', 'transport'), ('timeout', 'timeout'), ('model', 'identity'),
                                  ('provider', 'identity'), ('usage', 'usage'), ('missing_usage', 'usage'),
                                  ('bad_usage', 'usage'), ('price', 'price_or_reservation_overrun'), ('overrun', 'usage')]:
            with self.subTest(variant=variant):
                t = self.trial()
                t.start()
                self.assertIsNone(t.run(ID, variant))
                rows = t.broker.rows()
                self.assertEqual(rows[-1]['reason'], expected)
                self.assertEqual(rows[1]['input'], b.INPUT)
                self.assertEqual(len(t.sent), 1)
                with self.assertRaises(PermissionError):
                    t.run(b.screen_ids()[1])
                self.assertEqual(b.parse(t.report())['outcome'], 'INCONCLUSIVE')

    def test_d_and_deadline(self):
        t = self.trial()
        t.start()
        for rid in b.screen_ids()[:3]:
            t.run(rid)
        t.run(b.screen_ids()[3], 'none_ignored')
        self.assertEqual(t.broker.rows()[-1]['reason'], 'reasoning_setting')
        t = self.trial()
        t.start()
        t.t += 1200
        t.run(ID)
        self.assertEqual(t.broker.rows()[-1]['reason'], 'deadline')
        self.assertFalse(t.sent)

    def test_invalid_outputs_are_scored_not_retried(self):
        t = self.trial()
        t.start()
        for rid, fault in zip(b.screen_ids(), ['exhausted', 'malformed', 'duplicate', 'missing']):
            t.run(rid, fault)
        rows = [r['result'] for r in t.broker.rows() if r['type'] == 'settle']
        self.assertEqual([r['stage'] for r in rows], ['completion', 'schema', 'coverage', 'coverage'])
        self.assertEqual(len(t.sent), 4)
        self.assertEqual(t.broker.phase, 'AUTHORIZED_DISPATCH')

    def test_complete_replay_and_damage(self):
        t = self.trial()
        t.start()
        rid = ID
        while rid is not None:
            rid = t.run(rid, 'exhausted' if rid.split('.')[1] == 'A' else None)
        report = t.report()
        rendered = b.parse(report)
        self.assertEqual(rendered['outcome'], 'QUALIFIED')
        self.assertEqual(rendered['candidate'], 'D')  # equal cost/latency: smaller cap beats B/C
        self.assertEqual(len(t.sent), 20)
        self.assertEqual(dict(t.sent)['HSM036B.D.s02.1'], t.sent[-1][1])
        self.assertEqual(report, t.report())
        ledger = t.broker.ledger.read_bytes()
        witness = t.broker.witness.read_bytes()
        claim = (t.anchor / 'claim.json').read_bytes()
        for l, w, c in ((ledger[:-1], witness, claim), (ledger, witness[:-1], claim),
                        (ledger.rsplit(b'\n', 2)[0] + b'\n', witness, claim), (ledger, witness, b'')):
            with self.assertRaises((ValueError, PermissionError)):
                g.replay(l, w, t.receipt, c)
        # Resealing an inconsistent amount does not mask a semantic replay fault.
        rows = t.broker.rows()
        altered = []
        for row in rows:
            fields = {k: v for k, v in row.items() if k not in ('type', 'seq', 'previous', 'namespace', 'sha256')}
            if row['seq'] == 1:
                fields['ceiling_nusd'] += 1
            altered.append(g.event(altered, row['type'], **fields))
        with self.assertRaisesRegex(PermissionError, 'replay differs'):
            g.replay(b''.join(map(b.canonical, altered)), b''.join(map(g.witness_line, altered)), t.receipt, claim)

    def test_frozen_inputs_refused(self):
        t = self.trial()
        with patch.object(b, 'FROZEN_SHA256', 'a' * 64):
            with self.assertRaisesRegex(ValueError, 'freeze root digest'):
                t.start()
        self.assertEqual(t.sent, [])
        t.start()
        with patch.object(b, 'FROZEN_SHA256', 'a' * 64):
            with self.assertRaisesRegex(ValueError, 'freeze root digest'):
                t.run(ID)
        self.assertEqual(t.sent, [])

    def test_route_metadata_requires_exact_eligible_endpoint(self):
        endpoint = {'tag': b.TAG, 'model_id': b.MODEL, 'provider_name': b.PROVIDER, 'status': 0,
                    'quantization': 'fp8', 'supported_parameters': list(g.CAPABILITIES), 'safety_retention': False,
                    'pricing': {'prompt': '0.000000098', 'completion': '0.000000294', 'input_cache_read': '0.0000000029'}}
        calls = []
        def get(method, path, payload, headers, _deadline):
            calls.append((method, headers, payload))
            rows = [endpoint, endpoint | {'tag': 'deepinfra/fp8/priority'}]
            result = rows if path == '/api/v1/endpoints/zdr' else {'id': b.MODEL, 'endpoints': rows}
            return 200, b.canonical({'data': result})
        self.assertEqual(h.public_route(10, http=get), b.mock_route())
        self.assertEqual(calls, [('GET', {'Accept': 'application/json'}, None)] * 2)
        for k, v in [('safety_retention', True), ('service_tier', 'priority'), ('supported_parameters', ['seed']),
                     ('pricing', endpoint['pricing'] | {'completion': '0.000000295'})]:
            with self.subTest(field=k), patch.dict(endpoint, {k: v}):
                with self.assertRaises(PermissionError):
                    h.public_route(10, http=get)

    def test_no_arm_without_account_evidence(self):
        t = self.trial()
        root = t.state
        (root / 'control').mkdir(mode=0o700)
        root.chmod(0o700)
        raw = b.canonical(g.initial_evidence(COMMIT, HASHES, preflight(mode='live'), NOW, mock=False))
        g.immutable(root / 'control' / 'owner-admission.json', raw)
        with patch.object(h, 'HOST_ROOT', root), patch.object(h.socket, 'gethostname', return_value='hermes'), \
                patch.object(h, 'deployed', return_value=HASHES), patch.object(h.time, 'time', return_value=NOW), \
                patch.object(h, 'get_key', side_effect=AssertionError('no key read')), \
                patch.object(h, 'child', side_effect=AssertionError('no worker start')):
            with self.assertRaises(FileNotFoundError):
                h.arm(COMMIT, b.sha(raw))
        self.assertFalse((root / 'independent-send-anchor').exists())
        self.assertFalse((root / 'live-evidence').exists())

    def test_http_one_post_exact_payload_and_secret_refusal(self):
        panel = b.load()
        payload = b.canonical(b.request(ID, panel))
        original = b.control(ID, panel)['body']
        original['choices'][0]['message']['reasoning'] = 'BOGUS_RAW_REASONING'
        original['unneeded'] = 'BOGUS_EXTRA'
        calls = []
        def http(method, path, data, headers, deadline):
            calls.append((method, path, data, headers, deadline))
            return 200, b.canonical(original)
        env, error = h.transport(KEY, payload, 40, http=http)
        self.assertIsNone(error)
        self.assertEqual(calls, [('POST', '/api/v1/chat/completions', payload, {'Authorization': 'Bearer ' + KEY.decode(),
                               'Content-Type': 'application/json', 'Accept': 'application/json'}, 40)])
        self.assertNotIn(b'BOGUS_', b.canonical(env))
        self.assertEqual(h.clean_response(429, KEY, 0.1, KEY), (None, 'privacy'))
        original['choices'][0]['message']['content'] = KEY.decode()
        encoded = b.canonical(original).replace(KEY, KEY.replace(b'-', b'\\u002d'))
        self.assertEqual(h.clean_response(200, encoded, .1, KEY), (None, 'privacy'))
        original['choices'][0]['message']['content'] = None
        for exc, reason in ((TimeoutError, 'timeout'), (OSError, 'transport')):
            calls.clear()
            def fail(*args):
                calls.append(args)
                raise exc
            self.assertEqual(h.transport(KEY, payload, 40, http=fail), (None, reason))
            self.assertEqual(len(calls), 1)

    def test_cached_decimal_accounting(self):
        t = self.trial()
        t.start()
        def cached(payload, deadline):
            reply, error = t.reply(payload, deadline)
            body = reply['body']
            u = body['usage']
            u['prompt_tokens_details'] = {'cached_tokens': 1, 'cache_write': False}
            cost = (Decimal(799 * 98 + 1200 * 294) + Decimal('2.9')) / 10**9
            u['cost'], reply['reported_usd'] = float(cost), str(cost)
            return reply, error
        self.assertIsNotNone(t.broker.dispatch('/experiment/chat', ID, cached))
        self.assertEqual(b.parse(t.report())['attempts'][0]['reported_usd'], '0.0004311049')


if __name__ == '__main__':
    unittest.main()
