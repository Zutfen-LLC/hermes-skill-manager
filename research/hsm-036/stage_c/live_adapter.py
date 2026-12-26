"""Stage C host broker and replay. Importing this module cannot arm or send."""
from decimal import Decimal
import os
import time

from verify import FROZEN, frozen
import campaign as c
from oracle import canonical, sha
from live_broker import append, immutable, require, witness_line

PREPARATION = '702752923abc4caf1d843d7f28776f46401dc4ec'
AUTHORITY = {'dispatch': 'HSM-036-C-LIVE', 'campaign': c.CAMPAIGN,
             'account_provenance': 'owner_attestation', 'authenticated_readback': False,
             'existing_vetted_key_synthetic_only': True,
             'supplier_containment_waived': True, 'supplier_overrun_risk_accepted': True}
BUDGET = {'calls': c.MAX_CALLS, 'input': c.MAX_CALLS*c.INPUT, 'output': c.MAX_CALLS*c.OUTPUT,
          'ceiling_nusd': c.CAP_NUSD, 'call_s': c.CALL_SECONDS, 'campaign_s': c.CAMPAIGN_SECONDS,
          'retries': 0}
RESERVE = c.INPUT*c.b.PRICE_IN + c.OUTPUT*c.b.PRICE_OUT


def admission(commit, hashes, route, isolation, ci):
    require(c.b.route_matches(route), 'route')
    require(isolation == isolation_record(commit, hashes), 'isolation')
    require(type(ci) is dict and set(ci) == {'sha', 'jobs', 'runs'} and ci['sha'] == commit
            and ci['jobs'] == dict.fromkeys(('offline-verification', 'standalone', 'hermes-integration'), 'success')
            and type(ci['runs']) is list and len(ci['runs']) == 2 and all(type(i) is int and i > 0 for i in ci['runs'])
            and len(set(ci['runs'])) == 2, 'exact-head CI')
    return dict(campaign=c.CAMPAIGN, preparation=PREPARATION, freeze=FROZEN, adapter=commit,
                hashes=hashes, authority=AUTHORITY, route=route, budget=BUDGET, isolation=isolation,
                ci=ci, initial={'submissions': 0, 'spend_nusd': 0, 'pending': 0, 'consumed': False})


def isolation_record(commit, hashes):
    return dict(sha=commit, hashes=hashes, verdict='QUALIFIED_NOT_ARMED', boundary='ID-only offline bwrap worker')


def claim_bytes(receipt):
    return canonical(dict(campaign=c.CAMPAIGN, freeze=FROZEN, admission_sha256=sha(receipt)))


def validate_admission(data, digest, expected):
    require(type(expected) is dict and expected == admission(expected.get('adapter'), expected.get('hashes'),
            expected.get('route'), expected.get('isolation'), expected.get('ci')) and
            sha(data) == digest and data == canonical(expected), 'admission bytes')


def row(rows, kind, fields):
    value = dict(namespace=c.CAMPAIGN, seq=len(rows), previous=rows[-1]['sha256'] if rows else '0'*64,
                 type=kind, **fields)
    return value | {'sha256': sha(canonical(value))}


def inspect(receipt, payload, reply, error, elapsed, seen):
    problem, usage = c.b.check_usage(reply, c.b.input_reservation(payload), c.OUTPUT, 'none', RESERVE)
    cost = None
    if usage is not None:
        # Public exact-route cache rates, as in Stage B. Reserve all input as
        # uncached; never credit cache savings to the admission budget.
        details = reply['body']['usage'].get('prompt_tokens_details')
        cached = 0 if details is None else details.get('cached_tokens') if type(details) is dict else None
        route = receipt['route']
        if type(cached) is int and 0 <= cached <= usage['input'] and not (details and details.get('cache_write')):
            expected = ((usage['input']-cached)*route['price_in'] + usage['output']*route['price_out']
                        + Decimal('2.9')*cached)
            try:
                amount = Decimal(reply['reported_usd'])
                if amount.is_finite() and amount*10**9 == expected and 0 <= expected <= RESERVE:
                    cost = str(amount)
            except (KeyError, TypeError, ArithmeticError):
                pass
        if cost is None:
            problem = problem or 'price_or_reservation_overrun'
        if usage['generation_id'] in seen:
            problem = problem or 'duplicate_generation'
        seen.add(usage['generation_id'])
        if usage['latency_s'] > c.CALL_SECONDS:
            problem = problem or 'deadline'
    if elapsed >= c.CAMPAIGN_SECONDS*1000:
        problem = problem or 'campaign_deadline'
    problem = error or problem
    text = None
    if not problem:
        try:
            choices = reply['body']['choices']
            choice, = choices
            msg = choice['message']
            text = msg['content']
            require(choice['finish_reason'] == 'stop' and choice.get('native_finish_reason') != 'length'
                    and not choice.get('error') and not reply['body'].get('error')
                    and not msg.get('tool_calls') and not msg.get('refusal')
                    and type(text) is str and text.strip(), 'unavailable completion')
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            problem, text = 'unavailable_completion', None
    return problem, usage, text, cost


class Panel:
    def __init__(self, receipt):
        self.population, self.oracle = frozen()
        self.receipt = receipt
        self.order = c.schedule(self.population)
        self.loaded, self.normalized, self.outcomes, self.costs, self.seen = {}, {}, [], [], set()
        self.elapsed = 0

    def reserve(self, rid, elapsed):
        n = len(self.outcomes)
        require(type(elapsed) is int and self.elapsed <= elapsed < c.CAMPAIGN_SECONDS*1000, 'campaign deadline')
        require(n < len(self.order) and not self.stopped and self.order[n][0] == rid, 'schedule/order/repeat')
        cap = self.receipt['budget']
        require((n+1)*RESERVE <= cap['ceiling_nusd'] and (n+1)*c.INPUT <= cap['input']
                and (n+1)*c.OUTPUT <= cap['output'] and n < cap['calls'], 'budget')
        _, fx, phase = self.order[n]
        ticket = rid.rsplit('.', 1)[0]
        require(phase != 'answer' or not self.oracle[fx]['load'] or ticket in self.loaded, 'unbound retrieval')
        payload = c.request(fx, phase, self.population, self.loaded.get(ticket, []))
        envelope = c.b.request('HSM036B.D.s01.1', c.b.load())
        require({k: v for k, v in payload.items() if k != 'messages'} ==
                {k: v for k, v in envelope.items() if k != 'messages'} and payload['max_tokens'] == c.OUTPUT
                and payload['reasoning'] == {'effort': 'none'} and c.b.input_reservation(payload) <= c.INPUT, 'wire scope')
        self.elapsed = elapsed
        return canonical(payload), dict(rid=rid, elapsed_ms=elapsed,
                                        cutoff_ms=min(elapsed+c.CALL_SECONDS*1000, c.CAMPAIGN_SECONDS*1000),
                                        input=c.INPUT, output=c.OUTPUT,
                                        cost_nusd=RESERVE, payload_sha256=sha(canonical(payload)))

    @property
    def stopped(self):
        return bool(self.outcomes and self.outcomes[-1]['issue'])

    def settle(self, payload, reply, error, status, post_started, elapsed, cutoff):
        require(type(elapsed) is int and elapsed >= self.elapsed, 'settlement time ordering')
        require(error in (None, 'privacy', 'transport', 'timeout', 'usage'), 'unknown transport disposition')
        require((status is None or type(status) is int and 100 <= status <= 599)
                and (reply is None or type(reply) is dict and reply.get('status') == status), 'HTTP status mismatch')
        require(type(post_started) is bool and (post_started or status is None and reply is None), 'POST provenance')
        self.elapsed = elapsed
        rid, fx, phase = self.order[len(self.outcomes)]
        issue, usage, text, cost = inspect(self.receipt, c.b.parse(payload), reply, error, elapsed, self.seen)
        if elapsed >= cutoff:
            issue, text = issue or 'deadline', None
        record = dict(id=rid, fixture=fx, phase=phase, repeat='.07.' in rid, issue=issue, usage=usage)
        key = self.oracle[fx]
        if text is not None and phase == 'load':
            ok, paths = c.load_choice(text, set(self.population[fx][0])-{'SKILL.md'}, key['load'])
            record.update(retrieval=ok, paths=paths)
            if ok:
                self.loaded[rid.rsplit('.', 1)[0]] = paths
            else:
                record['issue'] = 'incorrect_retrieval'
        elif text is not None:
            grades = c.grade_batch(text, key['tasks'])
            record['grades'] = grades
            if all(v[0] for v in grades.values()):
                self.normalized[rid] = c.normalize(text, key['tasks'])
        self.outcomes.append(record)
        self.costs.append(cost)
        return dict(rid=rid, reply=reply, error=error, http_status=status, post_started=post_started,
                    elapsed_ms=elapsed, verdict=record, reported_usd=cost)

    def report(self, rows, terminal, ended_at):
        reservations = sum(r['type'] == 'reserve' for r in rows)
        intents = sum(r['type'] == 'attempt' for r in rows)
        invocations = sum(r['type'] == 'invoke' for r in rows)
        settlements = [r for r in rows if r['type'] == 'settle']
        ids = [f'{c.CAMPAIGN}.{i:02d}.answer' for i in (1, 7)]
        repeat = self.normalized[ids[0]] == self.normalized[ids[1]] if all(i in self.normalized for i in ids) else None
        us = [r['usage'] for r, cost in zip(self.outcomes, self.costs, strict=True) if cost is not None]
        out = c.summarize(self.population, self.oracle, self.outcomes, repeat,
                          [u['cost_nusd'] for u in us], [u['latency_s'] for u in us])
        verdict = out.pop('simulated_outcome')
        if terminal != 'panel':
            verdict = 'INCONCLUSIVE'
        posts = sum(r['post_started'] for r in settlements)
        costs_complete = len(us) == posts and invocations == len(settlements)
        known_costs = [Decimal(x) for x in self.costs if x is not None]
        return out | dict(mode='live', outcome=verdict, real_calls=posts,
                          real_spend_usd=str(sum(known_costs, Decimal(0))) if costs_complete else None,
                          reserved_nusd=reservations*RESERVE, remaining_nusd=c.CAP_NUSD-reservations*RESERVE,
                          pending=reservations-len(settlements), end_elapsed_ms=ended_at, terminal=terminal,
                          attempt_intents=intents, invocation_intents=invocations,
                          unresolved_invocations=invocations-len(settlements),
                          transport_responses=sum(r['http_status'] is not None for r in settlements),
                          validated_usage=len(us))

    def terminal(self, elapsed):
        require(type(elapsed) is int and elapsed >= self.elapsed, 'terminal clock ordering')
        if elapsed >= c.CAMPAIGN_SECONDS*1000:
            return 'campaign_deadline'
        return 'panel' if self.stopped or len(self.outcomes) == c.MAX_CALLS else 'interrupted'


class Broker:
    def __init__(self, state, anchor, data, expected_digest, expected, *, clock=time.monotonic, checkpoint=lambda _: None):
        validate_admission(data, expected_digest, expected)
        self.state, self.anchor = state, anchor
        # Exclusive mkdir is the persistent use latch; even a crash between it
        # and claim publication forbids restart. Neither path is worker-mounted.
        require(not state.exists() and not anchor.exists(), 'existing campaign state')
        anchor.mkdir(mode=0o700)
        fd = os.open(anchor.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        immutable(anchor/'claim.json', claim_bytes(data))
        state.mkdir(mode=0o700)
        self.panel = Panel(expected)
        self.rows, self.clock, self.started, self.checkpoint = [], clock, clock(), checkpoint
        self.record('armed', admission_sha256=expected_digest)

    def record(self, kind, **fields):
        r = row(self.rows, kind, fields)
        append(self.anchor/'witness.txt', witness_line(r))
        append(self.state/'ledger.jsonl', canonical(r))
        self.rows.append(r)
        self.checkpoint(r)

    def elapsed(self):
        return int((self.clock()-self.started)*1000)

    def dispatch(self, rid, transport):
        require(self.rows[-1]['type'] in {'armed', 'settle'}, 'pending or terminal')
        require((self.state/'ledger.jsonl').read_bytes() == b''.join(map(canonical, self.rows))
                and (self.anchor/'witness.txt').read_bytes() == b''.join(map(witness_line, self.rows)), 'evidence drift')
        payload, fields = self.panel.reserve(rid, self.elapsed())
        self.record('reserve', **fields)
        before = self.elapsed()
        require(before < fields['cutoff_ms'], 'request deadline before attempt')
        self.record('attempt', rid=rid, elapsed_ms=before)
        cutoff = self.started + fields['cutoff_ms']/1000
        invoke_at = self.elapsed()
        require(invoke_at < fields['cutoff_ms'], 'request deadline before transport')
        self.record('invoke', rid=rid, elapsed_ms=invoke_at)
        result = transport(payload, cutoff) if self.clock() < cutoff else (None, 'timeout', None, False)
        reply, error = result[:2]
        status = result[2] if len(result) >= 3 else (None if reply is None else reply.get('status'))
        post_started = result[3] if len(result) == 4 else True
        self.record('settle', **self.panel.settle(payload, reply, error, status, post_started,
                                                 self.elapsed(), fields['cutoff_ms']))

    def finish(self):
        require(self.rows[-1]['type'] not in {'terminal', 'sealed'}, 'already terminal')
        # Bind a durable local stop before measuring the execution interval;
        # the following terminal row attests when this flush finished.
        self.record('sealed')
        ended_at = self.elapsed()
        end = self.panel.terminal(ended_at)
        report = self.panel.report(self.rows, end, ended_at)
        # Persist the observation and externally witness it as closeout.
        self.record('terminal', disposition=end, elapsed_ms=ended_at)
        return canonical(report)


def replay(data, expected, claim, ledger, witness):
    validate_admission(data, sha(data), expected)
    require(claim == claim_bytes(data), 'claim drift')
    panel, chained, pending, report = Panel(expected), [], None, None
    cutoff, attempted_at, invoked_at = None, None, None
    for line in ledger.splitlines(keepends=True):
        r = c.b.parse(line)
        kind = r['type']
        require(report is None, 'rows after terminal')
        if not chained:
            require(kind == 'armed', 'missing armed row')
            fields = {'admission_sha256': sha(data)}
        elif chained[-1]['type'] == 'sealed' and kind != 'terminal':
            raise ValueError('event after local seal')
        elif kind == 'reserve':
            require(pending is None, 'unsettled preceding reservation')
            pending, fields = panel.reserve(r['rid'], r['elapsed_ms'])
            cutoff, attempted_at, invoked_at = fields['cutoff_ms'], None, None
        elif kind == 'attempt':
            require(pending is not None and attempted_at is None and type(r['elapsed_ms']) is int
                    and panel.elapsed <= r['elapsed_ms'] < cutoff, 'invalid attempt checkpoint')
            attempted_at = r['elapsed_ms']
            fields = {'rid': panel.order[len(panel.outcomes)][0], 'elapsed_ms': attempted_at}
        elif kind == 'invoke':
            require(pending is not None and attempted_at is not None and invoked_at is None and
                    type(r['elapsed_ms']) is int and attempted_at <= r['elapsed_ms'] < cutoff, 'invalid invocation intent')
            invoked_at = r['elapsed_ms']
            fields = {'rid': panel.order[len(panel.outcomes)][0], 'elapsed_ms': invoked_at}
        elif kind == 'settle':
            require(pending is not None and invoked_at is not None and r['elapsed_ms'] >= invoked_at,
                    'settlement without attempt or ordered timestamp')
            fields = panel.settle(pending, r['reply'], r['error'], r['http_status'], r['post_started'], r['elapsed_ms'], cutoff)
            pending = None
        elif kind == 'sealed':
            fields = {}
        elif kind == 'terminal':
            require(chained[-1]['type'] == 'sealed', 'missing durable local seal')
            require(type(r['elapsed_ms']) is int and r['elapsed_ms'] >= max(x.get('elapsed_ms', 0) for x in chained),
                    'terminal predates recorded timing')
            end = panel.terminal(r['elapsed_ms'])
            fields = {'disposition': end, 'elapsed_ms': r['elapsed_ms']}
            report = canonical(panel.report(chained, end, r['elapsed_ms']))
        else:
            raise ValueError('unexpected event kind')
        expected_row = row(chained, kind, fields)
        require(line == canonical(expected_row), 'ledger drift or inconsistent content')
        chained.append(expected_row)
    require(report is not None and witness == b''.join(map(witness_line, chained)), 'incomplete evidence or witness drift')
    return report
