"""Campaign-local admission and paired panel on the accepted Stage C broker."""
from decimal import Decimal
import os
import re
import sys
import time

import c2 as f
import freeze
# campaign prepends Stage B, which also has a verify.py. Resolve Stage C first.
sys.path.insert(0, str(f.HERE.parent/'stage_c'))
import live_adapter as stage_c
from live_broker import append, immutable, require, witness_line

canonical, sha, parse = f.canonical, f.sha, f.c.b.parse
BASE = '7332a3626c9b4adebd5f16b269c39cebae4fabd4'
FREEZE = '78b603822b21e66de30bcaa45b9d9805cb846452827bf4ffbbce0457da50a152'
AUTH = dict(owner='ezutfen', approval=8095104435, superseding_request=8094751140,
            account_provenance='owner_attestation', authenticated_readback=False,
            existing_vetted_key_synthetic_only=True,
            attested=['custody', 'credential/account privacy', 'retention/logging',
                      'routing/guardrails', 'plugins/exports', 'BYOK'],
            supplier_containment_waived=True, supplier_overrun_risk_accepted=True)
LIMITS = dict(zip(('calls', 'input', 'output', 'ceiling_nusd'), f.BUDGET, strict=True)) | dict(
    per_arm=17, per_input=f.INPUT, per_completion=f.OUTPUT, call_s=f.CALL_SECONDS,
    campaign_s=f.CAMPAIGN_SECONDS, expected_nusd=8996400, retries=0, replacements=0)
TTL = 300


def admission(binding, issued, nonce):
    require(type(issued) is int and issued > 0 and type(nonce) is str and
            re.fullmatch('[0-9a-f]{32}', nonce), 'admission epoch/nonce')
    return dict(campaign=f.CAMPAIGN, accepted_merge=BASE, workload_sha256=FREEZE,
                authority=AUTH, limits=LIMITS, binding=binding, issued=issued, expires=issued+TTL,
                nonce=nonce, initial=dict(submissions=0, pending=0, reserved_nusd=0, consumed=False))


def validate(data, digest, binding, now=None):
    require(type(data) is bytes and sha(data) == digest, 'admission digest')
    got = parse(data)
    require(type(got) is dict and data == canonical(admission(binding, got.get('issued'), got.get('nonce'))),
            'admission binding')
    require(now is None or got['issued'] <= now < got['expires'], 'stale or future admission')
    return got


def claim_bytes(data):
    return canonical(dict(campaign=f.CAMPAIGN, workload_sha256=FREEZE, admission_sha256=sha(data)))


def row(rows, kind, fields):
    return f.event(rows, kind, **fields)


# Stage C settlement rules with the C2 limits, not Stage C’s 300s cutoff.
def inspect(receipt, payload, reply, error, elapsed, seen):
    problem, usage = f.c.b.check_usage(reply, f.c.b.input_reservation(payload), f.OUTPUT, 'none', f.RESERVE)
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
                if amount.is_finite() and amount*10**9 == expected and 0 <= expected <= f.RESERVE:
                    cost = str(amount)
            except (KeyError, TypeError, ArithmeticError):
                pass
        if cost is None:
            problem = problem or 'price_or_reservation_overrun'
        if usage['generation_id'] in seen:
            problem = problem or 'duplicate_generation'
        seen.add(usage['generation_id'])
        if usage['latency_s'] > f.CALL_SECONDS:
            problem = problem or 'deadline'
    if elapsed >= f.CAMPAIGN_SECONDS*1000:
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
        require(freeze.check() == FREEZE, 'scientific freeze')
        self.population, self.oracle = f.cases()
        self.plan = f.schedule(self.population)
        self.order = [(c['id'], c['fixture'], c['phase']) for c in self.plan]
        self.receipt = receipt
        self.used = (0, 0, 0, 0)
        self.loaded, self.outcomes, self.costs, self.seen = {}, [], [], set()
        self.arm_reserved = dict.fromkeys(f.ROLES, 0)
        self.elapsed = 0

    @property
    def stopped(self):
        return bool(self.outcomes and self.outcomes[-1]['issue'])

    def reserve(self, rid, elapsed):
        require(type(elapsed) is int and self.elapsed <= elapsed < f.CAMPAIGN_SECONDS*1000, 'campaign deadline')
        i = len(self.outcomes)
        require(i < len(self.plan) and not self.stopped and self.plan[i]['id'] == rid, 'schedule order or duplicate')
        cell = self.plan[i]
        arm, fx, phase = (cell[k] for k in ('arm', 'fixture', 'phase'))
        ticket = (cell['ticket'], arm)
        require(self.arm_reserved[arm] < LIMITS['per_arm'], 'arm ceiling')
        require(phase != 'answer' or not self.oracle[fx]['load'] or ticket in self.loaded, 'unbound retrieval')
        payload = f.payload(cell, self.population, self.loaded.get(ticket, []))
        baseline = f.c.b.request('HSM036B.D.s01.1', f.c.b.load())
        require({k:v for k,v in payload.items() if k != 'messages'} ==
                {k:v for k,v in baseline.items() if k != 'messages'} and
                payload['max_tokens'] == f.OUTPUT and payload['reasoning'] == {'effort': 'none'}, 'wire envelope')
        self.used = f.check_reservation(self.used, elapsed/1000, payload, f.BUDGET)
        self.arm_reserved[arm] += 1
        self.elapsed = elapsed
        raw = canonical(payload)
        return raw, dict(rid=rid, elapsed_ms=elapsed,
                         cutoff_ms=min(elapsed+1000*f.CALL_SECONDS, 1000*f.CAMPAIGN_SECONDS),
                         input=f.INPUT, output=f.OUTPUT, cost_nusd=f.RESERVE, payload_sha256=sha(raw))

    def settle(self, payload, reply, error, status, post_started, elapsed, cutoff):
        require(type(elapsed) is int and elapsed >= self.elapsed, 'settlement time ordering')
        require(error in (None, 'privacy', 'transport', 'timeout', 'usage'), 'unknown transport disposition')
        require((status is None or type(status) is int and 100 <= status <= 599)
                and (reply is None or type(reply) is dict and reply.get('status') == status), 'HTTP status mismatch')
        require(type(post_started) is bool and (post_started or status is None and reply is None), 'POST provenance')
        self.elapsed = elapsed
        cell = self.plan[len(self.outcomes)]
        rid, fx, phase = (cell[k] for k in ('id', 'fixture', 'phase'))
        issue, usage, text, cost = inspect(self.receipt['binding'], parse(payload), reply, error, elapsed, self.seen)
        if elapsed >= cutoff:
            issue, text = issue or 'deadline', None
        obs = dict(id=rid, issue=issue, usage=usage)
        key = self.oracle[fx]
        if text is not None and phase == 'load':
            ok, paths = f.c.load_choice(text, set(self.population[fx][0])-{'SKILL.md'}, key['load'])
            obs.update(retrieval=ok, paths=paths)
            if ok:
                self.loaded[(cell['ticket'], cell['arm'])] = paths
            else:
                obs['issue'] = 'incorrect_retrieval'
        elif text is not None:
            obs['answers'] = f.decision.batch(text, key['tasks'], f.grader)
        self.outcomes.append(obs)
        self.costs.append(cost)
        return dict(rid=rid, reply=reply, error=error, http_status=status, post_started=post_started,
                    elapsed_ms=elapsed, verdict=obs, reported_usd=cost)

    def terminal(self, elapsed):
        require(type(elapsed) is int and elapsed >= self.elapsed, 'terminal clock ordering')
        if elapsed >= f.CAMPAIGN_SECONDS*1000:
            return 'campaign_deadline'
        return 'panel' if self.stopped or len(self.outcomes) == len(self.plan) else 'interrupted'

    def report(self, rows, terminal, ended_at):
        arms, paired, detail = f.decision.summarize(self.plan, self.outcomes, self.oracle, self.population, f.ROLES)
        verdict = f.decision.outcome(self.plan, self.outcomes, arms, detail, self.population, *f.ROLES)
        if terminal != 'panel' and verdict != 'NO_GO':
            verdict = 'INCONCLUSIVE'
        regressions = [list(k) for k, v in detail['control'].items() if v.get('protected') and
                       v['semantic'] and detail['treatment'][k] and not detail['treatment'][k]['semantic']]
        wins = sum(paired[g]['treatment_only'] for g in ('challenge', 'holdout'))
        losses = sum(paired[g]['control_only'] for g in ('challenge', 'holdout'))
        missing = sum(paired[g]['missing'] for g in ('challenge', 'holdout'))
        improvement = ('not_demonstrated' if regressions or losses >= wins and not missing else
                       'indeterminate' if missing or verdict == 'INCONCLUSIVE' else 'demonstrated_on_panel')
        settled = [r for r in rows if r['type'] == 'settle']
        invokes = sum(r['type'] == 'invoke' for r in rows)
        posts = sum(r['post_started'] for r in settled)
        verified = [(o, cost) for o, cost in zip(self.outcomes, self.costs, strict=True) if cost is not None]
        ids = {o['id'] for o in self.outcomes}
        for role in f.ROLES:
            usage = [o['usage'] for o, _ in verified if f'.{role}.' in o['id']]
            arms[role]['verified_usage'] = {k:sum(u[k] for u in usage) for k in ('input','output','reasoning','visible')}
            arms[role]['verified_usage']['records'] = len(usage)
        return dict(mode='live', outcome=verdict, arms=arms, paired=paired, protected_regressions=regressions,
                    improvement=improvement, missing=[c['id'] for c in self.plan if c['id'] not in ids],
                    coverage=f.coverage(self.population, self.oracle, self.plan),
                    outcomes=self.outcomes, reservations=list(self.used), per_arm_reserved=self.arm_reserved,
                    pending=self.used[0]-len(settled), transport_responses=sum(r['http_status'] is not None for r in settled),
                    settlements=len(settled), real_calls=posts, validated_usage=len(verified),
                    attempt_intents=sum(r['type']=='attempt' for r in rows), invocation_intents=invokes,
                    unresolved_invocations=invokes-len(settled), terminal=terminal, end_elapsed_ms=ended_at,
                    real_spend_usd=(str(sum((Decimal(cost) for _,cost in verified), Decimal(0)))
                                    if len(verified)==posts and invokes==len(settled) else None))


class Broker(stage_c.Broker):
    def __init__(self, state, anchor, data, digest, binding, *, checkpoint, clock=time.monotonic, wall=time.time):
        got = validate(data, digest, binding, int(wall()))
        panel = Panel(got)
        require(not os.path.lexists(state) and not os.path.lexists(anchor), 'already used or interrupted')
        anchor.mkdir(mode=0o700)
        fd = os.open(anchor.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        immutable(anchor/'claim.json', claim_bytes(data))
        state.mkdir(mode=0o700)
        self.state, self.anchor, self.panel = state, anchor, panel
        self.rows, self.clock, self.started, self.checkpoint = [], clock, clock(), checkpoint
        self.record('armed', admission_sha256=digest)

    def record(self, kind, **fields):
        r = row(self.rows, kind, fields)
        append(self.anchor/'witness.txt', witness_line(r))
        append(self.state/'ledger.jsonl', canonical(r))
        self.rows.append(r)
        self.checkpoint(r)


def replay(data, binding, claim, ledger, witness):
    receipt = validate(data, sha(data), binding)
    require(claim == claim_bytes(data), 'claim drift')
    panel, chained, pending, report = Panel(receipt), [], None, None
    cutoff, attempted_at, invoked_at = None, None, None
    for line in ledger.splitlines(keepends=True):
        r = parse(line)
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
