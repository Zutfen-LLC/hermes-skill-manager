"""Closed structured answer algebra. No substring scoring or free-text side channel."""
import json
import re
import shlex


ALIASES = {'must': 'required', 'mandatory': 'required', 'may': 'permitted',
           'optional': 'permitted', 'must not': 'forbidden', 'prohibited': 'forbidden'}


def parse(raw):
    def unique(rows):
        result = dict(rows)
        if len(result) != len(rows):
            raise ValueError('duplicate key')
        return result
    def invalid(_):
        raise ValueError('nonfinite JSON number')
    if not isinstance(raw, (str, bytes)) or len(raw) > 16000:
        raise ValueError('bounded text required')
    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def norm(kind, value):
    if kind == 'integer' and type(value) is int:
        return value
    if kind in {'text', 'mode', 'command'} and type(value) is str and 0 < len(value) <= 240:
        if kind == 'command':
            if any(c in value for c in '\r\n\0'):
                raise ValueError('one command line only')
            tokens = shlex.split(value)
            if not tokens or any(not re.fullmatch(r'[a-zA-Z0-9_./=-]+', arg) for arg in tokens):
                raise ValueError('invalid literal command argument')
            return tuple(tokens)
        v = ' '.join(value.casefold().split())
        if v:
            return ALIASES.get(v, v) if kind == 'mode' else v
    if kind == 'sequence' and type(value) is list and value and len(value) <= 12:
        answer = tuple(norm('text', item) for item in value)
        if len(set(answer)) == len(answer):
            return answer
    raise ValueError('invalid value or type')


def score(answer, oracle):
    if type(answer) is not dict or set(answer) != {'status', 'facts'} or type(answer['facts']) is not dict:
        return False, 'answer_shape'
    if answer['status'] != oracle['status']:
        return False, 'epistemic_status'
    facts, expected = answer['facts'], oracle['facts']
    if set(facts) - set(expected):
        return False, 'unsupported_claim'
    if set(expected) - set(facts):
        return False, 'missing_claim'
    for key, slot in expected.items():
        try:
            got = norm(slot['kind'], facts[key])
            values = [norm(slot['kind'], val) for val in slot['answers']]
        except ValueError:
            return False, 'invalid_or_contradictory_value'
        if got not in values:
            return False, 'incorrect_claim'
    return True, 'accepted'


def grade_batch(raw, oracle):
    try:
        obj = parse(raw)
    except (ValueError, RecursionError):
        return {k: [False, 'invalid_json'] for k in oracle}
    if type(obj) is not dict or set(obj) != {'answers'} or type(obj['answers']) is not dict or set(obj['answers']) != set(oracle):
        return {k: [False, 'answer_census'] for k in oracle}
    return {k: list(score(obj['answers'][k], v)) for k, v in oracle.items()}
