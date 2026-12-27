"""Independent request and deadline arithmetic over the HSM-047-FIX1 replay."""
from copy import deepcopy
from fractions import Fraction
import hashlib

import account
import fix1


# Git blob witnesses at the pre-calculation additive freeze (not run output).
for name, digest in {'FIX1-PROTOCOL.md': '1b94851392cd4dd1a1ef5991bad4461e29310c49',
                     'fix1_inputs.json': 'a477cfc0343270a02e3a43f52bb10074e84e369d'}.items():
    payload = (fix1.HERE / name).read_bytes()
    assert hashlib.sha1(f'blob {len(payload)}\0'.encode() + payload).hexdigest() == digest, name

source = account.run({})
base = {(r['task'], r['arm']): r for r in source}
inline = {(r['task'], r['arm']): r for r in account.run({'inline': True})}


def expected_requests(historical, mode):
    """Filter the historical schedule and price retained extra records.

    Unlike the producer, this never reroutes, emits fetches or executes a
    decision. It transforms the historical *observed* request boundaries.
    """
    snapshot = []
    metadata = []
    extra = []
    epoch = -1
    for i, decision in enumerate(historical['decisions']):
        arm_reqs = historical['requests'][slice(*decision['requests'])]
        if epoch != arm_reqs[0]['epoch']:
            epoch = arm_reqs[0]['epoch']
            metadata = []
        count = 0
        for j, req in enumerate(arm_reqs[:-1]):
            assert req['kind'] == 'fetch'
            retry = bool(decision['fallback'] and j == len(arm_reqs) - 2)
            augment = i and decision['event'] != 'reset' and not retry
            startup = not i and not retry
            add = (0 if mode == 'legacy' else 96 if mode == 'preinfer' else
                   64 if mode in ('startup', 'hybrid') and startup else
                   160 if mode in ('augment', 'hybrid') and augment else None)
            if add is None:
                snapshot.append((req, tuple(metadata)))
                count += 1
            elif add:
                metadata.append(add)
        extra.append(count)
        snapshot.append((arm_reqs[-1], tuple(metadata)))
    snapshot.append((historical['requests'][-1], tuple(metadata)))
    return snapshot, extra


rows = {m: fix1.run(m) for m in fix1.MODES}
summary = {m: fix1.aggregate(group) for m, group in rows.items()}
assert len(base) == len(inline) == 95
assert sum(r['tx'] for r in source if r['arm'] == 'A') == 1074700
assert {a: s['tx'] for a, s in summary['legacy'].items()} == fix1.CONFIG['legacy_inline_chars']
for mode, group in rows.items():
    assert {(r['task'], r['arm']) for r in group} == set(base) and len(group) == len(base)
    for r in group:
        key = r['task'], r['arm']
        orig = base[key]
        expected, extra = expected_requests(orig, mode)
        assert len(expected) == len(r['requests'])
        assert [d['induced'] for d in r['decisions']] == extra
        for (historical, metadata), observed in zip(expected, r['requests'], strict=True):
            clean = [item for item in observed['rows'] if item[1] != 'delivery_metadata']
            assert clean == historical['rows']
            assert tuple(item[2] for item in observed['rows'] if item[1] == 'delivery_metadata') == metadata
            for i, dim in ((2, 'chars'), (3, 'bytes')):
                assert observed[dim] == sum(item[i] for item in observed['rows']) == historical[dim] + sum(metadata)
        for d, prior in zip(r['decisions'], orig['decisions'], strict=True):
            for field in ('required', 'available', 'prior', 'delegated', 'missing', 'disposition', 'revision', 'fallback'):
                assert d[field] == prior[field]
            req = r['requests'][d['deadline_request']]
            allowed = set(req['source']) - set(d['unavailable']) | set(d['delegated'])
            assert set(d['missing']) == set(d['required']) - allowed
            assert d['total'] == d['induced'] + 1 and not d['direct']
        assert r['outcome'] == orig['outcomes'][0]
        assert r['additional'] == r['induced'] == sum(extra) and not r['direct']
        assert r['lookups'] == orig['fetches'] == r['tool_requests'] + r['inline_lookups']
        assert r['fallback'] == orig['fallback']
        assert r['generations'] == len(r['requests']) == r['planning'] + r['execution'] + sum(extra)
        assert r['zero'] == (r['outcome'] == 'completed' and not sum(extra))
        for field in ('tx', 'tx_bytes', 'peak'):
            expected_value = (max(req['chars'] for req in r['requests']) if field == 'peak' else
                              sum(req['bytes' if field == 'tx_bytes' else 'chars'] for req in r['requests']))
            assert r[field] == expected_value
            if mode in ('base', 'legacy'):
                assert r[field] == (orig if mode == 'base' else inline[key])[field]
        assert r['tx'] == sum(r.get(k + '_chars', 0) for k in
                              ('fixed', 'conversation', 'retrieval', 'enforcement', 'unique', 'repeat'))
    for values in summary[mode].values():
        assert (values['all_n'], values['normal_n'], values['skill_n'], values['complete']) == (19, 10, 9, 17)
        assert (values['planning'], values['execution']) == (28, 38)

# Same average probability, different unit of selection. Derive decision-mix
# expectation directly from each row's survival and independent earlier support,
# not from the generator's mask enumeration or its produced aggregate rows.
coeff = fix1.decision_coefficients(rows['base'])
for pc in fix1.CONFIG['grid_percent']:
    p = Fraction(pc, 100)
    for a in account.ARMS:
        expected_chars = expected_bytes = expected_zero = expected_normal = expected_skill = expected_rounds = 0
        for r in (x for x in source if x['arm'] == a):
            n = 0
            prev_batches = 0
            last_epoch = -1
            for d in r['decisions']:
                rs = r['requests'][slice(*d['requests'])]
                if rs[0]['epoch'] != last_epoch:
                    prev_batches = 0
                    last_epoch = rs[0]['epoch']
                k = len(rs) - 1
                n += bool(k)
                expected_rounds += r['weight'] * k * (1-p)
                for name in ('chars', 'bytes'):
                    expected = sum((req[name] + prev_batches * 96 * p) * (1-p) for req in rs[:-1])
                    expected += rs[-1][name] + (prev_batches + k) * 96 * p
                    if name == 'chars':
                        expected_chars += r['weight'] * expected
                    else:
                        expected_bytes += r['weight'] * expected
                prev_batches += k
            expected_chars += r['weight'] * (r['requests'][-1]['chars'] + prev_batches * 96 * p)
            expected_bytes += r['weight'] * (r['requests'][-1]['bytes'] + prev_batches * 96 * p)
            z = r['weight'] * p**n if r['completed'] else 0
            expected_zero += z
            if r['task'] not in fix1.CONFIG['exception']:
                expected_normal += z
                if r['task'] != 'X1':
                    expected_skill += z
        got = fix1.expectation(coeff, a, float(p))
        for field, expected in zip(fix1.MIX_FIELDS, (expected_chars, expected_bytes, expected_rounds,
                                                    expected_zero, expected_normal, expected_skill), strict=True):
            assert abs(got[field] - float(expected)) < 1e-7, (a, pc, field, got[field], expected)
assert fix1.expectation(coeff, 'D', .5)['zero'] < fix1.mixture('preinfer', summary, coeff, 'D', .5)['zero']

# Fail closed for absent, wrong revision, or first delivered after the deadline.
control = next(r for r in rows['preinfer'] if r['task'] == 'O1' and r['arm'] == 'C')
assert fix1.qualifies('completed', control['decisions'], control['requests'])
for defect in ('missing', 'stale', 'late'):
    damaged = deepcopy(control)
    decision = damaged['decisions'][0]
    witness = decision['deadline_request']
    required = next(x for x in decision['required'] if '.R' in x)
    damaged['requests'][witness]['source'].remove(required)
    if defect == 'stale':
        damaged['requests'][witness]['source'].append(required.replace('r1:', 'r0:'))
    elif defect == 'late':
        assert any(required in req['source'] for req in damaged['requests'][witness + 1:])
    assert not fix1.qualifies('completed', damaged['decisions'], damaged['requests']), defect

print('PASS: additive freeze, 570 paired arm/task ledgers, independent request arithmetic, 35 decision-mix cells and missing/stale/late deadline controls')
