"""F02 broker arming-gate checks with a synthetic fake upstream.

Qualification mode must refuse experiment dispatch before any ledger
write; armed mode requires a valid dispatch admission and enforces
the cumulative ceiling (opening D1 charge + this ledger + worst-case
reservation). No real network or credentials are used; the server
listens only on a temporary Unix socket.
"""
import copy, http.client, json, os, socket, tempfile, threading, time, unittest
from unittest import mock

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


FROZEN = "774dcec11b67daac274b9ab8c06ca430846f43a83489cc0653e48420be1e159c"


def valid_record(**over):
    rec = {"status": "AUTHORIZED_DISPATCH", "campaign_id": "hsm-034-e0-rec01",
           "preregistration_sha256": FROZEN,
           "corrected_head_sha": "a" * 40,
           "model": "deepseek/deepseek-v4.1-flash-1214",
           "provider": "deepinfra/fp8 (DeepInfra)",
           "ceilings": {"H": {"calls": 6, "input_tokens": 120000, "output_tokens": 12000,
                              "max_tokens_per_call": 2000},
                        "eval": {"calls": 40, "input_tokens": 800000, "output_tokens": 60000,
                                 "max_tokens_per_call": 1500},
                        "max_spend_usd": 0.25, "total_calls_max": 46},
           "cumulative_accounting": {"original_authorization_usd": 0.25,
                                     "d1_settled_incident_usd": 0.000007448,
                                     "remaining_cumulative_usd": 0.249992552,
                                     "cumulative_spend_cap_usd": 0.25},
           "owner_authorization_ref": "test-owner-authorization",
           "request_namespace": "REC01."}
    rec.update(over)
    return rec


def problems_for(rec, head="a" * 40, frozen=FROZEN, campaign="hsm-034-e0-rec01"):
    return L.validate_admission_record(rec, head, frozen, campaign)


def controller_req():
    return {"model": "claude-sonnet-5-6",
            "messages": [{"role": "user", "content": "synthetic"}]}


class Spies:
    """Record any credential read or real TLS connection attempt."""

    def __init__(self):
        self.credentials = []
        self.tls = []

    def __enter__(self):
        def fake_key():
            self.credentials.append("openrouter_key")
            raise B.Refused("credential spy: openrouter_key")

        def fake_token():
            self.credentials.append("controller_token")
            raise B.Refused("credential spy: controller_token")

        def fake_tls(*a, **kw):
            self.tls.append(a)
            raise AssertionError("real TLS connection attempted in mock test")

        self._stack = [
            mock.patch.object(B, "openrouter_key", fake_key),
            mock.patch.object(B, "controller_token", fake_token),
            mock.patch.object(http.client, "HTTPSConnection", fake_tls),
        ]
        for p in self._stack:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._stack:
            p.stop()
        return False

    def assert_silent(self, test):
        test.assertEqual(self.credentials, [])
        test.assertEqual(self.tls, [])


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


class TestQualificationNonForwarding(unittest.TestCase):
    """F05: qualification denies every inference-bearing request before
    credential access, ledger mutation, or upstream communication."""

    def test_qualification_refuses_controller_inference(self):
        calls = []
        with Spies() as spies, GateServer() as gs:
            gs.serve(L.Gate("qualification", upstream=ok_upstream(calls)))
            status, body = http1(gs.sock, "POST", "/anthropic/v1/messages", controller_req())
            self.assertEqual(status, 403, body)
            spies.assert_silent(self)
            self.assertEqual(calls, [])
            self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))
            self.assertEqual([f for f in os.listdir(gs.state)
                              if f.startswith("controller")], [])

    def test_qualification_refuses_unknown_post_routes(self):
        calls = []
        with Spies() as spies, GateServer() as gs:
            gs.serve(L.Gate("qualification", upstream=ok_upstream(calls)))
            for path in ("/unknown", "/v1/chat/completions", "/experiment/chat/extra",
                         "/anthropic/v1/chat/completions", "/experiment/status"):
                with self.subTest(path=path):
                    status, _body = http1(gs.sock, "POST", path, chat_req())
                    self.assertIn(status, (403, 404))
            spies.assert_silent(self)
            self.assertEqual(calls, [])
            self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))

    def test_qualification_experiment_refusal_reads_no_credentials(self):
        calls = []
        with Spies() as spies, GateServer() as gs:
            gs.serve(L.Gate("qualification", upstream=ok_upstream(calls)))
            status, body = http1(gs.sock, "POST", "/experiment/chat", chat_req())
            self.assertEqual(status, 403, body)
            spies.assert_silent(self)
            self.assertEqual(calls, [])
            self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))

    def test_qualification_unknown_get_is_404(self):
        calls = []
        with Spies() as spies, GateServer() as gs:
            gs.serve(L.Gate("qualification", upstream=ok_upstream(calls)))
            status, _ = http1(gs.sock, "GET", "/anthropic/v1/messages")
            self.assertEqual(status, 404)
            status, _ = http1(gs.sock, "GET", "/nope")
            self.assertEqual(status, 404)
            spies.assert_silent(self)
            self.assertEqual(calls, [])


class TestArmedRouteLockdown(unittest.TestCase):
    """F05/F06 armed REC01: only the approved experimental route with the
    REC01 namespace, approved model, and per-call ceilings forwards."""

    def serve_armed(self, calls, opening=0.000007448):
        gs = GateServer()
        gs.__enter__()
        self.addCleanup(gs.__exit__)
        gs.serve(L.Gate("armed", opening_balance_usd=opening, upstream=ok_upstream(calls)))
        return gs

    def test_armed_refuses_controller_inference(self):
        calls = []
        with Spies() as spies:
            gs = self.serve_armed(calls)
            status, body = http1(gs.sock, "POST", "/anthropic/v1/messages", controller_req())
            self.assertEqual(status, 403, body)
            spies.assert_silent(self)
            self.assertEqual(calls, [])
            self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))
            self.assertEqual([f for f in os.listdir(gs.state)
                              if f.startswith("controller")], [])

    def test_armed_refuses_unknown_post_routes(self):
        calls = []
        with Spies() as spies:
            gs = self.serve_armed(calls)
            for path in ("/unknown", "/v1/chat/completions", "/anthropic/v1/chat/completions"):
                with self.subTest(path=path):
                    status, _ = http1(gs.sock, "POST", path, chat_req())
                    self.assertIn(status, (403, 404))
            spies.assert_silent(self)
            self.assertEqual(calls, [])
            self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))

    def test_armed_refuses_unrelated_model_and_provider_fields(self):
        calls = []
        gs = self.serve_armed(calls)
        req = chat_req()
        req["model"] = "claude-sonnet-5-6"
        status, _ = http1(gs.sock, "POST", "/experiment/chat", req)
        self.assertEqual(status, 403)
        req = chat_req()
        req["provider"] = "openai/gpt-x"
        status, _ = http1(gs.sock, "POST", "/experiment/chat", req)
        self.assertEqual(status, 403)
        self.assertEqual(calls, [])
        self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))

    def test_armed_refuses_non_rec01_namespace(self):
        calls = []
        gs = self.serve_armed(calls)
        for rid, arm in (("H.t01", "H"), ("REC02.H.t01", "H"),
                         ("REC01.eval-H-t01", "H"), ("REC01.H.t01", "eval")):
            with self.subTest(rid=rid, arm=arm):
                req = chat_req(rid)
                req["arm"] = arm
                status, _ = http1(gs.sock, "POST", "/experiment/chat", req)
                self.assertEqual(status, 403)
        self.assertEqual(calls, [])
        self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))

    def test_armed_enforces_per_call_ceilings(self):
        calls = []
        gs = self.serve_armed(calls)
        req = chat_req()
        req["max_tokens"] = 2001
        status, _ = http1(gs.sock, "POST", "/experiment/chat", req)
        self.assertEqual(status, 403)
        req = chat_req("REC01.eval-H-t01")
        req["arm"] = "eval"
        req["max_tokens"] = 1501
        status, _ = http1(gs.sock, "POST", "/experiment/chat", req)
        self.assertEqual(status, 403)
        self.assertEqual(calls, [])
        self.assertFalse(os.path.exists(os.path.join(gs.state, "ledger.jsonl")))

    def test_armed_at_per_call_boundary_forwards(self):
        calls = []
        gs = self.serve_armed(calls)
        req = chat_req()
        req["max_tokens"] = 2000
        status, body = http1(gs.sock, "POST", "/experiment/chat", req)
        self.assertEqual(status, 200, body)
        self.assertEqual(len(calls), 1)


class TestAdmissionCompleteness(unittest.TestCase):
    """F06: complete independent admission validation, fail closed."""

    def assert_problem(self, rec, needle, **kw):
        problems = problems_for(rec, **kw)
        self.assertTrue(problems, f"expected problems for {needle}")
        self.assertTrue(any(needle in p for p in problems),
                        f"{needle!r} not in {problems}")

    def test_valid_record_passes(self):
        self.assertEqual(problems_for(valid_record()), [])

    def test_non_dict_record_fails_closed(self):
        for rec in (None, [], "x", 7):
            with self.subTest(rec=rec):
                self.assertTrue(problems_for(rec))

    def test_provider_required_exact(self):
        rec = valid_record()
        del rec["provider"]
        self.assert_problem(rec, "provider")
        self.assert_problem(valid_record(provider="deepinfra/fp8"), "provider")
        self.assert_problem(valid_record(provider=7), "provider")

    def test_namespace_required_exact(self):
        rec = valid_record()
        del rec["request_namespace"]
        self.assert_problem(rec, "namespace")
        self.assert_problem(valid_record(request_namespace="H."), "namespace")
        self.assert_problem(valid_record(request_namespace=""), "namespace")

    def test_campaign_and_frozen_constants_enforced(self):
        self.assert_problem(valid_record(), "campaign", campaign="other-campaign")
        self.assert_problem(valid_record(), "preregistration", frozen="0" * 64)
        self.assert_problem(valid_record(preregistration_sha256="0" * 64), "preregistration")

    def test_head_required_exact_40hex_matching(self):
        self.assert_problem(valid_record(), "head", head=None)
        rec = valid_record()
        del rec["corrected_head_sha"]
        self.assert_problem(rec, "head")
        self.assert_problem(valid_record(corrected_head_sha="abc123"), "head")
        self.assert_problem(valid_record(corrected_head_sha="A" * 40), "head")
        self.assert_problem(valid_record(corrected_head_sha="g" * 40), "head")

    def test_owner_ref_must_be_nonempty_string(self):
        for bad in (None, "", "   ", 123, ["x"]):
            with self.subTest(bad=bad):
                self.assert_problem(valid_record(owner_authorization_ref=bad), "owner")

    def test_ceilings_complete_and_typed(self):
        rec = copy.deepcopy(valid_record())
        del rec["ceilings"]["H"]["max_tokens_per_call"]
        self.assert_problem(rec, "ceiling")
        rec = copy.deepcopy(valid_record())
        del rec["ceilings"]["total_calls_max"]
        self.assert_problem(rec, "ceiling")
        rec = copy.deepcopy(valid_record())
        rec["ceilings"]["H"]["max_tokens_per_call"] = 2001
        self.assert_problem(rec, "ceiling")
        rec = copy.deepcopy(valid_record())
        rec["ceilings"]["eval"]["calls"] = 41
        self.assert_problem(rec, "ceiling")
        rec = copy.deepcopy(valid_record())
        rec["ceilings"]["H"]["calls"] = 6.0
        self.assert_problem(rec, "ceiling")
        rec = copy.deepcopy(valid_record())
        rec["ceilings"]["extra_arm"] = {"calls": 1}
        self.assert_problem(rec, "ceiling")
        rec = copy.deepcopy(valid_record())
        rec["ceilings"]["max_spend_usd"] = "0.25"
        self.assert_problem(rec, "ceiling")

    def test_accounting_exact_reconciled_never_zero_default(self):
        rec = valid_record()
        del rec["cumulative_accounting"]
        self.assert_problem(rec, "accounting")
        rec = copy.deepcopy(valid_record())
        del rec["cumulative_accounting"]["d1_settled_incident_usd"]
        self.assert_problem(rec, "accounting")
        self.assert_problem(
            valid_record(cumulative_accounting={
                "original_authorization_usd": 0.25, "d1_settled_incident_usd": 0.0,
                "remaining_cumulative_usd": 0.25, "cumulative_spend_cap_usd": 0.25}),
            "accounting")
        rec = copy.deepcopy(valid_record())
        rec["cumulative_accounting"]["remaining_cumulative_usd"] = 0.25
        self.assert_problem(rec, "accounting")
        rec = copy.deepcopy(valid_record())
        rec["cumulative_accounting"]["original_authorization_usd"] = 0.26
        self.assert_problem(rec, "accounting")
        rec = copy.deepcopy(valid_record())
        rec["cumulative_accounting"]["cumulative_spend_cap_usd"] = 0.26
        self.assert_problem(rec, "accounting")
        rec = copy.deepcopy(valid_record())
        rec["cumulative_accounting"]["d1_settled_incident_usd"] = "0.000007448"
        self.assert_problem(rec, "accounting")


class TestConcurrentCumulative(unittest.TestCase):
    """F06: cumulative validation + reservation cannot race."""

    def test_concurrent_boundary_exactly_one_dispatches(self):
        calls = []

        def slow_upstream(payload):
            calls.append(payload)
            time.sleep(0.05)
            return ok_upstream([])({})

        with tempfile.TemporaryDirectory() as tmp:
            probe = B.Ledger(os.path.join(tmp, "probe.jsonl"))
            _payload, bound, mt = B.validate(probe, chat_req("REC01.H.probe"))
            worst = B.worst_cost(bound, mt)
            opening = B.MAX_SPEND - worst - 1e-6
            gate = L.Gate("armed", opening_balance_usd=opening, upstream=slow_upstream)
            with GateServer() as gs:
                gs.serve(gate)
                barrier = threading.Barrier(6)
                statuses = []

                def worker(i):
                    barrier.wait()
                    status, _ = http1(gs.sock, "POST", "/experiment/chat",
                                      chat_req(f"REC01.H.race{i}"))
                    statuses.append(status)

                threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                self.assertEqual(sorted(statuses), [200] + [403] * 5)
                self.assertEqual(len(calls), 1)
                arms, cost = gs.ledger.totals()
                self.assertEqual(arms["H"]["calls"], 1)
                self.assertLessEqual(opening + cost, B.MAX_SPEND)


if __name__ == "__main__":
    unittest.main()
