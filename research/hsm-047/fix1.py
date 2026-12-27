"""HSM-047-01-FIX1: offline accounting; generate Markdown or a full JSON ledger."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path

import account as old

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / 'fix1_inputs.json').read_text())
MODES = ('base', 'legacy', 'startup', 'augment', 'hybrid', 'preinfer')


class Delivery(old.Ledger):
    """Keep historical routing, safety, and history; vary delivery only."""

    def __init__(self, arm, opts, sizes, mode, steps, supported):
        self.mode, self.steps, self.supported = mode, steps, supported
        self.batches = []
        super().__init__(arm, opts, sizes)

    def fetch(self, wanted, *, blocked=(), fallback=False, force=False):
        index = len(self.decisions)
        step = self.steps[index]
        route = self.mode
        if route == 'hybrid':
            route = 'startup' if not index else 'augment'
        if route == 'startup' and (index or fallback):
            route = 'base'
        if route == 'augment' and (not index or fallback or step['event'] == 'reset'):
            route = 'base'
        if route == 'preinfer' and self.supported is not None and index not in self.supported:
            route = 'base'
        start = self.fetches
        self.opts['inline'] = route != 'base'
        super().fetch(wanted, blocked=blocked, fallback=fallback, force=force)
        n = self.fetches - start
        # For an unbatched inline route, deterministic records travel together
        # to the same ordinary request; no intervening generation is added.
        meta = self.opts.get('metadata', CONFIG['metadata'].get(route, 0)) if route not in ('base', 'legacy') else 0
        for _ in range(n):
            self.batches.append(dict(decision=index, route=route, fallback=fallback, metadata=meta))
            if meta:
                self.add('delivery_metadata', meta, 'retrieval')


def qualifies(outcome, decisions, requests):
    return outcome == 'completed' and all(
        not d['missing'] and d['disposition'] == 'admitted'
        and set(d['required']) <= ((set(requests[d['deadline_request']]['source'])
                                    - set(d['unavailable'])) | set(d['delegated']))
        for d in decisions)


def replay(task, steps, weight, arm, mode, opts=None, supported=None):
    opts = dict(opts or {})
    ledger = Delivery(arm, opts, old.shape(opts), mode, steps, supported)
    outcome = ledger.run_attempt(steps, Counter(dict.fromkeys(old.F['sources'], 1)))
    ordinary = CONFIG['ordinary'][task['id']]
    assert len(ordinary) == len(steps) + 1 == len(ledger.decisions) + 1
    decisions = []
    for index, row in enumerate(ledger.decisions):
        requests = ledger.requests[slice(*row['requests'])]
        batches = [b for b in ledger.batches if b['decision'] == index]
        induced = sum(r['kind'] == 'fetch' for r in requests)
        decisions.append(dict(row, ordinary=ordinary[index], direct=0, induced=induced,
                              total=1 + induced, batches=batches,
                              tool_requests=induced,
                              inline_lookups=len(batches) - induced,
                              augmented_results=sum(b['route'] == 'augment' for b in batches)))
    reqs = ledger.requests
    result = dict(task=task['id'], arm=arm, mode=mode, weight=weight, outcome=outcome,
                  normal=task['id'] not in CONFIG['exception'], decisions=decisions,
                  terminal={'ordinary': ordinary[-1], 'direct': 0, 'induced': 0, 'total': 1}, requests=reqs)
    counts = Counter()
    seen = set()
    for req in reqs:
        index = 0 if req['kind'] == 'fetch' else 1
        counts['extra_request_input' if index == 0 else 'ordinary_input'] += req['chars']
        counts['extra_request_bytes' if index == 0 else 'ordinary_bytes'] += req['bytes']
        for kind, ident, chars, byte in req['rows']:
            if kind == 'source':
                part = 'repeat' if ident in seen else 'unique'
                seen.add(ident)
            else:
                part = kind
            counts[part + '_chars'] += chars
            counts[part + '_bytes'] += byte
    c = old.F['cost']
    induced = sum(b['route'] == 'base' for b in ledger.batches)
    complete = qualifies(outcome, decisions, reqs)
    # Emitted text is not the same boundary as later input serialization.
    ordinary_output = sum(c['deferral_note'] if d['disposition'] == 'deferred' else c['decision_output'] + (
        c['confined_args'] if d['delegated'] else c['action_args'] if d['family'] else 0) for d in decisions)
    result.update(counts, ordinary_output=ordinary_output, added_output=induced * c['fetch_args'][arm],
                  planning=ordinary.count('P'), execution=ordinary.count('E'), direct=0, induced=induced,
                  additional=induced, generations=len(ordinary) + induced,
                  lookups=len(ledger.batches), tool_requests=induced,
                  inline_lookups=len(ledger.batches) - induced,
                  augmented_results=sum(b['route'] == 'augment' for b in ledger.batches),
                  fallback=ledger.fallbacks, complete=int(complete), zero=int(complete and not induced),
                  tx=sum(r['chars'] for r in reqs), tx_bytes=sum(r['bytes'] for r in reqs),
                  peak=max(r['chars'] for r in reqs))
    return result


def run(mode, opts=None):
    return [replay(task, steps, weight, arm, mode, opts)
            for task, steps, weight in old.tasks({}) for arm in old.ARMS]


FIELDS = ('tx tx_bytes planning execution direct induced additional generations lookups tool_requests '
          'inline_lookups augmented_results fallback complete zero ordinary_output added_output '
          'ordinary_input ordinary_bytes extra_request_input extra_request_bytes unique_chars repeat_chars '
          'fixed_chars conversation_chars retrieval_chars enforcement_chars').split()


def sumrows(rows):
    s = {field: sum(r.get(field, 0) * r['weight'] for r in rows) for field in FIELDS}
    for subset, name in ((rows, 'all'), ([r for r in rows if r['normal']], 'normal'),
                         ([r for r in rows if r['normal'] and r['task'] != 'X1'], 'skill')):
        s[name + '_zero'] = sum(r['zero'] * r['weight'] for r in subset)
        s[name + '_n'] = sum(r['weight'] for r in subset)
    s['peak'] = max(r['peak'] for r in rows)
    return s


def aggregate(rows):
    return {a: sumrows([r for r in rows if r['arm'] == a]) for a in old.ARMS}


def decision_coefficients(base):
    """Per-arm Bernstein-form sum over per-task independent support masks."""
    source = {(r['task'], r['arm']): r for r in base}
    terms = {a: {} for a in old.ARMS}
    for task, steps, weight in old.tasks({}):
        for a in old.ARMS:
            active = [i for i, d in enumerate(source[task['id'], a]['decisions']) if d['batches']]
            n = len(active)
            cells = terms[a].setdefault(n, [Counter() for _ in range(n + 1)])
            for bits in product((0, 1), repeat=n):
                supported = {i for i, bit in zip(active, bits) if bit}
                row = replay(task, steps, weight, a, 'preinfer', supported=supported)
                assert [bool(d['batches']) for d in row['decisions']] == [i in active for i in range(len(steps))]
                cell = cells[len(supported)]
                for f in ('tx', 'tx_bytes', 'additional', 'zero'):
                    cell[f] += weight * row[f]
                cell['normal_zero'] += weight * row['zero'] * row['normal']
                cell['skill_zero'] += weight * row['zero'] * row['normal'] * (row['task'] != 'X1')
    return terms


MIX_FIELDS = ('tx', 'tx_bytes', 'additional', 'zero', 'normal_zero', 'skill_zero')


def expectation(terms, a, p):
    result = Counter()
    for n, cells in terms[a].items():
        for k, cell in enumerate(cells):
            prob = p**k * (1 - p)**(n - k)
            for field, value in cell.items():
                result[field] += prob * value
    return result


def mixture(kind, summaries, coeff, a, p):
    if kind == 'decision':
        return expectation(coeff, a, p)
    start, end = summaries['base'][a], summaries[kind][a]
    return {f: (1 - p) * start[f] + p * end[f] for f in MIX_FIELDS}


def crossing(candidate, comparator, factor):
    """Use a dense [0,1] bracket scan; report all observed crossings."""
    def gap(p):
        return candidate(p) - comparator(p) * factor

    ends = [gap(i / 1000) for i in range(1001)]
    # Relative tolerance here is much smaller than displayed rounding.
    if all(abs(x) < 1e-7 for x in ends):
        return 'tie throughout', None
    roots = []
    for i, (u, v) in enumerate(zip(ends, ends[1:])):
        if u * v < 0:
            lo, hi = i / 1000, (i + 1) / 1000
            for _ in range(36):
                mid = (lo + hi) / 2
                if gap(mid) * u > 0:
                    lo = mid
                else:
                    hi = mid
            roots.append((lo + hi) / 2)
        elif abs(u) < 1e-7:
            roots.append(i / 1000)
    if abs(ends[-1]) < 1e-7:
        roots.append(1.0)
    # An equality endpoint is a tie, not an improvement at that endpoint.
    if not roots:
        return ('all p' if ends[0] < 0 else 'never'), None
    fmt = ', '.join(f'{r:.2%}' for r in roots)
    direction = 'below from start' if ends[0] < -1e-7 else 'above from start' if ends[0] > 1e-7 else 'starts tied'
    return fmt + ' (' + direction + ')', roots


def saving(cost, ref):
    return f'{100 * (ref - cost) / ref:+.2f}%'


def table(lines, header, rows):
    lines.extend(['| ' + ' | '.join(header) + ' |', '| ' + ' | '.join(['---'] * len(header)) + ' |'])
    for row in rows:
        lines.append('| ' + ' | '.join(map(str, row)) + ' |')
    lines.append('')


def render(rows, summaries, coeff):
    out = ['# HSM-047-01-FIX1 generated accounting', '',
           'Offline synthetic request witnesses; S = scoped static. Signs are savings (positive is better).', '',
           '## Ordinary baseline and per-decision ledger', '',
           'Each vector lists extra agent generations per decision, in fixture order. Each position also has one ordinary generation; add one ordinary terminal E, never retrieval. Direct generations are 0 at every position, including fallbacks. Thus total per task is P + E + vector sum. Vectors retain zeros for unused lookup and excluded paths.', '']
    indexed = {(r['mode'], r['task'], r['arm']): r for r in rows}
    for mode in MODES:
        out.extend([f'### {mode}', ''])
        table(out, ['Task', 'Class', 'P/E', *old.ARMS], (
            [task['id'], CONFIG['exception'].get(task['id'], 'normal' if task['id'] != 'X1' else 'no-skill normal'),
             f"{CONFIG['ordinary'][task['id']].count('P')}/{CONFIG['ordinary'][task['id']].count('E')}",
             *[' '.join(str(d['induced']) for d in indexed[mode, task['id'], a]['decisions']) +
               f" → {indexed[mode, task['id'], a]['generations']}" for a in old.ARMS]]
            for task, _, _ in old.tasks({})))
    out.extend(['## Whole-workload counts and input comparisons', '',
                'Totals include both deferrals. N = eligible normal; K = skill-bearing normal; All = complete and timely with zero across every attempt. Full and scoped deltas are against the same delivery mode; mixture tables also use fixed historical comparators.', ''])
    table(out, ['Delivery', 'Arm', 'P/E', 'Direct', 'Induced = extra', 'Total', 'Zero N', 'Zero K', 'Zero All',
                'Standalone / inline lookups', 'Augmented results', 'Fallbacks', 'Input chars', 'Input bytes', 'Peak chars',
                'Chars / verified completion', 'vs A chars / bytes', 'vs S chars / bytes'], (
        [mode, a, f"{s['planning']}/{s['execution']}", s['direct'], s['induced'], s['generations'],
         *[f"{s[k+'_zero']}/{s[k+'_n']} ({s[k+'_zero']/s[k+'_n']:.0%})" for k in ('normal', 'skill', 'all')],
         f"{s['tool_requests']} / {s['inline_lookups']}", s['augmented_results'], s['fallback'],
         s['tx'], s['tx_bytes'], s['peak'], f"{s['tx']/s['complete']:.2f}",
         *[' / '.join(saving(s[f], summaries[mode][ref][f]) for f in ('tx', 'tx_bytes')) for ref in 'AS']]
        for mode, group in summaries.items() for a, s in group.items()))
    out.extend(['## Exception, fallback and refusal outcomes', '',
                'Per-decision and total generations for these tasks are above; entries below are completion / missing decisions / fallback attempts / zero pass. Delivery has no effect on safety outcomes in this model.', ''])
    table(out, ['Task', 'Reason', *old.ARMS], (
        [t, text, *[f"{r['outcome']} / {sum(bool(d['missing']) for d in r['decisions'])} / {r['fallback']} / {r['zero']}"
                    for a in old.ARMS for r in [indexed['legacy', t, a]]]]
        for t, text in CONFIG['exception'].items()))
    out.extend(['## Attribution by input component', '',
                'Unique means first transmission of distinct revision-bound source per task, repetition is every later occurrence (even after explicit reset). Ordinary context and extra-round context sum to total. Output is priced only where the fixture supplies a size, excluding final output; injected metadata is input, not generated text.', ''])
    table(out, ['Delivery', 'Arm', 'Unique', 'Repeat', 'Fixed', 'Conversation', 'Retrieval', 'Enforcement',
                'Ordinary input chars (change vs base)', 'Extra-request input chars', 'Modeled ordinary / added output chars'], (
        [mode, a, *[s[k+'_chars'] for k in ('unique', 'repeat', 'fixed', 'conversation', 'retrieval', 'enforcement')],
         f"{s['ordinary_input']} ({s['ordinary_input']-summaries['base'][a]['ordinary_input']:+d})", s['extra_request_input'],
         f"{s['ordinary_output']} / {s['added_output']}"]
        for mode, group in summaries.items() for a, s in group.items()))
    for kind in ('legacy', 'preinfer', 'decision'):
        out.extend([f'## Partial inline coverage: {kind}', '',
                    'Workload mixtures are `legacy` (original endpoints) and `preinfer` (with metadata); `decision` independently enables each reached retrieval decision with metadata and groups its fallback chain. Expected counts can be fractional. Δ columns compare to fixed base A/S/B, respectively; full roots below add inline and matched-coverage controls.', ''])
        table(out, ['Inline %', 'Arm', 'Input chars', 'Input bytes', 'Extra calls', 'Zero N / K / All counts',
                    'vs A / S / B (chars)', 'vs matched A / S (chars)'], (
            [pct, a, f"{s['tx']:.2f}", f"{s['tx_bytes']:.2f}", f"{s['additional']:.2f}",
             ' / '.join(f"{s[f]:.3f}" for f in ('normal_zero', 'skill_zero', 'zero')),
             ' / '.join(saving(s['tx'], summaries['base'][ref]['tx']) for ref in 'ASB'),
             ' / '.join(saving(s['tx'], mixture(kind, summaries, coeff, ref, p)['tx']) for ref in 'AS')]
            for pct in CONFIG['grid_percent'] for p in [pct / 100] for a in old.ARMS
            for s in [mixture(kind, summaries, coeff, a, p)]))
    out.extend(['## Break-even coverage and 5% engineering screen', '',
                'A/S/B are full static/scoped static/modular. Fixed inline = historical legacy endpoint. Matched = same mixing law and coverage for the comparator. A threshold is parity (or exactly 5%); “all p” means below that bound throughout, “never” means above it throughout. Scanned in 0.1 percentage-point brackets, then bisected; not production prevalence. Self comparisons only tie at matched parity and never clear the matched screen.', ''])
    for kind in ('legacy', 'preinfer', 'decision'):
        for metric in ('tx', 'tx_bytes'):
            out.extend([f'### {kind} / {metric}', ''])
            def threshold(a, ref, comparator, factor):
                return crossing(lambda p: mixture(kind, summaries, coeff, a, p)[metric],
                                lambda p: (mixture(kind, summaries, coeff, ref, p) if comparator == 'matched'
                                           else summaries[comparator][ref])[metric], factor)[0]
            table(out, ['Arm', 'Comparator', *[f'{label} parity / 5%' for label in ('Base', 'Inline', 'Matched')]], (
                [a, ref, *[' / '.join(threshold(a, ref, control, factor) for factor in
                                     (1, 1 - CONFIG['screen_percent'] / 100))
                           for control in ('base', 'legacy', 'matched')]]
                for a in old.ARMS for ref in 'ASB'))
    out.extend(['## Paired sensitivities and enforcement ablation', ''])
    stress = [('preinfer metadata=0', 'preinfer', {'metadata': 0}),
              ('preinfer metadata=320', 'preinfer', {'metadata': 320}),
              ('large discovery/schema', 'preinfer', {'schema_multiplier': 8}),
              ('reset every decision', 'preinfer', {'reset_every': True}),
              ('extra fallback on eligible traces', 'preinfer', {'fallback_more': True}),
              ('S physically resends scope', 'preinfer', {'physical_resend': True}),
              ('base unbatched', 'base', {'unbatched': True}),
              ('preinfer unbatched', 'preinfer', {'unbatched': True}),
              ('preinfer D enforcement disabled', 'preinfer', {'enforcement': 'none'})]
    table(out, ['Scenario', 'Arm', 'Input chars', 'Bytes', 'Peak', 'Lookups', 'Extra generations', 'Fallbacks', 'Zero / all',
                'vs A / S chars', 'vs A / S bytes'], (
        [title, a, *[s[k] for k in ('tx', 'tx_bytes', 'peak', 'lookups', 'additional', 'fallback')],
         f"{s['zero']}/{s['all_n']}", *[' / '.join(saving(s[f], g[ref][f]) for ref in 'AS') for f in ('tx', 'tx_bytes')]]
        for title, mode, opts in stress for g in [aggregate(run(mode, opts))] for a, s in g.items()))
    out.extend(['## D incremental comparison', ''])
    table(out, ['Delivery', 'D−B chars', 'D vs B chars / bytes', 'D−S chars', 'D vs S chars / bytes',
                'D−C chars', 'D extra calls − B'], (
        [m, g['D']['tx']-g['B']['tx'], ' / '.join(saving(g['D'][f], g['B'][f]) for f in ('tx', 'tx_bytes')),
         g['D']['tx']-g['S']['tx'], ' / '.join(saving(g['D'][f], g['S'][f]) for f in ('tx', 'tx_bytes')),
         g['D']['tx']-g['C']['tx'], g['D']['additional']-g['B']['additional']] for m, g in summaries.items()))
    return '\n'.join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--ledger', type=Path)
    args = parser.parse_args()
    rows = {m: run(m) for m in MODES}
    ledger = [r for group in rows.values() for r in group]
    if args.ledger:
        with args.ledger.open('x', encoding='utf-8') as stream:
            json.dump(ledger, stream, separators=(',', ':'))
        return
    text = render(ledger, {m: aggregate(r) for m, r in rows.items()}, decision_coefficients(rows['base']))
    if args.check:
        if (HERE / 'FIX1-TABLES.md').read_bytes() != text.encode('utf-8'):
            raise SystemExit('FAIL: additive tables drifted')
        print('PASS: additive tables byte-identical to replay')
    else:
        print(text, end='')


if __name__ == '__main__':
    main()
