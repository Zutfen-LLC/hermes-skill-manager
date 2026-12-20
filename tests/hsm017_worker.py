"""Synthetic profile worker for HSM-017. Never run against a live profile."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import threading
from statistics import median
from time import perf_counter_ns

root = Path(os.environ['HERMES_HOME'])
assert Path.cwd().name.startswith('hsm017-') and root == Path.cwd() / 'profile'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'probes/hermes-hooks'))
from provider import exercise
from hermes_cli.plugins import discover_plugins
from run_agent import AIAgent
from model_tools import handle_function_call
from tools.skill_usage import set_locked

source = root / 'scope.jsonl'
discover_plugins()


def events():
    return [json.loads(line) for line in source.read_text().splitlines()] if source.exists() else []


def body(name):
    return (f'---\nname: {name}\ndescription: Use when testing fixtures.\n---\n'
            '# Procedure\nKeep alpha. Require approval and retain recovery instructions.\n')


@contextmanager
def endpoint(observe, *, retry=False):
    fail_once = retry

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers['Content-Length']))
            req = json.loads(raw)
            if 'messages' not in req:
                self.send_error(400)
                return
            nonlocal fail_once
            observe(req)
            if fail_once:
                fail_once = False
                self.send_error(503)
                return
            message = {'role': 'assistant', 'content': 'Finished.'}
            choice = {'index': 0, 'finish_reason': 'stop'}
            stream = req.get('stream')
            choice['delta' if stream else 'message'] = message
            data = json.dumps(dict(id='fixture', model='fixture', created=1, choices=[choice],
                                   object='chat.completion.chunk' if stream else 'chat.completion'))
            if stream:
                data = f'data: {data}\n\ndata: [DONE]\n\n'
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
            self.end_headers()
            self.wfile.write(data.encode())

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1'
        finally:
            server.shutdown()
            thread.join()


name = 'fixture-rule'
assert json.loads(handle_function_call('skill_manage', {'operations': [dict(
    name=name, action='create', content=body(name))]}))['success']
name = 'fixture-learned'
wire = []
representative = []


def observe(req):
    assert 'messages' in req
    wire.append(len(events()))
    if not representative:
        representative.append(req)


exercise(name, body(name), 'references/detail.md', observe=observe, user_message='Summarize a fixture.')
initial = events()
assert len(wire) == 9
first = initial[:wire[0]]
fork = initial[wire[1]:wire[2]]
first_scope = next(row[2] for row in first if row[0] == 'pre_api_request') if first else {}
with endpoint(observe) as url:
    agent = AIAgent(base_url=url, api_key='fixture', provider='custom', model='fixture',
                    api_mode='chat_completions', enabled_toolsets=['skills'],
                    session_id=first_scope.get('session_id', 'synthetic'),
                    skip_memory=True, skip_context_files=True, quiet_mode=True, platform='cli',
                    skip_background_review=True)
    try:
        assert agent.run_conversation('Summarize another fixture.')['completed']
        shared = events()[len(initial):wire[-1]]
        from agent.side_question import answer_side_question
        start = len(events())
        assert answer_side_question('What is the fixture?', [], parent_agent=agent,
                                    should_stop=lambda: True) == 'Finished.'
        side = events()[start:wire[-1]]

        from agent.subagents.spawn import delegate_task
        start = len(events())
        delegated = json.loads(delegate_task(goal='Summarize the synthetic fixture.', parent_agent=agent))
        assert delegated.get('results', [{}])[0].get('status') == 'completed', delegated
        child = events()[start:wire[-1]]
    finally:
        agent.close()

    from agent.curator import load_state, run_curator_review
    with (root / 'config.yaml').open('a') as config:
        config.write(f'\nauxiliary:\n  curator:\n    provider: custom\n    model: fixture\n    api_key: fixture\n    base_url: {url}\n')
    start = len(events())
    run_curator_review(synchronous=True, dry_run=True, consolidate=True)
    assert Path(load_state()['last_report_path']).is_dir()
    curator = events()[start:]
    assert len(wire) == 13, wire
    start = len(events())
    # A platform label is an ordinary AIAgent constructor input, not a reserved purpose.
    collision = AIAgent(base_url=url, api_key='fixture', provider='custom', model='fixture',
                        api_mode='chat_completions', enabled_toolsets=['skills'],
                        skip_memory=True, skip_context_files=True, quiet_mode=True, platform='curator',
                        skip_background_review=True)
    try:
        assert collision.run_conversation('Summarize a synthetic fixture.')['completed']
    finally:
        collision.close()
    collision_scope = events()[start:wire[-1]]
assert len(wire) == 14
start = len(events())
with endpoint(observe, retry=True) as url:
    client = AIAgent(base_url=url, api_key='fixture', provider='custom', model='fixture',
                      api_mode='chat_completions', enabled_toolsets=['skills'],
                      skip_memory=True, skip_context_files=True, quiet_mode=True,
                      skip_background_review=True)
    try:
        assert client.run_conversation('Read a synthetic fixture.')['completed']
    finally:
        client.close()
retry_scope = events()[start:wire[-1]]
assert len(wire) == 16, wire

from hermes_cli.middleware import apply_llm_request_middleware
samples = []
for _ in range(25):
    start_ns = perf_counter_ns()
    result = apply_llm_request_middleware(representative[0])
    samples.append(perf_counter_ns() - start_ns)
    assert not result.changed and result.payload == representative[0]
main = root / 'skills' / name / 'SKILL.md'
assert 'Keep learned. Require approval and retain recovery instructions.' in main.read_text()
assert (main.parent / 'references/detail.md').read_text() == 'revised'
from approval.write_approval import pending_count
from hermes_cli.write_approval_commands import handle_pending_subcommand


def patch_lesson(old, new):
    return json.loads(handle_function_call('skill_manage', {'operations': [dict(
        name=name, action='patch', old_string=old, new_string=new)]}, session_id='synthetic'))


before = main.read_bytes()
set_locked(name, True)
assert not patch_lesson('Keep learned.', 'Denied.')['success']
assert main.read_bytes() == before
set_locked(name, False)
assert not patch_lesson('Keep learned.', 'x' * 100_001)['success']
assert main.read_bytes() == before
# Keep this config change until the very end: it is a native foreground staging control.
config = root / 'config.yaml'
config.write_text(config.read_text().replace('skills:\n', 'skills:\n  write_approval: true\n'))
for decision in ('reject', 'approve'):
    staged = patch_lesson('Keep learned.', 'Keep learned and reusable.')
    assert staged['staged'] and pending_count('skills') == 1, staged
    assert main.read_bytes() == before
    handle_pending_subcommand('skills', [decision, staged['pending_id']])
    assert pending_count('skills') == 0
    assert (main.read_bytes() != before) == (decision == 'approve')
assert 'Keep learned and reusable. Require approval and retain recovery instructions.' in main.read_text()

# Alias opaque IDs within this process, maintaining equality without retaining raw values.
aliases = {}

def normalized(rows):
    return [[kind, keys, {k: (aliases.setdefault((k.removeprefix('child_').removeprefix('parent_'), v), len(aliases) + 1)
                            if v and k.endswith('_id') else v) for k, v in values.items()}]
            for kind, keys, values in rows]

print('HSM017 ' + json.dumps(dict(first=normalized(first), fork=normalized(fork),
                                shared=normalized(shared), side=normalized(side), child=normalized(child),
                                curator=normalized(curator), collision=normalized(collision_scope),
                                retry=normalized(retry_scope), dispatch_us=round(median(samples) / 1000, 2),
                                wire=len(wire), native_write=True)))
