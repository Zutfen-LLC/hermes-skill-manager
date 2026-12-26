"""Exact-host qualification, receipt preparation and one-use dispatch."""
import argparse
import contextlib
import os
from pathlib import Path
import re
import secrets
import stat
import socket
import subprocess
import time

import c2_live as a
from c2 import HERE, canonical, sha
import live_host as host_b   # campaign.py added the frozen Stage B directory

ROOT = Path('/home/zutfen/hsm-036-c2-eval-01')
STATE, ANCHOR = ROOT/'live-state', ROOT/'send-anchor-HSM-036-C2-EVAL-01'
FILES = ('c2_host.py', 'c2_live.py', 'c2_worker.py', 'test_c2_live.py')
PRIVATE_MARKERS = (b'sk-or-v1-', b'OPENROUTER_API_KEY=', b'-----BEGIN PRIVATE KEY-----',
                   b'<engram-evidence', b'/home/zutfen/.hermes/', b'<engram-recall')
REPO = 'Zutfen-LLC/hermes-skill-manager'


def github(*cmd, timeout=8):
    return a.parse(subprocess.check_output(['/usr/bin/gh', *cmd], timeout=timeout, stderr=subprocess.DEVNULL))


def verified_ci(ci, commit):
    groups = {'research-hsm-036': {'offline-verification'}, 'tests': {'standalone', 'hermes-integration'}}
    a.require(type(ci) is dict and type(ci.get('runs')) is list and len(ci['runs']) == 2 and
              all(type(i) is int and i > 0 for i in ci['runs']), 'CI identifiers')
    for i in ci['runs']:
        run = github('run', 'view', str(i), '-R', REPO, '--json', 'headSha,status,conclusion,name,event,jobs')
        names = groups.pop(run['name'], None)
        a.require(run['headSha'] == commit and run['status'] == 'completed' and run['conclusion'] == 'success'
                  and run['event'] == 'pull_request' and names is not None
                  and {j['name'] for j in run['jobs']} == names
                  and all(j['conclusion'] == 'success' for j in run['jobs']), 'CI provenance')
    pr = github('api', f'repos/{REPO}/pulls/{ci["pr"]}')
    a.require(pr['head']['sha'] == commit and pr['base']['sha'] == a.BASE
              and pr['draft'] is True and pr['state'] == 'open', 'PR provenance')


class RemoteAnchor:
    """External checkpoint: only the receipt and chained event digests go to GitHub."""
    def __init__(self, digest, ident=None, api=github):
        self.base = f'repos/{REPO}/issues'
        self.body = f'HSM-036-C2-EVAL-01 external dispatch witness (digests only).\n\nAdmission SHA-256: `{digest}`'
        self.api = api
        if ident is None:
            out = api('api', f'{self.base}/36/comments', '-X', 'POST', '-f', 'body='+self.body)
            ident = out['id']
        a.require(type(ident) is int and ident > 0, 'external witness handle')
        self.path = f'{self.base}/comments/{ident}'
        self.ident = ident
        self.readback(self.body)

    def readback(self, body):
        record = self.api('api', self.path)
        a.require(record['id'] == self.ident and record['body'] == body and
                  record['issue_url'].endswith(f'/{REPO}/issues/36'), 'external witness readback')

    def __call__(self, event):
        if event['type'] not in {'armed', 'attempt', 'terminal'}:
            return
        body = self.body + f"\n\n{event['seq']} {event['type']}: `{event['sha256']}`"
        self.readback(self.body)
        self.api('api', self.path, '-X', 'PATCH', '-f', 'body='+body)
        self.readback(body)
        self.body = body


def deployed(commit):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(HERE), *args])
    a.require(re.fullmatch(r'[0-9a-f]{40}', commit) and git('rev-parse', 'HEAD').decode().strip() == commit,
              'deployed head')
    a.require(not git('status', '--porcelain', '--untracked-files=all'), 'dirty deployed tree')
    subprocess.run(['git', '-C', str(HERE), 'merge-base', '--is-ancestor', a.BASE, commit], check=True)
    a.require(a.freeze.check() == a.FREEZE, 'workload drift')
    a.require(not git('diff', a.BASE, 'HEAD', '--', 'src', 'research',
                      *[f':!research/hsm-036/stage_c2/{f}' for f in FILES]), 'predecessor or frozen bytes changed')
    members = [HERE/f for f in FILES]
    members += [HERE.parent/'stage_c'/f for f in ('live_adapter.py', 'campaign.py', 'verify.py')]
    members += [HERE.parent/'stage_b'/f for f in ('live_host.py', 'live_worker.py', 'live_broker.py', 'stage_b.py')]
    hashes = {}
    for path in members:
        rel = path.relative_to(HERE.parents[2]).as_posix()
        raw = path.read_bytes()
        a.require(not path.is_symlink() and raw == git('show', f'{commit}:{rel}'), 'deployed file mismatch')
        hashes[rel] = sha(raw)
    hashes['git_tree'] = git('rev-parse', 'HEAD^{tree}').decode().strip()
    return hashes


@contextlib.contextmanager
def worker():
    argv = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
            '--setenv', 'HOME', '/nonexistent', '--setenv', 'PATH', '/usr/bin', '--ro-bind', '/usr', '/usr',
            '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev',
            '--tmpfs', '/work', '--chdir', '/work', '--ro-bind', str(HERE/'c2_worker.py'), '/app/worker.py',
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
    plan = a.f.schedule(a.f.cases()[0])
    with worker() as peer:
        for cell in plan:
            echo(peer, cell['id'])
    fresh()
    return dict(sha=commit, hashes=hashes, verdict='QUALIFIED_NOT_ARMED', boundary='ID-only offline bwrap worker')


OWNER_DIGESTS = {8095104435: '87f666bb078d651f595a17779bf5c8419b914374e5b5807c9724f2e70e31245c',
                 8094751140: 'a73f3c1f6b4a83af995544b02dd45d669694a24c9f74765277a3808ffc84940a'}


def verified_owner():
    for ident, digest in OWNER_DIGESTS.items():
        record = github('api', f'repos/{REPO}/issues/comments/{ident}')
        a.require(record['user']['login'] == 'ezutfen' and record['id'] == ident and
                  record['issue_url'].endswith(f'/{REPO}/issues/36') and
                  sha(record['body'].encode('utf-8')) == digest, 'owner decision changed')
    return {str(i): d for i, d in OWNER_DIGESTS.items()}


def witness_census(expected):
    raw = subprocess.check_output(['/usr/bin/gh', 'api', '--paginate',
                                   f'repos/{REPO}/issues/36/comments?per_page=100', '--jq',
                                   '.[]|select(.body|startswith("HSM-036-C2-EVAL-01 external dispatch witness (digests only)."))|.id'],
                                  timeout=20, stderr=subprocess.DEVNULL)
    matches = [int(line) for line in raw.splitlines()]
    a.require(matches == expected, 'duplicate, missing or used external witness')


def expected(commit):
    fresh()
    control = ROOT/'control'
    host_b.safe_dir(control)
    pinned = a.parse(host_b.read_private(control/'isolation.json'))
    ci = a.parse(host_b.read_private(control/'ci.json'))
    a.require(type(ci) is dict and set(ci) == {'pr', 'runs'} and type(ci['pr']) is int and ci['pr'] > 0
              and len(set(ci['runs'])) == 2, 'CI receipt shape')
    verified_ci(ci, commit)
    a.require(pinned == qualify(commit), 'persisted isolation differs from fresh probe')
    owner = verified_owner()
    route = host_b.public_route(time.monotonic()+15)
    meta = host_b.CREDENTIAL_SOURCE.lstat()
    a.require(stat.S_ISREG(meta.st_mode) and meta.st_uid == os.getuid() and not meta.st_mode & 0o077
              and meta.st_nlink == 1 and host_b.CREDENTIAL_SOURCE == host_b.CREDENTIAL_SOURCE.resolve(), 'credential custody')
    return dict(adapter=commit, isolation=pinned, route=route, owner_comments=owner, ci=ci,
                custody='designated host-only Stage B credential custodian')


def transport(key, payload, cutoff, refusal, *, https=host_b.https, connection=host_b.HTTPSConnection):
    status = None
    post_started = False

    class CapturedConnection(connection):
        def request(self, *args, **kwargs):
            nonlocal post_started
            post_started = True
            return super().request(*args, **kwargs)

    def capture(*args):
        nonlocal status
        status, raw = https(*args, connect=CapturedConnection)
        return status, raw

    reply, error = host_b.transport(key, payload, cutoff, http=capture)
    if error == 'privacy' or (reply is not None and any(m in canonical(reply) for m in PRIVATE_MARKERS)):
        refusal[0] += 1
        return None, 'privacy', status, post_started
    return reply, error, status, post_started


def external_body(digest, rows):
    body = f'HSM-036-C2-EVAL-01 external dispatch witness (digests only).\n\nAdmission SHA-256: `{digest}`'
    return body + ''.join(f"\n\n{r['seq']} {r['type']}: `{r['sha256']}`" for r in rows
                          if r['type'] in {'armed', 'attempt', 'terminal'})


def run(commit, digest):
    data = host_b.read_private(ROOT/'control/admission.json')
    binding = expected(commit)
    a.validate(data, digest, binding, int(time.time()))
    host_b.safe_dir(ROOT/'evidence')
    bundle = ROOT/'evidence/live-result'
    a.require(not os.path.lexists(bundle) and not os.path.lexists(ROOT/'evidence/content-scan.json'),
              'evidence output already exists')
    anchor_id = a.parse(host_b.read_private(ROOT/'control/anchor-id.json'))
    witness_census([anchor_id])
    remote = RemoteAnchor(digest, anchor_id)
    with worker() as p:
        broker = a.Broker(STATE, ANCHOR, data, digest, binding, checkpoint=remote)
        key = None
        refusal = [0]
        try:
            key = host_b.get_key()

            for rid, _, _ in broker.panel.order:
                echo(p, rid)
                broker.dispatch(rid, lambda payload, cutoff: transport(key, payload, cutoff, refusal))
                if broker.panel.stopped:
                    break
        finally:
            report = broker.finish()
            ledger = (STATE/'ledger.jsonl').read_bytes()
            witness = (ANCHOR/'witness.txt').read_bytes()
            claim = (ANCHOR/'claim.json').read_bytes()
            a.require(a.replay(data, binding, claim, ledger, witness) == report, 'live replay drift')
            remote.readback(external_body(digest, broker.rows))
            outputs = {'external-witness.txt': (remote.body+'\n').encode(), 'admission.json': data, 'claim.json': claim, 'ledger.jsonl': ledger,
                       'witness.txt': witness, 'report.json': report}
            hits = sum(raw.count(m) for raw in outputs.values() for m in PRIVATE_MARKERS)
            key_hits = sum(raw.count(key) for raw in outputs.values()) if key is not None else 0
            a.immutable(ROOT/'evidence/content-scan.json', canonical({'marker_hits': hits, 'credential_hits': key_hits,
                                                                     'credential_match_tested': key is not None,
                                                                     'refused_replies': refusal[0]}))
            a.require(not hits and not key_hits, 'private evidence scan')
            bundle.mkdir(mode=0o700)
            for name, raw in outputs.items():
                a.immutable(bundle/name, raw)
            print(a.parse(report)['outcome'])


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
            witness_census([])
            binding = expected(args.commit)
            data = canonical(a.admission(binding, int(time.time()), secrets.token_hex(16)))
            a.immutable(ROOT/'control/admission.json', data)
            digest = sha(data)
            remote = RemoteAnchor(digest)
            a.immutable(ROOT/'control/anchor-id.json', canonical(remote.ident))
            print(digest)
        else:
            run(args.commit, args.digest)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, subprocess.SubprocessError):
        print('Stage C2 refused; inspect only sanitized checkpoint evidence.')
        raise SystemExit(2) from None


if __name__ == '__main__':
    main()
