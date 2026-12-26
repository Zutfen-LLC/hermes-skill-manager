"""Verify Stage B without accessing a credential, socket, or live transport."""
import io
from contextlib import redirect_stdout
import json
from pathlib import Path
import subprocess
import sys


from build_panel import build
import diagnose_rec01
import stage_b

LIVE_RESULT_HASHES = {
    'admission.json': 'db0a5cccf9d2449884dbf75e57ecf0d5c71f72625b33991b234559737b0fc4ea',
    'claim.json': '6f5d7ab6c9859d69364ebf6687ea8dc5bd947199115f37363148979790ece1c0',
    'ledger.jsonl': '0062d10d3e9adf98dfd95c6e1d40ea16a31c7e7dcc7bb76fd1807590d591ee8c',
    'report.json': 'bc3ee8460ff5064b5076d6ef26be1e223961511604155fbf9b99375bed31af10',
    'witness.txt': '6ea29a1b17b8848e2951561e7a5af7c98d7166db9e04f17b7a367cce6a899391',
}


def verify_live_result(evidence):
    from live_broker import replay
    if (evidence.is_symlink() or not evidence.is_dir() or
            {p.name for p in evidence.iterdir()} != LIVE_RESULT_HASHES.keys() or
            any(p.is_symlink() or not p.is_file() for p in evidence.iterdir())):
        raise ValueError('live evidence membership')
    data = {name: (evidence / name).read_bytes() for name in LIVE_RESULT_HASHES}
    if {name: stage_b.sha(raw) for name, raw in data.items()} != LIVE_RESULT_HASHES:
        raise ValueError('live evidence hash differs')
    receipt = stage_b.parse(data['admission.json'])
    if receipt.get('mode') != 'live':
        raise ValueError('mock result cannot be live evidence')
    regenerated = replay(data['ledger.jsonl'], data['witness.txt'], receipt, data['claim.json'])
    if regenerated != data['report.json']:
        raise ValueError('live report replay differs')


def main():
    here = Path(__file__).resolve().parent
    panel_bytes = (json.dumps(build(), ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()
    stage_b.load()
    if panel_bytes != (here / 'panel.json').read_bytes():
        raise ValueError('panel generator changed frozen bytes')
    report = io.StringIO()
    with redirect_stdout(report):
        diagnose_rec01.main()
    if report.getvalue().encode() != (here / 'rec01-table.md').read_bytes():
        raise ValueError('offline REC01 diagnostic table differs')
    subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v', 'test_stage_b'], cwd=here, check=True)
    print('Stage B: frozen synthetic panel, REC01 diagnostic and mock ledger/report replay verified; no dispatch path.')
    subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v', 'test_live_broker'], cwd=here, check=True)
    verify_live_result(here / 'live-result')
    print('Stage B: live campaign evidence replay verified byte-for-byte.')


if __name__ == '__main__':
    main()
