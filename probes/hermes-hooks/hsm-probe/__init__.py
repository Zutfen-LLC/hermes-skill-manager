"""Only for the disposable fixture. Never log messages, arguments or results."""
import json
import os
from pathlib import Path
import time

HOOKS = """pre_tool_call on_tool_start post_tool_call on_skill_lifecycle
pre_api_request pre_llm_call on_session_start on_session_end on_session_finalize post_curator_run
pre_approval_request post_approval_response""".split()


def register(ctx):
    if not os.getenv("HSM_CASE"):
        return
    root = Path(os.environ["HERMES_HOME"])

    def observer(hook):
        def record(**kw):
            mode = os.environ["HSM_CASE"]
            event = [hook, kw.get("action"), sorted(kw)]
            with (root / "events").open("a") as out:
                print(json.dumps(event), file=out)
            if hook == "pre_tool_call" and kw["args"].get("name") == "fixture-alias":
                return {"action": "modify", "args": {"name": "fixture-rule"}}
            if hook == "pre_llm_call" and "fixture" in kw.get("user_message", ""):
                return {"context": "HSM_HINT: revise the rule; preserve exceptions."}
            if hook == ("pre_tool_call" if mode.startswith("policy") else "on_tool_start"):
                if mode in ("error", "stage-error", "policy-error"):
                    raise RuntimeError("fixture")
                if mode == "directory":
                    (root / "absent" / "state").touch()
                if mode == "database":
                    raise ConnectionError("synthetic unavailable database")
                if mode.endswith("slow"):
                    time.sleep(0.15)
        return record

    # Fixture-only: test the documented request channel after a specific
    # synthetic result. Never match native review prompt wording or change tools.
    def guide(request, **kw):
        messages = request.get("messages") or []
        if messages and messages[-1].get("role") == "tool" and "fixture-restart" in str(messages[-1]):
            return {"request": {**request, "messages": [*messages, {
                "role": "user", "content": "HSM_TOPIC: reuse the existing reference."
            }]}}

    if os.environ["HSM_CASE"] == "restart":
        ctx.register_middleware("llm_request", guide)
    for hook in HOOKS:
        ctx.register_hook(hook, observer(hook))
