"""Read-only registered probe. Record metadata shape, never request contents."""
import json
from pathlib import Path
import os


def register(ctx):
    path = Path(os.environ['HERMES_HOME']) / 'scope.jsonl'
    fields = ('session_id', 'task_id', 'turn_id', 'api_request_id', 'platform',
              'api_call_count', 'retry_count', 'parent_session_id', 'child_session_id',
              'child_subagent_id', 'parent_turn_id')

    def observe(kind):
        def record(**kw):
            with path.open('a') as out:
                print(json.dumps([kind, sorted(kw), {k: kw[k] for k in fields if k in kw}]), file=out)
            if kind == 'llm_request' and os.environ.get('HSM017_MODE') == 'fault':
                raise RuntimeError('synthetic read-only probe fault')
        return record

    for hook in ('pre_llm_call', 'pre_api_request', 'post_curator_run', 'subagent_start'):
        ctx.register_hook(hook, observe(hook))
    ctx.register_middleware('llm_request', observe('llm_request'))
