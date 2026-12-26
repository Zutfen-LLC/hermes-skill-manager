"""C3 sealed request plan and deterministic, transport-free reply rehearsal."""
from collections import Counter
from pathlib import Path
import re
import sys

from evaluator import HERE, ARMS, c2, c, d, g, evidence, canonical, sha, payload, grade_answer, conclude

BASE = '82acff65daa1f5a205f99a19e22b9603de3aec30'
DEVELOPMENT = '02e5bca8f20723f61e7f889752ba1050fd11efbb6ab1357a0d235b41bf898e64'
C2 = '78b603822b21e66de30bcaa45b9d9805cb846452827bf4ffbbce0457da50a152'
ORDER = ('loom-check','amber-drawer','motor-unlogged','motor-failed','motor-cleared','lens-choice',
         'lens-conflict','canister-pass','canister-ban','motor-unlogged','motor-failed','lens-conflict','lens-choice')
INPUT, OUTPUT = 5120, 2000
CALL_SECONDS, DEADLINE_SECONDS = 30, 1020
EXPECTED = {'control':(500,150), 'treatment':(800,400)}  # planning assumptions; not provider measurements


def panel():
    historical = c2.original.fixtures()
    pop = {f:historical[f] for f in ORDER[:2]}
    keys = c2.original.derive(pop)
    fresh = c2.read_panel(g.parse((HERE/'holdout.json').read_bytes()), 'holdout')
    if set(fresh) != set(ORDER[2:]) or set(pop) & set(fresh):
        raise ValueError('fixture census')
    keys.update(c2.compile_panel(fresh, sha))
    return pop | fresh, keys


def schedule(pop):
    output, seen = [], set()
    for idx, fid in enumerate(ORDER):
        phases = ('load','answer') if pop[fid][1]['retrieval_probe'] else ('answer',)
        for arm in (ARMS if idx % 2 == 0 else ARMS[::-1]):
            for phase in phases:
                output.append(dict(id=f'HSM-036-C3-EVAL-01.{idx+1:02}.{arm}.{phase}', arm=arm,
                                   fixture=fid, repeat=fid in seen, phase=phase, ticket=idx))
        seen.add(fid)
    return output


def check_pairs(pop):
    for left, right in [('motor-unlogged','motor-failed'),('motor-unlogged','motor-cleared'),
                        ('lens-choice','lens-conflict'),('canister-pass','canister-ban')]:
        a, ac = pop[left]; b, bc = pop[right]
        assert ac == bc and a.keys() == b.keys()
        diff = 0
        for path in a:
            diff += sum(x != y for x, y in zip(a[path].splitlines(), b[path].splitlines(), strict=True))
        assert diff == 1


def materialize(pop, keys, plan):
    rendered, fingerprints, overhead = {}, {}, Counter()
    for cell in plan:
        fid, phase, arm = (cell[k] for k in ('fixture','phase','arm'))
        # Prospective successful path only. Live load selection is not supplied
        # by a key; the mock below renders again from the observed load choice.
        loaded = keys[fid]['load'] if phase == 'answer' else []
        env = payload(fid, phase, pop, loaded, arm)
        assert c.b.input_reservation(env) <= INPUT and env['max_tokens'] == OUTPUT
        projected = payload(fid, phase, pop, loaded, 'control')
        if arm == 'treatment':
            overhead['paired_request_bytes'] += len(canonical(env)) - len(canonical(projected))
            undo = g.parse(canonical(env))
            undo['messages'][0]['content'] = projected['messages'][0]['content']
            if phase == 'answer':
                user = g.parse(undo['messages'][1]['content'])
                user['contract'] = g.parse(projected['messages'][1]['content'])['contract']
                undo['messages'][1]['content'] = canonical(user).decode()
            assert canonical(undo) == canonical(projected)
        signature = (fid, arm, phase)
        wire = canonical(env)
        assert fingerprints.setdefault(signature, wire) == wire
        rendered[cell['id']] = sha(wire)
        overhead['largest_input_engineering_bound'] = max(overhead['largest_input_engineering_bound'], c.b.input_reservation(env))
    return rendered, dict(overhead)


def scripted(cell, keys, env, variant=0):
    key = keys[cell['fixture']]
    if cell['phase'] == 'load':
        return canonical({'load':key['load']}).decode()
    obj = {tid:c2.positive(task, variant) for tid, task in key['tasks'].items()}
    if cell['arm'] == 'treatment':
        user = g.parse(env['messages'][1]['content'])
        docs = {'SKILL.md':user['source'], **user['loaded']}
        for tid, response in obj.items():
            response['evidence'] = {slot:record[0] for slot, record in
                                    evidence.classify(docs,user['tasks'][tid]['fact_types']).items()}
    return canonical({'answers':obj}).decode()


def run(pop, keys, plan, replacements=None, replay=None):
    loaded, tape, observed = {}, {}, []
    for cell in plan:
        fid, arm, phase, rid = (cell[k] for k in ('fixture','arm','phase','id'))
        ticket = cell['ticket'], arm
        env = payload(fid, phase, pop, loaded.get(ticket, []), arm)
        wire = sha(canonical(env))
        if replay is not None:
            if replay[rid]['payload_sha256'] != wire:
                raise ValueError('replay payload mismatch')
            raw = replay[rid]['raw']
        else:
            raw = (replacements or {}).get(rid, scripted(cell, keys, env))
        tape[rid] = dict(payload_sha256=wire, raw=raw)
        obs = dict(id=rid, issue=None, usage=True)
        if raw is None:
            obs.update(issue='mock_untrusted_delivery', usage=False)
        elif phase == 'load':
            valid, paths = c.load_choice(raw, pop[fid][0], keys[fid]['load'])
            obs['retrieval'] = valid
            if not valid:
                obs['issue'] = 'incorrect_retrieval'
            else:
                loaded[ticket] = paths
        else:
            obs['answers'] = grade_answer(raw, env, arm, keys[fid]['tasks'])
        observed.append(obs)
        if obs['issue']:
            break
    if replay is not None and set(replay) != set(tape):
        raise ValueError('replay coverage')
    arms, paired, rows = d.summarize(plan, observed, keys, pop, ARMS)
    for arm in ARMS:
        if arm == 'treatment':
            arms[arm]['validation'] = dict(expected=len(rows[arm]),
                classifications=sum(bool(r.get('classification_valid')) for r in rows[arm].values()),
                consistent=sum(bool(r.get('evidence_valid')) for r in rows[arm].values()))
    return dict(mode='scripted-mock-only', calls=len(observed), verdict=conclude(plan, observed, arms, rows, pop),
                arms=arms, paired=paired, observations=observed), tape


def manifests():
    if sha((HERE/'DEVELOPMENT.sha256').read_bytes()) != DEVELOPMENT or sha((HERE.parent/'stage_c2/WORKLOAD.sha256').read_bytes()) != C2:
        raise ValueError('predecessor/development freeze')
    for line in (HERE/'DEVELOPMENT.sha256').read_text().splitlines():
        digest, name = line.split('  ')
        if sha((HERE/name).read_bytes()) != digest:
            raise ValueError('development member drift: '+name)


def artifacts():
    manifests()
    pop, keys = panel()
    plan = schedule(pop)
    check_pairs(pop)
    requests, accounting = materialize(pop, keys, plan)
    report, tape = run(pop, keys, plan)
    regenerated = run(pop, keys, plan, replay=tape)
    assert canonical(regenerated) == canonical((report, tape)) and report['verdict'] == 'QUALIFIED'
    assert requests == {rid:row['payload_sha256'] for rid,row in tape.items()}
    counts = Counter(cell['arm'] for cell in plan)
    accounting.update(calls=dict(counts), input_ceiling=len(plan)*INPUT, completion_ceiling=len(plan)*OUTPUT,
                      expected_nusd=sum(counts[a]*(i*c.b.PRICE_IN+o*c.b.PRICE_OUT) for a,(i,o) in EXPECTED.items()),
                      ceiling_nusd=len(plan)*(INPUT*c.b.PRICE_IN+OUTPUT*c.b.PRICE_OUT),
                      longest_scripted_reply_bytes=max(len(row['raw'].encode()) for row in tape.values()),
                      modeled_seconds=5*len(plan), call_deadline_seconds=CALL_SECONDS, campaign_deadline_seconds=DEADLINE_SECONDS)
    control_system = (HERE.parent/'stage_c2/treatment.txt').read_text().removesuffix('\n')
    treatment_system = (HERE/'treatment.txt').read_text().removesuffix('\n')
    units = lambda text: len(re.findall(r'\w+|[^\w\s]', text))
    accounting['system_delta_bytes'] = len(treatment_system.encode()) - len(control_system.encode())
    accounting['system_delta_lexical_units'] = units(treatment_system) - units(control_system)
    accounting['scripted_completion_delta_bytes'] = sum(len(row['raw'].encode()) * (1 if '.treatment.' in rid else -1)
                                                         for rid,row in tape.items())
    accounting['scripted_completion_delta_lexical_units'] = sum(units(row['raw']) * (1 if '.treatment.' in rid else -1)
                                                                  for rid,row in tape.items())
    work = dict(campaign='HSM-036-C3-EVAL-01', predecessor=BASE, c2_workload=C2, development=DEVELOPMENT,
                files={name:sha((HERE/name).read_bytes()) for name in ('holdout.json','rehearse.py')},
                calibrated_usage=False, input_reservation=INPUT, max_completion=OUTPUT,
                plan=plan, requests=requests, oracle_sha256=sha(canonical(keys)), accounting=accounting)
    return {'WORKLOAD.json':work, 'mock-tape.json':tape, 'mock-report.json':report}


def main():
    if {l.split(':')[0].strip() for l in Path('/proc/net/dev').read_text().splitlines()[2:]} != {'lo'}:
        raise SystemExit('network-disabled namespace required')
    if len(sys.argv) != 2:
        raise SystemExit('usage: rehearse.py output-directory')
    target = Path(sys.argv[1]); target.mkdir()
    for name, obj in artifacts().items():
        (target/name).write_bytes(canonical(obj))
    print('C3 exact matched request bytes, repeat parity and scripted replay verified; zero provider calls.')


if __name__ == '__main__':
    main()
