"""Isolated pinned-Hermes worker for proposal native semantics tests.

Run only with the pinned Hermes v1.0.2 runtime and a disposable profile under
a path containing ``hsm007-``. This is a test driver, not part of the product.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

root = Path(os.environ["HERMES_HOME"])
assert "hsm007-" in str(root), "run only inside a disposable hsm007-* profile"
mode = os.environ["HSM_PROPOSAL_MODE"]

from hermes_constants import get_hermes_home  # noqa: E402
assert get_hermes_home().resolve() == root.resolve()

from tools.skill_linter import lint_content  # noqa: E402
from tools import skill_manager_tool as smt  # noqa: E402
from agent.skill_utils import ESSENTIAL_SKILLS  # noqa: E402

summary: dict[str, object] = {"mode": mode}

if mode == "capacity":
    summary["max_chars"] = smt.MAX_SKILL_CONTENT_CHARS
    summary["at_limit"] = smt._validate_content_size("x" * smt.MAX_SKILL_CONTENT_CHARS)
    summary["over_limit"] = smt._validate_content_size("x" * (smt.MAX_SKILL_CONTENT_CHARS + 1))
    summary["essential"] = sorted(ESSENTIAL_SKILLS)
elif mode == "validate":
    payload = json.loads(Path(os.environ["HSM_PROPOSAL_INPUT"]).read_text(encoding="utf-8"))
    if payload.get("baseline"):
        target = (root / payload["baseline"]).resolve()
        assert target.is_relative_to(root.resolve())
        summary["baseline_length"] = len(target.read_text(encoding="utf-8-sig"))
    summary["length"] = len(payload["text"])
    summary["error"] = smt._validate_content_size(payload["text"])
elif mode == "lint":
    payload = json.loads(Path(os.environ["HSM_PROPOSAL_INPUT"]).read_text(encoding="utf-8"))
    summary["before"] = [[item.severity, item.rule, item.message]
                         for item in lint_content(payload["before"], skill_dir=None)]
    summary["after"] = [[item.severity, item.rule, item.message]
                        for item in lint_content(payload["after"], skill_dir=None)]
elif mode == "guards":
    from hermes_cli.plugins import discover_plugins  # noqa: E402
    from model_tools import handle_function_call  # noqa: E402

    discover_plugins()

    def call(name: str, action: str, **kwargs):
        arguments = {"name": name, **kwargs, "action": action}
        raw = handle_function_call("skill_manage", {"operations": [arguments]},
                                   session_id="synthetic", task_id="probe")
        try:
            return json.loads(raw)
        except ValueError:
            return {"raw": raw}

    results = {}
    for name in ("locked-skill", "pinned-skill", "agent-skill"):
        results[name] = call(name, "patch", old_string="Synthetic body.", new_string="Synthetic body patched.")
    results["pinned-delete"] = call("pinned-skill", "delete")
    summary["results"] = results
else:
    raise SystemExit(f"unknown mode: {mode}")

print("HSM_RESULT " + json.dumps(summary, sort_keys=True), flush=True)
