"""Reconstruct REC01 in scratch storage from retained replies only.

verify.py checks the archive seal first. This independent consistency check
uses the original payload builder and driver, not a new scoring method.
"""
import json
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE / 'experiment'
RAW = EXP / 'raw_rec01'
OUT = EXP / 'results_rec01'
sys.path[:0] = [str(EXP), str(HERE / 'isolation')]

import admission
import broker
import execute
import harness
import offline_guard


def require(condition, label):
    if not condition:
        raise ValueError(f'REC01 mismatch: {label}')


def inventory(directory):
    result = {}
    for p in directory.iterdir():
        require(not p.is_symlink() and (p.is_dir() or p.is_file()), 'unexpected entry')
        result[p.name] = inventory(p) if p.is_dir() else p.read_bytes()
    return result


def check_admission():
    path = OUT / 'DISPATCH_ADMISSION.json'
    record = json.loads(path.read_bytes())
    host = json.loads((OUT / 'host-status.json').read_bytes())
    campaign = admission.load_recovery_campaign()
    require(not admission.validate_admission(
        record, expected_head='7d96a4809477badef39fdcaeefd827ad0542b6f5'), 'dispatch admission')
    require(host['admission_sha256'] == harness.sha(path.read_bytes()), 'admission digest')
    require(host['campaign'] == record['campaign_id'] == 'hsm-034-e0-rec01', 'campaign')
    require(campaign['request_namespace']['prefix'] == record['request_namespace'] == 'REC01.',
            'namespace')
    require(campaign['frozen_experiment_sha256'] == admission.frozen_sha256(), 'frozen manifest')
    require(campaign['accounting'] == record['cumulative_accounting'], 'opening balance')
    require(admission.D1_INCIDENT.items() <= campaign['incident'].items(), 'D1 incident')
    return host['status_after']


def reconcile(requests, status, scratch):
    rows = (OUT / 'broker-ledger.jsonl').read_text().splitlines()
    require(len(rows) == 32 and len(requests) == 16, 'pair count')
    ledger = broker.Ledger(scratch / 'empty-ledger')
    generations = {admission.D1_INCIDENT['generation_id']}
    costs = {'H': Decimal(0), 'eval': Decimal(0)}
    for i, request in enumerate(requests):
        reserve, settle = map(json.loads, rows[2 * i:2 * i + 2])
        rid, arm = request['request_id'], request['arm']
        # validate() is the pure, no-network half of the frozen broker.
        payload, bound, limit = broker.validate(ledger, request)
        require(reserve['type'] == 'reserve' and settle['type'] == 'settle' and
                reserve['request_id'] == settle['request_id'] == rid and reserve['arm'] == arm,
                f'pair {i}')
        require(reserve['payload_sha256'] == harness.sha(json.dumps(payload, sort_keys=True)) and
                reserve['input_tokens'] == bound and reserve['output_tokens'] == limit and
                reserve['cost_usd'] == broker.worst_cost(bound, limit), f'reservation {i}')
        reply = json.loads((RAW / f'{rid}.json').read_bytes(), parse_float=Decimal)['reply']
        response = reply['response']
        usage = response['usage']
        require(response['id'] == settle['generation_id'] and response['id'] not in generations,
                f'generation {i}')
        generations.add(response['id'])
        require(response['model'] == settle['model'] == admission.MODEL and
                response['provider'] == settle['provider'] == 'DeepInfra', f'route {i}')
        charge = {'input_tokens': usage['prompt_tokens'], 'output_tokens': usage['completion_tokens'],
                  'cost_usd': usage['cost']}
        # Keep the frozen broker's float arithmetic for reservation checks,
        # but sum settled costs directly from the original decimal literals.
        exact = json.loads(rows[2 * i + 1], parse_float=Decimal)
        require(reply['charged'] == charge and charge.items() <= exact.items() and
                settle['usage_reported'] is True and settle['http_status'] == reply['http_status'] == 200 and
                settle['finish_reason'] == response['choices'][0]['finish_reason'] and
                settle['reasoning_tokens'] == usage['completion_tokens_details']['reasoning_tokens'] and
                usage['total_tokens'] == usage['prompt_tokens'] + usage['completion_tokens'],
                f'settlement {i}')
        costs[arm] += usage['cost']
        ledger._apply(reserve)
        ledger._apply(settle)

    used, _ = ledger.totals()
    require(used == status['used'] == {
        'H': {'calls': 6, 'input_tokens': 4115, 'output_tokens': 10136},
        'eval': {'calls': 10, 'input_tokens': 7636, 'output_tokens': 3188}}, 'arm totals')
    require(costs == {'H': Decimal('0.003261526'), 'eval': Decimal('0.0015273536')}, 'arm costs')
    spent = sum(costs.values())
    opening = Decimal(str(status['opening_balance_usd']))
    require(opening == Decimal(str(admission.D1_INCIDENT['spend_usd'])) == Decimal('0.000007448') and
            spent == Decimal('0.0047888796') and
            spent + opening == Decimal(str(status['cumulative_spend_usd'])) == Decimal('0.0047963276'),
            'cumulative accounting')


def audit():
    status = check_admission()
    requests = []

    def retained(request):
        requests.append(request)
        return json.loads((RAW / (request['request_id'] + '.json')).read_bytes())['reply']

    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        raw, out = scratch / 'raw', scratch / 'out'
        client = harness.Broker(raw, transport=retained)
        doc = execute.run(raw, out, broker=client, request_prefix='REC01.')
        reconcile(requests, status, scratch)
        require(inventory(raw) == inventory(RAW), 'responses and dispatch markers')
        require(inventory(out / 'candidates') == inventory(OUT / 'candidates'), 'candidate packages')
        for name in ('results_e_f.json', 'tables_e_f.txt'):
            require((out / name).read_bytes() == (OUT / name).read_bytes(), name)
        require(doc['unresolved_opportunities_sha256'] ==
                '849dc4cda5998d4d46eb6c88c1f7674b4419aa1a4952a493567fe6371b7d4fb9', 'workload')
        require(set(p.name for p in OUT.iterdir()) == {
            'candidates', 'results_e_f.json', 'tables_e_f.txt', 'broker-ledger.jsonl',
            'DISPATCH_ADMISSION.json', 'host-status.json'}, 'result inventory')


if __name__ == '__main__':
    with offline_guard.OfflineGuard():
        audit()
    print('REC01: all 16 retained exchanges, candidates and accounting verified')
