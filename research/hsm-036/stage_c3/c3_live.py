"""C3 binding, monotonic reservations and frozen scoring over the Stage C/C2 broker."""
from decimal import Decimal
import math
import os
import re
import time

import rehearse as r
from evaluator import c2 as f
from c2_live import stage_c, append, immutable, require, witness_line

canonical, sha, parse = f.canonical, f.sha, f.c.b.parse
CAMPAIGN = 'HSM-036-C3-EVAL-01'
BASE = '32e1fe7410cc83266005cbcaa1cb22ebe0dfe76e'
REVIEWED = '2a26900d606dcc39d5c7b476d67f895e7418aba8'
INFRA = 'efab5ce8cc80c8b456b5a645dbb0c01579ecbb6b'
INFRA_REVIEWED = '93eda4b8b2bd2bd70b8ba0c3fe1bbc727463b80f'
FREEZE = '8aa3df35e0b302c16ac2a3b542b6418caf647288b1cdfcef7e162cd09c1eae62'
OWNER_DIGESTS = {'8096915585': 'dc7afe2a8dc2a51a355f983a1d86b83186556f615b5deb9430764777b81871a5',
                 '8104641179': 'ea8c5b19385a08398601ce9e3f60c2e3be35780cd93ee943cf40e09d424f94fb'}
INPUT_POLICY = 'engineering-bound-full-reservation-actual-reconciliation-v1'
AUTH = dict(owner='ezutfen', approval=8096915585, amendment=8104641179,
            input_policy=INPUT_POLICY, supplier_input_proof_waived=True,
            account_provenance='owner_attestation', authenticated_readback=False,
            existing_vetted_key_synthetic_only=True,
            attested=['custody', 'credential/account privacy', 'retention/logging',
                      'routing/guardrails', 'plugins/exports', 'BYOK'],
            supplier_containment_waived=True, supplier_overrun_risk_accepted=True)
RESERVE = r.INPUT*f.c.b.PRICE_IN + r.OUTPUT*f.c.b.PRICE_OUT
BUDGET = (32, 163840, 64000, 34872320)
LIMITS = dict(zip(('calls','input','output','ceiling_nusd'), BUDGET, strict=True)) | dict(
    per_arm=16, per_arm_input=81920, per_arm_completion=32000,
    per_arm_load=3, per_arm_answer=13, per_input=r.INPUT, per_completion=r.OUTPUT,
    call_s=r.CALL_SECONDS, campaign_s=r.DEADLINE_SECONDS, expected_nusd=4625600,
    retries=0, replacements=0, fallbacks=False)
TTL = 300


def admission(binding, issued, nonce):
    require(type(issued) is int and issued > 0 and type(nonce) is str and
            re.fullmatch('[0-9a-f]{32}', nonce), 'admission epoch/nonce')
    require(type(binding) is dict and binding.get('owner_comments') == OWNER_DIGESTS, 'owner decision binding')
    require(binding.get('route') == f.c.b.mock_route(), 'exact frozen route')
    return dict(campaign=CAMPAIGN, accepted_merge=BASE, reviewed_head=REVIEWED, workload_sha256=FREEZE,
                infrastructure_merge=INFRA, infrastructure_reviewed_head=INFRA_REVIEWED,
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
    return canonical(dict(campaign=CAMPAIGN, workload_sha256=FREEZE, admission_sha256=sha(data)))


def row(rows, kind, fields):
    body = dict(campaign=CAMPAIGN, seq=len(rows), type=kind,
                previous=rows[-1]['sha256'] if rows else '0'*64, **fields)
    return body | {'sha256': sha(canonical(body))}


# Accepted settlement rules with C3 token and campaign ceilings.
def measured_usage(reply):
    if not isinstance(reply, dict) or reply.get('status') != 200:
        return 'transport', None
    try:
        body, latency = reply['body'], reply['latency_s']
        gen = body['id']
        if (body['model'], body['provider'], body.get('service_tier')) != (f.c.b.MODEL,f.c.b.PROVIDER,'default') or not isinstance(gen,str) or not gen.strip():
            return 'identity', None
        raw = body['usage']
        p, c, reasoning = raw['prompt_tokens'], raw['completion_tokens'], raw['completion_tokens_details']['reasoning_tokens']
        if (not all(type(n) is int for n in (p,c,reasoning,raw['total_tokens'])) or
                not (p > 0 and 0 <= reasoning <= c and raw['total_tokens'] == p+c) or
                type(latency) not in (int,float) or not math.isfinite(latency) or latency < 0):
            return 'usage', None
        return ('reasoning_setting' if reasoning else None,
                dict(input=p, output=c, reasoning=reasoning, visible=c-reasoning, latency_s=latency, generation_id=gen))
    except (KeyError, TypeError, AttributeError, OverflowError):
        return 'usage', None


def inspect(receipt, payload, reply, error, elapsed, seen):
    # Validate measured counters independently of limits so the reconciliation
    # can distinguish a real overrun from missing or contradictory telemetry.
    problem, usage = measured_usage(reply)
    cost = None
    if usage is not None:
        raw = reply['body']['usage']
        p, c = usage['input'], usage['output']
        # Public exact-route cache rates, as in Stage B. Reserve all input as
        # uncached; never credit cache savings to the admission budget.
        details = reply['body']['usage'].get('prompt_tokens_details')
        cached = 0 if details is None else details.get('cached_tokens') if type(details) is dict else None
        route = receipt['route']
        if (type(cached) is int and 0 <= cached <= p and not (details and details.get('cache_write'))
                and raw.get('is_byok') is False and not raw.get('deferred_tools_details') and not reply.get('billing_invalid')
                and type(raw.get('cost_details', {})) is dict and not raw.get('cost_details', {}).get('server_tool_cost')):
            expected = ((usage['input']-cached)*route['price_in'] + usage['output']*route['price_out']
                        + Decimal('2.9')*cached)
            try:
                amount = Decimal(reply['reported_usd'])
                if (type(reply['reported_usd']) is str and type(raw.get('cost')) in (int,float)
                        and amount.is_finite() and amount*10**9 == expected and expected >= 0
                        and float(amount) == raw['cost']):
                    cost = str(amount)
            except (KeyError, TypeError, ArithmeticError):
                pass
        if cost is None:
            problem = problem or 'price_or_reservation_overrun'
        if usage['generation_id'] in seen:
            problem = problem or 'duplicate_generation'
            cost = None
        seen.add(usage['generation_id'])
        if usage['latency_s'] > r.CALL_SECONDS:
            problem = problem or 'deadline'
        problem = ('input_overrun' if p > r.INPUT else 'completion_overrun' if c > r.OUTPUT else
                   'charge_overrun' if cost is not None and Decimal(cost)*10**9 > RESERVE else problem)
    if elapsed >= r.DEADLINE_SECONDS*1000:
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
        require(sha((r.HERE/'results/WORKLOAD.json').read_bytes()) == FREEZE, 'scientific freeze')
        r.manifests()
        self.population, self.oracle = r.panel()
        self.plan = r.schedule(self.population)
        self.fingerprints, _ = r.materialize(self.population, self.oracle, self.plan)
        frozen = parse((r.HERE/'results/WORKLOAD.json').read_bytes())
        require(self.plan == frozen['plan'] and sha(canonical(self.oracle)) == frozen['oracle_sha256'] and
                self.fingerprints == frozen['requests'], 'frozen schedule, oracle or request bytes')
        self.schedule_digest = sha(canonical(self.plan))
        self.order = [(c['id'], c['fixture'], c['phase']) for c in self.plan]
        self.receipt = receipt
        self.used = (0, 0, 0, 0)
        self.loaded, self.outcomes, self.costs, self.seen = {}, [], [], set()
        self.arm_reserved = dict.fromkeys(r.ARMS, 0)
        self.phase_reserved = {(arm, phase):0 for arm in r.ARMS for phase in ('load','answer')}
        self.elapsed = 0
        self.actual = dict.fromkeys(r.ARMS, (0, 0))
        self.pending_observation = None

    @property
    def stopped(self):
        return bool(self.outcomes and self.outcomes[-1]['issue'])

    def reserve(self, rid, elapsed):
        require(sha(canonical(self.plan)) == self.schedule_digest, 'schedule drift')
        require(type(elapsed) is int and self.elapsed <= elapsed < r.DEADLINE_SECONDS*1000, 'campaign deadline')
        i = len(self.outcomes)
        require(i < len(self.plan) and not self.stopped and self.plan[i]['id'] == rid, 'schedule order or duplicate')
        cell = self.plan[i]
        arm, fx, phase = (cell[k] for k in ('arm', 'fixture', 'phase'))
        ticket = (cell['ticket'], arm)
        require(self.arm_reserved[arm] < LIMITS['per_arm'], 'arm ceiling')
        require(phase != 'answer' or not self.oracle[fx]['load'] or ticket in self.loaded, 'unbound retrieval')
        payload = r.payload(fx, phase, self.population, self.loaded.get(ticket, []), arm)
        baseline = f.c.b.request('HSM036B.D.s01.1', f.c.b.load())
        require({k:v for k,v in payload.items() if k != 'messages'} ==
                {k:v for k,v in baseline.items() if k != 'messages'} and
                payload['max_tokens'] == r.OUTPUT and payload['reasoning'] == {'effort': 'none'}, 'wire envelope')
        bound = f.c.b.input_reservation(payload)
        require(type(bound) is int and 0 < bound <= r.INPUT, 'engineering input bound')
        require(sha(canonical(payload)) == self.fingerprints[rid], 'exact frozen payload')
        prospective = tuple(x+y for x,y in zip(self.used, (1,r.INPUT,r.OUTPUT,RESERVE), strict=True))
        require(all(got <= cap for got, cap in zip(prospective, BUDGET, strict=True)), 'aggregate reservation')
        require((self.arm_reserved[arm]+1)*r.INPUT <= LIMITS['per_arm_input'] and
                (self.arm_reserved[arm]+1)*r.OUTPUT <= LIMITS['per_arm_completion'], 'arm reservation')
        require(self.phase_reserved[(arm,phase)] < LIMITS['per_arm_'+phase], 'phase ceiling')
        self.used = prospective
        self.phase_reserved[(arm,phase)] += 1
        self.arm_reserved[arm] += 1
        self.elapsed = elapsed
        raw = canonical(payload)
        return raw, dict(rid=rid, elapsed_ms=elapsed,
                         cutoff_ms=min(elapsed+1000*r.CALL_SECONDS, 1000*r.DEADLINE_SECONDS),
                         input=r.INPUT, output=r.OUTPUT, cost_nusd=RESERVE, payload_sha256=sha(raw),
                         engineering_input_bound=bound)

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
        overrun = None
        if usage is not None:
            arm = cell['arm']
            self.actual[arm] = tuple(x+usage[k] for x,k in zip(self.actual[arm], ('input','output'), strict=True))
            campaign = tuple(map(sum, zip(*self.actual.values(), strict=True)))
            overrun = dict(input=max(0,usage['input']-r.INPUT), completion=max(0,usage['output']-r.OUTPUT),
                           arm_input=max(0,self.actual[arm][0]-LIMITS['per_arm_input']),
                           arm_completion=max(0,self.actual[arm][1]-LIMITS['per_arm_completion']),
                           campaign_input=max(0,campaign[0]-LIMITS['input']),
                           campaign_completion=max(0,campaign[1]-LIMITS['output']),
                           charge_usd=None if cost is None else str(max(Decimal(0), Decimal(cost)-Decimal(RESERVE)/10**9)))
            if any(overrun[k] for k in ('arm_input','arm_completion','campaign_input','campaign_completion')):
                issue, text = issue or 'aggregate_usage_overrun', None
        if elapsed >= cutoff:
            issue, text = issue or 'deadline', None
        obs = dict(id=rid, issue=issue, usage=usage, overrun=overrun, charge_reconciled=cost is not None,
                   supplier_reported_usd=None if reply is None else reply.get('reported_usd'))
        self.pending_observation = (cell, fx, phase, text, payload, obs)
        self.outcomes.append(obs)
        self.costs.append(cost)
        return dict(rid=rid, reply=reply, error=error, http_status=status, post_started=post_started,
                    elapsed_ms=elapsed, verdict=dict(obs), reported_usd=cost)

    def observe(self):
        # The financial settlement has already been persisted (or verified by
        # replay); grading cannot erase supplier evidence. No scorer changes.
        pending = self.pending_observation
        if pending is None:
            raise ValueError('missing durable settlement observation')
        cell, fx, phase, text, payload, obs = pending
        self.pending_observation = None
        if text is None:
            return
        key = self.oracle[fx]
        try:
            if phase == 'load':
                ok, paths = f.c.load_choice(text, set(self.population[fx][0])-{'SKILL.md'}, key['load'])
                obs.update(retrieval=ok, paths=paths)
                if ok:
                    self.loaded[(cell['ticket'], cell['arm'])] = paths
                else:
                    obs['issue'] = 'incorrect_retrieval'
            else:
                obs['answers'] = r.grade_answer(text, parse(payload), cell['arm'], key['tasks'])
        except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
            obs['issue'] = 'scoring_error'

    def terminal(self, elapsed):
        require(type(elapsed) is int and elapsed >= self.elapsed, 'terminal clock ordering')
        if elapsed >= r.DEADLINE_SECONDS*1000:
            return 'campaign_deadline'
        return 'panel' if self.stopped or len(self.outcomes) == len(self.plan) else 'interrupted'

    def report(self, rows, terminal, ended_at):
        arms, paired, detail = f.decision.summarize(self.plan, self.outcomes, self.oracle, self.population, r.ARMS)
        verdict = r.conclude(self.plan, self.outcomes, arms, detail, self.population)
        if terminal != 'panel' and verdict != 'NO_GO':
            verdict = 'INCONCLUSIVE'
        regressions = [list(k) for k, v in detail['control'].items() if v.get('protected') and
                       v['semantic'] and detail['treatment'][k] and not detail['treatment'][k]['semantic']]
        wins = sum(paired[g]['treatment_only'] for g in ('holdout',))
        losses = sum(paired[g]['control_only'] for g in ('holdout',))
        missing = sum(paired[g]['missing'] for g in ('holdout',))
        improvement = ('not_demonstrated' if regressions or losses >= wins and not missing else
                       'indeterminate' if missing or verdict == 'INCONCLUSIVE' else 'demonstrated_on_panel')
        settled = [r for r in rows if r['type'] == 'settle']
        invokes = sum(r['type'] == 'invoke' for r in rows)
        posts = sum(r['post_started'] for r in settled)
        verified = [(o, cost) for o, cost in zip(self.outcomes, self.costs, strict=True) if cost is not None]
        ids = {o['id'] for o in self.outcomes}
        for role in r.ARMS:
            usage = [o['usage'] for o, _ in verified if f'.{role}.' in o['id']]
            arms[role]['verified_usage'] = {k:sum(u[k] for u in usage) for k in ('input','output','reasoning','visible')}
            arms[role]['verified_usage']['records'] = len(usage)
            arms[role]['verified_usage']['latency_seconds'] = [u['latency_s'] for u in usage]
        scored = [grade for grade in detail['treatment'].values() if grade]
        arms['treatment']['validation'] = dict(expected=len(detail['treatment']), observed=len(scored),
            classifications=sum(g.get('classification_valid', False) for g in scored),
            consistent=sum(g.get('evidence_valid', False) for g in scored),
            correct_with_invalid_evidence=sum(g['semantic'] and not g['evidence_valid'] for g in scored),
            incorrect_with_valid_classification=sum(not g['semantic'] and g['classification_valid'] for g in scored),
            validated_correct=sum(g['semantic'] and g['evidence_valid'] for g in scored),
            unsupported_classification=sum(g['unsupported_classification'] for g in scored))
        return dict(mode='campaign', outcome=verdict, arms=arms, paired=paired, protected_regressions=regressions,
                    improvement=improvement, missing=[c['id'] for c in self.plan if c['id'] not in ids],
                    phase_reservations={a:{p:self.phase_reserved[(a,p)] for p in ('load','answer')} for a in r.ARMS},
                    outcomes=self.outcomes, reservations=list(self.used), per_arm_reserved=self.arm_reserved,
                    input_policy=INPUT_POLICY, measured_tokens=self.actual,
                    unresolved_charges=posts-len(verified)+invokes-len(settled),
                    reconciled_spend_usd=str(sum((Decimal(cost) for _,cost in verified), Decimal(0))),
                    engineering_bounds=[row['engineering_input_bound'] for row in rows if row['type']=='reserve'],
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
        self.record('armed', admission_sha256=digest, owner_comments=OWNER_DIGESTS, input_policy=INPUT_POLICY)

    def record(self, kind, **fields):
        r = row(self.rows, kind, fields)
        append(self.anchor/'witness.txt', witness_line(r))
        append(self.state/'ledger.jsonl', canonical(r))
        self.rows.append(r)
        if kind == 'settle':
            self.panel.observe()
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
            fields = dict(admission_sha256=sha(data), owner_comments=OWNER_DIGESTS, input_policy=INPUT_POLICY)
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
        if kind == 'settle':
            panel.observe()
    require(report is not None and witness == b''.join(map(witness_line, chained)), 'incomplete evidence or witness drift')
    return report
