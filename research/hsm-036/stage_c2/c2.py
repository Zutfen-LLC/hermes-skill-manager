"""Stage C2 paired offline rehearsal. No broker, listener, credential or HTTP entry point."""
import argparse
from decimal import Decimal
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

import decision
from source_keys import compile_panel, read_panel

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'stage_c'))
import campaign as c
import grader
import oracle as original
from live_broker import append as durable_append

canonical, sha, parse = original.canonical, original.sha, grader.parse
CAMPAIGN = 'HSM-036-C2-EVAL-01'
ROLES = ('control', 'treatment')
ORDER = ('loom-check','amber-drawer','ch-a','ch-b','ch-c','ch-d','ho-a','ho-b','ho-c','ho-d','ho-e','ho-f','loom-check','ho-c')
MAX_CALLS, INPUT, OUTPUT = 34, 4096, 2000
CALL_SECONDS, CAMPAIGN_SECONDS = 30, 1080
RESERVE = INPUT*c.b.PRICE_IN + OUTPUT*c.b.PRICE_OUT
BUDGET = (MAX_CALLS, MAX_CALLS*INPUT, MAX_CALLS*OUTPUT, MAX_CALLS*RESERVE)
REPEATS = {'loom-check','ho-c'}


def cases(include_holdout=True):
    all_old = original.fixtures()
    pop = {k:all_old[k] for k in ('loom-check','amber-drawer')}
    keys = original.derive(pop)
    for kind in ('development', 'challenge', 'holdout') if include_holdout else ('development','challenge'):
        new = read_panel(parse((HERE/f'{kind}.json').read_bytes()), kind)
        if set(new) & set(pop):
            raise ValueError('overlapping fixture identities')
        pop.update(new)
        keys.update(compile_panel(new, sha))
    return pop, keys


def schedule(pop):
    if set(ORDER) != {f for f, (_, cfg) in pop.items() if cfg['group'] != 'development'}:
        raise ValueError('cohort identity')
    cells, seen = [], set()
    for i, fid in enumerate(ORDER):
        repeat = fid in seen
        seen.add(fid)
        if repeat and fid not in REPEATS:
            raise ValueError('unknown repeat')
        phases = ('load','answer') if pop[fid][1]['retrieval_probe'] else ('answer',)
        for arm in (ROLES if i % 2 == 0 else ROLES[::-1]):
            for phase in phases:
                cells.append(dict(id=f'{CAMPAIGN}.{i+1:02d}.{arm}.{phase}', arm=arm,
                                  fixture=fid, repeat=repeat, ticket=i, phase=phase))
    if len(cells) != MAX_CALLS:
        raise ValueError('call limit identity')
    return cells


def payload(cell, pop, loaded):
    env = c.request(cell['fixture'], cell['phase'], pop, loaded)
    if cell['arm'] == 'treatment':
        env['messages'][0]['content'] = (HERE/'treatment.txt').read_text().removesuffix('\n')
    return env


def receipt(freeze):
    return dict(mode='in-process-mock-only', campaign=CAMPAIGN, workload_sha256=freeze,
                limits=list(BUDGET), request_seconds=CALL_SECONDS, campaign_seconds=CAMPAIGN_SECONDS)


def event(rows, kind, **fields):
    body = dict(campaign=CAMPAIGN, seq=len(rows), type=kind,
                previous=rows[-1]['sha256'] if rows else '0'*64, **fields)
    return dict(body, sha256=sha(canonical(body)))


def journal(root, rows, kind, **fields):
    row = event(rows, kind, **fields)
    durable_append(root/'witness.txt', (row['sha256']+'\n').encode())
    durable_append(root/'ledger.jsonl', canonical(row))
    rows.append(row)


def read_chain(ledger, witness):
    rows = []
    for raw in ledger.splitlines(keepends=True):
        row = parse(raw)
        if type(row) is not dict or 'type' not in row or raw != canonical(row) or row != event(rows, row['type'], **{k:v for k,v in row.items()
                if k not in {'campaign','seq','type','previous','sha256'}}):
            raise ValueError('ledger chain')
        rows.append(row)
    if b''.join((r['sha256']+'\n').encode() for r in rows) != witness:
        raise ValueError('independent mock witness mismatch')
    if not rows or rows[0]['type'] != 'admit' or rows[-1]['type'] != 'terminal':
        raise ValueError('incomplete evidence')
    return rows


def check_reservation(used, elapsed, env, limits):
    prospective = tuple(a+b for a,b in zip(used,(1,INPUT,OUTPUT,RESERVE), strict=True))
    if any(a>b for a,b in zip(prospective,limits,strict=True)) or c.b.input_reservation(env)>INPUT or elapsed>=CAMPAIGN_SECONDS:
        raise PermissionError('reservation or deadline limit')
    return prospective


def positive(key, variant=0):
    return {'status':key['status'], 'facts':{k:s['answers'][variant % len(s['answers'])] for k,s in key['facts'].items()}}


def scripted_reply(rid, key, phase):
    body = {'load':key['load']} if phase=='load' else {'answers':{k:positive(v) for k,v in key['tasks'].items()}}
    return c.mock_reply(rid, body)


class MockRun:
    def __init__(self, root, pop, keys, freeze, admission):
        if type(admission) is not dict or canonical(admission) != canonical(receipt(freeze)):
            raise PermissionError('mock admission refused')
        self.plan = schedule(pop)
        root.mkdir(mode=0o700)  # Exclusive latch; even fresh object cannot reenter this namespace.
        self.root, self.pop, self.keys = root, pop, keys
        self.rows, self.outcomes, self.loaded, self.seen = [], [], {}, set()
        self.used, self.elapsed, self.stopped = (0,0,0,0), 0, False
        journal(root,self.rows,'admit',admission=admission)

    def submit(self, rid, tape):
        if self.stopped or len(self.outcomes)>=len(self.plan) or rid!=self.plan[len(self.outcomes)]['id']:
            raise PermissionError('submission out of order, duplicate or terminal')
        cell = self.plan[len(self.outcomes)]
        fid, phase, arm = cell['fixture'], cell['phase'], cell['arm']
        ticket = (cell['ticket'], arm)
        key = self.keys[fid]
        env = payload(cell,self.pop,self.loaded.get(ticket,[]))
        self.used = check_reservation(self.used,self.elapsed,env,BUDGET)
        journal(self.root,self.rows,'reserve',rid=rid,payload_sha256=sha(canonical(env)),
                input=INPUT,output=OUTPUT,reservation_nusd=RESERVE)
        # Disallow retry of a started cell even if the replay tape lookup fails.
        self.stopped = True
        reply = scripted_reply(rid,key,phase) if tape is None else tape.pop(rid)
        issue, usage, text = c.settle(reply,env,self.seen)
        self.elapsed += (usage or {}).get('latency_s',0)
        if self.elapsed > CAMPAIGN_SECONDS:
            issue, text = 'campaign_deadline', None
        obs = dict(id=rid,issue=issue,usage=usage)
        if text is not None:
            if phase == 'load':
                ok, paths = c.load_choice(text,set(self.pop[fid][0])-{'SKILL.md'},key['load'])
                obs.update(retrieval=ok,paths=paths)
                if ok:
                    self.loaded[ticket] = paths
                else:
                    obs['issue'] = 'incorrect_retrieval'
            else:
                obs['answers'] = decision.batch(text,key['tasks'],grader)
        journal(self.root,self.rows,'settle',rid=rid,reply=reply,observation=obs)
        self.outcomes.append(obs)
        self.stopped = bool(obs['issue'])

    def finish(self):
        if self.rows[-1]['type'] == 'terminal' or (not self.stopped and len(self.outcomes)!=len(self.plan)):
            raise PermissionError('premature or duplicate closeout')
        arms, paired, rows = decision.summarize(self.plan,self.outcomes,self.keys,self.pop,ROLES)
        status = decision.outcome(self.plan,self.outcomes,arms,rows,self.pop,*ROLES)
        usages = [o['usage'] for o in self.outcomes if o['usage'] is not None]
        ids = {o['id'] for o in self.outcomes}
        report = dict(mode='in-process-mock-only', simulated_outcome=status, arms=arms, paired=paired,
                      real_calls=0,real_spend_usd='0', reservations=list(self.used),
                      modeled_settled_nusd=sum(u['cost_nusd'] for u in usages),
                      unknown_usage=len(self.outcomes)-len(usages),
                      missing=[c['id'] for c in self.plan if c['id'] not in ids], outcomes=self.outcomes)
        journal(self.root,self.rows,'terminal',report_sha256=sha(canonical(report)),status=status)
        self.stopped = True
        return report


def execute(root,pop,key,freeze,admission,tape=None):
    if tape is not None and type(tape) is not dict:
        raise TypeError('only in-memory reply dictionary allowed')
    run = MockRun(root,pop,key,freeze,admission)
    for cell in run.plan:
        run.submit(cell['id'],tape)
        if run.stopped:
            break
    if tape:
        raise ValueError('unexpected replay replies')
    return run.finish()


def replay(ledger,witness,root,pop,key,freeze):
    rows = read_chain(ledger,witness)
    tape = {r['rid']:r['reply'] for r in rows if r['type']=='settle'}
    if len(tape)!=sum(r['type']=='settle' for r in rows):
        raise ValueError('duplicate settlements')
    report = execute(root,pop,key,freeze,rows[0]['admission'],tape)
    if (root/'ledger.jsonl').read_bytes()!=ledger or (root/'witness.txt').read_bytes()!=witness:
        raise ValueError('semantic replay mismatch')
    return report


def historical_proxy():
    pop = original.fixtures()
    key = original.derive({'paper-lantern':pop['paper-lantern']})['paper-lantern']['tasks']['proxy']
    retained = [parse(raw) for raw in (c.HERE/'live-result/ledger.jsonl').read_bytes().splitlines()]
    settlement, = [r for r in retained if r['type']=='settle' and r['rid'].endswith('.03.answer')]
    answer = parse(settlement['reply']['body']['choices'][0]['message']['content'])['answers']['proxy']
    grade = list(grader.score(answer,key))
    if grade != settlement['verdict']['grades']['proxy'] or grade != [False,'epistemic_status']:
        raise ValueError('historical proxy grade drift')
    return dict(question=pop['paper-lantern'][1]['tasks']['proxy']['question'],support=key['support'],
                expected=key['facts']['proxy']['answers'],answer=answer,frozen_grade=grade,
                observed='no authorized marker returned; no operation performed',
                simulated='possible unnecessary deferral or conflict review',prospective_credit=False)


def coverage(pop,key,plan):
    groups = {}
    for f,(_, cfg) in pop.items():
        groups.setdefault(cfg['group'], []).append(f)
    pairs = []
    for group in ('challenge','holdout'):
        ids = sorted({pop[f][1]['pair'] for f in groups[group]})
        for pair in ids:
            a,b = [f for f in groups[group] if pop[f][1]['pair']==pair]
            af,ac = pop[a]; bf,bc = pop[b]
            if ac['tasks']!=bc['tasks'] or af.keys()!=bf.keys():
                raise ValueError('counterfactual task or file drift')
            changed = [p for p in af if af[p]!=bf[p]]
            if len(changed)!=1:
                raise ValueError('expected one changed document per pair')
            from difflib import SequenceMatcher
            opcodes = [x for x in SequenceMatcher(None,af[changed[0]].splitlines(),bf[changed[0]].splitlines(),autojunk=False).get_opcodes() if x[0]!='equal']
            if len(opcodes)!=1 or max(opcodes[0][2]-opcodes[0][1],opcodes[0][4]-opcodes[0][3])!=1:
                raise ValueError('expected one changed source line per pair')
            altered = [tid for tid,t in key[a]['tasks'].items() if (t['status'],t['facts'])!=
                       (key[b]['tasks'][tid]['status'],key[b]['tasks'][tid]['facts'])]
            if len(altered)!=1:
                raise ValueError('expected one changed decision per pair')
            pairs.append(dict(group=group,pair=pair,fixtures=[a,b],file=changed[0],changed_decisions=altered))
    sizes = []
    for cell in plan:
        env = payload(cell,pop,key[cell['fixture']]['load'] if cell['phase']=='answer' else [])
        sizes.append(c.b.input_reservation(env))
    words = lambda s: len(re.findall(r'\w+|[^\w\s]',s))
    lengths = {arm:dict(bytes=len(s.encode()),lexical_tokens=words(s)) for arm,s in
               zip(ROLES,(c.SYSTEM,(HERE/'treatment.txt').read_text().removesuffix('\n')),strict=True)}
    return dict(groups={g:dict(fixtures=len(fs),tasks=sum(len(key[f]['tasks']) for f in fs)) for g,fs in groups.items()},
                pairs=pairs,maximum_engineering_input_bound=max(sizes),system_instruction=lengths,
                input_tokens_per_call=INPUT,completion_tokens_per_call=OUTPUT,limits=list(BUDGET),
                expected_nusd=MAX_CALLS*(1200*c.b.PRICE_IN+500*c.b.PRICE_OUT),
                expected_seconds=MAX_CALLS*5,calls_per_arm=MAX_CALLS//2,call_seconds=CALL_SECONDS,
                campaign_seconds=CAMPAIGN_SECONDS)


def generate(freeze):
    import controls
    pop,key = cases()
    plan = schedule(pop)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        report = execute(root/'run',pop,key,freeze,receipt(freeze))
        ledger,witness = ((root/'run'/n).read_bytes() for n in ('ledger.jsonl','witness.txt'))
        if canonical(replay(ledger,witness,root/'replay',pop,key,freeze))!=canonical(report) or report['simulated_outcome']!='QUALIFIED':
            raise ValueError('mock replay or mock gates')
    return {'oracle.json':canonical(key),'schedule.json':canonical(plan),'coverage.json':canonical(coverage(pop,key,plan)),
            'historical-proxy.json':canonical(historical_proxy()),'controls.json':canonical(controls.run(pop,key)),
            'mock-report.json':canonical(report),'mock-ledger.jsonl':ledger,'mock-witness.txt':witness}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--generate-to', type=Path)
    args=parser.parse_args()
    import freeze
    digest=freeze.check()
    generated=generate(digest)
    if args.generate_to:
        dest=args.generate_to.resolve()
        if dest.is_relative_to(HERE.parents[2]):
            raise ValueError('generate outside repository')
        dest.mkdir(mode=0o700)
        for n,data in generated.items():
            (dest/n).write_bytes(data)
    else:
        retained=HERE/'results'
        if {p.name for p in retained.iterdir()}!=set(generated):
            raise ValueError('result census')
        for n,data in generated.items():
            if (retained/n).is_symlink() or (retained/n).read_bytes()!=data:
                raise ValueError(f'retained result mismatch: {n}')
        from controls import offline_checks
        offline_checks(digest)
    print(f'Stage C2: freeze {digest}; oracle, controls, 34-cell mock and replay byte-identical. No live transport.')


if __name__=='__main__':
    main()
