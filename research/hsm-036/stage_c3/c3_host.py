"""Host-only C3 qualification and a fail-closed live entry point."""
import argparse
import contextlib
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import time

import c3_live as a
from evaluator import HERE, canonical, sha
from c2_host import github, host_b, transport as inherited_transport, PRIVATE_MARKERS, REPO

ORIGINAL = Path('/home/zutfen/hsm-036-c3-eval-01')
ROOT = Path('/home/zutfen/hsm-036-c3-eval-01-amend')
STATE, ANCHOR = ROOT/'live-state', ORIGINAL/'send-anchor-HSM-036-C3-EVAL-01'
OLDER = (ORIGINAL, Path('/home/zutfen/hsm-036-c3-prep-01'))
FILES = ('c3_host.py', 'c3_live.py', 'c3_worker.py', 'test_c3_adapter.py')


def verified_ci(ci, commit, base):
    groups = {'research-hsm-036': {'offline-verification'}, 'tests': {'standalone','hermes-integration'}}
    for ident in ci['runs']:
        run = github('run','view',str(ident),'-R',REPO,'--json','headSha,status,conclusion,name,event,jobs')
        jobs = groups.pop(run['name'], None)
        a.require(jobs is not None and {j['name'] for j in run['jobs']} == jobs
                  and all(j['conclusion'] == 'success' for j in run['jobs'])
                  and (run['headSha'],run['status'],run['conclusion'],run['event']) ==
                      (commit,'completed','success','pull_request'), 'CI provenance')
    pr = github('api',f'repos/{REPO}/pulls/{ci["pr"]}')
    a.require(not groups and pr['head']['sha'] == commit and pr['base']['sha'] == base
              and pr['state'] == 'open' and pr['draft'] is True, 'PR provenance')


class RemoteAnchor:
    """External checkpoint: only the receipt and chained event digests go to GitHub."""
    def __init__(self, digest, ident=None, api=github):
        self.base = f'repos/{REPO}/issues'
        self.body = f'HSM-036-C3-EVAL-01 external dispatch witness (digests only).\n\nAdmission SHA-256: `{digest}`'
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
    for ancestor in (a.BASE, a.INFRA):
        subprocess.run(['git', '-C', str(HERE), 'merge-base', '--is-ancestor', ancestor, commit], check=True)
    for merge, reviewed in ((a.BASE,a.REVIEWED), (a.INFRA,a.INFRA_REVIEWED)):
        a.require(git('rev-parse',f'{merge}^2').decode().strip() == reviewed and
                  git('rev-parse',f'{merge}^{{tree}}') == git('rev-parse',f'{reviewed}^{{tree}}'),
                  'merge/reviewed identity')
    a.require(sha((HERE/'results/WORKLOAD.json').read_bytes()) == a.FREEZE, 'workload drift')
    a.r.manifests()
    a.require(not git('diff', a.BASE, 'HEAD', '--', 'src', 'research',
                      *[f':!research/hsm-036/stage_c3/{f}' for f in (*FILES, 'ADAPTER.md')]), 'predecessor or frozen bytes changed')
    members = [HERE/f for f in FILES]
    members += [HERE.parent/'stage_c2'/f for f in ('c2_live.py','c2_host.py','c2.py','decision.py')]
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
            '--tmpfs', '/work', '--chdir', '/work', '--ro-bind', str(HERE/'c3_worker.py'), '/app/worker.py',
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
    host_b.safe_dir(ORIGINAL)
    a.require(not os.path.lexists(STATE) and not os.path.lexists(ANCHOR), 'campaign already used or interrupted')
    for root in (*OLDER, ROOT):
        paths = ['live-state', 'send-anchor-HSM-036-C3-EVAL-01', 'evidence/live-result', 'evidence/content-scan.json']
        if root != ROOT:
            paths += ['control/admission.json', 'control/anchor-id.json']
        a.require(not any(os.path.lexists(root/name) for name in paths), 'prior campaign state')


def qualify(commit):
    fresh()
    hashes = deployed(commit)
    plan = a.r.schedule(a.r.panel()[0])
    with worker() as peer:
        for cell in plan:
            echo(peer, cell['id'])
    fresh()
    return dict(sha=commit, hashes=hashes, verdict='ISOLATION_VERIFIED_NOT_ARMED',
                boundary='ID-only offline bwrap worker', custody_metadata_verified=verify_custody())


def verify_custody():
    """Prove file metadata on the designated host without opening key bytes."""
    a.require(socket.gethostname() == 'hermes', 'wrong custody host')
    meta = host_b.CREDENTIAL_SOURCE.lstat()
    a.require(stat.S_ISREG(meta.st_mode) and meta.st_uid == os.getuid() and not meta.st_mode & 0o077
              and meta.st_nlink == 1 and host_b.CREDENTIAL_SOURCE == host_b.CREDENTIAL_SOURCE.resolve(),
              'credential custody')
    return True


def verified_owner():
    for ident, digest in a.OWNER_DIGESTS.items():
        record = github('api', f'repos/{REPO}/issues/comments/{ident}')
        a.require(record['user']['login'] == 'ezutfen' and record['id'] == int(ident) and
                  record['issue_url'].endswith(f'/{REPO}/issues/36') and
                  sha(record['body'].encode('utf-8')) == digest, 'owner decision changed')
    return dict(a.OWNER_DIGESTS)


def witness_census(expected):
    raw = subprocess.check_output(['/usr/bin/gh', 'api', '--paginate',
                                   f'repos/{REPO}/issues/36/comments?per_page=100', '--jq',
                                   '.[]|select(.body|startswith("HSM-036-C3-EVAL-01 external dispatch witness (digests only)."))|.id'],
                                  timeout=20, stderr=subprocess.DEVNULL)
    matches = [int(line) for line in raw.splitlines()]
    a.require(matches == expected, 'duplicate, missing or used external witness')


def expected(commit, route):
    fresh()
    control = ROOT/'control'
    host_b.safe_dir(control)
    pinned = a.parse(host_b.read_private(control/'isolation.json'))
    ci = a.parse(host_b.read_private(control/'ci.json'))
    a.require(type(ci) is dict and set(ci) == {'pr', 'runs'} and type(ci['pr']) is int and ci['pr'] > 0
              and len(set(ci['runs'])) == 2, 'CI receipt shape')
    verified_ci(ci, commit, a.INFRA)
    a.require(pinned == qualify(commit), 'persisted isolation differs from fresh probe')
    owner = verified_owner()
    return dict(adapter=commit, isolation=pinned, route=route, owner_comments=owner, ci=ci,
                custody='designated host-only Stage B credential custodian')


def external_body(digest, rows):
    body = f'HSM-036-C3-EVAL-01 external dispatch witness (digests only).\n\nAdmission SHA-256: `{digest}`'
    return body + ''.join(f"\n\n{r['seq']} {r['type']}: `{r['sha256']}`" for r in rows
                          if r['type'] in {'armed', 'attempt', 'terminal'})


def transport(key, payload, cutoff, refusal, *, https=host_b.https, connection=host_b.HTTPSConnection):
    started = time.monotonic()
    raw = None

    def capture(*args, **kwargs):
        nonlocal raw
        status, body = https(*args, **kwargs)
        if status == 200:
            raw = body
        return status, body

    reply, error, status, post = inherited_transport(key, payload, cutoff, refusal, https=capture,
                                                    connection=connection)
    if raw is None or error not in (None, 'usage'):
        return reply, error, status, post

    def unique(pairs):
        obj = dict(pairs)
        a.require(len(obj) == len(pairs), 'duplicate supplier key')
        return obj

    try:
        obj = json.loads(raw, parse_float=Decimal, object_pairs_hook=unique)
        usage = obj['usage']
        cache = usage.get('prompt_tokens_details')
        charge = usage.get('cost_details', {})
        invalid = (error == 'usage' or type(charge) is not dict or bool(charge.get('server_tool_cost')) or
                   bool(usage.get('deferred_tools_details')) or
                   (cache is not None and (type(cache) is not dict or
                    type(cache.get('cached_tokens')) is not int or
                    ('cache_write_tokens' in cache and type(cache['cache_write_tokens']) is not int))))
        if not invalid:
            return reply, error, status, post
        # Keep only allowlisted identity and numeric counters if the inherited
        # sanitizer rejected billing. Never return malformed fields or text.
        reduced = {k: obj.get(k) if type(obj.get(k)) is str else None
                   for k in ('model','provider','service_tier','id')}
        nums = {k: usage.get(k) if type(usage.get(k)) in (int,bool) else None
                for k in ('prompt_tokens','completion_tokens','total_tokens','is_byok')}
        details = usage.get('completion_tokens_details')
        token = details.get('reasoning_tokens') if type(details) is dict else None
        nums['completion_tokens_details'] = {'reasoning_tokens':token if type(token) is int else None}
        reduced['usage'] = nums
        elapsed = round(time.monotonic()-started, 6)
        reply, rejected = host_b.clean_response(200, canonical(reduced), elapsed, key)
        if rejected == 'privacy' or (reply is not None and any(m in canonical(reply) for m in PRIVATE_MARKERS)):
            refusal[0] += 1
            return None, 'privacy', status, post
        if reply is None:
            return None, 'usage', status, post
        amount = usage.get('cost')
        if type(amount) in (int,Decimal) and (type(amount) is int or amount.is_finite()) and 0 <= amount <= 1_000_000:
            reply['reported_usd'] = str(amount)
        reply['billing_invalid'] = True
        return reply, None, status, post
    except (KeyError, TypeError, ValueError, OSError, AttributeError, ArithmeticError, RecursionError):
        return reply, 'usage', status, post


def run(commit, digest, route):
    data = host_b.read_private(ROOT/'control/admission.json')
    binding = expected(commit, route)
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


def action(args):
    if args.action == 'qualify':
        print(canonical(qualify(args.commit)).decode(), end='')
        return
    fresh()
    a.require(verified_owner() == a.OWNER_DIGESTS, 'owner decision binding')
    route = host_b.public_route(time.monotonic()+15)
    a.require((route['price_in'],route['price_out']) == (98,294), 'exact route price drift')

    if args.action == 'prepare':
        witness_census([])
        binding = expected(args.commit, route)
        # Preflight the complete frozen panel before issuing a live receipt.
        a.Panel({'binding': binding})
        data = canonical(a.admission(binding, int(time.time()), secrets.token_hex(16)))
        a.immutable(ROOT/'control/admission.json', data)
        digest = sha(data)
        remote = RemoteAnchor(digest)
        witness_census([remote.ident])
        a.immutable(ROOT/'control/anchor-id.json', canonical(remote.ident))
        print(digest)
    else:
        run(args.commit, args.digest, route)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('qualify', 'prepare', 'arm'))
    parser.add_argument('--commit', required=True)
    parser.add_argument('--digest')
    try:
        action(parser.parse_args())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError, subprocess.SubprocessError):
        print('C3 refused; inspect sanitized checkpoint evidence. No retry.')
        raise SystemExit(2) from None


if __name__ == '__main__':
    main()
