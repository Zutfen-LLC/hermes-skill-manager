"""Host-only Stage B launcher. No Hermes agent, controller endpoint, or retries."""
import argparse
import contextlib
import ctypes
from decimal import Decimal
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import resource
import select
import signal
import socket
import stat
import subprocess
import time

import live_broker as g
import stage_b as b

HERE = Path(__file__).resolve().parent
HOST_ROOT = Path('/home/zutfen/hsm-036-b-live-r2-20261226')
CREDENTIAL_SOURCE = Path('/home/zutfen/.hermes/.env')
OPENROUTER = 'openrouter.ai'
MAX_BYTES = 2 * 1024 * 1024
MAP = {'account': 'account-readback.json', 'isolation': 'isolation-readback.json', 'ci': 'runner-ci.json'}


def file_hashes():
    return {x: b.sha((HERE / x).read_bytes()) for x in g.FILES}


def deployed(commit):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(HERE), *args], stderr=subprocess.DEVNULL)
    g.require(git('rev-parse', 'HEAD').decode().strip() == commit, 'wrong deployed head')
    g.require(not git('status', '--porcelain', '--untracked-files=all').strip(), 'uncommitted deployed tree')
    subprocess.run(['git', '-C', str(HERE), 'merge-base', '--is-ancestor', g.START, commit], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    hashes = file_hashes()
    for f, sha in hashes.items():
        g.require(sha == b.sha(git('show', f'{commit}:research/hsm-036/stage_b/{f}')), 'deployed file drift')
    return hashes


def read_private(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        attrs = os.fstat(f.fileno())
        g.require(stat.S_ISREG(attrs.st_mode) and attrs.st_uid == os.getuid() and not attrs.st_mode & 0o077
                  and attrs.st_nlink == 1 and attrs.st_size <= MAX_BYTES, 'unsafe private file')
        return f.read(MAX_BYTES + 1)


def safe_dir(path):
    attrs = path.lstat()
    g.require(stat.S_ISDIR(attrs.st_mode) and attrs.st_uid == os.getuid() and not attrs.st_mode & 0o077
              and path == path.resolve(), 'unsafe host custody directory')


def validate_reads(admission, control):
    pf = admission['preflight']
    records = {}
    for k, f in MAP.items():
        raw = read_private(control / f)
        g.require(b.sha(raw) == pf[k + '_evidence_sha256'], 'preflight artifact drift')
        records[k] = b.parse(raw)
    a = records['account']
    g.require(type(a) is dict and set(a) == {'source', 'checked_at_s', 'model', 'provider', 'checks'}
              and a['source'] == 'authenticated effective OpenRouter settings readback'
              and a['checked_at_s'] == pf['observed_at_s'] and a['model'] == b.MODEL and a['provider'] == b.TAG
              and a['checks'] == pf['account'], 'account readback missing effective settings')
    i = records['isolation']
    g.require(i == isolation_record(admission['runner_sha'], admission['file_sha256']), 'isolation binding')
    ci = records['ci']
    g.require(type(ci) is dict and ci.get('head_sha') == admission['runner_sha'] and ci.get('jobs') == {
              'offline-verification': 'success', 'standalone': 'success', 'hermes-integration': 'success'},
              'exact-head CI binding')


def child():
    return subprocess.Popen(['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
                             '--setenv', 'HOME', '/nonexistent', '--setenv', 'PATH', '/usr/bin',
                             '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
                             '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev',
                             '--tmpfs', '/work', '--chdir', '/work', '--ro-bind', str(HERE / 'live_worker.py'),
                             '/app/worker.py', '--', '/usr/bin/python3', '-IB', '/app/worker.py'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env={'PATH': '/usr/bin'}, close_fds=True)


def line(stream, timeout=4):
    fd = stream.fileno()
    end = time.monotonic() + timeout
    output = bytearray()
    while len(output) <= 120 and select.select([fd], [], [], max(0, end - time.monotonic()))[0]:
        chunk = os.read(fd, 1)
        if not chunk:
            break
        output += chunk
        if chunk == b'\n':
            return bytes(output)
    raise PermissionError('sandbox protocol length, EOF or deadline')


@contextlib.contextmanager
def sandbox():
    with child() as p:
        try:
            if p.stdout is None or p.stdin is None:
                raise PermissionError('worker pipe missing')
            g.require(line(p.stdout) == b'ISOLATION_READY\n', 'isolation probe')
            yield p.stdin, p.stdout
            p.stdin.write(b'STOP\n')
            p.stdin.flush()
            g.require(p.wait(timeout=4) == 0, 'worker closeout')
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=4)


def isolation_record(commit, hashes):
    return {'head_sha': commit, 'file_sha256': hashes, 'state': 'QUALIFIED_NOT_ARMED',
            'probe': 'clear env, no Hermes/tools/memory/home mounts, loopback only, literal ID protocol'}


def qualify(commit):
    hashes = deployed(commit)
    with sandbox() as (stdin, stdout):
        rid = b.screen_ids()[0].encode()
        stdin.write(rid + b'\n')
        stdin.flush()
        g.require(line(stdout) == b'/experiment/chat ' + rid + b'\n', 'worker protocol')
    return isolation_record(commit, hashes)


@contextlib.contextmanager
def deadline_at(deadline):
    def alarm(_signum, _frame):
        raise TimeoutError('absolute request deadline')
    old = signal.signal(signal.SIGALRM, alarm)
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('absolute request deadline')
        signal.setitimer(signal.ITIMER_REAL, remaining)
        yield remaining
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def https(method, path, payload, headers, deadline, *, connect=HTTPSConnection):
    with deadline_at(deadline) as timeout:
        conn = connect(OPENROUTER, 443, timeout=timeout)
        try:
            conn.request(method, path, body=payload, headers=headers)
            response = conn.getresponse()
            raw = response.read(MAX_BYTES + 1)
            g.require(len(raw) <= MAX_BYTES, 'unexpected response size')
            return response.status, raw
        finally:
            conn.close()


def public_route(deadline, *, http=https):
    def get(path):
        status, raw = http('GET', path, None, {'Accept': 'application/json'}, deadline)
        g.require(status == 200, 'public route unavailable')
        return b.parse(raw)['data']
    def match(rows):
        return [r for r in rows if type(r) is dict and r.get('tag') == b.TAG]
    data = get(f'/api/v1/models/{b.MODEL}/endpoints')
    exact = match(data['endpoints'])
    zdr = match([r for r in get('/api/v1/endpoints/zdr') if r.get('model_id') == b.MODEL])
    g.require(len(exact) == len(zdr) == 1 and data['id'] == b.MODEL, 'public route ambiguity')
    e = exact[0]
    g.require(e['status'] == 0 and e['provider_name'] == b.PROVIDER and e['quantization'] == 'fp8'
              and e.get('service_tier') in (None, 'default') and zdr[0].get('safety_retention') is False
              and set(g.CAPABILITIES) <= set(e['supported_parameters']), 'required route or parameters unavailable')
    pricing = e['pricing']
    g.require(set(pricing) <= {'prompt', 'completion', 'input_cache_read', 'discount'} and pricing.get('discount', 0) == 0,
              'unexpected price component')
    rates = [Decimal(pricing[k]) * 10**9 for k in ('prompt', 'completion')]
    g.require(all(x.is_finite() and x == int(x) for x in rates), 'unexpected price precision')
    route = b.mock_route() | dict(zip(('price_in', 'price_out'), map(int, rates), strict=True))
    g.require(b.route_matches(route), 'price above frozen ceiling')
    g.require(Decimal(pricing.get('input_cache_read', '0')) == Decimal('0.0000000029'), 'unexpected cache price')
    return route


def get_key():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    g.require(ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) == 0, 'host broker dump guard')  # Linux PR_SET_DUMPABLE
    fd = os.open(CREDENTIAL_SOURCE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        attrs = os.fstat(f.fileno())
        g.require(stat.S_ISREG(attrs.st_mode) and attrs.st_uid == os.getuid() and not attrs.st_mode & 0o077
                  and attrs.st_nlink == 1 and attrs.st_size <= MAX_BYTES, 'unsafe credential source')
        rows = [line.split(b'=', 1)[1].strip().strip(b'\'"') for line in f
                if line.startswith(b'OPENROUTER_API_KEY=')]
    g.require(len(rows) == 1 and rows[0].startswith(b'sk-or-v1-') and rows[0].isascii()
              and all(32 < v < 127 for v in rows[0]), 'credential missing or invalid')
    return rows[0]


def clean_response(status, raw, elapsed, key):
    if key in raw:
        return None, 'privacy'
    if status != 200:
        return {'status': status, 'latency_s': elapsed, 'body': {}}, 'transport'

    def pairs(rows):
        out = dict(rows)
        if len(out) != len(rows):
            raise ValueError('duplicate JSON key')
        return out

    def bad(_):
        raise ValueError('nonfinite')
    try:
        original = json.loads(raw, parse_float=Decimal, object_pairs_hook=pairs, parse_constant=bad)
        if type(original) is not dict:
            return None, 'transport'
        # Closed envelope: do not persist headers, raw reasoning, provider
        # diagnostics, account IDs, arbitrary metadata, or returned tools.
        body = {k: original.get(k) for k in ('model', 'provider', 'service_tier', 'id')}
        for k, v in body.items():
            if type(v) is not str or not g.GEN.fullmatch(v.replace('/', ':')):
                body[k] = None
        if 'error' in original:
            body['error'] = True
        choices = original.get('choices')
        if type(choices) is list and len(choices) == 1 and type(choices[0]) is dict:
            c = choices[0]
            obj = {}
            for k in ('finish_reason', 'native_finish_reason'):
                v = c.get(k)
                obj[k] = v if type(v) is str and g.GEN.fullmatch(v) else None
            if 'error' in c:
                obj['error'] = True
            m = c.get('message')
            if type(m) is dict:
                content = m.get('content')
                obj['message'] = {'content': content if type(content) is str else None,
                                  'refusal': bool(m.get('refusal')), 'tool_calls': bool(m.get('tool_calls'))}
                if any(m.get(k) for k in ('annotations', 'images', 'audio')):
                    return None, 'privacy'
            body['choices'] = [obj]
        usage = original.get('usage')
        reported = None
        if type(usage) is dict:
            u = {k: usage.get(k) if type(usage.get(k)) in (int, bool) else None
                 for k in ('prompt_tokens', 'completion_tokens', 'total_tokens', 'is_byok')}
            details = usage.get('completion_tokens_details')
            u['completion_tokens_details'] = None if type(details) is not dict else {
                'reasoning_tokens': details.get('reasoning_tokens') if type(details.get('reasoning_tokens')) is int else None}
            prompt_details = usage.get('prompt_tokens_details')
            u['prompt_tokens_details'] = None if type(prompt_details) is not dict else {
                'cached_tokens': prompt_details.get('cached_tokens') if type(prompt_details.get('cached_tokens')) is int else None,
                'cache_write': bool(prompt_details.get('cache_write_tokens'))}
            c = usage.get('cost')
            if type(c) in (int, Decimal) and 0 <= c <= 1_000_000:
                reported, u['cost'] = str(c), float(c)
            cost_details = usage.get('cost_details', {})
            if type(cost_details) is not dict or cost_details.get('server_tool_cost') or usage.get('deferred_tools_details'):
                return None, 'usage'
            body['usage'] = u
        envelope = {'status': status, 'latency_s': elapsed, 'body': body, 'reported_usd': reported}
        if key in b.canonical(envelope):  # also checks an escaped secret decoded from JSON
            return None, 'privacy'
        return envelope, None
    except (ValueError, TypeError, OverflowError, RecursionError, ArithmeticError):
        return None, 'transport'


def transport(key, payload, deadline, *, http=https):
    start = time.monotonic()
    try:
        status, raw = http('POST', '/api/v1/chat/completions', payload,
                           {'Authorization': 'Bearer ' + key.decode('ascii'), 'Content-Type': 'application/json',
                            'Accept': 'application/json'}, deadline)
        return clean_response(status, raw, round(time.monotonic() - start, 6), key)
    except TimeoutError:
        return None, 'timeout'
    except (OSError, HTTPException):
        return None, 'transport'


def arm(commit, digest):
    g.require(socket.gethostname() == 'hermes', 'wrong execution host')
    control = HOST_ROOT / 'control'
    safe_dir(HOST_ROOT)
    safe_dir(control)
    state, anchor = HOST_ROOT / 'live-evidence', HOST_ROOT / 'independent-send-anchor'
    # Do not create a new namespace after any interruption. These are host-only,
    # persistent directories never mounted into the sandbox.
    g.require(not state.exists() and not anchor.exists(), 'campaign state already exists')
    hashes = deployed(commit)
    data = read_private(control / 'owner-admission.json')
    receipt = g.admission(data, digest, commit, hashes, int(time.time()))
    validate_reads(receipt, control)
    g.require(receipt['preflight']['route'] == public_route(time.monotonic() + 15), 'live anonymous route drift')
    with sandbox() as (stdin, stdout):
        state.mkdir(mode=0o700)
        anchor.mkdir(mode=0o700)
        broker = g.Broker(state, anchor)
        broker.start(data, digest, commit, hashes, int(time.time()))
        try:
            key = get_key()  # after verified admission, never mount it or pass it to the worker
            rid = b.screen_ids()[0]
            started = broker.started
            if started is None:
                raise PermissionError('campaign clock not initialized')
            end = started + g.BUDGET['campaign_seconds']
            while rid is not None:
                now = time.monotonic()
                if now >= end:
                    broker.mark_terminal('deadline')
                    break
                if receipt['preflight']['route'] != public_route(min(end, now + 15)):
                    broker.mark_terminal('qualification')
                    break
                stdin.write(rid.encode('ascii') + b'\n')
                stdin.flush()
                message = line(stdout)
                g.require(message == b'/experiment/chat ' + rid.encode('ascii') + b'\n', 'worker refused')
                rid = broker.dispatch('/experiment/chat', rid, lambda p, d: transport(key, p, d))
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
            broker.mark_terminal('interrupted')
        finally:
            # A failed durable write may prevent further appends. The consumed
            # claim still forbids restart, and untrustworthy evidence is replay-refused.
            broker.mark_terminal('interrupted')
            report = g.replay(broker.ledger.read_bytes(), broker.witness.read_bytes(), receipt,
                              (anchor / 'claim.json').read_bytes())
            g.immutable(state / 'report.json', report)
            print(b.parse(report)['outcome'])


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_subparsers(dest='mode', required=True)
    group.add_parser('qualify').add_argument('--commit', required=True)
    group.add_parser('public-route')
    launch = group.add_parser('arm')
    launch.add_argument('--commit', required=True)
    launch.add_argument('--admission-sha256', required=True)
    opts = parser.parse_args()
    try:
        if opts.mode == 'qualify':
            print(b.canonical(qualify(opts.commit)).decode(), end='')
        elif opts.mode == 'public-route':
            print(b.canonical(public_route(time.monotonic() + 15)).decode(), end='')
        else:
            arm(opts.commit, opts.admission_sha256)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, subprocess.SubprocessError):
        print('Stage B refused; no further dispatch. Inspect only sanitized local evidence.')
        raise SystemExit(2) from None


if __name__ == '__main__':
    main()
