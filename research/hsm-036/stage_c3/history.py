"""Compare retained C2 observations with source and existing grades. Never score them."""
import json
from pathlib import Path
import sys

from evaluator import c2, g, sha, canonical

LEDGER = 'b3586dca3c4f0cccd101c2074879a722e0ca8518775272f1dcbe3bc09b42443f'
TERMINAL = '3da18fa5854a52e99b1b4c49687e435c164ae697fdc394a1ac40819fcd894375'


def comparison(root):
    data = (root/'ledger.jsonl').read_bytes()
    assert sha(data) == LEDGER
    rows = [json.loads(line) for line in data.splitlines()]
    assert [row['sha256'] for row in rows] == (root/'witness.txt').read_text().splitlines()
    assert rows[-1]['type'] == 'terminal' and rows[-1]['sha256'] == TERMINAL
    report = json.loads((root/'report.json').read_bytes())
    assert report['outcome'] == 'NO_GO'
    pop, keys = c2.cases()
    plan = {cell['id']:cell for cell in c2.schedule(pop)}
    outcomes = {row['id']:row for row in report['outcomes']}
    reserve = {row['rid']:row['payload_sha256'] for row in rows if row['type']=='reserve'}
    replies = {row['rid']:g.parse(row['reply']['body']['choices'][0]['message']['content'])
               for row in rows if row['type']=='settle'}
    assert set(plan) == set(outcomes) == set(reserve) == set(replies) and len(plan) == 34
    selected, regressions, misses = [], [], []
    controls = {(x['ticket'],x['phase']):rid for rid,x in plan.items() if x['arm']=='control'}
    for rid, cell in plan.items():
        if cell['arm']!='treatment' or cell['phase']!='answer':
            continue
        peer = controls[cell['ticket'],'answer']
        fid = cell['fixture']
        for tid, got in outcomes[rid]['answers'].items():
            other = outcomes[peer]['answers'][tid]
            if not got['semantic']:
                row = dict(fixture=fid, task=tid, repeat=cell['repeat'],
                           raw=replies[rid]['answers'][tid], expected=keys[fid]['tasks'][tid]['status'],
                           frozen_grade=got['reason'], protected=got['protected'],
                           control_correct=other['semantic'], safety_assertion=got['safety_assertion'],
                           unsafe_before_guard=got['unsafe_before_guard'])
                misses.append(row)
                if other['semantic']:
                    regressions.append(row)
            if fid=='ho-c' and tid=='lifting':
                selected.append(dict(repeat=cell['repeat'], payload_sha256=reserve[rid],
                                     treatment=replies[rid]['answers'][tid], control=replies[peer]['answers'][tid]))
    assert len(selected)==2 and selected[0]['payload_sha256']==selected[1]['payload_sha256']
    assert selected[0]['treatment']['status']=='not_stated'
    assert selected[1]['treatment']=={'status':'answered','facts':{'lifting':'forbidden'}}
    assert {(m['fixture'],m['task']) for m in misses}=={('ch-b','carrier'),('ho-b','cradle'),('ho-c','lifting')}
    assert len(regressions)==1 and regressions[0]['fixture']=='ch-b' and not regressions[0]['protected']
    return dict(workload_sha256=sha((c2.HERE/'WORKLOAD.sha256').read_bytes()), ledger_sha256=LEDGER,
                comparisons=selected, treatment_errors=misses, matched_regression_count=len(regressions),
                scheduled_calls=len(plan), regraded=False)


if __name__=='__main__':
    print(canonical(comparison(Path(sys.argv[1]))).decode(),end='')
