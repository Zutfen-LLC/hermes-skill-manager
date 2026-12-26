"""Exact-host qualification, receipt preparation and one-use dispatch."""
import argparse
import contextlib
import os
from pathlib import Path
import re
import socket
import subprocess
import time

import live_adapter as a
from oracle import HERE, canonical, sha
import live_host as host_b   # campaign.py added the frozen Stage B directory

ROOT = Path('/home/zutfen/hsm-036-c-live-20261226')
STATE, ANCHOR = ROOT/'live-state', ROOT/'send-anchor-HSM-036-C-EVAL-01'
FILES = ('c_live_host.py', 'live_adapter.py', 'live_worker.py', 'verify.py')
PRIVATE_MARKERS = (b'sk-or-v1-', b'OPENROUTER_API_KEY=', b'-----BEGIN PRIVATE KEY-----',
                   b'<engram-evidence', b'/home/zutfen/.hermes/', b'<engram-recall')


def deployed(commit):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(HERE), *args])
    a.require(re.fullmatch(r'[0-9a-f]{40}', commit) and git('rev-parse', 'HEAD').decode().strip() == commit,
              'deployed head')
    a.require(not git('status', '--porcelain', '--untracked-files=all'), 'dirty deployed tree')
    subprocess.run(['git', '-C', str(HERE), 'merge-base', '--is-ancestor', a.PREPARATION, commit], check=True)
    a.frozen()
    members = [HERE/f for f in FILES] + [HERE.parent/'stage_b'/f for f in ('live_host.py', 'live_worker.py',
                                                                        'live_broker.py', 'stage_b.py')]
    hashes = {}
    repo = HERE.parents[2]
    for path in members:
        rel = path.relative_to(repo).as_posix()
        raw = path.read_bytes()
        a.require(not path.is_symlink() and raw == git('show', f'{commit}:{rel}'), 'deployed file mismatch')
        hashes[rel] = sha(raw)
    # Includes inherited provider config, fixtures and all code used by c.request.
    from verify import PREDECESSOR
    predecessor = HERE/'PREDECESSORS.sha256'
    a.require(sha(predecessor.read_bytes()) == PREDECESSOR, 'predecessor manifest drift')
    for line in predecessor.read_text().splitlines():
        digest, rel = line.split('  ', 1)
        path = repo/rel
        a.require(not path.is_symlink() and sha(path.read_bytes()) == digest, 'predecessor drift')
    return hashes


@contextlib.contextmanager
def worker():
    argv = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
            '--setenv', 'HOME', '/nonexistent', '--setenv', 'PATH', '/usr/bin', '--ro-bind', '/usr', '/usr',
            '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev',
            '--tmpfs', '/work', '--chdir', '/work', '--ro-bind', str(HERE/'live_worker.py'), '/app/worker.py',
            '--ro-bind', str(HERE.parent/'stage_b/live_worker.py'), '/app/isolation_probe.py', '--',
            '/usr/bin/python3', '-IB', '/app/worker.py']
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={'PATH': '/usr/bin'}, close_fds=True) as p:
        try:
            a.require(host_b.line(p.stdout) == b'ISOLATION_READY\n', 'isolation probe')
            yield p
            p.stdin.write(b'STOP\n')
            p.stdin.flush()
            a.require(p.wait(timeout=4) == 0, 'worker shutdown')
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=4)


def echo(peer, rid):
    line = rid.encode('ascii') + b'\n'
    peer.stdin.write(line)
    peer.stdin.flush()
    a.require(host_b.line(peer.stdout) == b'/experiment/chat ' + line, 'worker protocol')


def fresh():
    a.require(socket.gethostname() == 'hermes', 'wrong host')
    host_b.safe_dir(ROOT)
    a.require(not os.path.lexists(STATE) and not os.path.lexists(ANCHOR), 'campaign already used or interrupted')


def qualify(commit):
    fresh()
    hashes = deployed(commit)
    plan = a.c.schedule(a.frozen()[0])
    with worker() as p:
        for rid, _, _ in plan:
            echo(p, rid)
    # No credential content was read, and no transport is called here.
    fresh()
    return a.isolation_record(commit, hashes)


def expected(commit):
    fresh()
    hashes = deployed(commit)
    control = ROOT/'control'
    host_b.safe_dir(control)
    isolation = a.c.b.parse(host_b.read_private(control/'isolation.json'))
    ci = a.c.b.parse(host_b.read_private(control/'ci.json'))
    route = host_b.public_route(time.monotonic()+15)
    return a.admission(commit, hashes, route, isolation, ci)


def run(commit, digest):
    data = host_b.read_private(ROOT/'control/admission.json')
    a.require(sha(data) == digest, 'external receipt identity')
    receipt = expected(commit)
    a.require(data == canonical(receipt), 'receipt mismatch')
    with worker() as p:
        broker = a.Broker(STATE, ANCHOR, data, digest, receipt)
        key = None
        refused = 0
        try:
            key = host_b.get_key()

            def transport(payload, cutoff):
                nonlocal refused
                reply, error = host_b.transport(key, payload, cutoff)
                if error == 'privacy' or (reply is not None and any(m in canonical(reply) for m in PRIVATE_MARKERS)):
                    refused += 1
                    return None, 'privacy'
                return reply, error

            for rid, _, _ in broker.panel.order:
                echo(p, rid)
                broker.dispatch(rid, transport)
                if broker.panel.stopped:
                    break
        finally:
            report = broker.finish()
            ledger = (STATE/'ledger.jsonl').read_bytes()
            witness = (ANCHOR/'witness.txt').read_bytes()
            claim = (ANCHOR/'claim.json').read_bytes()
            a.require(a.replay(data, receipt, claim, ledger, witness) == report, 'live replay drift')
            outputs = {'admission.json': data, 'claim.json': claim, 'ledger.jsonl': ledger,
                       'witness.txt': witness, 'report.json': report}
            hits = sum(raw.count(m) for raw in outputs.values() for m in PRIVATE_MARKERS)
            key_hits = sum(raw.count(key) for raw in outputs.values()) if key is not None else 0
            a.immutable(ROOT/'evidence/content-scan.json', canonical({'marker_hits': hits, 'credential_hits': key_hits,
                                                                     'credential_match_tested': key is not None,
                                                                     'refused_replies': refused}))
            a.require(not hits and not key_hits, 'private evidence scan')
            bundle = ROOT/'evidence/live-result'
            bundle.mkdir(mode=0o700)
            for name, raw in outputs.items():
                a.immutable(bundle/name, raw)
            print(a.c.b.parse(report)['outcome'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('qualify', 'prepare', 'arm'))
    parser.add_argument('--commit', required=True)
    parser.add_argument('--digest')
    args = parser.parse_args()
    try:
        if args.action == 'qualify':
            print(canonical(qualify(args.commit)).decode(), end='')
        elif args.action == 'prepare':
            data = canonical(expected(args.commit))
            a.immutable(ROOT/'control/admission.json', data)
            print(sha(data))
        else:
            run(args.commit, args.digest)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, subprocess.SubprocessError):
        print('Stage C refused; inspect only sanitized checkpoint evidence.')
        raise SystemExit(2) from None


if __name__ == '__main__':
    main()
