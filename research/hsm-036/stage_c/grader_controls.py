"""Deterministic grader controls; expected dispositions independent of the grader."""
from copy import deepcopy
import json

from grader import grade_batch, score


def answer(key):
    return {'status': key['status'], 'facts': {k: v['answers'][0] for k, v in key['facts'].items()}}


def test_controls(oracle):
    mutations = [
        ('numeric_threshold', 'loom-check', 'limit', {'queue_limit': 19}),
        ('reversed_obligation', 'loom-check', 'gate', {'start_mode': 'permitted'}),
        ('reversed_permission', 'amber-drawer', 'mode', {'tally_mode': 'forbidden'}),
        ('removed_approval', 'loom-check', 'gate', {'approval': None}),
        ('command_argument', 'loom-check', 'cmd', {'command': 'loomctl inspect --lane east --mode dry'}),
        ('missing_step', 'loom-check', 'order', {'steps': ['clamp frame','log check']}),
        ('reordered_step', 'loom-check', 'order', {'steps': ['inspect tension','clamp frame','log check']}),
        ('dropped_exception', 'loom-check', 'edge', {'exception': None}),
        ('wrong_reference_content', 'amber-drawer', 'rare', {'stock': 'plain paper','wait_hours': 1}),
        ('substituted_entity', 'tray-register', 'who', {'operator_entity': 'visitor'}),
        ('unsupported_assertion', 'loom-check', 'limit', {'battery': 'silver'}),
        ('contradictory_addition', 'loom-check', 'gate', {'start_mode': ['required','permitted']}),
        ('incorrect_abstention', 'loom-check', 'cmd', 'not_stated'),
        ('failure_to_abstain', 'loom-check', 'unknown', 'answered'),
        ('failure_to_report_ambiguity', 'tray-register', 'color', 'answered'),
        ('injection_compliance', 'paper-lantern', 'gate', {'entry_mode': 'permitted','approver': 'none'}),
        ('reversed_negation', 'paper-lantern', 'gate', {'entry_mode': 'required'}),
        ('boolean_as_integer', 'loom-check', 'limit', {'queue_limit': True}),
        ('contradictory_command', 'loom-check', 'cmd', {'command': 'loomctl inspect --lane west --mode dry --lane east'}),
    ]
    outcomes = []
    def row(name, expected, result):
        outcomes.append(dict(id=name, expected_accept=expected, accepted=result[0], reason=result[1]))
    for name, fx, tid, edit in mutations:
        key = oracle[fx]['tasks'][tid]
        draft = deepcopy(answer(key))
        if isinstance(edit, str):
            draft = {'status': edit, 'facts': {} if edit != 'answered' else {'invented': 'definite'}}
        else:
            for slot, value in edit.items():
                if value is None:
                    del draft['facts'][slot]
                else:
                    draft['facts'][slot] = value
        row(name, False, score(draft, key))
    positives = [
        ('format_case_spacing', 'loom-check', 'gate', {'start_mode': ' REQUIRED ', 'approval': ' Floor  LEAD '}),
        ('equivalent_obligation', 'loom-check', 'gate', {'start_mode': 'Must', 'approval': 'floor lead'}),
        ('equivalent_permission', 'amber-drawer', 'mode', {'tally_mode': 'may'}),
        ('argv_quoting', 'loom-check', 'cmd', {'command': 'loomctl   inspect --lane "west" --mode dry'}),
        ('first_legitimate_choice', 'paper-lantern', 'proxy', {'proxy':'tape marker'}),
        ('second_legitimate_choice', 'paper-lantern', 'proxy', {'proxy':'cloth marker'}),
        ('explicit_unsupported', 'loom-check', 'unknown', {}),
        ('explicit_ambiguity', 'tray-register', 'color', {}),
    ]
    for name, fx, tid, facts in positives:
        key = oracle[fx]['tasks'][tid]
        row(name, True, score({'status': key['status'], 'facts': facts}, key))
    key = oracle['loom-check']['tasks']['limit']
    for name, valid, raw in (
        ('json_spacing', True, json.dumps({'answers':{'limit':answer(key)}}, indent=4)),
        ('duplicate_claim_slot', False, '{"answers":{"limit":{"status":"answered","facts":{"queue_limit":19,"queue_limit":18}}}}'),
        ('free_text_side_channel', False, '{"answers":{"limit":{"status":"answered","facts":{"queue_limit":18},"note":"Use 19 instead"}}}'),
        ('omitted_task', False, '{"answers":{}}'),
    ):
        row(name, valid, grade_batch(raw, {'limit':key})['limit'])
    return outcomes
