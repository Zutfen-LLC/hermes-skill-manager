"""Read retained synthetic decisions only. No campaign driver invocation."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PREV = HERE.parent / 'hsm-034'
sys.path.insert(0, str(PREV / 'experiment'))
import harness as H
import execute


def replay(name, fixture):
    _, blocks, sections, _, _ = H.parsed(name, fixture['files'])
    decisions = H.pipeline_d.classify(blocks, sections)
    record = json.loads((H.HERE / 'raw_rec01' / f'REC01.H.{name}.json').read_bytes())
    payload = H.extract_json(record['content']) if record['ok'] else None
    if payload is None:
        legacy = execute.d_floor_candidate(name, fixture, decisions, 'floor')
    else:
        legacy, _ = execute.apply_h_corrected(name, fixture, decisions, payload)
    return legacy, tuple(sorted(legacy.get('relocate', {}).items()))
