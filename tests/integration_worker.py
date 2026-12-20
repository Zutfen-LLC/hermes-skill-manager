"""Isolated native Hermes integration worker for the optional HSM adapter.

Run only with a disposable HERMES_HOME/profile and the pinned Hermes runtime.
This is a test driver, not part of the adapter API.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

mode = os.environ["HSM_CASE"]
root = Path(os.environ["HERMES_HOME"])
assert Path.cwd().name.startswith("hsm003-"), "run inside a disposable hsm003-* directory"

from hermes_constants import get_hermes_home  # noqa: E402
assert get_hermes_home().resolve() == root.resolve()

from hermes_cli.plugins import discover_plugins, get_plugin_manager  # noqa: E402
from model_tools import handle_function_call  # noqa: E402

discover_plugins()

ENABLED_MODES = {
    "healthy", "enabled_basic", "consumer_error", "saturation",
    "missing_hook_data", "invalid_manager_config", "reinstalled",
}
ACTIVE = mode in ENABLED_MODES
summary: dict[str, object] = {"mode": mode, "active": ACTIVE}


def adapter_module():
    matches = [
        module for name, module in list(sys.modules.items())
        if name.startswith("hermes_plugins.hermes_skill_manager")
        and hasattr(module, "register") and hasattr(module, "registration_state")
    ]
    if not matches:
        return None
    return sorted(matches, key=lambda item: len(getattr(item, "__name__", "")))[0]


module = adapter_module()
if ACTIVE:
    assert module is not None, "adapter module was not loaded"
    plugin = next(
        (entry for entry in get_plugin_manager().list_plugins()
         if entry.get("name") == "hermes-skill-manager"),
        None,
    )
    assert plugin is not None, "adapter plugin was not discovered"
    assert plugin.get("enabled") is True and not plugin.get("error"), plugin
    assert int(plugin.get("hooks") or 0) >= 2, plugin
    state = module.registration_state()
    assert state["registered"] == ["on_skill_lifecycle", "post_tool_call"], state
    assert state["failed"] == [], state
    summary["hooks"] = state["registered"]
else:
    assert module is None, f"adapter should not be loaded in mode {mode}"


def skill_body(name: str) -> str:
    return (
        f"---\nname: {name}\ndescription: Use when testing fixtures.\n---\n"
        "# Rule\nKeep alpha.\n"
    )


def call(name: str, action: str, **kwargs):
    tool = action if action.startswith("skill") else "skill_manage"
    args = {"name": name, **kwargs}
    if tool == "skill_manage":
        args = (dict(args, action=action) if action == "edit"
                else {"operations": [dict(args, action=action)]})
    raw = handle_function_call(tool, args, session_id="synthetic", task_id="probe")
    try:
        return json.loads(raw)
    except ValueError:
        return {"success": False}


def ensure_fixture_rule() -> None:
    name = "fixture-rule"
    main = root / "skills" / name / "SKILL.md"
    if not main.exists():
        result = call(name, "create", content=skill_body(name))
        assert result.get("success"), result


def exercise_ops(name: str) -> None:
    body = skill_body(name)
    folder = root / "skills" / name
    main = folder / "SKILL.md"
    ref = "references/detail.md"
    assert call(name, "create", content=body).get("success")
    assert main.exists()
    loaded = call(name, "skill_view")
    assert loaded.get("success") and "Keep" in loaded.get("content", ""), loaded
    assert call(name, "write_file", file_path=ref, file_content="detail").get("success")
    assert (folder / ref).read_text(encoding="utf-8") == "detail"
    viewed_ref = call(name, "skill_view", file_path=ref)
    assert viewed_ref.get("success") and viewed_ref.get("content") == "detail", viewed_ref
    assert call(name, "patch", old_string="alpha", new_string="learned").get("success")
    assert "learned" in main.read_text(encoding="utf-8")
    assert call(name, "skill_view", file_path=ref).get("success")


def exercise_learning(learned: str) -> None:
    """Reuse the deterministic HSM-002 background-review fixture."""
    repo_root = Path(__file__).resolve().parents[1]
    probes = str(repo_root / "probes" / "hermes-hooks")
    if probes not in sys.path:
        sys.path.insert(0, probes)
    from provider import exercise  # type: ignore

    ensure_fixture_rule()
    hints = exercise(learned, skill_body(learned), "references/detail.md")
    assert hints == [False] * 9, hints
    destination = root / "skills" / learned
    assert (destination / "SKILL.md").exists()
    assert "learned" in (destination / "SKILL.md").read_text(encoding="utf-8")
    assert (destination / "references/detail.md").read_text(encoding="utf-8") == "revised"
    from tools.skill_usage import get_record
    assert get_record(learned)["created_by"] == "agent"
    summary["learned"] = learned


ALLOWED_KEYS = {"kind", "action", "skill_name", "provenance", "tool_name", "status"}


def assert_safe_shape() -> None:
    notifications = module.get_boundary().recent_dicts()
    for item in notifications:
        assert set(item) == ALLOWED_KEYS, item
    dumped = json.dumps(notifications)
    for forbidden in ("Keep alpha", "session_id", "task_id", "args", "result", "\"content\""):
        assert forbidden not in dumped, forbidden


def assert_safe_notifications() -> None:
    assert_safe_shape()
    notifications = module.get_boundary().recent_dicts()
    assert notifications, "expected notifications"
    kinds = {item["kind"] for item in notifications}
    actions = {item["action"] for item in notifications if item["kind"] == "skill_lifecycle"}
    tools = {item["tool_name"] for item in notifications if item["kind"] == "tool_activity"}
    assert "skill_lifecycle" in kinds and "tool_activity" in kinds, kinds
    assert "created" in actions and "patched" in actions and "edited" in actions, actions
    assert "skill_manage" in tools and "skill_view" in tools, tools


if mode == "absent":
    ensure_fixture_rule()
    exercise_ops(os.environ.get("HSM_OPS_NAME", "fixture-absent"))
    exercise_learning("learn-absent")
elif mode == "disabled":
    ensure_fixture_rule()
    exercise_ops(os.environ.get("HSM_OPS_NAME", "fixture-disabled"))
elif mode in ("healthy", "enabled_basic", "invalid_manager_config"):
    ensure_fixture_rule()
    exercise_ops(os.environ.get("HSM_OPS_NAME", f"fixture-{mode.replace('_', '-')}"))
    assert_safe_notifications()
    if mode == "healthy":
        exercise_learning("learn-healthy")
        assert_safe_notifications()
        summary["stats"] = module.notification_stats()
elif mode == "consumer_error":
    module.reset_boundary(capacity=64, consumer=lambda item: (_ for _ in ()).throw(RuntimeError("consumer boom")))
    ensure_fixture_rule()
    exercise_ops(os.environ.get("HSM_OPS_NAME", "fixture-consumer-error"))
    assert_safe_notifications()
    exercise_learning("learn-consumer-error")
    stats = module.notification_stats()
    assert stats["consumer_errors"] > 0, stats
    assert stats["emitted"] >= 1 and stats["stored"] <= 64, stats
    assert_safe_shape()
    summary["stats"] = stats
elif mode == "saturation":
    module.reset_boundary(capacity=2)
    ensure_fixture_rule()
    exercise_ops(os.environ.get("HSM_OPS_NAME", "fixture-saturation"))
    stats = module.notification_stats()
    assert stats["capacity"] == 2 and stats["stored"] <= 2, stats
    assert stats["dropped"] > 0, stats
    assert stats["consumer_errors"] == 0, stats
    summary["stats"] = stats
elif mode == "missing_hook_data":
    ensure_fixture_rule()
    exercise_ops(os.environ.get("HSM_OPS_NAME", "fixture-missing-hook-data"))
    # Missing payload fields and non-string values must not escape.
    assert module.on_skill_lifecycle() is None
    assert module.on_post_tool_call() is None
    assert module.on_skill_lifecycle(action=object(), skill_name=None) is None
    assert module.on_post_tool_call(tool_name="skill_view", status=None, args={"content": "RAW"}) is None

    class PartialCtx:
        def __init__(self):
            self.registered = []

        def register_hook(self, name, callback):
            if name == "on_skill_lifecycle":
                raise KeyError("optional hook unavailable")
            self.registered.append(name)

    ctx = PartialCtx()
    assert module.register(ctx) is None
    assert ctx.registered == ["post_tool_call"], ctx.registered
    state = module.registration_state()
    assert state["registered"] == ["post_tool_call"], state
    assert state["failed"] == ["on_skill_lifecycle"], state
    summary["missing_hook_registration"] = state
elif mode == "removed":
    # Adapter removed: existing native skill still loads and native learning still works.
    existing = call("fixture-rule", "skill_view")
    assert existing.get("success") and "Keep" in existing.get("content", ""), existing
    exercise_ops(os.environ.get("HSM_OPS_NAME", "fixture-removed"))
    exercise_learning("learn-removed")
elif mode == "reinstalled":
    existing = call("fixture-rule", "skill_view")
    assert existing.get("success"), existing
    exercise_ops(os.environ.get("HSM_OPS_NAME", "fixture-reinstalled"))
    assert_safe_notifications()
    summary["stats"] = module.notification_stats()
else:
    raise SystemExit(f"unknown mode: {mode}")

summary["notification_stats"] = module.notification_stats() if module is not None else None
print("HSM_RESULT " + json.dumps(summary, sort_keys=True), flush=True)
