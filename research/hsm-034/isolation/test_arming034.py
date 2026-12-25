"""F02 broker arming-gate checks with a synthetic fake upstream.

Qualification mode must refuse experiment dispatch before any ledger
write; armed mode requires a valid dispatch admission and enforces
the cumulative ceiling (opening D1 charge + this ledger + worst-case
reservation). No real network or credentials are used; the server
listens only on a temporary Unix socket.
"""
import json, os, socket, tempfile, threading, unittest

import broker as B
import broker_launcher as L


def ok_upstream(calls):
    def up(payload):
        calls.append(payload)
        return 200, json.dumps({
            "id": "gen-test", "model": "deepseek/deepseek-v4.1-flash-20261214",
            "provider": "DeepInfra",
            "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.000002},
        }).encode()
    return up


def chat_req(rid="REC01.H.t01"):
    return {"request_id": rid, "arm": "H", "model": B.MODEL, "max_tokens": 100,
            "temperature": 0, "seed": 34, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": "sys"},
                         {"role": "user", "content": "synthetic"}]}


def http1(sock_path, method, path, body=None):
    raw = b""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(10)
        s.connect(sock_path)
        payload = json.dumps(body).encode() if body is not None else b""
        req = (f"{method} {path} HTTP/1.1\r\nHost: gate\r\n"
               f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
               f"Connection: close\r\n\r\n").encode() + payload
        s.sendall(req)
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            raw += chunk
    head, _, text = raw.partition(b"\r\n\r\n")
    status = int(head.split()[1])
    return status, json.loads(text) if text else {}


class GateServer:
    def __enter__(self):
        self.dir = tempfile.mkdtemp()
        self.state = os.path.join(self.dir, "state")
        os.makedirs(self.state)
        self.sock = os.path.join(self.dir, "gate.sock")
        self.ledger = B.Ledger(os.path.join(self.state, "ledger.jsonl"))
        return self

    def serve(self, gate):
        self.server = B.Server(self.sock, L.build_handler(self.state, self.ledger, gate))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        if getattr(self, "server", None):
            self.server.shutdown()
            self.server.server_close()


def valid_record(**over):
    rec = {"status": "AUTHORIZED_DISPATCH", "campaign_id": "hsm-034-e0-rec01",
           "preregistration_sha256": "774dcec11b67daac274b9ab8c06ca430846f43a83489cc0653e48420be1e159c",
           "model": B.MODEL,
           "ceilings": {"H": {"calls": 6, "input_tokens": 120000, "output_tokens": 12000},
                        "eval": {"calls": 40, "input_tokens": 800000, "output_tokens": 60000},
                        "max_spend_usd": 0.25},
           "owner_authorization_ref": "test-owner-authorization",
           "corrected_head_sha": "a" * 40}
    rec.update(over)
    return rec


class T(unittest.TestCase):
    def test_qualification_refuses_before_ledger_or_upstream(self):
        calls = []
        with GateServer() as gs:
            gs.serve(L.Gate("qualification", upstream=ok_upstream(calls)))
            status, body = http1(gs.sock, "GET", "/experiment/status")
            self.assertEqual(status, 200)
            self.assertFalse(body["armed"])
            self.assertEqual(body["state"], "ISOLATION_QUALIFICATION")
            self.assertEqual(body["upstream"], "denied")
            self.assertEqual(body["spend_usd"], 0.0)
            status, body = http1(gs.sock, "POST", "/experiment/chat", chat_req())
            self.assertEqual(status, 403)
            self.assertIn("not armed", body["error"]["message"])
            self.assertEqual(calls, [])
            self.assertEqual(gs.ledger.totals()[0]["H"]["calls"], 0)
            self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))

    def test_armed_forwards_and_charges(self):
        calls = []
        gate = L.Gate("armed", opening_balance_usd=0.000007448, upstream=ok_upstream(calls))
        with GateServer() as gs:
            gs.serve(gate)
            status, body = http1(gs.sock, "POST", "/experiment/chat", chat_req())
            self.assertEqual(status, 200, body)
            self.assertIn("choices", body["response"])
            self.assertEqual(len(calls), 1)
            status, body = http1(gs.sock, "GET", "/experiment/status")
            self.assertTrue(body["armed"])
            self.assertEqual(body["upstream"], "forwarding")
            self.assertGreater(body["cumulative_spend_usd"], 0.000007448)

    def test_armed_cumulative_ceiling_refuses_before_upstream(self):
        calls = []
        gate = L.Gate("armed", opening_balance_usd=0.249999, upstream=ok_upstream(calls))
        with GateServer() as gs:
            gs.serve(gate)
            status, body = http1(gs.sock, "POST", "/experiment/chat", chat_req())
            self.assertEqual(status, 403)
            self.assertIn("cumulative", body["error"]["message"])
            self.assertEqual(calls, [])

    def test_admission_validation(self):
        frozen = valid_record()["preregistration_sha256"]
        ok = L.validate_admission_record(valid_record(), "a" * 40, frozen, "hsm-034-e0-rec01")
        self.assertEqual(ok, [])
        bad = L.validate_admission_record(
            valid_record(status="PROPOSED_NOT_ACTIVATED"), "a" * 40, frozen, "hsm-034-e0-rec01")
        self.assertTrue(any("status" in p for p in bad), bad)
        bad = L.validate_admission_record(valid_record(), "b" * 40, frozen, "hsm-034-e0-rec01")
        self.assertTrue(any("head" in p for p in bad), bad)
        bad = L.validate_admission_record(
            valid_record(campaign_id="other"), "a" * 40, frozen, "hsm-034-e0-rec01")
        self.assertTrue(any("campaign" in p for p in bad), bad)


if __name__ == "__main__":
    unittest.main()
