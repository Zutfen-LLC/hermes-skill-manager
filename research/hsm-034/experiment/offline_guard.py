"""F01 correction layer: offline verification without live transport.

Additive over the frozen harness (no frozen file is modified). Installed
in every offline-verification process (see sitecustomize.py and
verify.py). Properties:

- The live broker path (``Broker`` without an injected fake transport)
  raises :class:`LiveTransportAttempt` before any one-send marker is
  written, regardless of whether a valid authorization receipt exists.
  The committed receipt is never renamed, hidden, or mutated.
- Real network access is denied at the socket/`urlopen` layer, so no
  test can reach a credential-bearing or forwarding broker (loopback
  TCP included) or any upstream host. Unix sockets are denied only
  when the path names a broker socket.
- Every denied live-transport attempt is recorded on the guard and
  fails the calling test explicitly. Fake transports are unaffected.
- Receipt cases (absent / invalid / valid) are exercised against
  isolated temporary fixtures via :func:`receipt_fixture`, which
  replicates the frozen validator's checks against the fixture dir.

State: OFFLINE_VERIFICATION (see admission.py). This module never
opens a network connection itself.
"""
from __future__ import annotations

import json
import os
import socket
import tempfile
import urllib.request
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent

STATE = "OFFLINE_VERIFICATION"


class LiveTransportAttempt(PermissionError):
    """A test attempted live transport during offline verification.

    Subclasses PermissionError so the frozen gate test
    (``test_no_dispatch_without_authorization``) keeps its contract in
    every receipt state, while remaining an explicit, recorded failure
    for any other unexpected live-transport attempt.
    """


def _fixture_receipt(fixture_dir: Path) -> dict:
    """Frozen authorization_receipt() checks, against a fixture dir."""
    import harness as H

    path = fixture_dir / "AUTHORIZATION.json"
    if not path.exists():
        raise PermissionError("no authorization receipt: experimental inference is NOT authorized")
    receipt = json.loads(path.read_text())
    frozen_path = fixture_dir / "FROZEN.sha256"
    frozen = H.sha(frozen_path.read_bytes()) if frozen_path.exists() else None
    if receipt.get("preregistration_sha256") != frozen:
        raise PermissionError("authorization receipt does not match frozen preregistration")
    if receipt.get("model") != H.MODEL:
        raise PermissionError("authorization receipt model mismatch")
    return receipt


@contextmanager
def receipt_fixture(mode: str):
    """Isolated missing/invalid/valid receipt in a temporary dir.

    ``mode`` is one of ``absent``, ``invalid_hash``, ``invalid_model``,
    ``valid``. Patches ``harness.authorization_receipt`` for the block
    only; the real campaign receipt is never touched.
    """
    import harness as H

    if mode not in ("absent", "invalid_hash", "invalid_model", "valid"):
        raise ValueError(f"unknown receipt fixture mode: {mode}")
    with tempfile.TemporaryDirectory() as tmp:
        fixture_dir = Path(tmp)
        frozen_bytes = (HERE / "FROZEN.sha256").read_bytes()
        (fixture_dir / "FROZEN.sha256").write_bytes(frozen_bytes)
        frozen_hash = H.sha(frozen_bytes)
        if mode == "valid":
            payload = {"preregistration_sha256": frozen_hash, "model": H.MODEL}
        elif mode == "invalid_hash":
            payload = {"preregistration_sha256": "0" * 64, "model": H.MODEL}
        elif mode == "invalid_model":
            payload = {"preregistration_sha256": frozen_hash, "model": "wrong/model"}
        else:
            payload = None
        if payload is not None:
            (fixture_dir / "AUTHORIZATION.json").write_text(json.dumps(payload))
        original = H.authorization_receipt
        H.authorization_receipt = lambda: _fixture_receipt(fixture_dir)
        try:
            yield fixture_dir
        finally:
            H.authorization_receipt = original


class OfflineGuard:
    """Installs live-transport denial; records every denied attempt."""

    def __init__(self):
        self.attempts: list[dict] = []
        self._saved: list[tuple] = []
        self._installed = False

    def _record(self, kind, detail):
        self.attempts.append({"kind": kind, "detail": str(detail)[:300]})
        return LiveTransportAttempt(
            f"offline verification ({STATE}): live transport denied: {kind} {detail}")

    def install(self):
        if self._installed:
            return self
        import harness as H

        guard = self
        orig_call = H.Broker.call
        orig_transport = H.Broker.transport
        orig_connect = socket.socket.connect
        orig_connect_ex = socket.socket.connect_ex
        orig_create = socket.create_connection
        orig_getaddrinfo = socket.getaddrinfo
        orig_urlopen = urllib.request.urlopen

        def call_wrapper(self_broker, *args, **kwargs):
            if getattr(self_broker, "_transport", None) is None:
                rid = args[0] if args else kwargs.get("request_id", "?")
                raise guard._record("broker_live_path", f"request_id={rid}")
            return orig_call(self_broker, *args, **kwargs)

        def transport_wrapper(self_broker, payload):
            if getattr(self_broker, "_transport", None) is None:
                raise guard._record(
                    "broker_transport",
                    f"request_id={payload.get('request_id') if isinstance(payload, dict) else '?'}")
            return orig_transport(self_broker, payload)

        def _denied_address(address):
            # Deny all TCP; deny broker Unix sockets; allow other local
            # Unix sockets (in-process test servers) only.
            if isinstance(address, str):
                return "broker" in address.lower()
            return True  # (host, port) tuple -> TCP

        def connect_wrapper(sock, address):
            if _denied_address(address):
                raise guard._record("socket_connect", address)
            return orig_connect(sock, address)

        def connect_ex_wrapper(sock, address):
            if _denied_address(address):
                raise guard._record("socket_connect_ex", address)
            return orig_connect_ex(sock, address)

        def create_wrapper(*args, **kwargs):
            raise guard._record("socket_create_connection", args[:1])

        def getaddrinfo_wrapper(*args, **kwargs):
            raise guard._record("socket_getaddrinfo", args[:2])

        def urlopen_wrapper(*args, **kwargs):
            url = args[0] if args else kwargs.get("url", "?")
            raise guard._record("urllib_urlopen", getattr(url, "full_url", url))

        patches = [
            (H.Broker, "call", call_wrapper, orig_call),
            (H.Broker, "transport", transport_wrapper, orig_transport),
            (socket.socket, "connect", connect_wrapper, orig_connect),
            (socket.socket, "connect_ex", connect_ex_wrapper, orig_connect_ex),
            (socket, "create_connection", create_wrapper, orig_create),
            (socket, "getaddrinfo", getaddrinfo_wrapper, orig_getaddrinfo),
            (urllib.request, "urlopen", urlopen_wrapper, orig_urlopen),
        ]
        for owner, name, wrapper, _orig in patches:
            setattr(owner, name, wrapper)
        self._saved = patches
        self._installed = True
        return self

    def uninstall(self):
        for owner, name, _wrapper, orig in self._saved:
            setattr(owner, name, orig)
        self._saved = []
        self._installed = False

    def __enter__(self):
        return self.install()

    def __exit__(self, *exc):
        self.uninstall()
        return False

    def assert_no_attempts(self):
        if self.attempts:
            raise AssertionError(
                f"unexpected live-transport attempts in offline verification: {self.attempts}")


_ACTIVE: OfflineGuard | None = None


def install_from_env() -> OfflineGuard | None:
    """Install the process-wide guard when HSM034_OFFLINE_GUARD=1."""
    global _ACTIVE
    if os.environ.get("HSM034_OFFLINE_GUARD") != "1":
        return None
    if _ACTIVE is None:
        _ACTIVE = OfflineGuard().install()
    return _ACTIVE


def active_guard() -> OfflineGuard | None:
    return _ACTIVE
