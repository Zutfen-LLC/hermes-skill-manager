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
from .proposal_provider import ProviderConfig, ProviderError, build_provider
from .proposal_source import (
    PINNED_HERMES_REVISION,
    PackageSnapshot,
    ProposalRejected,
    evaluate_native_state,
    open_session,
    read_native_state,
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
    main_text = snapshot.main.data.decode("utf-8-sig")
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
        "native_content_chars": len(main_text),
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
    return doc


def load_native_lint(root: Path):
    """Load the pinned Hermes advisory linter when explicitly requested."""
    path = Path(os.path.abspath(root))
    linter = path / "tools" / "skill_linter.py"
    if not linter.is_file():
        raise ProposalRejected("native_lint_unavailable", f"no tools/skill_linter.py under {path}")
    revision = None
    try:
        completed = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"],
                                   capture_output=True, text=True, timeout=15)
        if completed.returncode == 0:
            revision = completed.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        revision = None
    if revision is None:
        stamp = path / "install-stamp.json"
        try:
            revision = json.loads(stamp.read_text(encoding="utf-8")).get("commit")
        except (OSError, ValueError, AttributeError):
            revision = None
    if revision != PINNED_HERMES_REVISION:
        raise ProposalRejected("native_lint_unavailable",
                               f"native lint source must be pinned Hermes {PINNED_HERMES_REVISION}; found {revision!r}")
    # The pinned linter imports sibling modules lazily, so the explicitly
    # requested checkout stays on sys.path for the lifetime of this process.
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
    try:
        import importlib
        module = importlib.import_module("tools.skill_linter")
        module_file = Path(getattr(module, "__file__", "")).resolve()
        if not module_file.is_relative_to(path.resolve()):
            raise ProposalRejected("native_lint_unavailable", "loaded skill_linter is outside the pinned checkout")
        return module, revision
    except ProposalRejected:
        raise
    except Exception as exc:  # import failure of an optional integration
        raise ProposalRejected("native_lint_unavailable", f"could not import pinned skill_linter: {type(exc).__name__}") from None


def _lint_findings(module, content: str) -> list[dict[str, str]]:
    findings = module.lint_content(content, skill_dir=None)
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


def _validate_destination(path: Path, root: Path) -> Path:
    target = Path(os.path.abspath(str(path)))
    parent = target.parent
    if not parent.is_dir():
        raise ProposalRejected("artifact_destination_unsafe", "artifact parent directory does not exist")
    if target.is_symlink():
        raise ProposalRejected("artifact_destination_unsafe", "artifact destination must not be a symlink")
    try:
        resolved_parent = parent.resolve(strict=True)
        resolved_target = resolved_parent / target.name
    except OSError:
        raise ProposalRejected("artifact_destination_unsafe", "artifact destination cannot be resolved") from None
    skills = (root / "skills").resolve()
    try:
        resolved_target.relative_to(skills)
    except ValueError:
        pass
    else:
        raise ProposalRejected("artifact_inside_native_skills", "artifacts must be written outside native skill directories")
    if resolved_target == root.resolve() or resolved_target == skills:
        raise ProposalRejected("artifact_destination_unsafe", "artifact destination overlaps the profile or skills store")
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
        revalidate()
        readback = json.loads((staging / "proposal.json").read_text(encoding="utf-8"))
        if readback.get("proposal", {}).get("candidate_digest") != json.loads(files["proposal.json"]).get("proposal", {}).get("candidate_digest"):
            raise ProposalRejected("artifact_verification_failed", "proposal.json readback did not match")
        digests = {item["path"]: item["sha256"] for item in readback["proposal"]["candidate_manifest"]}
        for rel in [name for name in files if name.startswith("candidate/")]:
            rel_in_package = rel.removeprefix("candidate/")
            if _sha256((staging / rel).read_bytes()) != digests.get(rel_in_package):
                raise ProposalRejected("artifact_verification_failed", f"candidate readback mismatch: {rel}")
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
                 profile_name: Optional[str] = None) -> dict[str, Any]:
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
        report["eligibility"] = eligibility
        report["warnings"] = list(eligibility.get("warnings", []))
        if not eligibility["eligible"]:
            report.update(status="rejected", reason=eligibility["reason"], detail=eligibility["detail"])
            return report

        bom, _frontmatter, body, _had_bom = parse_document(snapshot.main.data)
        report["warnings"].extend(check_source_references(body, {rel: item.data for rel, item in snapshot.files.items() if rel != "SKILL.md"}))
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
            "capacity_formula": "len(full SKILL.md text) in Unicode code points after utf-8-sig decoding",
            "ordering": "deterministic",
        }
        if notes:
            report["proposal"]["provider_notes"] = notes
        report["artifacts"] = {"written": False, "directory": None, "files": []}

        if result.status == "proposed" and artifact_dir is not None:
            target = _validate_destination(Path(artifact_dir), root)
            report["artifacts"] = {
                "written": True, "directory": str(target),
                "files": sorted(["proposal.json", "proposal.diff", "summary.txt",
                                 "candidate/SKILL.md",
                                 *[f"candidate/{change['path']}" for change in result.changed_files
                                   if change["path"] != "SKILL.md"]]),
            }
            payload_files = _artifact_payload(report, snapshot, result, result.candidate_files)

            def revalidate() -> None:
                current = snapshot_package(store_fd, root / "skills", root, entry)
                if current.package_digest != snapshot.package_digest or current.main.sha256 != snapshot.main.sha256:
                    raise ProposalRejected("source_changed", "native source changed during generation; no artifacts published")
                state_now = read_native_state(root)
                eligibility_now = evaluate_native_state(current, index, state_now)
                if not eligibility_now["eligible"]:
                    raise ProposalRejected("protection_changed",
                                           f"native protection/ownership changed during generation: {eligibility_now['detail']}")

            _write_artifacts(target, payload_files, revalidate)

        # Final native source preservation check (all paths, byte-for-byte).
        after_snapshot = snapshot_package(store_fd, root / "skills", root, entry)
        preserved = (after_snapshot.package_digest == snapshot.package_digest
                     and {rel: entry_.sha256 for rel, entry_ in after_snapshot.files.items()}
                     == {rel: entry_.sha256 for rel, entry_ in snapshot.files.items()})
        report["native_source_preserved"] = {
            "byte_for_byte": preserved,
            "checked_paths": len(snapshot.files),
            "before": {rel: entry_.sha256 for rel, entry_ in sorted(snapshot.files.items())},
            "after": {rel: entry_.sha256 for rel, entry_ in sorted(after_snapshot.files.items())},
        }
        if not preserved:
            report.update(status="rejected", reason="source_changed",
                          detail="native source changed during proposal generation")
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
                after_snapshot = snapshot_package(store_fd, root / "skills", root, entry)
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
