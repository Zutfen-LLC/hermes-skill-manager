"""F01 RED/GREEN regressions for offline verification (no live network).

RED reproduces the exact D1 mechanism with a mock endpoint only: with a
valid receipt and no fake transport, the unguarded frozen Broker writes
the one-send marker and calls the loopback broker URL. GREEN shows the
additive guard denying that path (and raw sockets) before any marker,
in every receipt state, without touching the real receipt file.
"""
from __future__ import annotations

import hashlib
import json
import socket
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import harness as H  # noqa: E402
import offline_guard as G  # noqa: E402


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _mock_broker_reply():
    body = {"http_status": 200, "latency_s": 0.01,
            "response": {"choices": [{"message": {"content": '{"pairs": []}'},
                                       "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 7, "completion_tokens": 23}}}
    return json.dumps(body).encode()


class TestRedMechanism(unittest.TestCase):
    def test_unguarded_valid_receipt_reaches_loopback_transport(self):
        """D1 mechanism proof (mock urlopen only; never real network)."""
        active = G.active_guard()
        if active is not None:
            active.uninstall()
        seen = []

        class FakeReply:
            def read(self):
                return _mock_broker_reply()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

        def fake_urlopen(request, timeout=None):
            seen.append(request.full_url)
            return FakeReply()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                broker = H.Broker(Path(tmp))  # real path, valid receipt in repo
                with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
                    rec = broker.call("H.t01", "H", "sys", "user", 100)
                self.assertEqual(seen, ["http://127.0.0.1:8811/experiment/chat"])
                self.assertTrue((Path(tmp) / "H.t01.sent").exists())
                self.assertTrue(rec["ok"])
        finally:
            if active is not None:
                active.install()


class TestGuardDeniesLivePath(unittest.TestCase):
    def test_valid_receipt_present_still_denied_no_marker(self):
        with G.OfflineGuard() as guard:
            with tempfile.TemporaryDirectory() as tmp:
                broker = H.Broker(Path(tmp))
                with self.assertRaises(G.LiveTransportAttempt):
                    broker.call("H.t01", "H", "sys", "user", 100)
                self.assertFalse((Path(tmp) / "H.t01.sent").exists())
                self.assertFalse((Path(tmp) / "H.t01.json").exists())
            self.assertEqual([a["kind"] for a in guard.attempts], ["broker_live_path"])

    def test_receipt_file_untouched_by_guard(self):
        receipt = HERE / "AUTHORIZATION.json"
        before = _sha(receipt)
        with G.OfflineGuard():
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(PermissionError):
                    H.Broker(Path(tmp)).call("H.t01", "H", "sys", "user", 100)
        self.assertTrue(receipt.exists())
        self.assertEqual(_sha(receipt), before)
        self.assertFalse((HERE / "AUTHORIZATION.json.hidden-by-verify").exists())

    def test_fake_transport_unaffected(self):
        calls = []

        def transport(payload):
            calls.append(payload["request_id"])
            return {"http_status": 200, "latency_s": 0.01,
                    "response": {"choices": [{"message": {"content": '{"pairs": []}'},
                                               "finish_reason": "stop"}],
                                 "usage": {"prompt_tokens": 10, "completion_tokens": 5}}}

        with G.OfflineGuard() as guard:
            with tempfile.TemporaryDirectory() as tmp:
                broker = H.Broker(Path(tmp), transport=transport)
                rec = broker.call("H.t01", "H", "sys", "user", 100)
                broker.call("H.t01", "H", "sys", "user", 100)
            self.assertTrue(rec["ok"])
            self.assertEqual(calls, ["H.t01"])
            guard.assert_no_attempts()

    def test_socket_and_urlopen_denied(self):
        with G.OfflineGuard() as guard:
            with self.assertRaises(G.LiveTransportAttempt):
                socket.create_connection(("127.0.0.1", 8811), timeout=1)
            with self.assertRaises(G.LiveTransportAttempt):
                urllib.request.urlopen("http://127.0.0.1:8811/experiment/chat", timeout=1)
            with self.assertRaises(G.LiveTransportAttempt):
                sock = socket.socket()
                sock.connect(("127.0.0.1", 8811))
            kinds = [a["kind"] for a in guard.attempts]
            self.assertEqual(kinds, ["socket_create_connection",
                                     "urllib_urlopen", "socket_connect"])


class TestReceiptFixtures(unittest.TestCase):
    def test_absent_invalid_valid_fixtures(self):
        with G.receipt_fixture("absent"):
            with self.assertRaises(PermissionError):
                H.authorization_receipt()
        with G.receipt_fixture("invalid_hash"):
            with self.assertRaisesRegex(PermissionError, "does not match"):
                H.authorization_receipt()
        with G.receipt_fixture("invalid_model"):
            with self.assertRaisesRegex(PermissionError, "model mismatch"):
                H.authorization_receipt()
        with G.receipt_fixture("valid") as fixture_dir:
            receipt = H.authorization_receipt()
            self.assertEqual(receipt["model"], H.MODEL)
            self.assertTrue((fixture_dir / "AUTHORIZATION.json").exists())

    def test_valid_fixture_still_cannot_dispatch_under_guard(self):
        with G.receipt_fixture("valid"):
            with G.OfflineGuard() as guard:
                with tempfile.TemporaryDirectory() as tmp:
                    with self.assertRaises(PermissionError):
                        H.Broker(Path(tmp)).call("H.t01", "H", "sys", "user", 100)
                    self.assertFalse((Path(tmp) / "H.t01.sent").exists())
                self.assertGreaterEqual(len(guard.attempts), 1)

    def test_absent_fixture_denied_before_marker(self):
        with G.receipt_fixture("absent"):
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(PermissionError):
                    H.Broker(Path(tmp)).call("H.t01", "H", "sys", "user", 100)
                self.assertFalse((Path(tmp) / "H.t01.sent").exists())


class TestVerifyNoReceiptHiding(unittest.TestCase):
    def test_verify_py_never_renames_receipt(self):
        source = (HERE.parent / "verify.py").read_text()
        self.assertNotIn("hidden-by-verify", source)
        self.assertNotIn("receipt.rename", source)
        self.assertIn("HSM034_OFFLINE_GUARD", source)

    def test_frozen_hashes_unchanged(self):
        self.assertEqual(H.verify_frozen(), [])


if __name__ == "__main__":
    unittest.main()
