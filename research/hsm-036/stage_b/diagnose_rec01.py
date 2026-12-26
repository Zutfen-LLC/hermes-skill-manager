"""Read only the repository's frozen, synthetic REC01 H records."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from replay_moves import H


def main():
    raw = H.HERE / 'raw_rec01'
    fixtures = H.load_fixtures()
    if len(fixtures) != 6 or len(list(raw.glob('REC01.H.*.json'))) != 6:
        raise ValueError('unexpected fixture population')
    print('|Fixture|Input tokens|Prompt chars/UTF-8 bytes|Request bytes|Pairs/movable|Cap|Completion|Reasoning|Visible*|Finish|JSON object|Expected → matched IDs (pairs/movable)|Latency s|USD|')
    print('|' + '---|' * 14)
    complete = []
    for name, fixture in sorted(fixtures.items()):
        _, blocks, sections, _, _ = H.parsed(name, fixture['files'])
        unresolved = H.pipeline_d.classify(blocks, sections)
        prompt = H.H_SYSTEM + H.h_prompt(name, blocks, unresolved)
        expected = [{i[key] for i in unresolved['unresolved'] if i['kind'] == kind}
                    for key, kind in [('pair_id', 'pair'), ('block', 'movable')]]
        record = json.loads((raw / f'REC01.H.{name}.json').read_bytes())
        usage = record['usage']
        reasoning = usage['completion_tokens_details'].get('reasoning_tokens')
        visible = usage['completion_tokens'] - reasoning if reasoning is not None else 'N/A'
        try:
            obj = json.loads(record['content'])
        except (ValueError, TypeError):
            obj = None
        groups = [(obj or {}).get(k, []) for k in ('pairs', 'movable')]
        coverage = []
        for ids, rows, key in zip(expected, groups, ('pair_id', 'block_id')):
            seen = [r.get(key) for r in rows]
            coverage.append(f'{len(ids)} → {len(ids.intersection(seen))} of {len(seen)} rows')
        print('|' + '|'.join(map(str, [name, usage['prompt_tokens'], f'{len(prompt)}/{len(prompt.encode())}',
                                       record['request_bytes'], '/'.join(str(len(x)) for x in expected),
                                       H.H_MAX_TOKENS, usage['completion_tokens'], reasoning, visible,
                                       record['finish_reason'], isinstance(obj, dict), ' / '.join(coverage),
                                       record['latency_s'], f"{usage['cost']:.9f}"])) + '|')
        if obj:
            complete.append((name, [[(r[key], r.get('verdict')) for r in rows]
                                    for rows, key in zip(groups, ('pair_id', 'block_id'))]))
    print('\nReturned verdicts (pair list / movable list):\n')
    for name, groups in complete:
        print(f'- {name}: ' + ' / '.join(', '.join(f'`{rid}:{verdict}`' for rid, verdict in rows) or '(none)'
                                        for rows in groups))


if __name__ == '__main__':
    main()
