"""Independent historic arithmetic and a second accounting pass over emitted ledgers."""
from collections import Counter
from fractions import Fraction as Q
from hashlib import sha256
import json
from math import floor
from pathlib import Path
from unittest.mock import patch

from account import ARMS, F, Ledger, aggregate, run, shape

EXPECTED_POPULATION = 'O1 O2 O3 O4 W1 W2 W3 W4 W5 D1 D2 X1 X2 X3 X4 X5 X6 X7 X8'.split()


def historic():
    # Hand-transcribed published inputs/answers; no simulator route/size functions.
    l = [5000, 2500, 2900, 7500, 6250, 4150, 5450, 7250, 9850, 9700, 9900]
    k = [4, 2, 3, 6, 3, 2, 3, 5, 7, 1, 2]
    worked = [[x, 700 + x + 50 * y, 1400 + 2 * x + 100 * y,
               21600 + x + 100 * y] for x, y in zip(l, k)]
    assert [w[1:] for w in worked] == [list(r) for r in zip(
        [5900, 3300, 3750, 8500, 7100, 4950, 6300, 8200, 10900, 10450, 10700],
        [11800, 6600, 7500, 17000, 14200, 9900, 12600, 16400, 21800, 20900, 21400],
        [27000, 24300, 24800, 29700, 28150, 25950, 27350, 29350, 32150, 31400, 31700])]

    def decimal(s):
        return Q(str(s))

    def sweep(u=.5, a=(.60, .20, .15, .05), p=(.40, .30, .20, .10), m=.20,
              s=.1, b=.1, sp=.8, bp=.6, h=300, r=.05, i=.04, f=.0625):
        a, p = [list(map(decimal, z)) for z in (a, p)]
        u, m, s, b, sp, bp, r, i, f = map(decimal, (u, m, s, b, sp, bp, r, i, f))
        # Enumerate actual primary, secondary and pool contributions; no w0/w shortcut.
        load = 10000 * u
        for j, probability in enumerate(p):
            for second, conditional in [(j, 1-m), *((t, m/(len(a)-1)) for t in range(len(a)) if t != j)]:
                load += probability * conditional * 10000 * (1-u) * (
                    (1-s-b) * sum(a[t] for t in {j, second}) + s*sp + b*bp)
        ok = 2 * (load + 600 + h) + r * load
        fb = 2 * (10600 + h + 100) + load/2
        success = (1-i)*(1-f)
        tx = success*ok + (1-success)*fb
        unique = success*(load+600+h) + (1-success)*(10700+h)
        return dict(load=float(load), unique=float(unique), ok=float(ok), fb=float(fb), tx=float(tx),
                    saved=float((1-tx/21200)*100), zero_fallback=float((21200-ok)/(fb-ok)),
                    five_fallback=float((20140-ok)/(fb-ok)))

    default = [sweep(u=u) for u in (.1,.25,.5,.75,.9)]
    assert [round(r['tx'], 2) for r in default] == [13278.32, 14860.27, 17496.85, 20133.42, 21715.37]
    assert [round(r['saved'], 2) for r in default] == [37.37,29.90,17.47,5.03,-2.43]
    assert [round(r['zero_fallback']*100, 2) for r in default] == [73.56,66.76,51.09,25.56,.74]
    assert [round(r['five_fallback']*100, 2) for r in default[:4]] == [65.05,57.27,39.33,10.10]
    assert default[-1]['five_fallback'] < 0
    mid_delta = 21200 - default[2]['tx']
    uses = [floor(cost / (mid_delta / 8_000_000)) + 1 for cost in (15, 25)]
    assert uses == [32405, 54009]
    lo, hi = default[3]['tx'], default[4]['tx']
    assert round(75 + 15*(20140-lo)/(hi-lo), 2) == 75.06
    alternatives = [dict(a=(.5,)*2,p=(.5,)*2),dict(a=(.125,)*8,p=(.125,)*8),dict(p=(.7,.15,.1,.05)),
                    dict(m=.5),dict(s=.2),dict(b=.2,bp=1),dict(h=500),dict(r=.2),dict(f=.2),dict(i=.2),
                    dict(h=500,r=.2,i=.1,f=.15),dict(m=.5,s=.2,b=.2,sp=1,bp=1)]
    tx = [round(sweep(**change)['tx'], 2) for change in alternatives]
    assert tx == [19169.50,15758.50,18434.24,18000.92,17895.43,18463.93,17896.85,18471.19,
                  18686.58,18848.82,19941.81,19619.56]
    rewrite = []
    for eg, compression, moved, cue, scaffold, fail, replay, overhead in [(414,.25,3141,400,20,.30,.20,200),
                                                                            (828,.5,9424,800,40,.1,.1,100)]:
        root = 430054 - eg*compression - moved + cue
        load = root + (moved+scaffold)*fail*(1+replay) + overhead
        rewrite.append(round(430054-load, 2))
    assert rewrite == [1506.54,7896.96]
    return dict(worked=worked, default=default, alternatives=tx, rewrite=rewrite)


def check_rows(rows, options):
    sizes = shape(options)
    # Independently encode each distinct placeholder length, rather than using n+extra.
    counts = {k: (len(body := 'x'*(n-extra)+'é'*extra), len(body.encode('utf-8')))
              for k, (n, extra) in sizes.items()}
    expected = {task: ('deferred' if task in ('X6','X8') else 'completed') for task in EXPECTED_POPULATION}
    census = Counter((r['task'], r['arm']) for r in rows)
    chosen = ('D1','D2') if options.get('mix') == 'dense-only' else EXPECTED_POPULATION
    assert census == Counter((t,a) for t in chosen for a in ARMS)
    for row in rows:
        assert row['outcomes'] == [expected[row['task']]] * options.get('repeat', 1), row['task']
        chars, byte_counts, occurrences = [], [], []
        for req in row['requests']:
            items = req['rows']
            assert items[:3] == [['fixed', label, F['cost'][label], F['cost'][label]]
                                 for label in ('system','generic_schema','request_frame')]
            assert req['chars'] == sum(i[2] for i in items)
            assert req['bytes'] == sum(i[3] for i in items)
            assert req['retrieval_chars'] == sum(i[2] for i in items if i[0] == 'retrieval')
            assert req['source'] == [i[1] for i in items if i[0] == 'source']
            for k, name, n, b in items:
                if k == 'source':
                    assert counts[name.split(':')[1]] == (n, b)
                    occurrences.append(name)
                else:
                    assert n == b and n >= 0
            chars.append(req['chars'])
            byte_counts.append(req['bytes'])
        assert (row['tx'], row['peak'], row['tx_bytes'], row['peak_bytes']) == (
            sum(chars), max(chars), sum(byte_counts), max(byte_counts))
        load_counts = sum((Counter(d['introduced']) for d in row['decisions']), Counter())
        assert sum(load_counts.values()) - len(load_counts) == row['repeated_loads']
        assert row['fetches'] == sum(d['fetches'] for d in row['decisions'])
        assert row['fallback'] == sum(d['fallback'] for d in row['decisions'])
        assert row['turns'] == len(row['requests'])
        for index, suffix in enumerate(('chars', 'bytes')):
            assert row['unique_'+suffix] == sum(counts[k.split(':')[1]][index] for k in load_counts)
            assert row['repeated_'+suffix] == sum(counts[k.split(':')[1]][index]
                                                  for k in (Counter(occurrences)-Counter(set(occurrences))).elements())
        on_time = 0
        for d in row['decisions']:
            req = row['requests'][d['deadline_request']]
            assert set(d['available']) == set(req['source']) - set(d['unavailable'])
            required = set(d['required'])
            # Strip split markers and independently regroup source keys into the oracle's letters.
            letters = set(d['oracle']) | ({'L'} if d['family'] else set())
            if options.get('overlap') == 'more' and d['direct'] or options.get('overlap') == 'less' and set(d['direct']) & {'G','X'}:
                letters.add('K')
            assert {k.split('.')[1][0] for k in required} == letters
            for name in required:
                assert name.startswith(f"r{d['revision']}:{d['family']}.")
                if name.endswith(('ops.Gp','dev.Rp')):
                    assert name[:-1]+'m' in required
            delegated = set(d['delegated'])
            assert not delegated or (row['arm'] == 'D' and d['event'] in ('confined','alternate'))
            assert delegated <= required
            assert all(k.endswith(('ops.Gm','dev.Rm')) for k in delegated)
            if delegated:
                assert any(k == 'enforcement' and name == 'confined_schema' for k,name,*_ in req['rows'])
                following_req = row['requests'][d['deadline_request']+1]
                if req['epoch'] == following_req['epoch']:
                    assert any(k == 'enforcement' and name == 'confined_result' for k,name,*_ in following_req['rows'])
                else:
                    assert any(name == 'checkpoint' for _,name,*_ in following_req['rows'])
            missing = required - set(d['available']) - delegated
            assert missing == set(d['missing'])
            assert missing == ({f"r{d['revision']}:ops.R"} if d['event'] == 'unavailable' else set())
            on_time += not missing
            refused = bool(missing) or d['authority'] == 'unresolved'
            assert (req['kind'], d['disposition']) == (('defer','deferred') if refused else ('decision','admitted'))
            # Recovery must be model-visible before actual upgrade/migration choices.
            if d['family'] == 'ops' and d['authority'] == 'mutate' and not refused:
                assert {f"r{d['revision']}:ops.{k}" for k in 'PRV'} <= set(d['available'])
        assert (row['coverage'], row['due']) == (on_time, len(row['decisions']))
    totals = aggregate(rows)
    for arm, totals_for_arm in totals.items():
        matched = [r for r in rows if r['arm'] == arm]
        n = sum(sum(o == 'completed' for o in r['outcomes']) * r['weight'] for r in matched)
        assert n == totals_for_arm['completed']
        assert totals_for_arm['per_completion'] == sum(r['tx'] * r['weight'] for r in matched)/n
    return len(rows), sum(r['due'] for r in rows), sum(len(r['requests']) for r in rows)


def witnesses(rows):
    records = {(r['task'],r['arm']):r for r in rows}
    no_skill = records['X1','A']
    assert no_skill['tx'] == 6350 and no_skill['fetches'] == 0
    assert all(records['X1',a]['tx'] == 6350 for a in ARMS)
    # Three fixed overheads 2000+700+70, task 300, prompt 50. Second request adds output 110.
    assert [r['chars'] for r in no_skill['requests']] == [3120,3230]
    # Static single skill triage: original 10000, legacy 220, envelope 210+120;
    # the first turn is before the 10220 payload; final adds output and operation 110+95+165.
    assert [r['chars'] for r in records['O2','A']['requests']] == [3240,13670,14040]
    # Mechanical source lost from a successful decision must be rejected by the independent checklist.
    probe = json.loads(json.dumps(rows))
    key = 'r1:ops.R'
    mutant = next(r for r in probe if (r['task'],r['arm']) == ('O1','C'))
    mutant['decisions'][1]['available'].remove(key)
    try:
        check_rows(probe,{})
    except AssertionError:
        pass
    else:
        raise AssertionError('missing-before-mutation control survived')

    # Exercise the actual admission path too. Remove the recovery occurrence
    # from the retrieval result, not from the oracle or just the reported row.
    def missing_recovery(ledger, ident):
        if ident != key:
            load(ledger, ident)

    load = Ledger.load
    with patch.object(Ledger, 'load', missing_recovery):
        mutated = next(r for r in run({}) if (r['task'],r['arm']) == ('O1','C'))
    assert mutated['outcomes'] == ['deferred']
    assert mutated['decisions'][0]['missing'] == [key]
    assert not any(d['authority'] == 'mutate' for d in mutated['decisions'])
    assert records['X3','B']['fallback'] == 1 and records['X3','A']['fallback'] == 0
    assert records['X5','C']['decisions'][1]['revision'] == 2
    assert 'r1:dev.P' in records['X5','C']['decisions'][1]['available']
    assert records['X7','C']['decisions'][1]['prior'] == []
    assert not records['W5','D']['decisions'][5]['delegated']
    assert not records['X3','D']['decisions'][1]['delegated']
    assert records['O1','D']['decisions'][1]['delegated'] == ['r1:ops.Gm']


if __name__ == '__main__':
    here = Path(__file__).resolve().parent
    # File identities from the pre-calculation protocol-freeze commit, not the generator.
    for name, digest in json.loads((here/'freeze.json').read_text()).items():
        assert sha256((here/name).read_bytes()).hexdigest() == digest
    h = historic()
    total = [0,0,0]
    scenarios = dict(F['sensitivity'], physical_resend={'physical_resend': True})
    for name, options in scenarios.items():
        rows = run(options)
        total = [a+b for a,b in zip(total,check_rows(rows,options))]
        if name == 'base':
            witnesses(rows)
            assert run(options) == rows
    print(f'PASS: {len(scenarios)} scenarios, {total[0]} arm/task runs, {total[1]} decision deadlines, {total[2]} modeled input requests; deterministic base and missing-knowledge negative control')
    print(f'PASS: {len(h["worked"])} historical examples, {len(h["default"])} default slices, {len(h["alternatives"])} alternatives, {len(h["rewrite"])} older net scenarios')
