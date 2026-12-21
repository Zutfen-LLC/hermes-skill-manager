"""Native pilot worker. Run ONLY under the pinned Hermes interpreter in a disposable HERMES_HOME.

Modes (env HSM_MODE): ``learn`` (scripted repeated learning arm) and ``fixtures`` (native skill_view task
fixtures against an already-built disposable profile). Scripted loopback inference only: the endpoint is
127.0.0.1, answers from a fixed script, and bills nothing.
"""

from __future__ import annotations

import json
import math
import os
import re
import resource
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "src")]

root = Path(os.environ["HERMES_HOME"])
assert Path.cwd().name.startswith("hsm009-"), "run inside a disposable hsm009-* directory"

from hermes_constants import get_hermes_home  # noqa: E402

assert get_hermes_home().resolve() == root.resolve()

from hermes_cli.plugins import discover_plugins  # noqa: E402
from model_tools import handle_function_call  # noqa: E402

discover_plugins()

from qualification.hsm009 import synth  # noqa: E402
from qualification.hsm009.common import run_manager, tree_hashes, tree_digest  # noqa: E402
from hermes_skill_manager.guidance_plugin import assess_capacity  # noqa: E402

MODE = os.environ["HSM_MODE"]
OUT = Path(os.environ["HSM_OUT"])


def call(tool: str, args: dict) -> dict:
    raw = handle_function_call(tool, args, session_id="hsm009", task_id="pilot")
    try:
        return json.loads(raw)
    except ValueError:
        return {"success": False, "error": "non-json"}


def body_chars(text: str) -> int:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return len(text[end + 5:])
    return len(text)


def measure(name: str) -> dict:
    package = root / "skills" / name
    main = (package / "SKILL.md").read_bytes()
    files = [p for p in package.rglob("*") if p.is_file() and p.name != "SKILL.md"]
    cap = assess_capacity(main, mode="patch_baseline")
    return {"body_chars": body_chars(main.decode("utf-8")), "main_bytes": len(main),
            "supporting_count": len(files), "supporting_bytes": sum(p.stat().st_size for p in files),
            "package_bytes": len(main) + sum(p.stat().st_size for p in files),
            "full_file_chars": cap.consumed, "remaining_chars": cap.remaining,
            "capacity_status": cap.status}


class Counters:
    requests = 0
    request_bytes = 0
    response_bytes = 0
    prompt_tokens_est = 0
    completion_tokens_est = 0


def run_round(calls: list[dict]) -> dict:
    """One scripted foreground learning conversation: one request with N native tool calls, one to finish."""
    from run_agent import AIAgent

    outcomes: dict[int, dict] = {}
    seen = {"first": False}

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            req = json.loads(body)
            if "messages" not in req:
                self.send_error(400)
                return
            Counters.requests += 1
            Counters.request_bytes += len(body)
            prompt = math.ceil(len(body) / 4)
            messages = req["messages"]
            if messages and messages[-1].get("role") == "tool":
                for message in messages:
                    if message.get("role") == "tool":
                        index = int(str(message.get("tool_call_id", "call_-1")).split("_")[-1])
                        raw_content = str(message.get("content") or "")
                        try:  # tolerate trailing native guard text after the JSON payload
                            parsed, _ = json.JSONDecoder().raw_decode(raw_content.lstrip() or "{}")
                        except ValueError:
                            parsed = {}
                        if isinstance(parsed, str):  # native repeated-failure guard re-wraps the JSON payload
                            try:
                                parsed = json.loads(parsed)
                            except ValueError:
                                parsed = {}
                        if not isinstance(parsed, dict):
                            parsed = {}
                        detail = parsed.get("error") or parsed.get("message") or raw_content
                        outcomes[index] = {"success": parsed.get("success") is True,
                                           "error": None if parsed.get("success") is True else str(detail)[:200]}
                msg = dict(role="assistant", content="Finished.")
                finish = "stop"
            else:
                seen["first"] = True
                tool_calls = [dict(index=i, type="function", id=f"call_{i}", function=dict(
                    name="skill_manage", arguments=json.dumps(c["args"]))) for i, c in enumerate(calls)]
                msg = dict(role="assistant", content=None, tool_calls=tool_calls)
                finish = "tool_calls"
            completion = math.ceil(len(json.dumps(msg)) / 4)
            Counters.prompt_tokens_est += prompt
            Counters.completion_tokens_est += completion
            usage = dict(prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion)
            stream = req.get("stream")
            choice = dict(index=0, finish_reason=finish)
            choice["delta" if stream else "message"] = msg
            data = json.dumps(dict(id=f"fixture-{Counters.requests}", created=1, model="fixture",
                                   object="chat.completion.chunk" if stream else "chat.completion",
                                   choices=[choice], usage=usage))
            if stream:
                data = f"data: {data}\n\ndata: [DONE]\n\n"
            Counters.response_bytes += len(data)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
            self.end_headers()
            self.wfile.write(data.encode())

    with HTTPServer(("127.0.0.1", 0), Endpoint) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            agent = AIAgent(base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="fixture",
                            provider="custom", model="fixture", api_mode="chat_completions",
                            enabled_toolsets=["skills"], max_iterations=6, skip_memory=True,
                            skip_context_files=True, quiet_mode=True)
            result = agent.run_conversation("Apply the scripted learning for this round.")
            completed = bool(result.get("completed"))
        finally:
            server.shutdown()
            thread.join()
    return {"completed": completed, "outcomes": outcomes}


def adapter_module():
    matches = [m for n, m in list(sys.modules.items())
               if n.startswith("hermes_plugins.hermes_skill_manager") and hasattr(m, "register")
               and hasattr(m, "registration_state")]
    return sorted(matches, key=lambda m: len(m.__name__))[0] if matches else None


def learn() -> None:
    arm = os.environ["HSM_ARM"]
    reconcile = os.environ.get("HSM_RECONCILE") == "1"
    module = adapter_module()
    adapter_expected = arm in ("C_enabled", "C_faulting")
    assert (module is not None) == adapter_expected, (arm, module)
    if arm == "C_faulting":
        def boom(item):
            raise RuntimeError("synthetic adapter fault")
        module.reset_boundary(capacity=64, consumer=boom)
    home = Path(os.environ["HOME"])
    report = {"arm": arm, "rounds": [], "reconcile": [], "adapter": None}
    names = [s.name for s in synth.specs()]
    started = time.monotonic()
    state = root / "skill-manager" / "state"
    if reconcile:
        first = run_manager(["inventory", "reconcile", "--root", str(root), "--json"], home)
        report["reconcile"].append({"round": -1, "rc": first["rc"], "wall_s": first["wall_s"],
                                    "cpu_s": first["cpu_s"], "peak_rss_kib": first["peak_rss_kib"],
                                    "status": (first["json"] or {}).get("status")})
    for rnd in range(synth.ROUNDS):
        calls = synth.round_operations(rnd)
        outcome = run_round(calls)
        ok = {}
        for index, call_spec in enumerate(calls):
            key = call_spec["skill"] + (":ref" if call_spec.get("kind") == "reference" else "")
            ok[key] = outcome["outcomes"].get(index, {"success": False, "error": "no tool result"})
        entry = {"round": rnd, "completed": outcome["completed"], "outcomes": ok,
                 "skills": {n: measure(n) for n in names}}
        if reconcile:
            rec = run_manager(["inventory", "reconcile", "--root", str(root), "--json"], home)
            db = state / "inventory.sqlite3"
            report["reconcile"].append({
                "round": rnd, "rc": rec["rc"], "wall_s": rec["wall_s"], "cpu_s": rec["cpu_s"],
                "peak_rss_kib": rec["peak_rss_kib"], "status": (rec["json"] or {}).get("status"),
                "db_bytes": db.stat().st_size if db.exists() else None,
                "error": ((rec["json"] or {}).get("error") or "")[:160] if rec["rc"] not in (0, 3) else None})
        report["rounds"].append(entry)
    # Native background-review learning (the accepted deterministic HSM-002 fixture) after the pilot rounds.
    probes = str(REPO / "probes" / "hermes-hooks")
    sys.path.insert(0, probes)
    from provider import exercise  # type: ignore
    config = root / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8").replace("creation_nudge_interval: 0",
                                                                 "creation_nudge_interval: 1"), encoding="utf-8")
    body = ("---\nname: {n}\ndescription: Use when testing fixtures.\n---\n# Rule\nKeep alpha.\n")
    fixture = call("skill_manage", {"operations": [{"action": "create", "name": "fixture-rule",
                                                    "content": body.format(n="fixture-rule")}]})
    learned = f"learn-{arm.lower().replace('_', '-')}"
    hints = exercise(learned, body.format(n=learned), "references/detail.md")
    report["background_review"] = {
        "fixture_created": bool(fixture.get("success")), "requests": len(hints),
        "persisted": (root / "skills" / learned / "SKILL.md").exists()
        and "learned" in (root / "skills" / learned / "SKILL.md").read_text(encoding="utf-8")
        and (root / "skills" / learned / "references/detail.md").read_text(encoding="utf-8") == "revised"}
    if module is not None:
        report["adapter"] = module.notification_stats()
    usage = resource.getrusage(resource.RUSAGE_SELF)
    report["inference"] = {"endpoint": "scripted-loopback", "requests": Counters.requests,
                           "request_bytes": Counters.request_bytes, "response_bytes": Counters.response_bytes,
                           "prompt_tokens_estimated": Counters.prompt_tokens_est,
                           "completion_tokens_estimated": Counters.completion_tokens_est,
                           "token_basis": "scripted usage = ceil(bytes/4); an observation, not billing",
                           "actual_spend_usd": 0.0}
    report["native_process"] = {"cpu_s": usage.ru_utime + usage.ru_stime, "peak_rss_kib": usage.ru_maxrss,
                                "wall_s": time.monotonic() - started}
    skills = root / "skills"
    report["package_hashes"] = {n: tree_digest(tree_hashes(skills / n)) for n in names}
    report["package_files"] = {n: tree_hashes(skills / n) for n in names}
    OUT.write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
    print("HSM009_DONE", flush=True)


def fixtures() -> None:
    spec = json.loads(Path(os.environ["HSM_FIXTURE_SPEC"]).read_text(encoding="utf-8"))
    results = {}
    for name, expect in spec["skills"].items():
        view = call("skill_view", {"name": name})
        content = view.get("content", "") if view.get("success") else ""
        refs = sorted(set(re.findall(r"references/[A-Za-z0-9_./-]+\.md", content)))
        loaded = {}
        for ref in refs:
            got = call("skill_view", {"name": name, "file_path": ref})
            loaded[ref] = got.get("content", "") if got.get("success") else None
        common = {tok: tok in content for tok in expect["common"]}
        conditional = {tok: (tok in content) or any(v and tok in v for v in loaded.values())
                       for tok in expect["conditional"]}
        via_ref = [tok for tok, found in conditional.items() if found and tok not in content]
        results[name] = {
            "loaded": view.get("success", False), "common_path_chars": len(content),
            "common_total": len(common), "common_found": sum(common.values()),
            "conditional_total": len(conditional), "conditional_found": sum(conditional.values()),
            "conditional_via_reference": len(via_ref),
            "reference_mentions": len(refs), "reference_accessible": sum(v is not None for v in loaded.values()),
            "reference_bytes": sum(len(v.encode()) for v in loaded.values() if v is not None)}
    OUT.write_text(json.dumps(results, indent=1, sort_keys=True), encoding="utf-8")
    print("HSM009_DONE", flush=True)


{"learn": learn, "fixtures": fixtures}[MODE]()
