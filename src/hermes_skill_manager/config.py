"""Manager-owned configuration inspection.

Manager configuration is profile-local and separate from native Hermes files::

    <profile-root>/skill-manager/config.json   # configuration (optional)
    <profile-root>/skill-manager/state/        # reserved for future state (#4), never created here

The current schema is intentionally minimal: only ``schema_version`` exists,
because no feature settings are implemented in this slice. Missing
configuration is valid and means defaults. Inspection is strictly read-only.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

MANAGER_DIR_NAME = "skill-manager"
MANAGER_CONFIG_NAME = "config.json"
MANAGER_STATE_NAME = "state"
CONFIG_SCHEMA_VERSION = 1
MAX_CONFIG_BYTES = 65536


@dataclass(frozen=True)
class ManagerConfigReport:
    path: Optional[str]
    status: str  # missing | valid | invalid | unreadable | unavailable
    valid: Optional[bool]
    schema_version: Optional[int]
    detail: Optional[str]

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "status": self.status,
            "valid": self.valid,
            "schema_version": self.schema_version,
            "detail": self.detail,
        }


def manager_dir(root: Path) -> Path:
    return root / MANAGER_DIR_NAME


def manager_config_path(root: Path) -> Path:
    return manager_dir(root) / MANAGER_CONFIG_NAME


def manager_state_dir(root: Path) -> Path:
    return manager_dir(root) / MANAGER_STATE_NAME


def _result(status: str, valid: Optional[bool], schema_version: Optional[int],
            detail: Optional[str], path: Optional[Path]) -> ManagerConfigReport:
    return ManagerConfigReport(
        path=str(path) if path is not None else None,
        status=status,
        valid=valid,
        schema_version=schema_version,
        detail=detail,
    )


def inspect_manager_config(root: Optional[Path]) -> ManagerConfigReport:
    """Inspect manager configuration without creating or modifying anything."""
    if root is None:
        return _result("unavailable", None, None, "profile root unavailable", None)
    try:
        root_ok = root.is_dir()
    except OSError:
        root_ok = False
    if not root_ok:
        return _result("unavailable", None, None, "profile root unavailable", manager_config_path(root))
    if not os.access(root, os.R_OK | os.X_OK):
        return _result("unavailable", None, None, "profile root not readable", manager_config_path(root))

    path = manager_config_path(root)
    try:
        if not path.exists() and not path.is_symlink():
            return _result("missing", True, None, "defaults apply", path)
        if path.is_symlink():
            return _result("invalid", False, None, "configuration path must not be a symlink", path)
        if not path.is_file():
            return _result("invalid", False, None, "configuration path is not a regular file", path)
        size = path.stat().st_size
        if size > MAX_CONFIG_BYTES:
            return _result("invalid", False, None, "configuration file is too large", path)
        data = path.read_bytes()
    except OSError:
        return _result("unreadable", False, None, "configuration file could not be read", path)

    try:
        document = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _result("invalid", False, None, "invalid JSON", path)
    if not isinstance(document, dict):
        return _result("invalid", False, None, "configuration must be a JSON object", path)

    allowed = {"schema_version"}
    if not set(document).issubset(allowed):
        return _result("invalid", False, None, "unknown configuration keys", path)
    if "schema_version" not in document:
        return _result("invalid", False, None, "missing schema_version", path)
    version = document["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        return _result("invalid", False, None, "schema_version must be an integer", path)
    if version != CONFIG_SCHEMA_VERSION:
        return _result("invalid", False, None, "unsupported schema_version", path)
    return _result("valid", True, version, None, path)
