"""Diagnostics report construction for ``hermes-skill-manager doctor``."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping, Optional

from . import PACKAGE_NAME, __version__
from .adapter import inspect_adapter
from .config import inspect_manager_config, manager_dir, manager_state_dir
from .hermes import inspect_hermes
from .profiles import (
    ProfileSelection,
    profile_has_identity,
    profile_is_tombstoned,
    resolve_profile,
)

SCHEMA_VERSION = 1
PYTHON_REQUIREMENT = ">=3.11"


def _check(check_id: str, status: str, summary: str) -> dict:
    return {"id": check_id, "status": status, "summary": summary}


def _profile_section(selection: ProfileSelection, env: Mapping[str, str]) -> tuple[dict, bool]:
    root = selection.root
    exists = False
    is_dir = False
    readable = False
    writable = False
    reason: Optional[str] = None
    if selection.error:
        reason = "invalid_selection"
    elif root is None:
        reason = "unavailable"
    else:
        try:
            exists = root.exists()
            if exists:
                is_dir = root.is_dir()
                if is_dir:
                    readable = os.access(root, os.R_OK | os.X_OK)
                    writable = os.access(root, os.W_OK | os.X_OK)
                    if not readable:
                        reason = "unreadable"
                else:
                    reason = "not_a_directory"
            else:
                reason = "missing"
        except OSError:
            reason = "inaccessible"
    identity_markers_present: Optional[bool] = None
    tombstoned = False
    if root is not None and is_dir and selection.named:
        identity_markers_present = profile_has_identity(root)
        tombstoned = profile_is_tombstoned(root)
        if reason is None:
            if tombstoned:
                reason = "tombstoned"
            elif not identity_markers_present:
                reason = "missing_identity_markers"
    available = bool(
        is_dir and readable
        and (not selection.named or (bool(identity_markers_present) and not tombstoned))
    )
    root_available = available
    skills: dict = {
        "path": str(root / "skills") if root is not None else None,
        "exists": False,
        "readable": False,
    }
    if root is not None and is_dir:
        skills_path = root / "skills"
        try:
            skills["exists"] = skills_path.exists()
            if skills["exists"]:
                skills["is_directory"] = skills_path.is_dir()
                skills["readable"] = os.access(skills_path, os.R_OK | os.X_OK)
        except OSError:
            pass
    manager_path = manager_dir(root) if root is not None else None
    state_path = manager_state_dir(root) if root is not None else None

    def _exists(path: Optional[Path]) -> bool:
        if path is None or not is_dir:
            return False
        try:
            return path.exists()
        except OSError:
            return False

    section = {
        "name": selection.name,
        "root": str(root) if root is not None else None,
        "selection_source": selection.source,
        "requested": selection.requested,
        "named_profile": selection.named,
        "error": selection.error,
        "available": available,
        "exists": exists,
        "is_directory": is_dir,
        "readable": readable,
        "writable": writable,
        "reason": reason,
        "identity_markers_present": identity_markers_present,
        "tombstoned": tombstoned,
        "skills_directory": skills,
        "manager_directory": {
            "path": str(manager_path) if manager_path is not None else None,
            "exists": _exists(manager_path),
        },
        "state_directory": {
            "path": str(state_path) if state_path is not None else None,
            "exists": _exists(state_path),
        },
    }
    return section, root_available


def build_report(selection: Optional[ProfileSelection] = None, *,
                 env: Optional[Mapping[str, str]] = None) -> dict:
    env = os.environ if env is None else env
    selection = selection if selection is not None else resolve_profile(env=env)
    profile, root_available = _profile_section(selection, env)
    effective_root = selection.root if root_available else None

    config = inspect_manager_config(effective_root)
    hermes = inspect_hermes(selection.root, env)
    adapter = inspect_adapter(effective_root, root_available, hermes.config)

    python_version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    runtime_compatible = sys.version_info >= (3, 11)

    checks: list[dict] = []
    checks.append(_check(
        "manager.runtime",
        "ok" if runtime_compatible else "incompatible",
        f"Python {python_version} satisfies {PYTHON_REQUIREMENT}"
        if runtime_compatible else f"Python {python_version} does not satisfy {PYTHON_REQUIREMENT}",
    ))

    if selection.error:
        checks.append(_check("profile.selection", "error", "profile selection is invalid"))
    elif not profile["exists"]:
        if selection.requested:
            checks.append(_check("profile.filesystem", "error",
                                 "selected profile root does not exist"))
        else:
            checks.append(_check("profile.filesystem", "unavailable",
                                 "default profile root does not exist; standalone operation is supported"))
    elif not profile["is_directory"]:
        checks.append(_check("profile.filesystem", "error", "profile root is not a directory"))
    elif not profile["readable"]:
        checks.append(_check("profile.filesystem", "error", "profile root is not readable"))
    elif profile["reason"] == "missing_identity_markers":
        checks.append(_check("profile.filesystem", "error",
                             "named profile directory lacks Hermes identity markers"))
    elif profile["reason"] == "tombstoned":
        checks.append(_check("profile.filesystem", "error",
                             "named profile directory is marked deleted"))
    else:
        checks.append(_check("profile.filesystem", "ok", "profile root is readable"))

    if config.status in ("missing", "valid"):
        config_detail = "missing; defaults apply" if config.status == "missing" else "valid"
        checks.append(_check("config.validity", "ok", f"manager configuration is {config_detail}"))
    elif config.status == "unavailable":
        checks.append(_check(
            "config.validity",
            "error" if selection.requested else "unavailable",
            "manager configuration unavailable because the profile root is unavailable",
        ))
    else:
        detail = config.detail or "invalid"
        checks.append(_check("config.validity", "error", f"manager configuration is invalid: {detail}"))

    presence_status = {
        "detected": "ok",
        "not_found": "unavailable",
        "unknown": "unknown",
    }.get(hermes.presence, "unknown")
    checks.append(_check("hermes.presence", presence_status, hermes.detail))

    compatibility_status = {
        "supported": "ok",
        "untested": "unknown",
        "unknown": "unknown",
        "unavailable": "unavailable",
        "incompatible": "incompatible",
    }.get(hermes.compatibility, "unknown")
    checks.append(_check("hermes.compatibility", compatibility_status,
                         f"Hermes compatibility: {hermes.compatibility}"))

    adapter_status = {
        "unavailable": "unavailable",
        "not_installed": "unavailable",
        "installed_not_enabled": "unavailable",
        "installed_disabled_in_config": "unavailable",
        "installed_enabled_unverified": "unknown",
        "invalid_manifest": "incompatible",
        "unknown": "unknown",
    }.get(adapter.state, "unknown")
    checks.append(_check("adapter.files", adapter_status, adapter.detail or adapter.state))

    exit_code = 1 if any(check["status"] in ("error", "incompatible") for check in checks) else 0
    report = {
        "schema_version": SCHEMA_VERSION,
        "manager": {
            "name": PACKAGE_NAME,
            "version": __version__,
            "python_version": python_version,
            "python_requirement": PYTHON_REQUIREMENT,
            "runtime_compatible": runtime_compatible,
            "runtime_status": "supported" if runtime_compatible else "incompatible",
        },
        "profile": profile,
        "config": config.to_dict(),
        "hermes": hermes.to_dict(),
        "adapter": adapter.to_dict(),
        "checks": checks,
        "status": "ok" if exit_code == 0 else "error",
        "exit_code": exit_code,
    }
    return report


def render_human(report: dict) -> str:
    manager = report["manager"]
    profile = report["profile"]
    config = report["config"]
    hermes = report["hermes"]
    adapter = report["adapter"]
    lines = [
        f"Hermes Skill Manager {manager['version']}",
        f"Status: {report['status']}",
        "",
        f"Manager runtime: {manager['runtime_status']} "
        f"(Python {manager['python_version']}; requires {manager['python_requirement']})",
        f"Profile: {profile['name'] if profile['name'] is not None else '(unnamed)'} "
        f"[{profile['selection_source']}]",
        f"  Root: {profile['root'] if profile['root'] is not None else '(none)'}",
        f"  Available: {'yes' if profile['available'] else 'no'}"
        f" (exists={profile['exists']}, directory={profile['is_directory']}, "
        f"readable={profile['readable']}, writable={profile['writable']})",
        f"  Skills directory: {profile['skills_directory']['path']} "
        f"(exists={profile['skills_directory']['exists']}, "
        f"readable={profile['skills_directory']['readable']})",
        f"  Manager configuration: {config['status']} "
        f"({config['path'] if config['path'] is not None else '(none)'})",
        f"Hermes installation: {hermes['presence']}"
        + (f" at {hermes['install_root']}" if hermes["install_root"] else ""),
        f"  Version: {hermes['version'] if hermes['version'] is not None else 'unknown'}"
        f"  Revision: {hermes['revision'] if hermes['revision'] is not None else 'unknown'}",
        f"  Compatibility: {hermes['compatibility']}",
        f"  Native config plugin lists: {hermes['config']['status']}",
        f"Adapter: {adapter['state']}",
        f"  Path: {adapter['path'] if adapter['path'] is not None else '(unavailable)'}",
        f"  Manifest: {adapter['manifest']}  Enabled in config: "
        f"{adapter['enabled_in_config']}  Disabled in config: {adapter['disabled_in_config']}",
        f"  Runtime loading: {adapter['runtime_loaded']} (files alone do not prove it is loaded)",
        "Checks:",
    ]
    for check in report["checks"]:
        lines.append(f"  {check['id']}: {check['status']} - {check['summary']}")
    lines.append(f"Exit code: {report['exit_code']}")
    return "\n".join(lines)
