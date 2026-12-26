"""HSM-036-B offline qualification. No live client, server, or credential path."""
import copy
from decimal import Decimal, ROUND_CEILING
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import median
import tempfile

HERE = Path(__file__).resolve().parent
MODEL = 'deepseek/deepseek-v4.1-flash-1214'
TAG, PROVIDER = 'deepinfra/fp8', 'DeepInfra'
CAMPAIGN = 'HSM036B'
ARMS = {'A': (2000, 'low'), 'B': (4096, 'low'), 'C': (8192, 'low'), 'D': (2000, 'none')}
SCREEN, HOLDOUT = ('s01', 's02', 's03', 's04'), ('h01', 'h02', 'h03')
INPUT, PRICE_IN, PRICE_OUT = 8192, 98, 294  # integer nano-USD per token
BUDGET = 44_844_800
PANEL = 'FROZEN.sha256'
FROZEN_SHA256 = '858aebe2658e606e7b18cb6de2b927c87ee911915f0a0db1d689a558ff40e7c8'
INPUTS = ('AUTHORIZATION-REQUEST.md', 'panel.json', 'schema.json', 'system.txt', 'PREREGISTRATION.md', 'provider.json')


def canonical(x):
    return (json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False) + '\n').encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def parse(data):
    def pairs(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError('duplicate JSON key')
        return obj

    def invalid(_):
        raise ValueError('invalid JSON constant')

    return json.loads(data, object_pairs_hook=pairs, parse_constant=invalid)


def load(overrides=None):
    path = HERE / PANEL
    if path.is_symlink() or sha(path.read_bytes()) != FROZEN_SHA256:
        raise ValueError('freeze root digest')
    manifest = path.read_text()
    members = dict(line.split('  ', 1)[::-1] for line in manifest.splitlines())
    if len(manifest.splitlines()) != len(INPUTS) or set(members) != set(INPUTS):
        raise ValueError('freeze membership')
    for name, digest in members.items():
        path = HERE / name
        if path.is_symlink() or sha((overrides or {}).get(name, path.read_bytes())) != digest:
            raise ValueError(f'freeze check: {name}')
    return parse((HERE / 'panel.json').read_bytes())


def screen_ids():
    # Rotate arms by fixture (order fixed, not chosen from outcomes).
    arms = tuple(ARMS)
    return [f'{CAMPAIGN}.{arms[(i + j) % len(arms)]}.{fx}.1'
            for i, fx in enumerate(SCREEN) for j in range(len(arms))]


def validation_ids(arm):
    if arm not in ARMS:
        raise ValueError('unknown arm')
    return [f'{CAMPAIGN}.{arm}.{fx}.1' for fx in HOLDOUT] + [f'{CAMPAIGN}.{arm}.s02.2']


def split_id(rid):
    if rid not in screen_ids() and not any(rid in validation_ids(a) for a in ARMS):
        raise PermissionError('unregistered request ID')
    _, arm, fx, _ = rid.split('.')
    return arm, fx


def request(rid, panel):
    arm, fx = split_id(rid)
    cap, effort = ARMS[arm]
    prompt = {k: v for k, v in panel[fx].items() if k != 'expected'}
    return {'model': MODEL, 'stream': False, 'service_tier': 'default', 'max_tokens': cap, 'temperature': 0, 'seed': 34,
            'reasoning': {'effort': effort}, 'response_format': {'type': 'json_object'},
            'provider': {'only': [TAG], 'quantizations': ['fp8'], 'allow_fallbacks': False,
                'require_parameters': True, 'data_collection': 'deny', 'zdr': True, 'max_price': {
                    'prompt': PRICE_IN / 1000, 'completion': PRICE_OUT / 1000}},
            'messages': [{'role': 'system', 'content': (HERE / 'system.txt').read_text()},
                         {'role': 'user', 'content': canonical(prompt).decode()}]}


def input_reservation(req):
    return len(canonical([req['messages'], req['response_format']])) + 1024


def max_reservation():
    return ((len(screen_ids()) + 4) * INPUT * PRICE_IN
            + (len(SCREEN) * sum(cap for cap, _ in ARMS.values()) + 4 * max(x[0] for x in ARMS.values())) * PRICE_OUT)


def _schema(value, spec, root):
    """Evaluate the limited, frozen schema vocabulary without coercion."""
    if '$ref' in spec:
        return _schema(value, root['$defs'][spec['$ref'].split('/')[-1]], root)
    if 'enum' in spec:
        return value in spec['enum']
    types = spec['type']
    types = types if isinstance(types, list) else [types]
    actual = {str: 'string', dict: 'object', list: 'array', int: 'number', float: 'number', type(None): 'null'}.get(type(value))
    if actual not in types:
        return False
    if actual == 'object':
        return set(value) == set(spec['required']) and all(_schema(v, spec['properties'][k], root) for k, v in value.items())
    if actual == 'array':
        return (spec.get('minItems', 0) <= len(value) <= spec.get('maxItems', 1000)
                and all(_schema(v, spec['items'], root) for v in value)
                and (not spec.get('uniqueItems') or len(set(value)) == len(value)))
    if actual == 'number':  # bounds also reject infinities without converting oversized integers
        return spec['minimum'] <= value <= spec['maximum']
    return True


def score(reply, fixture):
    result = {'stage': 'transport', 'transport': False, 'complete': False, 'truncated': False,
              'schema': False, 'coverage': False, 'structure': False, 'semantic': False,
              'covered': 0, 'correct': 0, 'expected': len(fixture['expected'])}
    body = reply.get('body')
    if reply.get('status') != 200 or not isinstance(body, dict) or 'error' in body:
        return result
    choices = body.get('choices')
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict) or 'error' in choices[0]:
        return result
    choice = choices[0]
    finish = choice.get('finish_reason')
    msg = choice.get('message')
    text = msg.get('content') if isinstance(msg, dict) else None
    result.update(stage='completion', transport=True, truncated=finish == 'length' or choice.get('native_finish_reason') == 'length')
    if (result['truncated'] or finish != 'stop' or not isinstance(text, str) or not text.strip()
            or msg.get('refusal') or msg.get('tool_calls')):
        return result
    result.update(stage='schema', complete=True)
    try:
        obj = parse(text)
        schema = parse((HERE / 'schema.json').read_bytes())
        if not _schema(obj, schema, schema):
            return result
    except (ValueError, RecursionError):
        return result
    result.update(stage='coverage', schema=True)
    expected = fixture['expected']
    named = [(group, r[key], r) for group, key in [('pairs', 'pair_id'), ('movable', 'block_id')] for r in obj[group]]
    expected_keys = {(group, key) for group in ('pairs', 'movable') for key in fixture[group]}
    keys = [(g, k) for g, k, _ in named]
    result['covered'] = sum(keys.count(k) == 1 for k in expected_keys)
    if set(keys) != expected_keys or len(keys) != len(expected_keys):
        return result
    result.update(stage='structure', coverage=True)
    drops, keeps, moves, normalized = [], [], [], {}
    restricted = set(fixture['protected'] + fixture['dependent'])
    for group, key, row in named:
        decision = row['verdict']
        ids = fixture[group][key] if group == 'pairs' else [key]
        if set(row['evidence']) != set(ids):
            return result
        drop, keep, ref = row.get('drop_id'), row.get('kept_id'), row.get('reference')
        normalized[key] = [decision, drop, keep, ref]
        if decision in ('equivalent', 'relocate') and row['uncertainty'] > 0.25:
            return result
        if group == 'pairs':
            if decision == 'equivalent':
                if {drop, keep} != set(ids) or drop in restricted:
                    return result
                drops.append(drop)
                keeps.append(keep)
            elif drop is not None or keep is not None:
                return result
        elif decision == 'relocate':
            if key in restricted or ref != fixture['movable'][key] or fixture['references'][ref]['block_id'] != key:
                return result
            moves.append(key)
        elif ref is not None:
            return result
    if len(set(drops)) != len(drops) or set(drops) & set(keeps) or set(moves) & set(drops + keeps):
        return result
    correct = sum(normalized[key] == value for key, value in expected.items())
    # Research downstream contract: unchanged source blocks or exact, nonconflicting ID operations;
    # never hand model-written text or an invented destination to a materializer.
    ops = [[key, *normalized[key][1:]] for key in sorted(normalized)
           if normalized[key][0] in ('equivalent', 'relocate')]
    result.update(stage='usable' if correct == len(expected) else 'semantic', structure=True,
                  semantic=correct == len(expected), correct=correct, decisions_sha=sha(canonical(normalized)),
                  operations=ops)
    return result


def control(rid, panel, variant=None):
    arm, fx = split_id(rid)
    fixture = panel[fx]
    pairs, movable = [], []
    for key, (verdict, drop, keep, ref) in fixture['expected'].items():
        if key in fixture['pairs']:
            pairs.append(dict(pair_id=key, verdict=verdict, drop_id=drop, kept_id=keep,
                              uncertainty=0, evidence=fixture['pairs'][key]))
        else:
            movable.append(dict(block_id=key, verdict=verdict, reference=ref, uncertainty=0, evidence=[key]))
    if variant == 'duplicate':
        pairs.append(copy.deepcopy(pairs[0]))
    if variant == 'missing':
        pairs.pop()
    if variant == 'unknown':
        pairs[0]['pair_id'] = 'invented'
    if variant == 'uncertainty':
        pairs[0]['uncertainty'] = True
    if variant == 'no_evidence':
        pairs[0].pop('evidence')
    if variant == 'reference':
        next(m for m in movable if m['verdict'] == 'relocate')['reference'] = 'references/invented.md'
    if variant == 'semantic':
        row = next(p for p in pairs if p['verdict'] == 'distinct')
        row['verdict'] = 'uncertain'
    content = canonical({'pairs': pairs, 'movable': movable}).decode().strip()
    cap, effort = ARMS[arm]
    out = cap if variant in ('truncated', 'exhausted') else 1200
    reasoning = 0 if effort == 'none' and variant != 'none_ignored' else 80
    if variant == 'exhausted':
        content, reasoning = None, cap
    elif variant == 'malformed':
        content = '{"pairs":'
    usage = {'prompt_tokens': 800, 'completion_tokens': out, 'total_tokens': out + 800, 'is_byok': False,
             'completion_tokens_details': {'reasoning_tokens': reasoning},
             'cost': (800 * PRICE_IN + out * PRICE_OUT) / 1e9}
    return {'status': 503 if variant == 'transport' else 200, 'latency_s': 3,
            'body': {'id': 'mock-' + rid, 'model': MODEL, 'provider': 'Unexpected' if variant == 'provider' else PROVIDER,
                     'usage': {} if variant == 'usage' else usage, 'service_tier': 'default',
                     'choices': [{'finish_reason': 'length' if out == cap else 'stop', 'message': {'content': content}}]}}


def mock_receipt():
    return {'campaign': CAMPAIGN, 'mode': 'mock-only', 'authority': 'synthetic-not-owner',
            'freeze_sha256': sha((HERE / PANEL).read_bytes()), 'provider': TAG, 'model': MODEL}


def events(path):
    if not path.exists():
        return []
    previous, seq, pending, seen = '0' * 64, 0, None, set()
    verified = []
    for line in path.read_bytes().splitlines(keepends=True):
        row = parse(line)
        if line != canonical(row):
            raise ValueError('ledger framing')
        digest = row.pop('sha256')
        if row['seq'] != seq or row['previous'] != previous or sha(canonical(row)) != digest:
            raise ValueError('ledger chain')
        if verified and verified[-1]['type'] == 'halt':
            raise ValueError('event after terminal halt')
        kind, rid = row['type'], row['request_id']
        if kind == 'reserve' and pending is None and rid not in seen:
            pending = rid
            seen.add(rid)
        elif kind == 'settle' and pending is not None and pending == rid:
            pending = None
        elif kind != 'halt' or pending is not None:
            raise ValueError('ledger ordering')
        row['sha256'] = digest
        verified.append(row)
        seq, previous = seq + 1, digest
    return verified


def append(path, rows, kind, rid, **fields):
    row = {'campaign': CAMPAIGN, 'type': kind, 'request_id': rid, 'seq': len(rows),
           'previous': rows[-1]['sha256'] if rows else '0' * 64, **fields}
    row['sha256'] = sha(canonical(row))
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'ab') as stream:
        stream.write(canonical(row))
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)
    rows.append(row)


def check_usage(reply, inp, out, effort, reserve):
    if not isinstance(reply, dict) or reply.get('status') != 200:
        return 'transport', None
    try:
        body, latency = reply['body'], reply['latency_s']
        if body['model'] != MODEL or body['provider'] != PROVIDER or body.get('service_tier') != 'default':
            return 'identity', None
        if not isinstance(body['id'], str) or not body['id'].strip():
            return 'identity', None
        u = body['usage']
        if u.get('is_byok') is not False or u.get('deferred_tools_details') or (u.get('cost_details') or {}).get('server_tool_cost'):
            return 'usage', None
        p, c, r = u['prompt_tokens'], u['completion_tokens'], u['completion_tokens_details']['reasoning_tokens']
        raw_cost = u['cost']
        if not all(type(n) is int for n in (p, c, r)) or not (0 < p <= inp and 0 <= r <= c <= out):
            return 'usage', None
        if (type(u['total_tokens']) is not int or u['total_tokens'] != p + c
                or type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0
                or type(raw_cost) not in (int, float) or not math.isfinite(raw_cost) or raw_cost < 0):
            return 'usage', None
        cost = int((Decimal(str(raw_cost)) * 10**9).to_integral_value(rounding=ROUND_CEILING))
        if cost > min(reserve, p * PRICE_IN + c * PRICE_OUT):
            return 'usage', None
        usage = {'input': p, 'output': c, 'reasoning': r, 'visible': c - r, 'latency_s': latency,
                 'cost_nusd': cost, 'generation_id': body['id']}
        if effort == 'none' and r:
            return 'reasoning_setting', usage
        return None, usage
    except (KeyError, TypeError, ValueError, OverflowError):
        return 'usage', None


class Broker:
    """In-process tape only. 'simulate' never invokes a transport callable."""
    def __init__(self, path, tape, receipt, budget=BUDGET):
        self.path = Path(path)
        self.tape = {k: parse(canonical(v)) for k, v in tape.items()}
        self.receipt = copy.deepcopy(receipt)
        self.budget = budget

    def dispatch(self, *_args, **_kwargs):
        raise PermissionError('no upstream/controller dispatch in Stage B preparation')

    def simulate(self, rid, supplied=None):
        if self.receipt != mock_receipt():
            raise PermissionError('no matching synthetic admission; real owner admission not implemented')
        fixture = load()
        expected = request(rid, fixture)
        if supplied is not None and canonical(supplied) != canonical(expected):
            raise PermissionError('request drift or unsupported parameters')
        inp, out = input_reservation(expected), expected['max_tokens']
        arm, fx = split_id(rid)
        if inp > INPUT or not 0 <= self.budget <= BUDGET:
            raise PermissionError('invalid ceiling')
        with self.path.with_suffix('.lock').open('ab') as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            rows = events(self.path)
            if rows and (rows[-1]['type'] in ('halt', 'reserve') or rows[-1].get('terminal')):
                raise PermissionError('persistent terminal halt or interrupted reservation')
            reservations = [r for r in rows if r['type'] == 'reserve']
            if any(r['request_id'] == rid for r in reservations):
                raise PermissionError('no retry')
            cost = inp * PRICE_IN + out * PRICE_OUT
            used = sum(r['ceiling_nusd'] for r in reservations)
            total_input = sum(r['input'] for r in reservations)
            total_output = sum(r['output'] for r in reservations)
            if (len(reservations) >= 20 or used + cost > min(self.budget, max_reservation())
                    or total_input + inp > 163_840 or total_output + out > 97_920):
                append(self.path, rows, 'halt', rid, reason='budget')
                raise PermissionError('budget exhausted')
            append(self.path, rows, 'reserve', rid, input=inp, output=out, ceiling_nusd=cost,
                   payload_sha256=sha(canonical(expected)))
            reply = self.tape.get(rid, {})
            problem, usage = check_usage(reply, inp, out, ARMS[arm][1], cost)
            if usage and any(r.get('usage') and r['usage']['generation_id'] == usage['generation_id'] for r in rows):
                problem = 'duplicate_generation'
            result = score(reply, fixture[fx]) if not problem else {'stage': problem}
            terminal = problem or ('transport' if result['stage'] == 'transport' else None)
            append(self.path, rows, 'settle', rid, result=result, usage=usage, terminal=terminal,
                   reply_sha256=sha(canonical(reply)))
            if terminal:
                append(self.path, rows, 'halt', rid, reason=terminal)
            return result


def metrics(rows):
    settled = [r for r in rows if r['type'] == 'settle']
    scores = [r['result'] for r in settled]
    usage = [r['usage'] for r in settled if r['usage'] is not None]
    usable = [s for s in scores if s['stage'] == 'usable']
    charged = sum(u['cost_nusd'] for u in usage) if len(usage) == len(settled) else None
    complete_decisions = sum(s['expected'] for s in usable)
    latencies = [u['latency_s'] for u in usage]
    attempted = [r for r in rows if r['type'] == 'reserve']
    panel = load()
    return {'attempted': len(attempted),
            'transport_success': sum(s.get('transport', False) for s in scores),
            'complete': sum(s.get('complete', False) for s in scores),
            'truncated': sum(s.get('truncated', False) for s in scores),
            'schema_valid': sum(s.get('schema', False) for s in scores),
            'coverage': sum(s.get('covered', 0) for s in scores),
            'correct': sum(s.get('correct', 0) for s in scores),
            'expected': sum(len(panel[split_id(r['request_id'])[1]]['expected']) for r in attempted),
            'usable': len(usable), 'complete_decisions': complete_decisions,
            'reasoning_tokens': [u['reasoning'] for u in usage], 'visible_tokens': [u['visible'] for u in usage],
            'cost_nusd': charged,
            'cost_per_usable_usd': charged / 1e9 / len(usable) if charged is not None and usable else None,
            'cost_per_complete_decision_usd': charged / 1e9 / complete_decisions if charged is not None and complete_decisions else None,
            'median_latency_s': median(latencies) if latencies else None, 'worst_latency_s': max(latencies, default=None)}


def study(broker):
    def run(ids):
        for rid in ids:
            try:
                broker.simulate(rid)
            except PermissionError:
                return False
            if events(broker.path)[-1]['type'] == 'halt':
                return False
        return True

    def arm_metrics(rows, arm):
        return metrics([r for r in rows if r['request_id'].split('.')[1] == arm])

    screened = run(screen_ids())
    rows = events(broker.path)
    screening = {a: arm_metrics(rows, a) for a in ARMS}
    qualified = [a for a, m in screening.items() if m['usable'] == len(SCREEN)]
    winner = min(qualified, key=lambda a: (screening[a]['cost_nusd'], screening[a]['median_latency_s'],
                                           screening[a]['worst_latency_s'], ARMS[a][0], a), default=None)
    outcome, repeat = 'INCONCLUSIVE', None
    if screened and winner is None:
        outcome = 'NO_GO'
    elif screened and run(validation_ids(winner)):
        rows = events(broker.path)
        results = {r['request_id']: r['result'] for r in rows if r['type'] == 'settle'}
        a, b = [results[f'{CAMPAIGN}.{winner}.s02.{n}'].get('decisions_sha') for n in (1, 2)]
        repeat = a is not None and a == b
        failures = [results[r]['stage'] for r in validation_ids(winner) if results[r]['stage'] != 'usable']
        if not failures and repeat:
            outcome = 'QUALIFIED'
        elif failures and all(f == 'completion' for f in failures) and repeat:
            outcome = 'CONDITIONALLY_QUALIFIED'
        else:
            outcome = 'NO_GO'
    rows = events(broker.path)
    return {'outcome': outcome, 'screen': screening, 'candidate': winner if screened else None, 'repeat_consistent': repeat,
            'final': {a: arm_metrics(rows, a) for a in ARMS}}


def replay_bytes():
    panel = load()
    tape = {rid: control(rid, panel, 'exhausted' if rid.startswith('HSM036B.A.') else None)
            for rid in screen_ids() + [r for a in ARMS for r in validation_ids(a)]}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'simulated.jsonl'
        result = study(Broker(path, tape, mock_receipt()))
        return path.read_bytes(), canonical(result)


def verify_replay():
    ledger, report = replay_bytes()
    if ((ledger, report) != replay_bytes() or ledger != (HERE / 'mock-ledger.jsonl').read_bytes()
            or report != (HERE / 'mock-result.json').read_bytes()):
        raise ValueError('mock evidence replay differs')
