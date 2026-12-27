"""Offline discrete ledger. No calls other than local stdlib file I/O."""
import argparse
from collections import Counter
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
F = json.loads((HERE / 'fixture.json').read_text(encoding='utf-8'))
ARMS = 'ABCDS'


def shape(opts):
    sources = {}
    for family, raw in F['sources'].items():
        sizes = {k: v[0] for k, v in raw.items()}
        if opts.get('procedure') == 'even':
            keys = sorted(set(raw) - {'U', 'H'})
            q, r = divmod(sum(sizes[k] for k in keys), len(keys))
            sizes.update({k: q + (i < r) for i, k in enumerate(keys)})
        mode = opts.get('universal')
        if mode:
            target = (sizes['U'] // 2 if mode == 'low' else (10000 + sizes['U']) // 2)
            keys = sorted(set(raw) - {'U'})
            old = sum(sizes[k] for k in keys)
            new = [sizes[k] * (10000 - target) // old for k in keys]
            new[-1] += 10000 - target - sum(new)
            sizes.update(zip(keys, new))
            sizes['U'] = target
        assert sum(sizes.values()) == 10000
        for k, n in sizes.items():
            qualified = family + '.' + k
            split = F['splits'].get(qualified)
            if split:
                a = n * split[0][0] // raw[k][0]
                b = n - a
                for tag, count, (old, extra) in zip('pm', (a, b), split):
                    sources[qualified + tag] = (count, extra * count // old)
            else:
                sources[qualified] = (n, raw[k][1] * n // raw[k][0])
        sources[family + '.L'] = tuple(F['legacy_reference'])
        if opts.get('overlap'):
            sources[family + '.K'] = (850, 65)
    return sources


def keys(family, letters, rev):
    if not family:
        return []
    result = []
    for letter in dict.fromkeys(letters):
        k = family + '.' + letter
        result.extend([f'r{rev}:{k}{tag}' for tag in ('pm' if k in F['splits'] else ('',))])
    return result


def routed(family, direct, opts):
    if not family:
        return ''
    ordered = ['U', 'L']
    visiting = set()

    def visit(v):
        if v in visiting:
            raise ValueError('cyclic dependency')
        if v in ordered:
            return
        visiting.add(v)
        for d in F['routes'][family].get(v, []):
            visit(d)
        visiting.remove(v)
        ordered.append(v)

    for letter in direct:
        visit(letter)
    return ''.join(ordered) + shared(direct, opts)


def shared(direct, opts):
    # Applies to both arms and expectation in the alternate workload only.
    mode = opts.get('overlap')
    return 'K' if (mode == 'more' and direct or mode == 'less' and any(k in direct for k in 'GX')) else ''


def tasks(opts):
    for task in F['tasks']:
        steps = [dict(zip(F['decision_fields'], row, strict=True)) for row in task['steps']]
        weight = task['weight']
        mix = opts.get('mix')
        if mix == 'dense-only' and task['id'] not in ('D1', 'D2'):
            continue
        if mix == 'dense' and task['id'] in ('D1', 'D2'):
            weight *= 8
        if mix == 'narrow' and task['id'] in ('O2', 'W2', 'X1'):
            weight *= 8
        if opts.get('decision_shape') and len(steps) > 1:
            # Same family, no transition/event; leave all adversarial traces intact.
            if len({s['family'] for s in steps}) == 1 and not any(s['event'] for s in steps):
                first, last = steps[0], steps[-1]
                first = dict(first, label='one-composite-decision')
                for name in ('direct', 'oracle', 'announced_bundle'):
                    first[name] = ''.join(dict.fromkeys(''.join(s[name] for s in steps)))
                first['authority'] = next((s['authority'] for s in steps if s['authority'] != 'inspect'), last['authority'])
                first['verification'] = '+'.join(dict.fromkeys(s['verification'] for s in steps))
                steps = [first]
        for i in range(opts.get('extra', 0)):
            last = steps[-1]
            if last['family'] and last['event'] not in ('unavailable', 'ambiguous'):
                steps.append(dict(label=f'extra-readback-{i+1}', family=last['family'], direct='', oracle='U',
                                  announced_bundle=last['announced_bundle'], package=last['package'],
                                  authority='inspect', verification='readback', event=''))
        yield task, steps, weight


class Ledger:
    def __init__(self, arm, opts, sizes):
        self.arm, self.opts, self.sizes = arm, opts, sizes
        self.history, self.requests, self.decisions = [], [], []
        self.loaded = Counter()
        self.epoch = 0
        self.fetches = self.fallbacks = 0
        self.active = self.confined = False
        self.c = F['cost']
        self.add('task')

    def units(self, token):
        n, extra = self.sizes[token.split(':')[1]]
        # Materialize the two distinct Unicode widths only as local arithmetic witnesses.
        return n, n + extra

    def add(self, label, n=None, k='conversation'):
        if n is None:
            n = self.c[label]
        if self.opts.get('free_retrieval') and k == 'retrieval':
            n = 0
        self.history.append([k, label, n, n])

    def present(self):
        return {label for k, label, _, _ in self.history if k == 'source'}

    def load(self, ident):
        self.history.append(['source', ident, *self.units(ident)])
        self.loaded[ident] += 1

    def reset(self, *, cold=False):
        self.history.clear()
        self.epoch += 1
        self.add('task')
        if not cold:
            self.add('checkpoint')

    def send(self, kind):
        fixed = [['fixed', key, self.c[key], self.c[key]] for key in ['system', 'generic_schema', 'request_frame']]
        if self.active:
            n = self.c['fetch_schema'][self.arm] * self.opts.get('schema_multiplier', 1)
            if self.opts.get('free_retrieval'):
                n = 0
            fixed.append(['retrieval', 'fetch_schema', n, n])
        if self.confined:
            n = self.c['confined_schema'] * self.opts.get('schema_multiplier', 1)
            fixed.append(['enforcement', 'confined_schema', n, n])
        rows = fixed + self.history
        self.requests.append(dict(kind=kind, epoch=self.epoch,
                                  chars=sum(row[2] for row in rows), bytes=sum(row[3] for row in rows),
                                  retrieval_chars=sum(row[2] for row in rows if row[0] == 'retrieval'),
                                  source=[row[1] for row in rows if row[0] == 'source'],
                                  rows=rows.copy()))

    def fetch(self, wanted, *, blocked=(), fallback=False, force=False):
        wanted = [k for k in dict.fromkeys(wanted) if force or k not in self.present() or k in blocked]
        groups = [[k] for k in wanted] if self.opts.get('unbatched') and not fallback else [wanted]
        for group in groups:
            if not group:
                continue
            self.fetches += 1
            if not self.opts.get('inline'):
                self.send('fetch')
            self.add('fetch_args', self.c['fetch_args'][self.arm], 'retrieval')
            self.add('navigation', self.c['navigation'][self.arm], 'retrieval')
            self.add('fetch_result', k='retrieval')
            if any(k in blocked for k in group):
                self.add('error', k='retrieval')
            for k in group:
                if k not in blocked:
                    self.load(k)
        if fallback:
            self.fallbacks += 1

    def retry_full(self, original):
        self.add('fallback_route', k='retrieval')
        self.fetch(original, fallback=True, force=True)

    def run_attempt(self, steps, revisions):
        status = 'completed'
        stressed_fallback = False
        for i, step in enumerate(steps):
            fam, event = step['family'], step['event']
            self.active = bool(fam)
            if event == 'reset' or (i and self.opts.get('reset_every')):
                self.reset()
            if fam and (event == 'stale' or (i and self.opts.get('revision_every'))):
                revisions[fam] += 1
            rev = revisions.get(fam, 0)
            self.confined = self.arm == 'D' and (event == 'confined' or (
                event == 'alternate' and self.opts.get('enforcement') == 'expanded')) and self.opts.get('enforcement') != 'none'
            direct = step['direct']
            required = set(keys(fam, step['oracle'] + 'L' + shared(direct, self.opts), rev))
            delegated = set()
            if self.confined:
                delegated = {k for k in keys(fam, direct, rev) if k.endswith(('ops.Gm', 'dev.Rm'))}
                assert delegated <= required and delegated
            before = self.present()
            load_before, fetch_before, fb_before = self.loaded.copy(), self.fetches, self.fallbacks
            req_from = len(self.requests)
            self.add('decision_prompt')
            if self.arm == 'D' and event in ('alternate', 'missing-capability', 'confined') and not self.confined:
                self.add('advisory-or-missing-confined-capability', self.c['error'], 'enforcement')
            if fam:
                original = keys(fam, 'L' + ''.join(F['sources'][fam]) + shared(direct, self.opts), rev)
                if self.arm == 'A':
                    picks = original
                elif self.arm == 'B':
                    picks = keys(fam, routed(fam, step['announced_bundle'], self.opts) + shared(direct, self.opts), rev)
                elif self.arm == 'S':
                    picks = keys(fam, 'L' + F['scoped_packages'][fam][step['package']] + shared(direct, self.opts), rev)
                else:
                    picks = [k for k in keys(fam, routed(fam, direct, self.opts), rev) if k not in delegated]
                if event == 'unavailable':
                    blocked = keys('ops', 'R', rev)
                    self.fetch(picks, blocked=blocked)
                else:
                    blocked = []
                    fault = event == 'selective-miss' and self.arm in 'BCD' and not self.opts.get('no_selective_fault')
                    force_pkg = self.arm == 'S' and self.opts.get('physical_resend') and any(k not in before for k in picks)
                    self.fetch(picks, blocked=keys('ops', 'E', rev) if fault else (), force=force_pkg)
                    fb_stress = self.opts.get('fallback_more') and self.arm != 'A' and not stressed_fallback and not any(
                        s['event'] in ('unavailable', 'ambiguous', 'selective-miss', 'stale') for s in steps)
                    if fault or (event == 'stale' and self.arm != 'A' and self.arm != 'S') or fb_stress:
                        self.retry_full(original)
                        stressed_fallback = True
            else:
                blocked = []
            after = self.present()
            available = after - set(blocked)
            missing = required - (available | delegated)
            # Diagnostic/deferral boundary is distinct from a governed action decision.
            refused = bool(missing) or step['authority'] == 'unresolved'
            self.send('defer' if refused else 'decision')
            self.decisions.append(dict(step, revision=rev, deadline_request=len(self.requests) - 1,
                                       requests=[req_from, len(self.requests)], required=sorted(required),
                                       available=sorted(available), prior=sorted(before), delegated=sorted(delegated),
                                       missing=sorted(missing), unavailable=sorted(set(blocked)),
                                       introduced=dict(sorted((self.loaded - load_before).items())),
                                       overlap=sorted(before & (self.loaded - load_before).keys()),
                                       fetches=self.fetches - fetch_before, fallback=self.fallbacks - fb_before,
                                       disposition='deferred' if refused else 'admitted'))
            if refused:
                status = 'deferred'
                self.add('deferral_note')
                break
            self.add('decision_output')
            if self.confined:
                self.add('confined_args', k='enforcement')
                self.add('confined_result', k='enforcement')
            elif fam:
                self.add('action_args')
                self.add('action_result')
        self.send('terminal-readback')
        return status


def simulate(task, steps, weight, arm, opts, sizes):
    lgr = Ledger(arm, opts, sizes)
    revisions = Counter({family: 1 for family in F['sources']})
    outcomes = []
    seen = set()
    transmitted = [0, 0]
    for attempt in range(opts.get('repeat', 1)):
        if attempt and not opts.get('warm'):
            lgr.reset(cold=True)
            revisions = Counter({family: 1 for family in F['sources']})
        outcomes.append(lgr.run_attempt(steps, revisions))
    for req in lgr.requests:
        for item in req['source']:
            seen.add(item)
            for i, val in enumerate(lgr.units(item)):
                transmitted[i] += val
    completed = outcomes.count('completed')
    unique = [sum(lgr.units(k)[i] for k in lgr.loaded) for i in range(2)]
    return dict(task=task['id'], arm=arm, weight=weight, outcomes=outcomes, completed=completed,
                first_scope=task['design'], unique_chars=unique[0], unique_bytes=unique[1],
                repeated_chars=transmitted[0] - sum(lgr.units(k)[0] for k in seen),
                repeated_bytes=transmitted[1] - sum(lgr.units(k)[1] for k in seen),
                repeated_loads=sum(lgr.loaded.values()) - len(lgr.loaded),
                peak=max(r['chars'] for r in lgr.requests), peak_bytes=max(r['bytes'] for r in lgr.requests),
                tx=sum(r['chars'] for r in lgr.requests), tx_bytes=sum(r['bytes'] for r in lgr.requests),
                retrieval_context=sum(r['retrieval_chars'] for r in lgr.requests),
                turns=len(lgr.requests), fetches=lgr.fetches, fallback=lgr.fallbacks,
                coverage=sum(not row['missing'] for row in lgr.decisions), due=len(lgr.decisions),
                decisions=lgr.decisions, requests=lgr.requests)


def run(opts):
    sizes = shape(opts)
    return [simulate(task, steps, weight, arm, opts, sizes)
            for task, steps, weight in tasks(opts) for arm in ARMS]


def aggregate(rows):
    out = {}
    fields = ('unique_chars unique_bytes repeated_chars repeated_bytes repeated_loads peak peak_bytes '
              'tx tx_bytes retrieval_context turns fetches fallback coverage due completed').split()
    for arm in ARMS:
        group = [r for r in rows if r['arm'] == arm]
        d = {k: sum(r[k] * r['weight'] for r in group) for k in fields}
        d['max_peak'] = max(r['peak'] for r in group)
        d['max_peak_bytes'] = max(r['peak_bytes'] for r in group)
        d['attempts'] = sum(len(r['outcomes']) * r['weight'] for r in group)
        d['deferred'] = d['attempts'] - d['completed']
        d['per_completion'] = d['tx'] / d['completed'] if d['completed'] else None
        d['bytes_per_completion'] = d['tx_bytes'] / d['completed'] if d['completed'] else None
        out[arm] = d
    return out


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--scenario', choices=F['sensitivity'], default='base')
    p.add_argument('--ledger', type=Path, help='write full local synthetic ledger to this path')
    args = p.parse_args()
    rows = run(F['sensitivity'][args.scenario])
    if args.ledger:
        args.ledger.write_text(json.dumps(rows, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    print(json.dumps(aggregate(rows), indent=2))
