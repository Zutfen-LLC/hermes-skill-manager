"""Adapter installation, manifest inspection and safe removal.

The adapter is a standalone profile plugin directory at
``<profile-root>/plugins/hermes-skill-manager``. The CLI never edits native
Hermes ``config.yaml``; enabling/disabling uses Hermes's own commands.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .hermes import HermesConfigReport, _parse_scalar, _strip_yaml_comment

ADAPTER_NAME = "hermes-skill-manager"
ADAPTER_FILES = ("plugin.yaml", "__init__.py", "notifications.py")
ADAPTER_MANIFEST_VERSION = "2"
ADAPTER_API_VERSION = "1"
MAX_MANIFEST_BYTES = 16384
_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+[0-9A-Za-z.+-]*$")


class AdapterOperationError(RuntimeError):
    """Adapter install/remove could not be completed safely."""


@dataclass(frozen=True)
class AdapterReport:
    name: str
    installed: Optional[bool]
    path: Optional[str]
    manifest: str  # valid | invalid | missing | unknown
    installed_version: Optional[str]
    enabled_in_config: Optional[bool]
    disabled_in_config: Optional[bool]
    state: str
    runtime_loaded: str = "unverified"
    detail: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "installed": self.installed,
            "path": self.path,
            "manifest": self.manifest,
            "installed_version": self.installed_version,
            "enabled_in_config": self.enabled_in_config,
            "disabled_in_config": self.disabled_in_config,
            "state": self.state,
            "runtime_loaded": self.runtime_loaded,
            "detail": self.detail,
        }


def adapter_source_dir() -> Path:
    return Path(__file__).resolve().parent / "adapter_plugin"


def adapter_install_path(root: Path) -> Path:
    return root / "plugins" / ADAPTER_NAME


def parse_manifest_fields(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if raw_line[0].isspace():
            continue
        line = _strip_yaml_comment(raw_line).strip()
        if not line:
            continue
        match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if not match:
            raise ValueError("malformed manifest field")
        key, rest = match.group(1), match.group(2).strip()
        if not rest:
            continue
        if key in fields:
            raise ValueError("duplicate manifest field")
        fields[key] = _parse_scalar(rest)
    return fields


def validate_adapter_tree(path: Path) -> tuple[bool, Optional[dict[str, str]], str]:
    """Validate adapter files without importing or executing plugin code."""
    try:
        if path.is_symlink() or not path.is_dir():
            return False, None, "adapter path must be a regular directory"
        manifest_path = path / "plugin.yaml"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            return False, None, "adapter manifest is missing"
        if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
            return False, None, "adapter manifest is too large"
        fields = parse_manifest_fields(manifest_path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False, None, "adapter manifest could not be parsed"
    if fields.get("name") != ADAPTER_NAME:
        return False, fields, "adapter manifest name does not match"
    version = fields.get("version", "")
    if not _VERSION_RE.fullmatch(version):
        return False, fields, "adapter manifest version is invalid"
    if fields.get("manifest_version") != ADAPTER_MANIFEST_VERSION:
        return False, fields, "unsupported adapter manifest version"
    if fields.get("api_version") != ADAPTER_API_VERSION:
        return False, fields, "unsupported adapter API version"
    for filename in ("__init__.py", "notifications.py"):
        file_path = path / filename
        try:
            if file_path.is_symlink() or not file_path.is_file():
                return False, fields, f"adapter file {filename} is missing"
        except OSError:
            return False, fields, f"adapter file {filename} could not be inspected"
    return True, fields, "adapter manifest and files are structurally valid (runtime loading unverified)"


def inspect_adapter(root: Optional[Path], root_available: bool,
                    hermes_config: Optional[HermesConfigReport] = None) -> AdapterReport:
    if not root_available or root is None:
        return AdapterReport(
            name=ADAPTER_NAME,
            installed=None,
            path=None,
            manifest="unknown",
            installed_version=None,
            enabled_in_config=None,
            disabled_in_config=None,
            state="unavailable",
            detail="profile root unavailable",
        )
    path = adapter_install_path(root)
    enabled: Optional[bool] = None
    disabled: Optional[bool] = None
    config_known = bool(hermes_config and hermes_config.lists_known
                        and hermes_config.enabled_names is not None
                        and hermes_config.disabled_names is not None)
    if config_known and hermes_config is not None:
        enabled = ADAPTER_NAME in hermes_config.enabled_names
        disabled = ADAPTER_NAME in hermes_config.disabled_names

    try:
        exists = path.exists() or path.is_symlink()
    except OSError:
        exists = False
    if not exists:
        return AdapterReport(
            name=ADAPTER_NAME,
            installed=False,
            path=str(path),
            manifest="missing",
            installed_version=None,
            enabled_in_config=enabled,
            disabled_in_config=disabled,
            state="not_installed",
            detail="adapter is not installed",
        )
    valid, fields, detail = validate_adapter_tree(path)
    if not valid:
        return AdapterReport(
            name=ADAPTER_NAME,
            installed=True,
            path=str(path),
            manifest="invalid",
            installed_version=(fields or {}).get("version"),
            enabled_in_config=enabled,
            disabled_in_config=disabled,
            state="invalid_manifest",
            detail=detail,
        )
    installed_version = (fields or {}).get("version")
    if not config_known:
        state = "unknown"
        detail = "adapter files are valid; native plugin enablement could not be determined"
    elif disabled:
        state = "installed_disabled_in_config"
        detail = "adapter files are valid; listed in plugins.disabled"
    elif enabled:
        state = "installed_enabled_unverified"
        detail = "adapter files are valid; listed in plugins.enabled; runtime loading unverified"
    else:
        state = "installed_not_enabled"
        detail = "adapter files are valid; not enabled in native config"
    return AdapterReport(
        name=ADAPTER_NAME,
        installed=True,
        path=str(path),
        manifest="valid",
        installed_version=installed_version,
        enabled_in_config=enabled,
        disabled_in_config=disabled,
        state=state,
        detail=detail,
    )


def _source_files() -> dict[str, bytes]:
    source = adapter_source_dir()
    result: dict[str, bytes] = {}
    for filename in ADAPTER_FILES:
        path = source / filename
        if not path.is_file():
            raise AdapterOperationError(f"bundled adapter file is missing: {filename}")
        result[filename] = path.read_bytes()
    return result


def install_adapter(root: Path, force: bool = False) -> tuple[str, Path]:
    """Copy the adapter into a profile's plugin directory without touching config."""
    try:
        if not root.is_dir():
            raise AdapterOperationError("profile root does not exist or is not a directory")
    except OSError as exc:
        raise AdapterOperationError("profile root is not accessible") from exc
    files = _source_files()
    plugins_dir = root / "plugins"
    if plugins_dir.is_symlink():
        raise AdapterOperationError("refusing to install through a symlinked plugins directory")
    try:
        if plugins_dir.exists() and not plugins_dir.is_dir():
            raise AdapterOperationError("plugins path exists and is not a directory")
        plugins_dir.mkdir(mode=0o755, exist_ok=True)
    except OSError as exc:
        raise AdapterOperationError("plugins directory could not be created") from exc

    destination = plugins_dir / ADAPTER_NAME
    if destination.is_symlink():
        raise AdapterOperationError("adapter destination is a symlink; remove it explicitly first")
    if destination.exists():
        if not destination.is_dir():
            raise AdapterOperationError("adapter destination exists and is not a directory")
        existing_valid, existing_fields, _ = validate_adapter_tree(destination)
        if not existing_fields or existing_fields.get("name") != ADAPTER_NAME:
            raise AdapterOperationError("refusing to overwrite an unrecognized plugin directory")
        identical = existing_valid and all(
            (destination / filename).is_file()
            and not (destination / filename).is_symlink()
            and (destination / filename).read_bytes() == data
            for filename, data in files.items()
        )
        if identical:
            return "already-installed", destination
        if not force:
            raise AdapterOperationError(
                "adapter is already installed with different contents; pass --force to replace"
            )

    staging: Optional[Path] = None
    backup: Optional[Path] = None
    try:
        staging = Path(tempfile.mkdtemp(prefix=".hsm-adapter-install-", dir=plugins_dir))
        os.chmod(staging, 0o755)
        for filename, data in files.items():
            target = staging / filename
            with target.open("wb") as handle:
                handle.write(data)
            os.chmod(target, 0o644)
        if destination.exists():
            backup = Path(tempfile.mkdtemp(prefix=".hsm-adapter-backup-", dir=plugins_dir))
            backup.rmdir()
            os.replace(destination, backup)
        os.replace(staging, destination)
        staging = None
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=False)
            backup = None
    except OSError as exc:
        if backup is not None and not destination.exists() and backup.exists():
            try:
                os.replace(backup, destination)
                backup = None
            except OSError:
                pass
        raise AdapterOperationError("adapter installation failed") from exc
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if backup is not None and backup.exists() and destination.exists():
            shutil.rmtree(backup, ignore_errors=True)
    return "installed", destination


def remove_adapter(root: Path) -> tuple[str, Path]:
    """Remove only the adapter plugin directory; native config is untouched."""
    try:
        if not root.is_dir():
            raise AdapterOperationError("profile root does not exist or is not a directory")
    except OSError as exc:
        raise AdapterOperationError("profile root is not accessible") from exc
    plugins_dir = root / "plugins"
    if plugins_dir.is_symlink():
        raise AdapterOperationError("refusing to remove through a symlinked plugins directory")
    destination = plugins_dir / ADAPTER_NAME
    if not destination.exists() and not destination.is_symlink():
        return "not-installed", destination
    try:
        if destination.is_symlink():
            destination.unlink()
            return "removed", destination
        if not destination.is_dir():
            raise AdapterOperationError("adapter destination is not a directory")
        valid, fields, _ = validate_adapter_tree(destination)
        if not fields or fields.get("name") != ADAPTER_NAME:
            raise AdapterOperationError("refusing to remove an unrecognized plugin directory")
        shutil.rmtree(destination)
    except OSError as exc:
        raise AdapterOperationError("adapter removal failed") from exc
    return "removed", destination
