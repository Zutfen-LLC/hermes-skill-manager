"""Offline, point-in-time review of deterministic compaction artifacts."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat

from .inventory_scan import DIR, open_dir, read_file, signature
from .proposal_source import PINNED_HERMES_REVISION, ProposalRejected, _unique_json
from .proposals import GENERATOR, _make_diff, run_proposal

REPORT_LIMIT = 32 * 1024 * 1024


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _require(condition, reason):
    if not condition:
        raise ProposalRejected(reason, "proposal review refused")


def _private(info):
    _require(info.st_uid == os.geteuid() and not info.st_mode & 0o077, "artifact_not_private")


def _read(fd, name, limit, observed, relative):
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    _private(info)
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "artifact_unsafe")
    observed[relative] = signature(info)
    return bytes(read_file(fd, name, limit, observed[relative], capture=True)[2])


def _check_candidate(fd, expected, observed, prefix="candidate"):
    info = os.fstat(fd)
    _private(info)
    observed[prefix] = signature(info)
    files = {name: data for name, data in expected.items() if "/" not in name}
    dirs = {name.split("/", 1)[0] for name in expected if "/" in name}
    with os.scandir(fd) as entries:
        names = {entry.name for _, entry in zip(range(len(files) + len(dirs) + 1), entries)}
    _require(names == files.keys() | dirs, "candidate_membership_mismatch")
    for name, data in files.items():
        _require(_read(fd, name, len(data), observed, f"{prefix}/{name}") == data,
                 "candidate_bytes_mismatch")
    for name in sorted(dirs):
        child = os.open(name, DIR, dir_fd=fd)
        try:
            _check_candidate(child, {path.split("/", 1)[1]: data for path, data in expected.items()
                                     if path.startswith(name + "/")}, observed, f"{prefix}/{name}")
        finally:
            os.close(child)


def _check_observations(artifact, observed):
    # Reopen from the explicit absolute path: an old descriptor is not
    # evidence that the same directory is still reachable by that path.
    for relative, expected in observed.items():
        path = artifact / relative
        try:
            fd = open_dir(path.parent if relative else path)
            try:
                info = (os.stat(path.name, dir_fd=fd, follow_symlinks=False)
                        if relative else os.fstat(fd))
                _require(signature(info) == expected, "artifact_changed_during_review")
            finally:
                os.close(fd)
        except OSError:
            raise ProposalRejected("artifact_changed_during_review", "artifact changed during review") from None


def review(root: Path, skill: str, artifact: Path, reviewed_digest: str | None = None,
           *, apply: bool = False) -> dict:
    result = {"schema_version": 1, "status": "rejected", "persisted": False,
              "native_approval_staged": False, "application_supported": False,
              "semantic_equivalence": "not_proven", "review_digest_matched": False}
    try:
        _require(root.is_absolute() and ".." not in root.parts and root.anchor == "/", "profile_root_unsafe")
        _require(artifact.is_absolute() and ".." not in artifact.parts and artifact.anchor == "/",
                 "artifact_unsafe")
        _require(not apply or reviewed_digest is not None, "review_digest_required")
        _require(reviewed_digest is None or re.fullmatch(r"[0-9a-f]{64}", reviewed_digest),
                 "invalid_review_digest")
        _require(not any(a.is_relative_to(b) for a, b in
                         ((artifact, root / "skills"), (root, artifact))), "artifact_store_overlap")
        rebuilt = {}

        def capture(snapshot, transform, revalidate):
            rebuilt.update(snapshot=snapshot, transform=transform, revalidate=revalidate)

        # No model, native imports, editable plan, or metadata-supplied path.
        fresh = run_proposal(root, skill, _inspect_candidate=capture)
        _require(fresh["status"] != "rejected", fresh.get("reason", "source_unavailable"))
        _require(fresh["status"] == "proposed", "source_has_no_candidate")
        protection = fresh["eligibility"]["protection"]
        _require(not protection["aliases_observed"] and protection["inline_shell"] != "unknown",
                 "unsupported_native_identity_or_configuration")
        context = fresh["review_context"]
        _require(context["configuration_digest"] is not None and context["configured_stores"] is not None,
                 "configuration_unavailable")
        for store in map(Path, context["configured_stores"]):
            _require(not (artifact.is_relative_to(store) or store.is_relative_to(artifact)),
                     "artifact_store_overlap")
        fd = open_dir(artifact)
        try:
            info = os.fstat(fd)
            _private(info)
            observed = {"": signature(info)}
            with os.scandir(fd) as entries:
                names = {entry.name for _, entry in zip(range(5), entries)}
            _require(names == {"candidate", "proposal.json", "proposal.diff", "summary.txt"},
                     "artifact_membership_mismatch")
            raw = _read(fd, "proposal.json", REPORT_LIMIT, observed, "proposal.json")
            meta = json.loads(raw, object_pairs_hook=_unique_json)
            provenance = meta["provenance"]
            _require(type(meta["schema_version"]) is int and meta["schema_version"] == 1 and
                     meta["status"] == "proposed" and meta["dry_run"] is False and
                     provenance["generator"] == GENERATOR and
                     provenance["provider"]["name"] == "deterministic" and
                     provenance["pinned_hermes_revision"] == PINNED_HERMES_REVISION and
                     provenance["manager_version"] == fresh["provenance"]["manager_version"],
                     "unsupported_artifact")
            _require(meta["profile"]["root"] == str(root) and meta["selector"] == skill, "identity_mismatch")
            _require(_canonical(meta["source"]) == _canonical(fresh["source"]), "source_manifest_mismatch")
            _require(_canonical(meta["review_context"]) == _canonical(context), "configuration_changed")
            _require(_canonical(meta["eligibility"]) == _canonical(fresh["eligibility"]), "protection_changed")
            proposal = fresh["proposal"]
            _require(proposal["native_capacity"]["candidate_within_size_limit"], "native_capacity_exceeded")
            _require(_canonical(meta["proposal"]) == _canonical(proposal), "proposal_reconstruction_mismatch")
            transform, snapshot = rebuilt["transform"], rebuilt["snapshot"]
            paths = [change["path"] for change in transform.changed_files]
            paths = sorted(paths, key=lambda path: path != "SKILL.md")
            expected = {path: transform.candidate_files[path] for path in {"SKILL.md", *paths}}
            candidate_fd = os.open("candidate", DIR, dir_fd=fd)
            try:
                _check_candidate(candidate_fd, expected, observed)
            finally:
                os.close(candidate_fd)
            diff = "".join(_make_diff(snapshot.files[path].data if path in snapshot.files else None,
                                      expected[path], path) for path in paths).encode()
            _require(_read(fd, "proposal.diff", len(diff), observed, "proposal.diff") == diff,
                     "proposal_diff_mismatch")
            summary = _read(fd, "summary.txt", REPORT_LIMIT, observed, "summary.txt")
            rebuilt["revalidate"]()
            _check_observations(artifact, observed)
        finally:
            os.close(fd)
        binding = {"contract": "hsm-reviewed-proposal-v1", "profile_root": str(root),
                   "artifact_root": str(artifact), "selector": skill, "source": fresh["source"],
                   "native_revision": PINNED_HERMES_REVISION, "configuration": context,
                   "protection": protection, "candidate_manifest": proposal["candidate_manifest"],
                   "candidate_digest": proposal["candidate_digest"],
                   "artifact_report_sha256": hashlib.sha256(raw).hexdigest(),
                   "artifact_summary_sha256": hashlib.sha256(summary).hexdigest()}
        digest = hashlib.sha256(_canonical(binding)).hexdigest()
        _require(reviewed_digest is None or hmac.compare_digest(digest, reviewed_digest), "review_digest_mismatch")
        result.update(status="validated", review_digest=digest, review_digest_matched=reviewed_digest is not None,
                      source_digest=fresh["source"]["package_digest"], candidate_digest=proposal["candidate_digest"],
                      pinned_hermes_revision=PINNED_HERMES_REVISION)
        if apply:
            result.update(status="unsupported", reason="no_qualified_native_mutation_path")
    except ProposalRejected as exc:
        result["reason"] = exc.reason
    except (OSError, KeyError, TypeError, ValueError, RecursionError, AttributeError):
        result["reason"] = "artifact_unreadable_or_malformed"
    return result
