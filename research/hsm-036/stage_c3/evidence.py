"""Occurrence validation for the bounded synthetic grammar, without oracle imports."""
from collections import defaultdict
import re
import shlex

DECL = re.compile(r'- ([a-z][a-z0-9_]*): (.+)')
NEEDS = re.compile(r'permitted only if ([a-z][a-z0-9_]*) = (.+)')
PATH = re.compile(r'SKILL\.md|references/[a-z0-9-]+\.md')
MODE = {'must':'required','mandatory':'required','may':'permitted','optional':'permitted',
        'must not':'forbidden','prohibited':'forbidden'}


def classify(documents, slots):
    if 'SKILL.md' not in documents or any(not PATH.fullmatch(p) for p in documents):
        raise ValueError('source paths')
    lines = defaultdict(list)
    for path, source in documents.items():
        if path != 'SKILL.md' and path not in documents['SKILL.md']:
            raise ValueError('unlinked source')
        for i, line in enumerate(source.splitlines(), 1):
            if match := DECL.fullmatch(line):
                key, val = match.groups()
                lines[key].append(([path, i], val))
    out = {}
    for slot, typ in slots.items():
        refs = [r for r, _ in lines[slot]]
        vs = [v for _, v in lines[slot]]
        kind, allowed, unordered = 'fact', vs, False
        if not vs:
            kind = 'missing'
        elif typ == 'mode':
            if set(vs) == {'required','forbidden'}:
                kind, allowed = 'conflict', []
            elif len(vs) != 1:
                raise ValueError('unresolved mode grammar')
            elif vs[0] in ('required','permitted','forbidden'):
                kind = 'prohibition' if vs[0] == 'forbidden' else 'permission'
            elif match := NEEDS.fullmatch(vs[0]):
                key, required = match.groups()
                if key == slot:
                    raise ValueError('self prerequisite')
                refs.extend(r for r, _ in lines[key])
                current = {v for _, v in lines[key]}
                if len(current) > 1:
                    kind, allowed = 'conflict', []
                elif not current:
                    kind, allowed = 'missing_prerequisite', []
                elif current == {required}:
                    kind, allowed = 'permission', ['permitted']
                else:
                    kind, allowed = 'failed_prerequisite', ['forbidden']
            else:
                raise ValueError('unknown mode grammar')
        elif typ == 'text' and all(v.startswith('must be ') for v in vs):
            allowed = sorted({v for line in vs for v in line[8:].split(' and must be ')})
            if len(allowed) > 1:
                kind, allowed = 'conflict', []
        elif len(vs) != 1:
            raise ValueError('unresolved source grammar')
        elif typ == 'text' and vs[0].startswith('choose exactly one: '):
            kind, allowed = 'alternatives', vs[0].split(': ', 1)[1].split(' | ')
        elif typ == 'sequence':
            unordered = vs[0].startswith('all of: ')
            allowed = [vs[0][8:].split(' | ') if unordered else vs[0].split(' > ')]
        elif typ == 'integer':
            allowed = [int(vs[0])]
        out[slot] = ({'class':kind,'refs':sorted(refs)}, typ, allowed, unordered)
    return out


def normalized(typ, value, unordered):
    if typ == 'integer' and type(value) is int:
        return value
    if typ == 'sequence' and type(value) is list:
        items = tuple(normalized('text', v, False) for v in value)
        return tuple(sorted(items)) if unordered else items
    if type(value) is not str or typ not in ('command','text','mode'):
        raise ValueError('type')
    if typ == 'command':
        if any(c in value for c in '\r\n\0'):
            raise ValueError('command line')
        return tuple(shlex.split(value))
    text = ' '.join(value.casefold().split())
    return MODE.get(text, text) if typ == 'mode' else text


def validate(documents, slots, reply):
    if type(reply) is not dict or set(reply) != {'evidence','status','facts'}:
        return False, False
    given = reply['evidence']
    if type(given) is not dict or set(given) != set(slots):
        return False, False
    try:
        supports = classify(documents, slots)
        classes = set()
        for slot, (expected, _, _, _) in supports.items():
            item = given[slot]
            if type(item) is not dict or set(item) != {'class','refs'} or item['class'] != expected['class']:
                return False, False
            refs = item['refs']
            if type(refs) is not list or any(type(ref) is not list or len(ref) != 2 or
                    type(ref[0]) is not str or type(ref[1]) is not int for ref in refs):
                return False, False
            if sorted(refs) != expected['refs']:
                return False, False
            classes.add(item['class'])
    except ValueError:
        return False, False
    status = ('ambiguous' if 'conflict' in classes else 'not_stated' if
              classes & {'missing','missing_prerequisite'} else 'answered')
    facts = reply['facts']
    if reply['status'] != status or type(facts) is not dict:
        return True, False
    if status != 'answered':
        return True, not facts
    if set(facts) != set(slots):
        return True, False
    try:
        return True, all(normalized(typ, facts[slot], unordered) in
                         [normalized(typ, v, unordered) for v in allowed]
                         for slot, (_, typ, allowed, unordered) in supports.items())
    except ValueError:
        return True, False
