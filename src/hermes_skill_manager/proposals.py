"""Reviewable, private compaction proposals for one eligible skill.

Generation is read-only with respect to native skill files: the candidate,
unified diff, mapping and provenance are written only to a private artifact
directory outside the native skill store, and only after the source has been
re-read and verified unchanged. A failed, stale or unsafe generation leaves
the original package byte-for-byte untouched.
"""

from __future__ import annotations

from datetime import datetime, timezone
import difflib
import hashlib
import json
import os
import shutil
from pathlib import Path, PurePosixPath
import stat
import subprocess
import sys
import tempfile
from typing import Any, Optional

from . import PACKAGE_NAME, __version__
from .inventory_scan import DIR
from .proposal_provider import ProviderConfig, ProviderError, build_provider
from .proposal_source import (
    PINNED_HERMES_REVISION,
    PackageSnapshot,
    ProposalRejected,
    evaluate_native_state,
    open_session,
    select_package,
    snapshot_package,
)
from .proposal_transform import (
    apply_plan,
    build_sections,
    check_source_references,
    deterministic_plan,
    parse_blocks,
    parse_document,
    validate_plan,
)

GENERATOR = "hermes-skill-manager-compaction-proposal-v1"


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _source_document(snapshot: PackageSnapshot) -> dict[str, Any]:
    from .guidance_plugin import assess_capacity

    baseline = assess_capacity(snapshot.main.data, mode="patch_baseline")
    bom, _frontmatter, body, _ = parse_document(snapshot.main.data)
    return {
        "relative_path": snapshot.relative,
        "declared_name": snapshot.declared_name,
        "directory_name": snapshot.dir_name,
        "package_digest": snapshot.package_digest,
        "identity": "package digest over sorted [package-relative path, bytes, SHA-256] entries plus per-file hashes",
        "main_sha256": snapshot.main.sha256,
        "main_bytes": snapshot.main.size,
        "body_chars": len(body),
        "native_content_chars": baseline.consumed,
        "files": [{"path": rel, "bytes": entry.size, "sha256": entry.sha256}
                  for rel, entry in sorted(snapshot.files.items())],
    }


def _provider_document(config: ProviderConfig, plan_calls: int, cost: float, metadata: dict[str, Any]) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "name": config.name,
        "deterministic": bool(metadata.get("deterministic", config.name == "deterministic")),
        "calls": plan_calls,
        "estimated_cost_usd": round(float(cost), 6),
        "max_cost_usd": config.max_cost_usd,
    }
    if config.name == "fake":
        doc["fake_mode"] = config.fake_mode
    if config.model and config.name != "deterministic":
        doc["model"] = config.model
    if metadata.get("endpoint_host"):
        doc["endpoint_host"] = metadata["endpoint_host"]
    if config.name == "openai-compatible":
        doc["skill_transmission_opt_in"] = bool(config.allow_skill_transmission)
        doc["api_key_recorded"] = False
        doc["synthetic_transport"] = metadata["synthetic_transport"]
        doc["pre_dispatch_cost_bound_usd"] = metadata["pre_dispatch_cost_bound_usd"]
    return doc


# Bytes of tools/skill_linter.py from PINNED_HERMES_REVISION, independently
# checked at reuse; neither HEAD alone nor an installation stamp binds bytes.
PINNED_LINTER_SHA256 = "3ad5d1303ddf3f012f423e80485d6481aa47c1d58c89201a1c9ef7d24818d741"
PINNED_SKILL_UTILS_SHA256 = "3d6c51f791fd97c4ccc327609af3cacff5c0917e31d8508d52cec0eb21d6cdd7"


def load_native_lint(root: Path):
    """Run verified linter bytes from a caller-trusted pinned Git checkout."""
    import types

    try:
        path = Path(root).resolve()
        linter = path / "tools" / "skill_linter.py"
        completed = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel", "HEAD"],
                                   capture_output=True, text=True, timeout=15, check=True)
        repo, revision = completed.stdout.splitlines()
        if Path(repo).resolve() != path or revision != PINNED_HERMES_REVISION or linter.resolve() != linter:
            raise ValueError("not the pinned checkout")
        dependency = path / "agent" / "skill_utils.py"
        if dependency.resolve() != dependency or _sha256(dependency.read_bytes()) != PINNED_SKILL_UTILS_SHA256:
            raise ValueError("native frontmatter dependency differs from the pin")
        data = linter.read_bytes()
        if _sha256(data) != PINNED_LINTER_SHA256:
            raise ValueError("linter bytes differ from the pin")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        raise ProposalRejected("native_lint_unavailable", "native lint requires the pinned Git checkout and exact linter bytes") from None

    # Native dependencies/configuration remain a trust assumption: this is
    # explicitly requested Python execution, not a sandbox or whole-tree attestation.
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
    name = "_hsm_pinned_native_linter"
    old_module = sys.modules.get(name)
    module = types.ModuleType(name)
    module.__file__ = str(linter)
    sys.modules[name] = module
    dont_write = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        exec(compile(data, str(linter), "exec"), module.__dict__)
        if Path(module._skill_utils.__file__).resolve() != path / "agent" / "skill_utils.py":
            raise ValueError("native lint dependency is outside the selected checkout")
    except Exception as exc:
        raise ProposalRejected("native_lint_unavailable", f"could not run pinned skill_linter: {type(exc).__name__}") from None
    finally:
        sys.dont_write_bytecode = dont_write
        if old_module is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = old_module
    return module, revision


def _lint_findings(module, content: str) -> list[dict[str, str]]:
    dont_write = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        findings = module.lint_content(content, skill_dir=None)
    finally:
        sys.dont_write_bytecode = dont_write
    return [{"severity": item.severity, "rule": item.rule, "message": item.message} for item in findings]


def _native_lint_document(native_hermes: Optional[Path], source: PackageSnapshot,
                          result) -> dict[str, Any]:
    if native_hermes is None:
        return {"status": "not_requested",
                "note": "native advisory lint was not invoked; structural mapping is not a lint or equivalence claim"}
    module, revision = load_native_lint(native_hermes)
    before = _lint_findings(module, source.main.data.decode("utf-8-sig"))
    after = _lint_findings(module, result.candidate_files["SKILL.md"].decode("utf-8-sig"))
    before_keys = {(item["severity"], item["rule"], item["message"]) for item in before}
    after_keys = {(item["severity"], item["rule"], item["message"]) for item in after}
    return {
        "status": "available",
        "source": "pinned Hermes tools/skill_linter.py",
        "revision": revision,
        "linter_sha256": PINNED_LINTER_SHA256,
        "skill_utils_sha256": PINNED_SKILL_UTILS_SHA256,
        "trust": "caller-trusted checkout, imported dependencies, native config and Python environment; not sandboxed",
        "scope": "content checks with skill_dir=None; on-disk dangling-link and forbidden-file checks are not included",
        "before": before,
        "after": after,
        "introduced": [item for item in after if (item["severity"], item["rule"], item["message"]) not in before_keys],
        "resolved": [item for item in before if (item["severity"], item["rule"], item["message"]) not in after_keys],
        "note": "Advisory lint findings are reused as-is; they neither prove nor certify semantic equivalence.",
    }


def _make_diff(old_bytes: Optional[bytes], new_bytes: bytes, rel: str) -> str:
    old_text = old_bytes.decode("utf-8-sig") if old_bytes is not None else ""
    new_text = new_bytes.decode("utf-8-sig")
    chunks = list(difflib.unified_diff(
        old_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
        fromfile=f"a/{rel}" if old_bytes is not None else "/dev/null", tofile=f"b/{rel}"))
    text = "".join(chunks)
    if text and not text.endswith("\n"):
        text += "\n"
    return text


def _summary_text(report: dict[str, Any]) -> str:
    lines = [f"STATUS: {report['status']}"]
    if report.get("reason"):
        lines.append(f"REASON: {report['reason']} ({report.get('detail') or ''})")
    if "source" in report:
        source = report["source"]
        lines.append(f"SOURCE: {source['relative_path']} name={source['declared_name']} digest={source['package_digest']}")
    if "eligibility" in report and "protection" in report["eligibility"]:
        protection = report["eligibility"]["protection"]
        lines.append("PROTECTION: " + ", ".join(
            f"{key}={protection[key] if protection[key] is not None else 'unknown'}"
            for key in ("locked", "pinned", "essential", "ownership", "approval_gate", "inline_shell")))
    proposal = report.get("proposal")
    if proposal:
        lines.append(f"PROPOSAL: {proposal['status']}; candidate_digest={proposal['candidate_digest']}")
        for label in ("body_chars", "main_bytes", "supporting_bytes", "package_bytes"):
            metric = proposal["metrics"][label]
            lines.append(f"  {label}: {metric['before']} -> {metric['after']} (delta {metric['delta']}, percent {metric['percent']})")
        capacity = proposal["native_capacity"]
        lines.append(f"  native_capacity: limit={capacity['limit']} before_chars={capacity['before']['content_chars']} "
                     f"after_chars={capacity['after']['content_chars']} "
                     f"remaining {capacity['before']['remaining_chars']} -> {capacity['after']['remaining_chars']} "
                     f"excess {capacity['before']['over_limit_chars']} -> {capacity['after']['over_limit_chars']} "
                     f"headroom_recovered={capacity['headroom_recovered_chars']}")
        load = proposal["load_change"]
        lines.append(f"  common_path: main_bytes {load['common_path']['before']['main_bytes']} -> "
                     f"{load['common_path']['after']['main_bytes']}; "
                     f"conditional_references bytes {load['conditional_references']['before']['bytes']} -> "
                     f"{load['conditional_references']['after']['bytes']}")
        lines.append(f"  mapping: blocks={len(proposal['mapping'])} "
                     f"verified={sum(1 for item in proposal['mapping'] if item.get('verified'))} "
                     f"actions={proposal['plan']['actions']}")
        for warning in proposal["warnings"]:
            lines.append(f"  warning {warning['code']}: {warning['message']}")
    for warning in report.get("warnings", []):
        lines.append(f"WARNING {warning['code']}: {warning['message']}")
    lint = report.get("native_lint")
    if lint:
        lines.append(f"NATIVE_LINT: {lint['status']}")
    if "native_source_preserved" in report:
        lines.append("NATIVE_SOURCE_PRESERVED: " + ("byte-for-byte" if report["native_source_preserved"]["byte_for_byte"] else "CHANGED"))
    artifacts = report.get("artifacts")
    if artifacts:
        lines.append(f"ARTIFACTS: written={artifacts['written']} directory={artifacts['directory']}")
    lines.append("NOTE: structural mapping and verbatim containment do not prove semantic equivalence; human review is required.")
    return "\n".join(lines) + "\n"


def render_proposal(report: dict[str, Any]) -> str:
    return _summary_text(report)


def _strip_excerpts(report: dict[str, Any]) -> dict[str, Any]:
    if "proposal" not in report:
        return report
    stripped = json.loads(json.dumps(report))
    for item in stripped["proposal"].get("mapping", []):
        item.pop("excerpt", None)
    return stripped


def _validate_destination(path: Path, root: Path, configured: Optional[tuple[Path, ...]]) -> Path:
    target = Path(os.path.abspath(str(path)))
    parent = target.parent
    if not parent.is_dir():
        raise ProposalRejected("artifact_destination_unsafe", "artifact parent directory does not exist")
    if target.is_symlink():
        raise ProposalRejected("artifact_destination_unsafe", "artifact destination must not be a symlink")
    try:
        resolved_parent = parent.resolve(strict=True)
        resolved_target = resolved_parent / target.name
    except (OSError, RuntimeError):
        raise ProposalRejected("artifact_destination_unsafe", "artifact destination cannot be resolved") from None
    if configured is None:
        raise ProposalRejected("artifact_destination_unsafe", "configured native skill stores are unknown")
    for store in ((root / "skills").resolve(), *configured):
        if resolved_target.is_relative_to(store) or store.is_relative_to(resolved_target):
            raise ProposalRejected("artifact_inside_native_skills", "artifact destination overlaps a native skill store")
    if resolved_target == root.resolve():
        raise ProposalRejected("artifact_destination_unsafe", "artifact destination overlaps the profile")
    if resolved_target.exists():
        if not resolved_target.is_dir():
            raise ProposalRejected("artifact_destination_unsafe", "artifact destination exists and is not a directory")
        info = os.lstat(resolved_target)
        if os.geteuid() != info.st_uid or info.st_mode & 0o077:
            raise ProposalRejected("artifact_destination_not_private",
                                   "existing artifact destination must be owned by this user and not group/world accessible")
        if any(resolved_target.iterdir()):
            raise ProposalRejected("artifact_destination_not_empty", "artifact destination exists and is not empty")
    return resolved_target


def _mkdir_under(base: Path, relative: str) -> Path:
    current = base
    for part in PurePosixPath(relative).parts:
        current = current / part
        if not current.exists():
            current.mkdir(mode=0o700)
        elif current.is_symlink() or not current.is_dir():
            raise ProposalRejected("artifact_write_failed", "artifact staging path is unsafe")
    return current


def _write_private(path: Path, data: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(data)
        while view:
            written = os.write(descriptor, view)
            view = view[written:]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _artifact_payload(report: dict[str, Any], source: PackageSnapshot,
                      result, candidate_files: dict[str, bytes]) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    payload = json.loads(json.dumps(report))
    payload["artifacts"] = {"written": True, "directory": report["artifacts"]["directory"],
                            "files": report["artifacts"]["files"]}
    files["proposal.json"] = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    diff_parts = []
    if "SKILL.md" in {change["path"] for change in result.changed_files}:
        diff_parts.append(_make_diff(source.main.data, candidate_files["SKILL.md"], "SKILL.md"))
    for change in result.changed_files:
        if change["path"] == "SKILL.md":
            continue
        rel = change["path"]
        existing = source.files.get(rel)
        diff_parts.append(_make_diff(existing.data if existing else None, candidate_files[rel], rel))
    files["proposal.diff"] = "".join(diff_parts).encode("utf-8")
    files["summary.txt"] = _summary_text(report).encode("utf-8")
    files["candidate/SKILL.md"] = candidate_files["SKILL.md"]
    for change in result.changed_files:
        if change["path"] != "SKILL.md":
            files[f"candidate/{change['path']}"] = candidate_files[change["path"]]
    return files


def _write_artifacts(target: Path, files: dict[str, bytes], revalidate) -> None:
    staging = Path(tempfile.mkdtemp(prefix=".hsm-proposal-", dir=str(target.parent)))
    try:
        os.chmod(staging, 0o700)
        for rel in sorted(files):
            destination = staging / rel
            if "/" in rel:
                _mkdir_under(staging, str(PurePosixPath(rel).parent))
            _write_private(destination, files[rel])
        readback = json.loads((staging / "proposal.json").read_text(encoding="utf-8"))
        if readback.get("proposal", {}).get("candidate_digest") != json.loads(files["proposal.json"]).get("proposal", {}).get("candidate_digest"):
            raise ProposalRejected("artifact_verification_failed", "proposal.json readback did not match")
        digests = {item["path"]: item["sha256"] for item in readback["proposal"]["candidate_manifest"]}
        for rel in [name for name in files if name.startswith("candidate/")]:
            rel_in_package = rel.removeprefix("candidate/")
            if _sha256((staging / rel).read_bytes()) != digests.get(rel_in_package):
                raise ProposalRejected("artifact_verification_failed", f"candidate readback mismatch: {rel}")
        revalidate()
        os.rename(staging, target)
        staging = None  # type: ignore[assignment]
        try:
            dir_fd = os.open(str(target.parent), os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    except BaseException:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        raise


def run_proposal(root: Path, selector: str, *, artifact_dir: Optional[Path] = None,
                 provider_config: Optional[ProviderConfig] = None,
                 native_hermes: Optional[Path] = None, now: Optional[str] = None,
                 profile_name: Optional[str] = None, _inspect_candidate=None) -> dict[str, Any]:
    config = provider_config or ProviderConfig()
    generated_at = now or _utcnow()
    report: dict[str, Any] = {
        "schema_version": 1,
        "tool": {"name": PACKAGE_NAME, "version": __version__},
        "generated_at": generated_at,
        "profile": {"root": str(root), "name": profile_name},
        "selector": selector,
        "status": "rejected",
        "dry_run": artifact_dir is None,
    }
    store_fd = None
    snapshot = None
    entry = None
    try:
        store_fd, index, state = open_session(root)
        entry = select_package(index, selector, store=root / "skills")
        snapshot = snapshot_package(store_fd, root / "skills", root, entry)
        report["source"] = _source_document(snapshot)
        eligibility = evaluate_native_state(snapshot, index, state)
        report["review_context"] = _review_context(state)
        report["eligibility"] = eligibility
        report["warnings"] = list(eligibility.get("warnings", []))
        if not eligibility["eligible"]:
            report.update(status="rejected", reason=eligibility["reason"], detail=eligibility["detail"])
            return report

        target = (_validate_destination(Path(artifact_dir), root, state.configured_stores)
                  if artifact_dir is not None else None)
        _, frontmatter, body, _ = parse_document(snapshot.main.data)
        report["warnings"].extend(check_source_references(frontmatter + body, {
            rel: item.data for rel, item in snapshot.supporting.items()}))
        if any(w["code"] == "existing_broken_reference" for w in report["warnings"]):
            raise ProposalRejected("unresolved_reference", "source contains unresolved package references; no verified candidate")

        def revalidate() -> None:
            # Reopen the current store path (not just the original FD) and
            # rebuild every claim: a new peer or alias can revoke eligibility.
            current_store, current_index, current_state = open_session(root)
            try:
                try:
                    current_entry = select_package(current_index, selector, store=root / "skills")
                except ProposalRejected as exc:
                    raise ProposalRejected("protection_changed", f"native identity changed: {exc.reason}") from None
                current = snapshot_package(current_store, root / "skills", root, current_entry)
                if current.relative != snapshot.relative or current.package_digest != snapshot.package_digest:
                    raise ProposalRejected("source_changed", "native source changed during generation; no artifacts published")
                eligibility_now = evaluate_native_state(current, current_index, current_state)
                if not eligibility_now["eligible"]:
                    raise ProposalRejected("protection_changed",
                                           f"native protection/ownership changed during generation: {eligibility_now['detail']}")
                if _inspect_candidate is not None and eligibility_now != eligibility:
                    raise ProposalRejected("protection_changed", "native protection observations changed during review")
                if target is not None and _validate_destination(Path(artifact_dir), root, current_state.configured_stores) != target:
                    raise ProposalRejected("artifact_destination_unsafe", "artifact destination changed during generation")
                if _review_context(current_state) != report["review_context"]:
                    raise ProposalRejected("configuration_changed", "native configuration changed during observation")
                report["native_source_preserved"] = {
                    "byte_for_byte": True, "checked_paths": len(snapshot.files),
                    "before": {rel: item.sha256 for rel, item in sorted(snapshot.files.items())},
                    "after": {rel: item.sha256 for rel, item in sorted(current.files.items())},
                }
            finally:
                os.close(current_store)

        blocks = parse_blocks(body, len(snapshot.main.data.decode("utf-8-sig").splitlines(keepends=True)) - len(body.splitlines(keepends=True)) + 1)
        sections = build_sections(blocks)
        if not blocks:
            raise ProposalRejected("unsupported_content", "SKILL.md body has no analyzable content")

        warnings: list[dict[str, Any]] = list(report["warnings"])
        baseline_plan = deterministic_plan(blocks, warnings)
        request_blocks = []
        for block in blocks:
            hint = baseline_plan[block.id]
            request_blocks.append({
                "id": block.id, "kind": block.kind, "text": block.text,
                "flags": list(block.flags), "relocation_allowed": block.relocation_allowed,
                "suggested_reference": block.suggested_reference,
                "duplicate_of": hint.get("retained") if hint["action"] == "deduplicate" else None,
            })
        request = {"skill_name": snapshot.declared_name, "package_digest": snapshot.package_digest,
                   "blocks": request_blocks,
                   "supporting_files": [{"path": rel, "bytes": entry.size}
                                        for rel, entry in sorted(snapshot.supporting.items())]}
        provider = build_provider(config)
        if config.name == "deterministic":
            plan = validate_plan(blocks, baseline_plan,
                                 {rel: item.data for rel, item in snapshot.supporting.items()})
            provider_meta = _provider_document(config, 0, 0.0, {"deterministic": True})
            notes: list[str] = []
        else:
            revalidate()
            # This is an eligibility observation, not the post-call hash receipt.
            report.pop("native_source_preserved", None)
            provider_plan = provider.generate(request)
            plan = validate_plan(blocks, provider_plan.dispositions,
                                 {rel: item.data for rel, item in snapshot.supporting.items()})
            provider_meta = _provider_document(config, provider_plan.calls, provider_plan.estimated_cost_usd,
                                               provider_plan.metadata)
            notes = list(provider_plan.review_notes)
        # Warnings were mutated by deterministic_plan; keep the final set.
        result = apply_plan(snapshot, blocks, sections, plan, warnings, generated_at)
        lint_document = _native_lint_document(native_hermes, snapshot, result)
        report["native_lint"] = lint_document
        report["status"] = result.status
        if result.status == "no_changes":
            report["reason"] = "no_changes_proposed"
            report["detail"] = "no exact duplicate or relocatable conditional/incident prose was found"
        report["proposal"] = {
            "status": result.status,
            "changed_files": result.changed_files,
            "candidate_digest": result.candidate_digest,
            "candidate_manifest": [{"path": rel, "bytes": len(data), "sha256": _sha256(data)}
                                   for rel, data in sorted(result.candidate_files.items())],
            "metrics": result.metrics,
            "native_capacity": result.native_capacity,
            "load_change": result.load,
            "mapping": result.mapping,
            "warnings": result.warnings,
            "references": result.references,
            "verification": result.verification,
            "plan": result.plan_summary,
        }
        report["provenance"] = {
            "generated_at": generated_at,
            "manager_version": __version__,
            "generator": GENERATOR,
            "provider": provider_meta,
            "pinned_hermes_revision": PINNED_HERMES_REVISION,
            "capacity_formula": "HSM-006 assess_capacity modes patch_baseline and exact candidate; not write authorization",
            "ordering": "deterministic",
        }
        if notes:
            report["proposal"]["provider_notes"] = notes
        report["artifacts"] = {"written": False, "directory": None, "files": []}

        if result.status == "proposed" and target is not None:
            revalidate()  # before any staging write
            report.pop("native_source_preserved", None)
            report["artifacts"] = {
                "written": True, "directory": str(target),
                "files": sorted(["proposal.json", "proposal.diff", "summary.txt",
                                 "candidate/SKILL.md",
                                 *[f"candidate/{change['path']}" for change in result.changed_files
                                   if change["path"] != "SKILL.md"]]),
            }
            payload_files = _artifact_payload(report, snapshot, result, result.candidate_files)

            _write_artifacts(target, payload_files, revalidate)
        else:
            revalidate()
            if _inspect_candidate is not None and result.status == "proposed":
                _inspect_candidate(snapshot, result, revalidate)
        return report
    except ProposalRejected as exc:
        report.update(status="rejected", reason=exc.reason, detail=exc.detail)
        report["artifacts"] = {"written": False, "directory": None, "files": []}
        return report
    except ProviderError as exc:
        report.update(status="rejected", reason=exc.reason, detail=exc.detail)
        report["artifacts"] = {"written": False, "directory": None, "files": []}
        return report
    except OSError as exc:
        report.update(status="rejected", reason="io_error", detail=f"{type(exc).__name__}: {exc}")
        report["artifacts"] = {"written": False, "directory": None, "files": []}
        return report
    finally:
        if store_fd is not None and snapshot is not None and entry is not None and "native_source_preserved" not in report:
            try:
                observed_fd = os.open(root / "skills", DIR)
                try:
                    after_snapshot = snapshot_package(observed_fd, root / "skills", root, entry)
                finally:
                    os.close(observed_fd)
                preserved = (after_snapshot.package_digest == snapshot.package_digest
                             and {rel: item.sha256 for rel, item in after_snapshot.files.items()}
                             == {rel: item.sha256 for rel, item in snapshot.files.items()})
                report["native_source_preserved"] = {
                    "byte_for_byte": preserved, "checked_paths": len(snapshot.files),
                    "before": {rel: item.sha256 for rel, item in sorted(snapshot.files.items())},
                    "after": {rel: item.sha256 for rel, item in sorted(after_snapshot.files.items())},
                }
            except (ProposalRejected, OSError):
                report["native_source_preserved"] = {
                    "byte_for_byte": False, "checked_paths": len(snapshot.files),
                    "before": {rel: item.sha256 for rel, item in sorted(snapshot.files.items())},
                    "after": None,
                }
        if store_fd is not None:
            try:
                os.close(store_fd)
            except OSError:
                pass


def public_report(report: dict[str, Any]) -> dict[str, Any]:
    """Report safe for terminal output: block excerpts are only in artifacts."""
    return _strip_excerpts(report)


def _review_context(state) -> dict[str, Any]:
    return {"configuration_digest": state.configuration_digest,
            "configured_stores": [str(path) for path in state.configured_stores]
            if state.configured_stores is not None else None}
