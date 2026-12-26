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


if __name__ == '__main__':
    main()
