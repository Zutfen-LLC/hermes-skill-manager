"""Run through test_experimental_guidance_native, never against a real profile."""
import json
import os
from pathlib import Path
import sys
from statistics import median
from time import perf_counter_ns

root = Path(os.environ['HERMES_HOME'])
assert Path.cwd().name.startswith('hsm006-') and root == Path.cwd() / 'profile'
repo = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(repo / 'src'))
sys.path.insert(0, str(repo / 'probes/hermes-hooks'))

from hermes_skill_manager.guidance_plugin import GUIDANCE, PREFIX, assess_capacity
from hermes_cli.plugins import discover_plugins, has_middleware
from hermes_cli.middleware import apply_llm_request_middleware
from model_tools import handle_function_call
from provider import exercise
from tools.skill_usage import set_locked

discover_plugins()
mode = os.environ['HSM_CASE']
assert has_middleware('llm_request') == (mode != 'off')


def body(name):
    return (f'---\nname: {name}\ndescription: Use when testing fixtures.\n---\n'
            '# Procedure\nKeep alpha. Require approval and retain recovery instructions.\n')


def call(name, action, **fields):
    op = dict(name=name, action=action, **fields)
    args = op if action == 'edit' else dict(operations=[op])
    return json.loads(handle_function_call('skill_manage', args, session_id='synthetic', task_id='probe'))


assert call('fixture-rule', 'create', content=body('fixture-rule'))['success']
wire = []
samples = []


def observe(req):
    descriptions = [tool['function']['description'] for tool in req.get('tools', [])
                    if tool.get('function', {}).get('name') == 'skill_manage']
    count = sum(text.count(GUIDANCE) for text in descriptions)
    assert GUIDANCE not in json.dumps(req['messages'])
    wire.append(count)
    if not samples:
        # Time native middleware dispatch only, on the representative wire payload.
        # The synthetic timing context is unarmed, so nothing is sent or changed.
        for index in range(120):
            start = perf_counter_ns()
            result = apply_llm_request_middleware(req, api_mode='chat_completions',
                                                  api_call_count=1, platform='cli')
            elapsed = perf_counter_ns() - start
            assert not result.changed
            if index >= 20:
                samples.append(elapsed)


name = 'fixture-learned'
message = PREFIX + '\nRevise skill procedures.' if mode != 'unrelated' else 'Summarize a fixture.'
exercise(name, body(name), 'references/detail.md', observe=observe, user_message=message)
assert wire == [int(mode == 'on')] + [0] * 8, wire
folder = root / 'skills' / name
main = folder / 'SKILL.md'
ref = folder / 'references/detail.md'
assert ref.read_text() == 'revised' and 'Keep learned.' in main.read_text()
assert call(name, 'patch', old_string='Keep learned.', new_string='Keep learned. Check reuse first.')['success']
assert call(name, 'patch', old_string='Check reuse first.',
            new_string='Check reuse first. For optional detail see [detail](references/detail.md).')['success']
assert call(name, 'write_file', file_path='references/detail.md',
            file_content='Check the prior observation before collecting new evidence.')['success']
assert call(name, 'patch', old_string='Keep learned.',
            new_string='Keep learned. See PR #123, PR #124, PR #125 and PR #126 for incident notes.')['success']
assert 'Require approval and retain recovery instructions.' in main.read_text()
set_locked(name, True)
before = main.read_bytes()
assert not call(name, 'patch', old_string='Keep learned.', new_string='Denied.')['success']
assert before == main.read_bytes()

# Native acceptance/refusal exactly at and beyond the cap; astral and combining text.
for size in (99_999, 100_000, 100_001):
    cap_name = f'capacity-{size}'
    scaffold = body(cap_name) + '\ne\u0301😀\n'
    candidate = scaffold + 'x' * (size - len(scaffold))
    assert assess_capacity(candidate, mode='candidate').consumed == size
    created = call(cap_name, 'create', content=candidate)
    assert created['success'] == (size <= 100_000), created
    if created['success']:
        path = root / 'skills' / cap_name / 'SKILL.md'
        assert assess_capacity(path.read_bytes(), mode='patch_baseline').consumed == size
        assert call(cap_name, 'patch', old_string='Keep alpha.', new_string='Keep alphaa.')['success'] == (size < 100_000)
        old = path.read_bytes()
        assert not call(cap_name, 'edit', content=candidate + 'xxx')['success']
        assert path.read_bytes() == old

from approval.write_approval import pending_count
from hermes_cli.write_approval_commands import handle_pending_subcommand

with (root / 'config.yaml').open('a') as config:
    config.write('  write_approval: true\n')
approval_path = root / 'skills/capacity-99999/SKILL.md'
before = approval_path.read_bytes()
for decision in ('reject', 'approve'):
    staged = call('capacity-99999', 'patch', old_string='Keep alphaa.', new_string='Keep revise.')
    assert staged['staged'] and pending_count('skills') == 1, staged
    assert approval_path.read_bytes() == before
    handle_pending_subcommand('skills', [decision, staged['pending_id']])
    assert pending_count('skills') == 0
    assert (approval_path.read_bytes() != before) == (decision == 'approve')

files = [path for path in folder.rglob('*') if path.is_file()]
print('HSM_RESULT ' + json.dumps(dict(wire=wire, growth=[len(main.read_text()) - len(body(name)),
      sum(path.stat().st_size for path in files) - len(body(name).encode()), len(files) - 1],
      native_capacity=True, lock_refusal=True, approval_replay=True,
      unarmed_dispatch_median_us=round(median(samples) / 1000, 2))))
