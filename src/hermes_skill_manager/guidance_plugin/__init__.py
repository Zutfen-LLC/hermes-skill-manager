"""Opt-in, one-request Hermes v1.0.2 editorial experiment; no write authority."""
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from time import monotonic

PREFIX = 'HSM: guide this skill update'
GUIDANCE = (
    'For this skill update, revise existing procedures first and consolidate overlap. '
    'Keep substantive lessons and why they matter, including genuinely new operational knowledge. '
    'Reuse topic references for conditional detail; keep mandatory safeguards, approvals and '
    'recovery in SKILL.md. Omit session narratives, transient evidence and duplicate references.'
)
LIMIT = 100_000


@dataclass(frozen=True)
class Capacity:
    status: str
    consumed: int | None = None
    remaining: int | None = None


def assess_capacity(data: object, *, mode: str) -> Capacity:
    """Measure full candidate text or pinned native patch input from complete disk bytes."""
    try:
        if mode == 'candidate' and isinstance(data, str):
            data.encode('utf-8')  # Lone surrogates cannot be persisted natively.
            text = data
        elif mode == 'patch_baseline' and isinstance(data, bytes):
            text = data.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
        else:
            return Capacity('unknown')
    except UnicodeError:
        return Capacity('unknown')
    count = len(text)
    status = next((band for floor, band in ((LIMIT, 'at_or_over'), (95_000, 'imminent'),
                  (90_000, 'urgent'), (80_000, 'approaching')) if count >= floor), 'normal')
    return Capacity(status, count, max(0, LIMIT - count))


def _scope(context):
    if context.get('platform') != 'cli':
        return None
    key = tuple(context.get(field) for field in ('session_id', 'task_id', 'turn_id'))
    if all(type(value) is str and 0 < len(value) <= 256 for value in key):
        return key
    return None


def _explicit(text):
    return type(text) is str and text.startswith(PREFIX + '\n')


class Guidance:
    def __init__(self):
        self._armed = OrderedDict()
        self._lock = Lock()

    def arm(self, *, user_message=None, parent_session_id=None, **context):
        # Observe only; do not inject into persisted history or return any directive.
        if not _explicit(user_message) or parent_session_id != '':
            return None
        if (key := _scope(context)) is not None:
            with self._lock:
                self._armed[key] = monotonic()
                self._armed.move_to_end(key)
                if len(self._armed) > 32:
                    self._armed.popitem(last=False)
        return None

    def apply(self, request, **context):
        if context.get('api_mode') != 'chat_completions' or context.get('api_call_count') != 1:
            return None
        if (key := _scope(context)) is None:
            return None
        with self._lock:
            stamp = self._armed.pop(key, None)
        if stamp is None or monotonic() - stamp > 60:
            return None
        if not isinstance(request, dict):
            return None
        messages, tools = request.get('messages'), request.get('tools')
        if not isinstance(messages, list) or not messages or not isinstance(messages[-1], dict):
            return None
        tail = messages[-1]
        if tail.get('role') != 'user' or not _explicit(tail.get('content')):
            return None
        if not isinstance(tools, list):
            return None
        matches = [(i, item) for i, item in enumerate(tools)
                   if isinstance(item, dict) and item.get('type') == 'function'
                   and isinstance(item.get('function'), dict)
                   and item['function'].get('name') == 'skill_manage']
        if len(matches) != 1:
            return None
        index, tool = matches[0]
        function = tool['function']
        description = function.get('description')
        if not isinstance(description, str) or not description or GUIDANCE in description:
            return None
        updated = list(tools)
        updated[index] = {**tool, 'function': {**function, 'description': description + '\n\n' + GUIDANCE}}
        return {'request': {**request, 'tools': updated}, 'reason': 'explicit skill guidance'}


def register(ctx):
    # Native plugin enablement is the first opt-in; the actual user turn is the second.
    # Register middleware before the observer so partial registration stays inert.
    guide = Guidance()
    if callable(getattr(ctx, 'register_middleware', None)) and callable(getattr(ctx, 'register_hook', None)):
        ctx.register_middleware('llm_request', guide.apply)
        ctx.register_hook('pre_llm_call', guide.arm)
