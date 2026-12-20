"""Native integration test driver, not a plugin API example."""
import json
import os
from pathlib import Path
import statistics
import time

mode = os.environ["HSM_CASE"]
root = Path(os.environ["HERMES_HOME"])
assert root == Path.cwd() / "profile" and Path.cwd().name.startswith("hsm002-")
from hermes_constants import get_hermes_home
assert get_hermes_home().resolve() == root
from hermes_cli.plugins import discover_plugins
from model_tools import handle_function_call

discover_plugins()
log = root / "events"
name = "fixture-rule"
body = f"---\nname: {name}\ndescription: Use when testing fixtures.\n---\n# Rule\nKeep alpha.\n"
folder = root / "skills" / name
main = folder / "SKILL.md"
ref = "references/detail.md"
link = folder / ref
active = mode not in ("off", "disabled", "removed")
print(mode, flush=True)


def call(action, **kwargs):
    tool = action if action.startswith("skill") else "skill_manage"
    args = {"name": name, **kwargs}
    if tool == "skill_manage":
        args = dict(args, action=action) if action == "edit" else {"operations": [dict(args, action=action)]}
    log.write_text("")
    start = time.perf_counter_ns()
    raw = handle_function_call(tool, args, session_id="synthetic", task_id="probe")
    elapsed = (time.perf_counter_ns() - start) / 1e6
    events = trace()
    assert bool(events) == active
    if active and not mode.startswith("policy") and mode != "slow":
        assert events[:2] == ["pre_tool_call", "on_tool_start"] and events[-1] == "post_tool_call"
    try:
        result = json.loads(raw)
    except ValueError:
        result = {"success": False}
    if not timing:
        print(action, result.get("success"), events, round(elapsed, 2), flush=True)
    samples.append(elapsed)
    return result


def trace():
    return [action or hook for hook, action, keys in map(json.loads, log.read_text().splitlines())]


timing = False
samples = []
if active:
    from hermes_cli.plugins import has_hook
    assert all(has_hook(hook) for hook in ("on_session_finalize", "post_curator_run",
                                           "pre_approval_request", "post_approval_response"))
if mode == "off":
    assert call("create", content=body)["success"]
assert main.exists()
if mode.startswith("policy"):
    assert not call("patch", old_string="alpha", new_string="blocked").get("success")
    assert trace() == ["pre_tool_call", "post_tool_call"]
    assert "blocked" not in main.read_text()
    time.sleep(.2)
    raise SystemExit
if mode.startswith("stage"):
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from approval.write_approval import pending_count

    def inventory_digest():
        import subprocess
        import sys
        source = Path(__file__).resolve().parents[2] / 'src'
        script = ('import sys; sys.path.insert(0, sys.argv.pop(1)); '
                  'from hermes_skill_manager.cli import main; raise SystemExit(main())')
        config = root / 'config.yaml'
        before = main.read_bytes(), config.read_bytes()
        result = subprocess.check_output([sys.executable, '-IB', '-c', script, str(source),
                                          'inventory', 'scan', '--root', str(root), '--json'])
        assert (main.read_bytes(), config.read_bytes()) == before
        rows = json.loads(result)['skills']
        return next(row['main_digest'] for row in rows if row['display_name'] == name)

    for decision in ("reject", "approve"):
        old, new = ("alpha", "approved") if mode == "stage" else ("approved", "alpha")
        before_digest = inventory_digest()
        result = call("patch", old_string=old, new_string=new)
        assert result["staged"] and old in main.read_text()
        assert inventory_digest() == before_digest
        log.write_text("")
        handle_pending_subcommand("skills", [decision, result["pending_id"]])
        print(decision, trace())
        assert trace() == (["patched"] if decision == "approve" else [])
        assert pending_count("skills") == 0
        assert (new in main.read_text()) == (decision == "approve")
        assert (inventory_digest() != before_digest) == (decision == "approve")
    raise SystemExit
assert "Keep" in call("skill_view")["content"]
assert call("write_file", file_path=ref, file_content=mode)["success"]
assert link.read_text() == mode
if mode in ("restart", "error", "off", "removed"):
    from provider import exercise
    learned = f"fixture-{mode}"
    log.write_text("")
    def foreground_write():
        op = dict(name=learned, action="write_file", file_path="references/other.md",
                  file_content="parallel")
        raw = handle_function_call("skill_manage", {"operations": [op]}, session_id="second")
        assert json.loads(raw)["success"]

    hints = exercise(learned, body.replace(name, learned), ref,
                     foreground_write if mode == "restart" else None)
    assert hints == [active] * 9
    print("agent", trace(), flush=True)
    if active:
        assert trace().count("created") == trace().count("patched") == 1
        assert trace().count("edited") == (3 if mode == "restart" else 2)
        assert trace().count("pre_llm_call") == 1 and trace().count("pre_api_request") == 9
        print({row[0]: row[2] for row in map(json.loads, log.read_text().splitlines())
               if row[0] not in ("pre_tool_call", "on_tool_start", "post_tool_call")})
    else:
        assert not trace()
    dest = folder.with_name(learned)
    if mode == "restart":
        assert (dest / "references/other.md").read_text() == "parallel"
    from tools.skill_usage import get_record
    assert get_record(learned)["created_by"] == "agent"
    assert "learned" in (dest / "SKILL.md").read_text()
    assert (dest / ref).read_text() == "revised"
if mode == "slow":
    time.sleep(.2)
if mode in ("off", "healthy"):
    timing = True
    samples.clear()
    for _ in range(65):
        assert call("skill_view")["success"]
    print("ms median/p95", statistics.median(samples[5:]), sorted(samples[5:])[56])
    timing = False
if mode == "healthy":
    from tools import skill_usage as usage
    assert "healthy" in call("skill_view", name="fixture-alias", file_path=ref)["content"]
    assert call("delete")["success"] and not main.exists()
    assert call("create", content=body)["success"] and main.exists()
    assert call("patch", old_string="alpha", new_string="beta")["success"]
    assert "beta" in main.read_text() and "patched" in trace()
    assert call("skill_view")["success"]
    assert call("patch", content=body.replace("alpha", "gamma"))["success"]
    assert "gamma" in main.read_text()
    assert call("edit", content=body)["success"] and "alpha" in main.read_text()
    for text in ("one", "two"):
        assert call("write_file", file_path=ref, file_content=text)["success"]
        assert link.read_text() == text
    assert "two" in call("skill_view", file_path=ref)["content"]
    assert call("remove_file", file_path=ref)["success"] and not link.exists()
    before = main.read_bytes()
    from tools.skill_linter import lint_content
    findings = {item.rule for item in lint_content(body + " #123 #234 #345 #456")}
    print("lint", sorted(findings))
    assert "incident-log-shape" in findings
    assert not call("edit", content="invalid")["success"]
    assert not call("patch", old_string="missing", new_string="x")["success"]
    usage.set_locked(name, True)
    assert not call("patch", old_string="alpha", new_string="x")["success"]
    assert main.read_bytes() == before
    usage.set_locked(name, False)
    usage.set_pinned(name, True)
    assert not call("delete")["success"] and main.exists()
    assert call("patch", old_string="alpha", new_string="alpha pinned")["success"]
    assert "pinned" in main.read_text()
    usage.set_pinned(name, False)
    log.write_text("")
    main.write_bytes(before + b"direct")
    assert main.read_bytes() != before
    temp = folder / "next"
    temp.write_bytes(before)
    temp.replace(main)
    other = folder.with_name("fixture-other")
    other.mkdir()
    (other / "SKILL.md").write_text(body.replace(name, other.name))
    (other / "SKILL.md").unlink()
    other.rmdir()
    assert not trace() and main.read_bytes() == before
    usage.mark_agent_created(name)
    data = usage.load_usage()
    for key in ("created_at", "last_used_at", "last_viewed_at", "last_patched_at"):
        data[name][key] = "2001-01-01T00:00:00+00:00"
    assert usage.save_usage(data)
    from agent.curator import run_curator_review
    for dry in (True, False):
        log.write_text("")
        run_curator_review(synchronous=True, dry_run=dry, consolidate=False)
        print("curator", dry, trace())
        assert main.exists() == dry
        assert trace() == ([] if dry else ["archived"]) + ["post_curator_run"]
    log.write_text("")
    assert usage.restore_skill(name)[0] and main.exists()
    print("restore", trace())
    assert trace() == ["restored"]
