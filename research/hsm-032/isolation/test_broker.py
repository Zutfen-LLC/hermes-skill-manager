"""Limit-enforcement checks with a synthetic fake upstream (no network, no credentials)."""
import json, os, tempfile, unittest
import broker as b


def req(i, **kw):
    r = {"request_id": "t%d" % i, "arm": "B", "model": b.MODEL, "max_tokens": 100,
         "messages": [{"role": "user", "content": "synthetic"}]}
    r.update(kw)
    return r


def ok(model="deepseek/deepseek-v4.1-flash-20261214", provider="DeepInfra"):
    def up(p):
        return 200, json.dumps({"id": "g", "model": model, "provider": provider, "choices": [{"finish_reason": "stop"}],
                                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.000002}}).encode()
    return up


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.l = b.Ledger(os.path.join(self.d, "l.jsonl"))

    def run_(self, r, up=None):
        return b.experiment(self.l, r, self.d, up or ok())

    def refused(self, r, text):
        with self.assertRaisesRegex(b.Refused, text):
            self.run_(r, lambda p: self.fail("dispatched"))

    def test_positive_and_routing(self):
        seen = []
        self.run_(req(1), lambda p: (seen.append(p), ok()(p))[1])
        pr = seen[0]["provider"]
        self.assertEqual((pr["only"], pr["allow_fallbacks"], pr["zdr"], pr["data_collection"]), (["deepinfra/fp8"], False, True, "deny"))
        self.assertEqual(self.l.totals()[0]["B"]["input_tokens"], 10)

    def test_refusals(self):
        self.refused(req(1, model="meta/muse-ember-1.1"), "not approved")
        self.refused(req(1, provider={"only": ["x"]}), "unsupported")
        self.refused(req(1, max_tokens=360_001), "output token")
        self.refused(req(1, messages=[{"role": "user", "content": "x" * 480_000}]), "input token")
        self.run_(req(1))
        self.refused(req(1), "no retries")

    def test_call_and_spend_ceiling(self):
        for i in range(12):
            self.run_(req(i, arm="C"))
        self.refused(req(99, arm="C"), "call ceiling")
        self.l.write({"type": "reserve", "request_id": "big", "arm": "eval", "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.99999})
        self.refused(req(100, max_tokens=1000), "spend ceiling")

    def test_failure_charges_full_reservation_and_persists(self):
        def boom(p):
            raise TimeoutError()
        self.run_(req(1), boom)
        again = b.Ledger(self.l.path)
        self.assertEqual(again.totals()[0]["B"]["output_tokens"], 100)

    def test_approved_identities_pass(self):
        for i, model in enumerate(("deepseek/deepseek-v4.1-flash-1214", "deepseek/deepseek-v4.1-flash-20261214")):
            out = self.run_(req(i), ok(model=model))
            self.assertIsNone(out["halted"], model)
            self.assertIn("choices", out["response"])

    def test_unapproved_identities_halt_and_withhold_output(self):
        base = "deepseek/deepseek-v4.1-flash"
        for i, model in enumerate((base, base + "-1017", base + "-1214:tee", base + "-1214-preview", base + "-12140",
                                   base + "-20261017", base.upper() + "-1214", " " + base + "-1214", "", None, 7,
                                   ["deepseek/deepseek-v4.1-flash-1214"])):
            with self.subTest(model=model):
                self.l = b.Ledger(os.path.join(self.d, "l%d.jsonl" % i))
                out = self.run_(req(1), ok(model=model))
                self.assertEqual(out["halted"], "model/provider identity mismatch")
                self.assertNotIn("choices", out["response"])
                self.assertEqual(self.l.totals()[0]["B"]["input_tokens"], 10)   # still charged
                self.refused(req(2), "halted")
                self.assertIsNotNone(b.Ledger(self.l.path).halted)               # persists across restart

    def test_identity_mismatch_halts(self):
        self.run_(req(1), ok(provider="Other"))
        self.refused(req(2), "halted")


if __name__ == "__main__":
    unittest.main()
