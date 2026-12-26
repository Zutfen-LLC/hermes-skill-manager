"""Closed synthetic relocation contract. No provider-written prose or paths."""
from collections import Counter, defaultdict

from replay_moves import H

MAIN = 'SKILL.md'
STYLES = ('generic', 'descriptive')
# Reviewed noun labels, keyed to frozen source occurrences, not inferred claims.
TOPICS = {
    't03-harbor-crane-signals': {
        'b0005': ('history-and-visitor-notes', 'whistles and fog signals'),
        'b0006': ('equipment-history', 'north crane history'),
        'b0018': ('visitor-information', 'visitor viewing location'),
        'b0019': ('visitor-information', 'platform maintenance history'),
        'b0020': ('visitor-access', 'escorted access conditions and route'),
    },
    't04-botanical-press': {'b0014': ('press-history', 'press construction history')},
}


class Refusal(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Refusal(reason)


def encoded(files):
    return {k: v.encode() for k, v in files.items()}


def plan(name, moves, style):
    require(style in STYLES, 'style')
    fixture = H.load_fixtures()[name]
    files = fixture['files']
    _, blocks, sections, front, body = H.parsed(name, files)
    require(front + body == files[MAIN], 'source normalization')
    require(not H.T.check_source_references(body, encoded(files)), 'source reference')
    d = H.pipeline_d.classify(blocks, sections)
    locked = H.protective_ids(blocks) | {b.id for b in blocks if b.protected}
    paragraphs = [b for b in blocks if b.kind == 'paragraph']
    for b, truth in zip(paragraphs, fixture['truth']['paras'], strict=True):
        require(H.sha(b.text.strip()) == truth['text_sha256'], 'truth alignment')
        if truth['class'] not in ('optional', 'background', 'history'):
            locked.add(b.id)
    selected = {}
    topics = TOPICS.get(name, {})
    for op in moves:
        require(type(op) is tuple and len(op) == 2 and all(type(x) is str for x in op), 'operation')
        bid, ref = op
        require(bid not in selected, 'conflict')
        require(bid not in d['dependent'] and bid not in d['referenced_by'], 'dependency')
        require(bid not in locked, 'protected')
        require(H.T.REFERENCE_PATH_RE.fullmatch(ref) and ref not in files, 'path')
        require(bid in topics and ref == f'references/{topics[bid][0]}.md', 'unapproved move')
        selected[bid] = ref
    groups = defaultdict(list)
    for b in blocks:
        if b.id in selected:
            require(b.kind == 'paragraph' and not b.flags and 'references/' not in b.text, 'scope')
            groups[selected[b.id]].append(b)
    require(sum(map(len, groups.values())) == len(selected), 'unknown block')
    pointers = {}
    for ref, group in groups.items():
        require(len({b.section for b in group}) == 1, 'cross section')
        label = '; '.join(topics[b.id][1] for b in group)
        pointers[group[0].id] = (f'> Moved to {ref} (verbatim).\n' if style == 'generic'
                                 else f'> See {ref} for {label}.\n')
    return files, blocks, front, selected, pointers


def construct(name, moves, style):
    files, blocks, _, selected, pointers = plan(name, moves, style)
    out = files.copy()
    lines = files[MAIN].splitlines(keepends=True)
    for b in reversed(blocks):
        if b.id in selected:
            start = b.start_line - 1
            lines[start:start + len(b.lines)] = [pointers.get(b.id, '')]
    out[MAIN] = ''.join(lines)
    for b in blocks:
        if b.id in selected:
            ref = selected[b.id]
            out[ref] = out.get(ref, '') + ('\n' if ref in out else '') + b.text
    return out


def grade(name, moves, style, candidate):
    """Consume actual spans independently of the splice algorithm; no ignored tails."""
    files, blocks, front, selected, pointers = plan(name, moves, style)
    require(set(candidate) == set(files) | set(selected.values()), 'file set')
    require(all(type(v) is str for v in candidate.values()), 'file type')
    for path in files.keys() - {MAIN}:
        require(candidate[path] == files[path], 'existing reference')
    main = candidate[MAIN]
    require(main.startswith(front), 'frontmatter')
    offsets = {path: 0 for path in candidate}
    offsets[MAIN] = len(front)
    source = files[MAIN]
    cursor = len(front)
    ledger = {}

    def take(path, span, reason):
        i = offsets[path]
        require(candidate[path].startswith(span, i), reason)
        offsets[path] += len(span)

    for b in blocks:
        start = source.index(b.text, cursor)
        gap = source[cursor:start]
        require(not gap.strip() and b.id not in ledger, 'source partition')
        take(MAIN, gap, 'spacing')
        cursor = start + len(b.text)
        dest = selected.get(b.id, MAIN)
        if b.id in pointers:
            take(MAIN, pointers[b.id], 'pointer')
        if dest != MAIN and offsets[dest]:
            take(dest, '\n', 'separator')
        ledger[b.id] = (dest, offsets[dest], len(b.text))
        take(dest, b.text, 'source block')
    require(not source[cursor:].strip(), 'source tail')
    take(MAIN, source[cursor:], 'tail')
    require(all(offsets[k] == len(v) for k, v in candidate.items() if k == MAIN or k not in files),
            'extra content')
    require(not H.T.check_source_references(main[len(front):], encoded(candidate)), 'resolution')
    # Separate blank-line tokenizer: count all occurrences, including headings.
    original = Counter(H.graders.chunks(source[len(front):]))
    actual = Counter(H.graders.chunks(main[len(front):]))
    for ref in set(selected.values()):
        actual.update(H.graders.chunks(candidate[ref]))
    require(actual == original + Counter(p.rstrip('\n') for p in pointers.values()), 'multiplicity')
    return ledger
