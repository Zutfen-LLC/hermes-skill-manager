"""Stage B's sandbox peer: a closed request-ID protocol, no agent runtime."""
import os
import re
import socket
import sys
from pathlib import Path


def probe():
    # The namespace has only explicit system, interpreter and this file mounts.
    assert set(os.environ) <= {'HOME', 'PATH', 'LANG', 'LC_CTYPE', 'PWD'}
    assert not Path('/home').exists() and not Path('/run').exists() and not Path('/sys').exists()
    assert not Path('/work/.hermes').exists() and not Path('/work/.env').exists()
    assert [line.split(':')[0].strip() for line in Path('/proc/net/dev').read_text().splitlines()[2:]] == ['lo']
    try:
        with socket.socket() as s:
            s.settimeout(0.25)
            s.connect(('192.0.2.1', 443))
    except OSError:
        pass
    else:
        raise RuntimeError('external socket unexpectedly connected')
    return b'ISOLATION_READY\n'


def main():
    sys.stdout.buffer.write(probe())
    sys.stdout.buffer.flush()
    for row in iter(lambda: sys.stdin.buffer.readline(128), b''):
        if row == b'STOP\n':
            return
        if not re.fullmatch(rb'HSM036B\.[A-D]\.(?:s0[1-4]|h0[1-3])\.[12]\n', row):
            raise SystemExit(2)
        sys.stdout.buffer.write(b'/experiment/chat ' + row)
        sys.stdout.buffer.flush()


if __name__ == '__main__':
    main()
