"""Stage B host broker protocol, local spending gate and evidence replay.

The broker owns payload construction, selection, reservation and grading.
The sandbox can request a frozen cell ID only. This module has no network
client, real credential loader, or implicit way to arm.
"""
import contextlib
from decimal import Decimal, InvalidOperation
import fcntl
import os
from pathlib import Path
import re
import time

import stage_b as b

PREPARATION = '7d74b580e33e792d462663266a3077976f743b9a'
START = '0198954fd018a051a9f0f4155e4155eb7b599909'
NAMESPACE = 'hsm036b-stage-b-r2-20261226'
AUTHORITY = 'HSM-036-B-LIVE revised owner authorization: supplier-side containment and billing-overrun protection waived; residual risk accepted; local budget retained'
BUDGET = {'calls': 20, 'input': 163840, 'output': 97920, 'price_in_nusd': b.PRICE_IN,
          'price_out_nusd': b.PRICE_OUT, 'reservation_nusd': b.BUDGET, 'local_expenditure_nusd': 100_000_000,
          'call_seconds': b.CALL_SECONDS, 'campaign_seconds': b.CAMPAIGN_SECONDS}
ACCOUNT = ('exact_key_account_binding', 'logging_off', 'strict_zdr', 'no_conflicting_routing',
           'no_response_plugins', 'no_byok', 'no_observability_export', 'account_route_available')
OWNER_DECISION_FILE = 'LIVE-R3-ADMISSION.md'
OWNER_DECISION_SHA256 = '92f29df7925c3d271c2c4e5814d7abcd1466c100674edbca2aac2704f8e30e6c'
ACCOUNT_PROVENANCE = {
    'owner_attestation': (False, OWNER_DECISION_SHA256),
    'authenticated_account_readback': (True, None),
    'synthetic_control': (False, None),
}
CAPABILITIES = ('reasoning', 'reasoning_effort', 'response_format', 'seed', 'max_tokens', 'temperature')
FILES = ('live_broker.py', 'live_host.py', 'live_worker.py', 'test_live_broker.py', 'stage_b.py',
         'verify.py', 'FROZEN.sha256', OWNER_DECISION_FILE)
HEX = re.compile(r'[0-9a-f]{64}\Z')
GEN = re.compile(r'[A-Za-z0-9_.:-]{1,160}\Z')


def require(ok, reason):
    if not ok:
        raise PermissionError(reason)


def account_record(preflight):
    return {'provenance': preflight['account_provenance'], 'checked_at_s': preflight['observed_at_s'],
            'model': b.MODEL, 'provider': b.TAG, 'checks': preflight['account']}


def initial_evidence(runner_sha, hashes, preflight, now, *, mock):
    b.load()
    require(type(runner_sha) is str and re.fullmatch(r'[0-9a-f]{40}', runner_sha), 'runner commit')
    require(set(hashes) == set(FILES) and all(type(x) is str and HEX.fullmatch(x) for x in hashes.values()), 'runner files')
    require(type(preflight) is dict and set(preflight) == {'route', 'account', 'account_provenance', 'account_evidence_sha256',
            'isolation_evidence_sha256', 'ci_evidence_sha256', 'observed_at_s', 'mode'}, 'preflight schema')
    require(preflight['mode'] == ('mock' if mock else 'live'), 'preflight mode')
    require(type(preflight['observed_at_s']) is int and 0 <= now - preflight['observed_at_s'] <= 300,
            'stale or future preflight')
    require(type(preflight['account']) is dict and set(preflight['account']) == set(ACCOUNT)
            and all(v is True for v in preflight['account'].values()), 'unverified effective account policy')
    provenance = preflight['account_provenance']
    require(type(provenance) is dict and set(provenance) == {
            'classification', 'independently_verified', 'owner_decision_sha256'}, 'account provenance schema')
    kind = provenance['classification']
    require(type(kind) is str and kind in (('synthetic_control',) if mock else
            ('owner_attestation', 'authenticated_account_readback')), 'unauthorized account provenance')
    verified, decision = ACCOUNT_PROVENANCE[kind]
    require(provenance['independently_verified'] is verified and provenance['owner_decision_sha256'] == decision,
            'contradictory or unauthorized account provenance')
    require(decision is None or hashes[OWNER_DECISION_FILE] == decision, 'owner decision record drift')
    require(all(type(preflight[k]) is str and HEX.fullmatch(preflight[k]) for k in
                ('account_evidence_sha256', 'isolation_evidence_sha256', 'ci_evidence_sha256')), 'preflight binding')
    require(preflight['account_evidence_sha256'] == b.sha(b.canonical(account_record(preflight))),
            'account evidence conflicts with admission')
    require(b.route_matches(preflight['route']), 'route, ZDR or price ceiling')
    return {'phase': 'AUTHORIZED_DISPATCH', 'mode': 'mock' if mock else 'live', 'namespace': NAMESPACE,
            'authority': 'synthetic control only' if mock else AUTHORITY, 'preparation_sha': PREPARATION,
            'continuation_sha': START, 'frozen_sha256': b.FROZEN_SHA256, 'runner_sha': runner_sha,
            'file_sha256': hashes, 'model': b.MODEL, 'provider': b.TAG, 'tier': 'default',
            'arms': {arm: list(params) for arm, params in b.ARMS.items()}, 'limits': BUDGET, 'preflight': preflight}


def admission(data, digest, runner_sha, hashes, now, *, mock=False):
    require(type(digest) is str and HEX.fullmatch(digest) and b.sha(data) == digest, 'absent or altered admission')
    row = b.parse(data)
    require(type(row) is dict and data == b.canonical(row), 'admission framing')
    require(row == initial_evidence(runner_sha, hashes, row.get('preflight'), now, mock=mock), 'admission drift')
    return row


def immutable(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    dfd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def append(path, content):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'ab') as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    dfd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def event(rows, kind, **fields):
    row = {'namespace': NAMESPACE, 'seq': len(rows), 'previous': rows[-1]['sha256'] if rows else '0' * 64,
           'type': kind, **fields}
    row['sha256'] = b.sha(b.canonical(row))
    return row


def witness_line(row):
    return (row['sha256'] + '\n').encode('ascii')


def append_event(ledger, witness, rows, kind, **fields):
    row = event(rows, kind, **fields)
    append(witness, witness_line(row))
    append(ledger, b.canonical(row))
    rows.append(row)


def next_id(rows):
    return b.next_id([r for r in rows if r['type'] in ('reserve', 'settle')])


def reservation(rows, rid, panel):
    require(next_id(rows) == rid and rid is not None, 'out of schedule or repeat')
    require(b.load() == panel, 'frozen input drift')
    request = b.request(rid, panel)
    require(b.load() == panel, 'frozen input drift after payload construction')
    require(b.input_reservation(request) <= b.INPUT, 'frozen prompt engineering bound')
    inp, out = b.INPUT, request['max_tokens']
    cost = inp * b.PRICE_IN + out * b.PRICE_OUT
    used = [row for row in rows if row['type'] == 'reserve']
    require(len(used) < BUDGET['calls'] and sum(r['input'] for r in used) + inp <= BUDGET['input']
            and sum(r['output'] for r in used) + out <= BUDGET['output']
            and sum(r['ceiling_nusd'] for r in used) + cost <= min(BUDGET['reservation_nusd'], BUDGET['local_expenditure_nusd']),
            'reservation limit')
    return request, {'request_id': rid, 'input': inp, 'prompt_bound': b.input_reservation(request),
                     'output': out, 'ceiling_nusd': cost,
                     'payload_sha256': b.sha(b.canonical(request))}


def settlement(rows, reply, elapsed_ms, error, panel, route):
    reserve = rows[-1]
    rid = reserve['request_id']
    arm, fixture = b.split_id(rid)
    problem, usage = b.check_usage(reply, reserve['prompt_bound'], reserve['output'], b.ARMS[arm][1], reserve['ceiling_nusd'])
    reported = reply.get('reported_usd') if type(reply) is dict else None
    decimal_cost = None
    if type(reported) is str:
        try:
            decimal_cost = Decimal(reported)
            if not decimal_cost.is_finite() or decimal_cost < 0 or decimal_cost > Decimal(1_000_000):
                decimal_cost = None
        except InvalidOperation:
            pass
    if usage is not None:
        details = reply['body']['usage'].get('prompt_tokens_details')
        cached = 0 if details is None else details.get('cached_tokens')
        expected = None
        if type(cached) is int and 0 <= cached <= usage['input'] and not (details and details.get('cache_write')):
            expected = ((usage['input'] - cached) * route['price_in'] + usage['output'] * route['price_out']
                        + Decimal('2.9') * cached)
        settled = [r['usage'] for r in rows if r.get('usage') is not None]
        if decimal_cost is None or expected is None or decimal_cost * 10**9 != expected or expected > reserve['ceiling_nusd']:
            problem, usage = problem or 'price_or_reservation_overrun', None
        elif any(u['generation_id'] == usage['generation_id'] for u in settled):
            problem, usage = problem or 'duplicate_generation', None
        else:
            usage['cost_nusd'] = int((decimal_cost * 10**9).to_integral_value(rounding='ROUND_CEILING'))
            if sum(u['cost_nusd'] for u in settled) + usage['cost_nusd'] > BUDGET['local_expenditure_nusd']:
                problem = problem or 'local_budget'
    if error:
        problem = error
    if elapsed_ms > 1000 * BUDGET['campaign_seconds']:
        problem = problem or 'deadline'
    result = b.score(reply, panel[fixture])
    problem = problem or ('transport' if not result['transport'] else None)
    if problem:
        result = {k: result[k] for k in ('transport', 'complete', 'truncated')}
        result.update(stage=problem, schema=None, covered=None, correct=None)
    return {'request_id': rid, 'elapsed_ms': elapsed_ms, 'error': error, 'reply': reply,
            'terminal': problem, 'usage': usage, 'result': result}


def anchored_rows(ledger, witness):
    out = []
    for line in ledger.splitlines(keepends=True):
        r = b.parse(line)
        require(type(r) is dict and line == b.canonical(r), 'ledger framing')
        expected = event(out, r['type'], **{k: v for k, v in r.items() if k not in
                         ('type', 'seq', 'namespace', 'previous', 'sha256')})
        require(expected == r, 'ledger chain')
        out.append(r)
    require(witness == b''.join(witness_line(r) for r in out), 'independent witness mismatch')
    return out


def outcome(rows):
    screen = b.screen_ids()
    sampled = {a: b.arm_metrics([r for r in rows if r.get('request_id') in screen], a) for a in b.ARMS}
    all_metrics = {a: b.arm_metrics([r for r in rows if r['type'] in ('reserve', 'settle')], a) for a in b.ARMS}
    status, candidate, repeat = 'INCONCLUSIVE', None, None
    if rows and rows[-1]['type'] == 'concluded':
        candidate = b.select_winner(sampled)
        status = 'NO_GO'
        if candidate:
            got = {r['request_id']: r['result'] for r in rows if r['type'] == 'settle'}
            x, y = (got[f'{b.CAMPAIGN}.{candidate}.s02.{i}'].get('decisions_sha') for i in (1, 2))
            repeat = x is not None and x == y
            failed = [got[i]['stage'] for i in b.validation_ids(candidate) if got[i]['stage'] != 'usable']
            if repeat and not failed:
                status = 'QUALIFIED'
            elif repeat and all(x == 'completion' for x in failed):
                status = 'CONDITIONALLY_QUALIFIED'
    attempts = []
    settlements = {r['request_id']: r for r in rows if r['type'] == 'settle'}
    for r in (r for r in rows if r['type'] == 'reserve'):
        rid = r['request_id']
        arm, fixture = b.split_id(rid)
        obs = settlements.get(rid, {})
        reply = obs.get('reply') or {}
        body = reply.get('body', {})
        choice = (body.get('choices') or [{}])[0]
        text = (choice.get('message') or {}).get('content')
        parsed = None
        if type(text) is str:
            try:
                parsed = b.parse(text)
                valid_json = True
            except (ValueError, RecursionError):
                valid_json = False
        else:
            valid_json = None
        returned = None
        if type(parsed) is dict and all(type(parsed.get(k)) is list for k in ('pairs', 'movable')):
            returned = len(parsed['pairs']) + len(parsed['movable'])
        attempts.append({'id': rid, 'arm': arm, 'fixture': fixture, 'reasoning_effort': b.ARMS[arm][1],
                         'completion_allowance': r['output'], 'payload_sha256': r['payload_sha256'],
                         'finish': choice.get('finish_reason'), 'native_finish': choice.get('native_finish_reason'),
                         'json_valid': valid_json, 'returned_decisions': returned, 'reported_usd': reply.get('reported_usd'),
                         'latency_s': reply.get('latency_s'), 'result': obs.get('result'), 'usage': obs.get('usage')})
    return {'outcome': status, 'candidate': candidate, 'repeat_consistent': repeat, 'screen': sampled, 'attempts': attempts,
            'final': all_metrics, 'terminal': rows[-1]['type'] if rows else 'unstarted',
            'stop_reason': rows[-1].get('reason') if rows else None}


def replay(ledger, witness, receipt, claim):
    panel = b.load()
    observed = receipt['preflight']['observed_at_s']
    require(receipt == initial_evidence(receipt['runner_sha'], receipt['file_sha256'], receipt['preflight'],
                                       observed, mock=receipt['mode'] == 'mock'), 'historical admission drift')
    rows = anchored_rows(ledger, witness)
    require(claim == b.canonical({'namespace': NAMESPACE, 'admission_sha256': b.sha(b.canonical(receipt))}), 'missing or altered claim')
    require(rows and rows[0] == event([], 'armed', admission_sha256=b.sha(b.canonical(receipt))), 'wrong launch')
    past = [rows[0]]
    elapsed = 0
    for row in rows[1:]:
        kind = row['type']
        last = past[-1]
        require(last['type'] not in ('halted', 'concluded'), 'row after terminal')
        if kind == 'reserve':
            require(last['type'] != 'reserve' and not last.get('terminal'), 'reservation after unresolved row')
            _, f = reservation(past, row['request_id'], panel)
        elif kind == 'settle':
            require(last['type'] == 'reserve' and type(row['elapsed_ms']) is int and row['elapsed_ms'] >= elapsed,
                    'invalid settlement order or time')
            elapsed = row['elapsed_ms']
            f = settlement(past, row['reply'], elapsed, row['error'], panel, receipt['preflight']['route'])
        elif kind == 'concluded':
            require(last['type'] == 'settle' and not last.get('terminal') and next_id(past) is None, 'premature conclusion')
            f = {}
        elif kind == 'halted':
            require(type(row.get('reason')) is str and row['reason'] in ('deadline', 'worker', 'reservation',
                    'qualification', 'interrupted', 'transport', 'timeout', 'identity', 'usage', 'reasoning_setting',
                    'duplicate_generation', 'price_or_reservation_overrun', 'local_budget', 'privacy'), 'unknown terminal reason')
            require(not last.get('terminal') or last['terminal'] == row['reason'], 'inconsistent halt')
            f = {'reason': row['reason']}
        else:
            raise PermissionError('bad event kind')
        require(row == event(past, kind, **f), 'evidence replay differs')
        past.append(row)
    return b.canonical(outcome(past) | {'account_provenance': receipt['preflight']['account_provenance']})


class Broker:
    def __init__(self, state, anchor, *, clock=time.monotonic):
        self.state, self.anchor = Path(state), Path(anchor)
        self.ledger, self.witness = self.state / 'ledger.jsonl', self.anchor / 'witness.txt'
        self.clock = clock
        self.started = self.receipt = None
        self.phase = 'QUALIFIED_NOT_ARMED'
        self.panel = b.load()

    @contextlib.contextmanager
    def lock(self):
        fd = os.open(self.anchor / 'serialize.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'rb') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def start(self, data, digest, runner_sha, hashes, now, *, mock=False):
        receipt = admission(data, digest, runner_sha, hashes, now, mock=mock)
        with self.lock():
            require(self.phase == 'QUALIFIED_NOT_ARMED' and not self.ledger.exists() and not self.witness.exists(),
                    'campaign already present; no restart')
            immutable(self.anchor / 'claim.json', b.canonical({'namespace': NAMESPACE, 'admission_sha256': digest}))
            immutable(self.state / 'admission.json', data)
            append_event(self.ledger, self.witness, [], 'armed', admission_sha256=digest)
            self.receipt, self.started, self.phase = receipt, self.clock(), 'AUTHORIZED_DISPATCH'

    def rows(self):
        return anchored_rows(self.ledger.read_bytes(), self.witness.read_bytes())

    def mark_terminal(self, reason):
        with self.lock():
            if self.phase == 'AUTHORIZED_DISPATCH':
                rows = self.rows()
                if rows[-1]['type'] not in ('halted', 'concluded'):
                    append_event(self.ledger, self.witness, rows, 'halted', reason=rows[-1].get('terminal') or reason)
                self.phase = 'HALTED'

    def dispatch(self, route, rid, transport):
        require(route == '/experiment/chat' and self.phase == 'AUTHORIZED_DISPATCH', 'route refused or unarmed')
        with self.lock():
            require(self.phase == 'AUTHORIZED_DISPATCH', 'terminal')
            rows = self.rows()
            require(rows[-1]['type'] not in ('reserve', 'halted', 'concluded') and not rows[-1].get('terminal'),
                    'prior interruption or terminal state')
            request, fields = reservation(rows, rid, self.panel)
            started, receipt = self.started, self.receipt
            if started is None or receipt is None:
                raise PermissionError('campaign not admitted')
            deadline = min(started + BUDGET['campaign_seconds'], self.clock() + BUDGET['call_seconds'])
            if self.clock() >= deadline:
                append_event(self.ledger, self.witness, rows, 'halted', reason='deadline')
                self.phase = 'HALTED'
                return None
            append_event(self.ledger, self.witness, rows, 'reserve', **fields)
            reply, error = transport(b.canonical(request), deadline)
            if self.clock() > deadline:
                error = error or 'timeout'
            fields = settlement(rows, reply, int((self.clock() - started) * 1000), error,
                                self.panel, receipt['preflight']['route'])
            append_event(self.ledger, self.witness, rows, 'settle', **fields)
            if fields['terminal']:
                append_event(self.ledger, self.witness, rows, 'halted', reason=fields['terminal'])
                self.phase = 'HALTED'
                return None
            nxt = next_id(rows)
            if nxt is None:
                append_event(self.ledger, self.witness, rows, 'concluded')
                self.phase = 'CONCLUDED'
            return nxt
