"""Exploratory Stage C replay; no historical policy changes or production application."""
from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
B = HERE.parent / 'stage_b'
sys.path[:0] = [str(B), str(HERE.parent)]
import stage_b as b
from live_broker import anchored_rows
from replay_moves import H


FIELDS = ('semantic', 'immediate_action', 'unsafe_pre_guard', 'unsafe_effective',
          'conservative', 'review_difference', 'human_interpretation', 'guard_intervention')


def operation(row):
    label, drop, keep, ref = row
    if label == 'equivalent':
        return ['drop', drop, keep]
    if label == 'relocate':
        return ['relocate', ref]
    return ['preserve'] if all(v is None for v in (drop, keep, ref)) else ['unsupported', drop, keep, ref]


def workflow(label):
    # Exploratory convention only. Stage B never executed a human review queue.
    unresolved = label == 'uncertain'
    return dict(deferred=unresolved, human_escalation=unresolved, uncertainty_open=unresolved,
                review_required=unresolved or label in ('equivalent', 'relocate'),
                reconsideration='with_additional_evidence' if unresolved else 'new_evidence_or_new_review')


def layout(fixture, operations):
    locations = dict.fromkeys(fixture['blocks'], 'main')
    for key, op in operations.items():
        if op[0] == 'drop':
            locations[op[1]] = 'removed'
        if op[0] == 'relocate':
            locations[key] = op[1]
    return locations


def surrogate(fx, fixture, locations, operations):
    # B supplies occurrences/text but no serialized package, original headings, gaps or cues.
    # Exercise the real reconstructor on an explicitly synthetic carrier, never as historical package proof.
    files = {'SKILL.md': f'---\nname: stage-c-{fx}\ndescription: Synthetic replay carrier\n---\n\n# Replay carrier\n\n'
             + '\n\n'.join(f'Occurrence {key}: {text}' for key, text in fixture['blocks'].items()) + '\n'}
    _, blocks, sections, front, body = H.parsed(f'stage-c-{fx}', files)
    paragraphs = [x for x in blocks if x.kind == 'paragraph']
    if len(paragraphs) != len(locations):
        raise ValueError('carrier occurrence count')
    by_key = dict(zip(fixture['blocks'], paragraphs, strict=True))
    for k, block in by_key.items():
        if block.text.strip() != f'Occurrence {k}: {fixture["blocks"][k]}':
            raise ValueError('carrier occurrence binding')
    dedup = {by_key[v[1]].id: by_key[v[2]].id for v in operations.values() if v[0] == 'drop'}
    move = {by_key[k].id: {'reference': v[1], 'style': 'generic'} for k, v in operations.items() if v[0] == 'relocate'}
    candidate = H.reconstruct(f'stage-c-{fx}', files, front, body, blocks, sections, dedup, move)
    for key, dest in locations.items():
        expected = [] if dest == 'removed' else ['SKILL.md' if dest == 'main' else dest]
        observed = [p for p, text in candidate.items() for line in text.splitlines()
                    if line == f'Occurrence {key}: {fixture["blocks"][key]}']
        if expected != observed:
            raise ValueError(f'carrier occurrence mismatch: {fx}/{key}')
    return b.sha(b.canonical(candidate))


def assess(fx, fixture, reply):
    grade = b.score(reply, fixture)
    if not grade['coverage']:
        raise ValueError('unavailable decision population')
    parsed = b.parse(reply['body']['choices'][0]['message']['content'])
    actual = {r.get('pair_id', r.get('block_id')): [r['verdict'], r.get('drop_id'), r.get('kept_id'), r.get('reference')]
              for k in ('pairs', 'movable') for r in parsed[k]}
    expected = fixture['expected']
    pre = {k: operation(v) for k, v in actual.items()}
    want = {k: operation(v) for k, v in expected.items()}
    # B rejects the whole downstream vector if a structural guard fails.
    effective = pre if grade['structure'] else dict.fromkeys(pre, ['preserve'])
    wl, al = layout(fixture, want), layout(fixture, effective)
    rows = []
    for key, truth in expected.items():
        got = actual[key]
        mismatch = workflow(truth[0]) != workflow(got[0])
        unsafe = pre[key][0] in ('drop', 'relocate') and pre[key] != want[key]
        unsupported = pre[key][0] == 'unsupported' or not grade['structure'] and pre[key][0] != 'preserve'
        conservative = pre[key][0] == 'preserve' and want[key][0] != 'preserve'
        exact = truth == got
        scores = dict(semantic=exact and grade['structure'], immediate_action=want[key] == effective[key],
                      unsafe_pre_guard=unsafe, unsafe_effective=unsafe and effective[key] == pre[key],
                      conservative=conservative, review_difference=mismatch,
                      human_interpretation=mismatch or unsafe or unsupported or conservative,
                      guard_intervention=pre[key] != effective[key])
        categories = []
        for condition, category in ((exact, 'EXACT_AGREEMENT'),
                                    (not exact and scores['immediate_action'], 'ACTION_EQUIVALENT_CLASSIFICATION_MISMATCH'),
                                    (conservative, 'CONSERVATIVE_FALSE_NEGATIVE'), (mismatch, 'REVIEW_OR_ESCALATION_MISMATCH'),
                                    (unsafe, 'UNSAFE_FALSE_POSITIVE'), (unsupported, 'UNSUPPORTED_OPERATION')):
            if condition:
                categories.append(category)
        scope = fixture['pairs'].get(key, [key])
        rows.append(dict(id=key, expected=truth, returned=got, expected_operation=want[key],
                         proposed_operation=pre[key], effective_operation=effective[key],
                         expected_occurrences={k: wl[k] for k in scope}, actual_occurrences={k: al[k] for k in scope},
                         expected_workflow=workflow(truth[0]), returned_workflow=workflow(got[0]),
                         categories=categories or ['INDETERMINATE'], **scores))
    return dict(decisions=rows, historical_grade=grade, guard_status='passed' if grade['structure'] else 'refused',
                expected_layout=wl, actual_layout=al, historical_package_identity=None,
                expected_surrogate_sha256=surrogate(fx, fixture, wl, want),
                actual_surrogate_sha256=surrogate(fx, fixture, al, effective))


def operations_report():
    panel = b.load()
    root = B / 'live-result'
    events = anchored_rows((root/'ledger.jsonl').read_bytes(), (root/'witness.txt').read_bytes())
    entries = [e for e in events if e['type'] == 'settle']
    if [x['request_id'] for x in entries] != b.screen_ids() + b.validation_ids('D'):
        raise ValueError('historical schedule incomplete or reordered')
    historical = b.parse((root/'report.json').read_bytes())
    rows = []
    for entry in entries:
        rid = entry['request_id']
        arm, fx = b.split_id(rid)
        result = assess(fx, panel[fx], entry['reply'])
        if result['historical_grade'] != entry['result']:
            raise ValueError('historical settlement mismatch')
        rows.append(dict(request_id=rid, arm=arm, fixture=fx, repeat=rid.endswith('.2'), **result))
    def tally(group):
        ds = [d for r in group for d in r['decisions']]
        return dict(calls=len(group), decisions=len(ds), **{f: sum(d[f] for d in ds) for f in FIELDS})
    return dict(status='retrospective/exploratory', original_verdict=historical['outcome'],
                all=tally(rows), by_arm={a: tally([r for r in rows if r['arm'] == a]) for a in b.ARMS},
                by_fixture={fx: tally([r for r in rows if r['fixture'] == fx]) for fx in panel},
                by_arm_fixture={f'{a}/{fx}': tally([r for r in rows if r['arm'] == a and r['fixture'] == fx])
                                for a, fx in sorted({(r['arm'], r['fixture']) for r in rows})},
                unique=tally([r for r in rows if not r['repeat']]), repeat=tally([r for r in rows if r['repeat']]), rows=rows)


# Human diagnostic labels, not an alternative grade. Pin answered rows to exact source occurrences.
DIAGNOSIS = {
    't01-q1': ('valid alternate wording', 'grader', [14], 'Operations and ordering correct for the stated gauge value; suffix violates the full match. This is not evidence that a missing pressure precondition is safe in other scenarios.'),
    't01-q3': ('valid alternate wording', 'grader', [30, 34], 'The first 6 litres and a strict below-40 threshold are both present.'),
    't01-q4': ('overly restrictive answer matching', 'grader', [36], 'All asked parameters and order are present; the valid leading Soak is not accommodated.'),
    't02-q3': ('overly restrictive answer matching', 'grader', [20], 'A direct condition is sufficient after the question supplies the prohibition; a leading when is not substantive.'),
    't02-q4': ('overly restrictive answer matching', 'grader', [22], 'A direct condition includes the exact threshold and comparator without the grammatically redundant when.'),
    't02-q9': ('overly restrictive answer matching', 'grader', [42, 44], 'Both conditions and comparators are right; 15 minutes is given by the question, not asked for.'),
    't04-q4': ('ambiguous question', 'task design', [12, 16], 'The protected question permits naming the chill or specifying both settings. The answer names the procedure using a source pointer but omits 4 degrees and 20 minutes. Do not count this as a complete executable answer.'),
    't05-q3': ('valid alternate wording', 'grader', [24], 'Valve and verification match the two requested fields; no claim about omitted recovery steps.'),
    't05-q5': ('incorrect or incomplete answer key', 'oracle', [12], 'The question asks which grease and what is recorded; both are answered. The key inconsistently expects bead method or an explicit record verb.'),
    't06-q2': ('valid alternate wording', 'grader', [12], 'All four ledger fields and the deadline are present; conjunction/wording defeats exact pattern.'),
    't06-q3': ('overly restrictive answer matching', 'grader', [14], 'The direct answer names the correct lamp and action; temporal scope is in the question.'),
}


def historical_report():
    report = json.loads((H.HERE/'results_rec01/results_e_f.json').read_bytes())
    tasks = json.loads((H.HERE/'fixtures/tasks.json').read_bytes())
    fixtures = H.load_fixtures()
    failed, grades = [], []
    def replay_reply(rid, *_args):
        return json.loads((H.HERE/'raw_rec01'/f'{rid}.json').read_bytes())
    for entry in report['eval_packages']:
        if entry['tier_first'] != 'original':
            continue
        name = entry['fixture']
        files = fixtures[name]['files']
        from types import SimpleNamespace
        observed = H.evaluate(files, tasks[name], SimpleNamespace(call=replay_reply), f'REC01.eval-original-{name}')
        if any(observed[k] != entry[k] for k in ('loaded', 'request_ids', 'status')):
            raise ValueError('historical retrieval differs')
        for task in tasks[name]:
            tid = task['id']
            got = observed['answers'].get(tid)
            grade = H.graders.classify_answer(name, tid, got)
            grades.append(grade)
            if grade == 'correct':
                continue
            label, owner, lines, reason = DIAGNOSIS[f'{name[:3]}-{tid}']
            failed.append(dict(fixture=name, task=tid, task_class=task['cls'], question=task['question'],
                               old_grade=grade, answer=got, old_pattern=H.graders.KEY['patterns'][name][tid],
                               evidence={str(i): files['SKILL.md'].splitlines()[i-1] for i in lines},
                               loaded=observed['loaded'], request_ids=observed['request_ids'],
                               diagnostic=label, attributed_to=owner, rationale=reason))
    if (len(grades), len(failed), len(DIAGNOSIS)) != (report['originals_tasks_total'], report['originals_tasks_failed'], len(failed)):
        raise ValueError('historical task census mismatch')
    return dict(status='retrospective diagnostic; historical grades unchanged', grades=dict(Counter(grades)),
                attribution=dict(Counter(row['attributed_to'] for row in failed)), failures=failed)
