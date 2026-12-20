"""Offline maintenance policy; source analysis emits aggregates only."""
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
import math
import re
import unicodedata

BANDS = ('normal', 'elevated', 'maintenance candidate', 'high priority', 'critical review')
THRESHOLDS = (12000, 16000, 24000, 40000)
RETENTION = 90
ABS_RATE = 1000
PCT_RATE = 20
METRICS = ('body_chars', 'main_bytes', 'supporting_count', 'supporting_bytes', 'package_bytes')
ANALYSIS_LIMIT = 131072
FLAG_EXPLANATIONS = {
    'size_band': 'Main body reached the lower bound of its size band.',
    'rapid_absolute_growth': 'Main-body characters added per day reached the configured threshold.',
    'rapid_proportional_growth': 'Daily growth relative to the earlier body reached the configured threshold.',
    'repeated_paragraphs': 'Long paragraphs repeat after Unicode, case and whitespace normalization.',
    'incident_like_lines': 'Sampled headings or lines match date or incident/session marker patterns.',
    'main_dominates_growth': 'Main file grew at least four times as much as supporting files while the body grew.',
}
INCIDENT = re.compile(r'(?im)^(?:[ \t]*#{1,6}[ \t]+.*\b(?:incident|postmortem|session|outage)\b|'
                      r'[ \t]*(?:[-*][ \t]+)?(?:20\d\d-\d\d-\d\d\b|(?:session|incident)\s*(?:id|#|:)))')


def validate_policy(retention, thresholds, absolute, proportional):
    if type(retention) is not int or not 2 <= retention <= 365:
        raise ValueError('retention must be between 2 and 365 scans')
    if (len(thresholds) != 4 or any(type(x) is not int or x <= 0 for x in thresholds)
            or any(a >= b for a, b in zip(thresholds, thresholds[1:]))):
        raise ValueError('body thresholds must be four positive, strictly increasing integers')
    if any(type(x) not in (int, float) or not 0 < x <= 1e9 or not math.isfinite(x)
           for x in (absolute, proportional)):
        raise ValueError('rapid growth rates must be positive finite numbers up to 1e9')


def analyze(body):
    sample = body[:ANALYSIS_LIMIT]
    counts = Counter()
    for paragraph in re.split(r'\r?\n[ \t]*\r?\n', sample):
        normalized = ' '.join(unicodedata.normalize('NFKC', paragraph).casefold().split())
        if len(normalized) >= 40:
            counts[normalized] += 1
    return {'repeated_paragraphs': sum(n - 1 for n in counts.values()),
            'incident_like_lines': sum(bool(INCIDENT.search(line)) for line in sample.splitlines()),
            'sample_chars': len(sample), 'truncated': len(body) > len(sample)}


def compatible(a, b):
    return a['scope'] == b['scope'] and set(a['roots']) == set(b['roots'])


def timestamp(value):
    return datetime.fromisoformat(value)


def comparison(current, prior, before, after, reason=None):
    days = None if reason else (timestamp(after) - timestamp(before)).total_seconds() / 86400
    growth = {}
    for metric in METRICS:
        old, new = prior.get(metric), current.get(metric)
        delta = None if reason or old is None or new is None else new - old
        pct = None if delta is None or not old else 100 * delta / old
        growth[metric] = dict(before=old, after=new, delta=delta, percent=pct,
                              per_day=delta / days if delta is not None and days is not None and days > 0 else None,
                              percent_per_day=pct / days if pct is not None and days is not None and days > 0 else None,
                              reason=reason or ('unknown_measurement' if delta is None else
                                               'zero_baseline' if not old else None),
                              rate_reason=reason or ('unknown_measurement' if delta is None else
                                                    'nonpositive_elapsed' if days is not None and days <= 0 else None))
    return days, growth


def assess(row, growth, thresholds, absolute, proportional):
    chars = row['body_chars']
    index = bisect_right(thresholds, chars) if chars is not None else -1
    flags = []

    def flag(code, **values):
        flags.append(dict(code=code, explanation=FLAG_EXPLANATIONS[code], **values))

    if index > 0:
        flag('size_band', body_chars=chars, lower_bound=thresholds[index - 1])
    body = growth['body_chars']
    if body['per_day'] is not None and body['per_day'] >= absolute:
        flag('rapid_absolute_growth', chars_per_day=body['per_day'], threshold=absolute)
    if body['percent_per_day'] is not None and body['percent_per_day'] >= proportional:
        flag('rapid_proportional_growth', percent_per_day=body['percent_per_day'], threshold=proportional)
    heuristics = row.get('analysis') or {}
    for code in ('repeated_paragraphs', 'incident_like_lines'):
        if heuristics.get(code, 0):
            flag(code, count=heuristics[code], sampled_chars=heuristics['sample_chars'],
                 truncated=heuristics['truncated'])
    main = growth['main_bytes']['delta']
    support = growth['supporting_bytes']['delta']
    if (body['delta'] is not None and body['delta'] > 0 and main is not None
            and support is not None and main >= 1000 and main >= 4 * max(0, support)):
        flag('main_dominates_growth', main_delta_bytes=main, support_delta_bytes=support,
             body_delta_chars=body['delta'], min_main_bytes=1000, ratio=4)
    candidate = index >= 2 or any(f['code'] != 'size_band' for f in flags)
    return dict(band=BANDS[index] if index >= 0 else 'unknown', band_index=index,
                candidate=candidate, flags=flags, analysis_available=bool(heuristics))


def snapshot_info(scan):
    if scan is None:
        return None
    info = {key: scan[key] for key in ('scan_id', 'observed_at', 'status', 'coverage', 'roots', 'scope', 'errors')}
    info['age_seconds'] = (datetime.now(timezone.utc) - timestamp(info['observed_at'])).total_seconds()
    return info


def build(latest, previous, history, thresholds, absolute, proportional):
    reason = ('incomplete_observation' if latest['status'] != 'complete' else
              'insufficient_history' if previous is None else
              'incompatible_scope' if not compatible(latest, previous) else None)
    old = {row['id']: row for row in previous['skills']} if previous else {}
    rows = []
    for skill in latest['skills']:
        prior = old.pop(skill['id'], None)
        change = ('unknown' if reason else 'newly_observed' if prior is None else
                  'unchanged' if prior['package_digest'] == skill['package_digest'] else 'changed')
        days, growth = comparison(skill, prior or {}, previous['observed_at'] if previous else None,
                                  latest['observed_at'], reason or ('newly_observed' if prior is None else None))
        rows.append(dict(**skill, change=change, elapsed_days=days, growth=growth,
                         **assess(skill, growth, thresholds, absolute, proportional)))
    candidates = sorted((r for r in rows if r['candidate']),
                        key=lambda r: (-r['band_index'], -len(r['flags']), -(r['body_chars'] or 0), r['path'], r['id']))
    baseline = latest if latest['status'] == 'complete' else latest['last_complete']
    return {'status': latest['status'], 'latest_attempt': snapshot_info(latest),
            'last_complete': snapshot_info(baseline), 'comparison_base': snapshot_info(previous),
            'comparison_limit': reason, 'locations': rows, 'candidates': candidates,
            'no_longer_observed': [] if reason else list(old.values()), 'history': history,
            'flag_explanations': FLAG_EXPLANATIONS,
            'thresholds': thresholds, 'rapid_chars_per_day': absolute, 'rapid_percent_per_day': proportional}


def render(report):
    if 'latest_attempt' not in report:
        return f"Maintenance: {report['status']}; {report.get('error', 'no stored observations')}"
    lines = [f"Maintenance (advisory): {report['status']}"]
    for key in ('latest_attempt', 'last_complete', 'comparison_base'):
        s = report[key]
        lines.append(f"{key}: " + (f"scan {s['scan_id']} at {s['observed_at']}; {s['coverage']}; "
                                   f"age {s['age_seconds']:.0f}s; roots {ascii(s['roots'])}" if s else 'unavailable'))
        if s:
            lines.extend(f"  {ascii(e['path'])}: {e['reason']}" for e in s['errors'])
    lines.append(f"Comparison limit: {report['comparison_limit'] or 'none'}")
    lines.append('Ranked candidates: ' + (', '.join(ascii(r['path']) for r in report['candidates']) or 'none'))
    for row in report['locations']:
        lines.append(f"{ascii(row['path'])}: {row['band']}; {row['change']}; id={row['id']}")
        protection = '; '.join(f"{key}={row[key] if row[key] is not None else 'unknown'}"
                               for key in ('ownership', 'locked', 'pinned'))
        lines.append(f"  {protection}")
        if not row['analysis_available']:
            lines.append('  Text heuristics: unavailable')
        for metric, growth in row['growth'].items():
            lines.append(f"  {metric}: " + ', '.join(f'{k}={v if v is not None else "unavailable"}'
                                                      for k, v in growth.items()))
        for flag in row['flags']:
            lines.append(f"  {flag['code']}: " + ', '.join(f'{k}={v}' for k, v in flag.items() if k != 'code'))
    lines.extend(f"No longer observed: {ascii(r['path'])}" for r in report['no_longer_observed'])
    for entry in report['history']:
        message = entry.get('membership') or ', '.join(f'{m}={entry["location"][m]}' for m in METRICS
                                                        if 'location' in entry) or entry['coverage']
        lines.append(f"History: scan {entry['scan_id']} at {entry['observed_at']}; {entry['status']}; {message}")
    return '\n'.join(lines)
