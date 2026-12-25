#!/usr/bin/env python3
"""Host-side egress broker for the isolated `research` profile.

The sandbox has no network. Its only exit is this Unix socket. Real credentials
stay in this process. Experiment calls are built here, so routing, privacy and
limits cannot be changed from inside the sandbox.
"""
import argparse, hashlib, http.client, json, math, os, re, socketserver, threading, time
from http.server import BaseHTTPRequestHandler

HOME = os.path.expanduser("~")
MODEL = "deepseek/deepseek-v4.1-flash-1214"
PROVIDER_TAG, PROVIDER_NAME = "deepinfra/fp8", "DeepInfra"
# Exact response identities only; no prefix or pattern matching. The second entry is the endpoint permaslug that
# the retained OpenRouter endpoint listing ties to MODEL (evidence/provider-identity.json).
APPROVED_RESPONSE_MODELS = frozenset({MODEL, "deepseek/deepseek-v4.1-flash-20261214"})
PRICE_IN, PRICE_OUT = 0.098, 0.294            # USD per 1M tokens (approved caps)
CONTROLLER_MODEL = "claude-sonnet-5-6"
CONTROLLER_MAX_CALLS = 250
MAX_SPEND = 0.25  # HSM-034 preregistered ceiling; no #32 budget carries forward
ARMS = {"H": (6, 120_000, 12_000), "eval": (40, 800_000, 60_000)}
EXTRA_PARAMS = {"temperature", "response_format", "seed"}
LOCK = threading.Lock()


class Refused(Exception):
    pass


class Ledger:
    """Append-only JSONL. A reservation with no settlement counts at its full worst case."""

    def __init__(self, path):
        self.path, self.calls, self.halted = path, {}, None
        if os.path.exists(path):
            with open(path) as f:
                for line in f:
                    self._apply(json.loads(line))

    def _apply(self, r):
        if r["type"] == "reserve":
            self.calls[r["request_id"]] = dict(r, settled=False)
        elif r["type"] == "settle":
            self.calls[r["request_id"]].update(r, type="reserve", settled=True)
        elif r["type"] == "halt":
            self.halted = r["reason"]

    def write(self, r):
        r["t"] = time.time()
        with open(self.path, "a") as f:
            f.write(json.dumps(r) + "\n"); f.flush(); os.fsync(f.fileno())
        self._apply(r)

    def totals(self):
        arms = {a: {"calls": 0, "input_tokens": 0, "output_tokens": 0} for a in ARMS}
        cost = 0.0
        for c in self.calls.values():
            a = arms[c["arm"]]
            a["calls"] += 1
            a["input_tokens"] += c["input_tokens"]
            a["output_tokens"] += c["output_tokens"]
            cost += c["cost_usd"]
        return arms, cost


def worst_cost(i, o):
    return i * PRICE_IN / 1e6 + o * PRICE_OUT / 1e6


def validate(ledger, req):
    """Return (payload, input_bound, max_tokens) or raise Refused. No network."""
    if ledger.halted:
        raise Refused("broker halted: " + ledger.halted)
    allowed = {"request_id", "arm", "model", "messages", "max_tokens"} | EXTRA_PARAMS
    if set(req) - allowed:
        raise Refused("unsupported fields: %s" % sorted(set(req) - allowed))
    rid, arm = req.get("request_id"), req.get("arm")
    if not isinstance(rid, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", rid):
        raise Refused("bad request_id")
    if rid in ledger.calls:
        raise Refused("request_id already used (no retries)")
    if arm not in ARMS:
        raise Refused("unknown arm")
    if req.get("model") != MODEL:
        raise Refused("model not approved for dispatch")
    msgs, mt = req.get("messages"), req.get("max_tokens")
    if not (isinstance(msgs, list) and msgs and all(
            isinstance(m, dict) and set(m) == {"role", "content"} and m["role"] in ("system", "user", "assistant")
            and isinstance(m["content"], str) for m in msgs)):
        raise Refused("messages must be [{role, content:str}]")
    if not (type(mt) is int and mt > 0):
        raise Refused("max_tokens must be a positive integer")
    payload = {
        "model": MODEL, "messages": msgs, "max_tokens": mt, "stream": False,
        "reasoning": {"effort": "low"}, "usage": {"include": True},
        "provider": {"only": [PROVIDER_TAG], "allow_fallbacks": False, "require_parameters": True,
                     "data_collection": "deny", "zdr": True,
                     "max_price": {"prompt": PRICE_IN, "completion": PRICE_OUT}},
    }
    payload.update({k: req[k] for k in EXTRA_PARAMS if k in req})
    # One token is at least one UTF-8 byte, so the serialized size plus template slack bounds input.
    bound = len(json.dumps([msgs, req.get("response_format")], ensure_ascii=False).encode()) + 512
    arms, cost = ledger.totals()
    used, (mc, mi, mo) = arms[arm], ARMS[arm]
    if used["calls"] + 1 > mc:
        raise Refused("call ceiling")
    if used["input_tokens"] + bound > mi:
        raise Refused("input token ceiling: used %d + worst case %d > %d" % (used["input_tokens"], bound, mi))
    if used["output_tokens"] + mt > mo:
        raise Refused("output token ceiling")
    if cost + worst_cost(bound, mt) > MAX_SPEND:
        raise Refused("spend ceiling")
    return payload, bound, mt


def identity_approved(body):
    model = body.get("model")
    return isinstance(model, str) and model in APPROVED_RESPONSE_MODELS and body.get("provider") == PROVIDER_NAME


def openrouter_key():
    with open(os.path.join(HOME, ".hermes", ".env")) as f:
        for line in f:
            if line.startswith("OPENROUTER_API_KEY="):
                return line.split("=", 1)[1].strip().strip("\"'")
    raise Refused("credential unavailable")


def controller_token():
    """Read-only. Never refreshes, so production auth state is not rotated."""
    with open(os.path.join(HOME, ".claude", ".credentials.json")) as f:
        d = json.load(f)["claudeAiOauth"]
    if d.get("expiresAt", 0) / 1000 < time.time() + 60:
        raise Refused("controller token expired")
    return d["accessToken"]


def upstream_openrouter(payload):
    c = http.client.HTTPSConnection("openrouter.ai", timeout=600)
    c.request("POST", "/api/v1/chat/completions", json.dumps(payload).encode(),
              {"Authorization": "Bearer " + openrouter_key(), "Content-Type": "application/json",
               "X-Title": "hsm-034-research"})
    r = c.getresponse()
    return r.status, r.read()


def experiment(ledger, req, rawdir, upstream=upstream_openrouter):
    with LOCK:                                   # serial: at most one outstanding reservation
        payload, bound, mt = validate(ledger, req)
        rid = req["request_id"]
        ledger.write({"type": "reserve", "request_id": rid, "arm": req["arm"], "input_tokens": bound,
                      "output_tokens": mt, "cost_usd": worst_cost(bound, mt),
                      "payload_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()})
        started, status, body = time.time(), None, {}
        try:
            status, raw = upstream(payload)
            body = json.loads(raw)
        except Exception as e:                   # no retry; full reservation stays charged
            body = {"error": {"message": type(e).__name__}}
        latency = time.time() - started
        usage = body.get("usage") or {}
        out = {"type": "settle", "request_id": rid, "http_status": status, "latency_s": round(latency, 3),
               "generation_id": body.get("id"), "model": body.get("model"), "provider": body.get("provider"),
               "usage_reported": "prompt_tokens" in usage}
        if "prompt_tokens" in usage:
            i, o = usage["prompt_tokens"], usage.get("completion_tokens", mt)
            out.update(input_tokens=i, output_tokens=o, cost_usd=max(usage.get("cost") or 0.0, 0.0) or worst_cost(i, o),
                       reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                       finish_reason=((body.get("choices") or [{}])[0]).get("finish_reason"))
        ledger.write(out)
        with open(os.path.join(rawdir, rid.replace(":", "_") + ".json"), "w") as f:
            json.dump({"status": status, "body": body}, f)
        if status == 200 and "choices" in body and not identity_approved(body):
            ledger.write({"type": "halt", "reason": "model/provider identity mismatch"})
            body = {k: v for k, v in body.items() if k != "choices"}   # never hand unapproved output back
        c = ledger.calls[rid]
        if c["input_tokens"] > bound or c["output_tokens"] > mt or c["cost_usd"] > worst_cost(bound, mt) + 1e-9:
            ledger.write({"type": "halt", "reason": "usage exceeded reservation"})
        return {"http_status": status, "latency_s": out["latency_s"], "response": body,
                "charged": {k: c[k] for k in ("input_tokens", "output_tokens", "cost_usd")},
                "halted": ledger.halted}


def make_handler(state_dir, ledger):
    rawdir = os.path.join(state_dir, "responses"); os.makedirs(rawdir, exist_ok=True)
    clog = os.path.join(state_dir, "controller.jsonl")
    count = {"n": sum(1 for _ in open(clog)) if os.path.exists(clog) else 0}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def address_string(self):
            return "sandbox"

        def log_message(self, *a):
            pass

        def reply(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Connection", "close")
            self.end_headers(); self.wfile.write(b)
            self.close_connection = True

        def do_GET(self):
            if self.path == "/experiment/status":
                arms, cost = ledger.totals()
                return self.reply(200, {"model": MODEL, "provider": PROVIDER_TAG, "used": arms,
                                        "limits": {a: dict(zip(("calls", "input_tokens", "output_tokens"), v)) for a, v in ARMS.items()},
                                        "spend_usd": cost, "max_spend_usd": MAX_SPEND, "halted": ledger.halted})
            self.reply(404, {"error": "not found"})

        def do_POST(self):
            try:
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if self.path == "/experiment/chat":
                    return self.reply(200, experiment(ledger, json.loads(raw), rawdir))
                if self.path.split("?")[0] == "/anthropic/v1/messages":
                    return self.controller(raw)
                self.reply(404, {"error": "not found"})
            except Refused as e:
                self.reply(403, {"error": {"type": "refused", "message": str(e)}})
            except (ValueError, KeyError) as e:
                self.reply(400, {"error": {"type": "bad_request", "message": type(e).__name__}})

        def controller(self, raw):
            body = json.loads(raw)
            if body.get("model") != CONTROLLER_MODEL:
                raise Refused("controller model not allowed")
            if count["n"] >= CONTROLLER_MAX_CALLS:
                raise Refused("controller call ceiling")
            count["n"] += 1
            # Exact request the model saw (sandbox content only; no headers, so no credentials).
            with open(os.path.join(state_dir, "controller-request-%03d.json" % count["n"]), "wb") as f:
                f.write(raw)
            keep = ("content-type", "anthropic-version", "anthropic-beta", "user-agent", "x-app", "accept")
            hdr = {k: v for k, v in self.headers.items() if k.lower() in keep or k.lower().startswith("x-stainless")}
            hdr["Authorization"] = "Bearer " + controller_token()
            hdr["Accept-Encoding"] = "identity"
            c = http.client.HTTPSConnection("api.anthropic.com", timeout=900)
            c.request("POST", self.path[len("/anthropic"):], raw, hdr)
            r = c.getresponse()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() in ("content-type", "request-id", "retry-after"):
                    self.send_header(k, v)
            self.send_header("Connection", "close"); self.end_headers()
            self.close_connection = True
            seen = bytearray()
            while True:
                chunk = r.read1(65536)
                if not chunk:
                    break
                seen += chunk
                self.wfile.write(chunk); self.wfile.flush()
            use = {}
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                v = re.findall(rb'"%s":\s*(\d+)' % k.encode(), bytes(seen))
                use[k] = max(map(int, v)) if v else 0
            with open(clog, "a") as f:
                f.write(json.dumps({"n": count["n"], "status": r.status, "t": time.time(), **use}) + "\n")

    return H


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--socket", required=True)
    ap.add_argument("--state", required=True)
    a = ap.parse_args()
    os.makedirs(a.state, exist_ok=True)
    if os.path.exists(a.socket):
        os.unlink(a.socket)
    os.umask(0o077)
    srv = Server(a.socket, make_handler(a.state, Ledger(os.path.join(a.state, "ledger.jsonl"))))
    print("broker ready", flush=True)
    srv.serve_forever()
