"""Adapter installation, manifest inspection and safe removal.

The adapter is a standalone profile plugin directory at
``<profile-root>/plugins/hermes-skill-manager``. The CLI never edits native
Hermes ``config.yaml``; enabling/disabling uses Hermes's own commands.
"""

from __future__ import annotations

import importlib.util
import marshal
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Never, Optional

from .profiles import profile_eligibility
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


def _destination(root: Path) -> Path:
    reason = profile_eligibility(root).reason
    if reason == "missing":
        raise AdapterOperationError("profile root does not exist")
    if reason:
        raise AdapterOperationError(f"unrecognized or ineligible profile root: {reason}")
    plugins = root / "plugins"
    try:
        if not stat.S_ISDIR(plugins.lstat().st_mode):
            raise AdapterOperationError("plugins must be a real directory")
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise AdapterOperationError("cannot inspect plugins directory") from exc
    return plugins / ADAPTER_NAME


def _installed(path: Path) -> bool:
    try:
        if not stat.S_ISDIR(path.lstat().st_mode):
            _reject()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise AdapterOperationError("cannot inspect adapter destination") from exc


def _reject() -> Never:
    raise AdapterOperationError("unrecognized adapter tree; preserve and move it aside manually")


def _owned(path: Path, files: dict[str, bytes]) -> list[Path]:
    """Recognize bundled payloads, not just a plausible plugin manifest."""
    try:
        valid, fields, _ = validate_adapter_tree(path)
        if not valid or not fields:
            _reject()
        if {p.name for p in path.iterdir()} - set(ADAPTER_FILES) - {"__pycache__"}:
            _reject()
        for name, expected in files.items():
            if name == "plugin.yaml":
                # Permit version-only upgrades of the same adapter layout.
                expected = re.sub(rb"(?m)^version: .+$", b"version: " + fields["version"].encode(), expected)
            target = path / name
            if target.stat().st_size != len(expected) or target.read_bytes() != expected:
                _reject()
        cache = path / "__pycache__"
        try:
            mode = cache.lstat().st_mode
        except FileNotFoundError:
            return []
        if not stat.S_ISDIR(mode):
            _reject()
        entries = list(cache.iterdir())
        for item in entries:
            match = re.fullmatch(r"(__init__|notifications)\.[^.]+(?:\.opt-([12]))?\.pyc", item.name)
            if not match or not stat.S_ISREG(item.lstat().st_mode):
                _reject()
            module, opt = match.groups()
            # A backup still contains code compiled for the original location.
            source = path.absolute().parent / ADAPTER_NAME / (module + ".py")
            if Path(importlib.util.cache_from_source(str(source), optimization=opt or "")).name != item.name:
                _reject()
            # Recompile trusted bytes only. Never unmarshal or execute cache contents.
            code = compile(files[source.name], str(source), "exec", dont_inherit=True, optimize=int(opt or 0))
            payload = marshal.dumps(code)
            with item.open("rb") as handle:
                header = handle.read(16)
                if (len(header) != 16 or header[:4] != importlib.util.MAGIC_NUMBER
                        or handle.read(len(payload) + 1) != payload):
                    _reject()
        return entries
    except OSError as exc:
        raise AdapterOperationError("cannot verify adapter ownership") from exc


def _discard_owned(path: Path, files: dict[str, bytes]) -> None:
    # Never recursively delete a user-facing tree, even after validation.
    for item in _owned(path, files):
        item.unlink()
    cache = path / "__pycache__"
    if cache.exists():
        cache.rmdir()
    for name in ADAPTER_FILES:
        (path / name).unlink()
    path.rmdir()


def install_adapter(root: Path, force: bool = False) -> tuple[str, Path]:
    """Copy the adapter into a profile's plugin directory without touching config."""
    destination = _destination(root)
    plugins_dir = destination.parent
    files = _source_files()
    replacing = _installed(destination)
    if replacing:
        _owned(destination, files)
        try:
            identical = (destination / "plugin.yaml").read_bytes() == files["plugin.yaml"]
        except OSError as exc:
            raise AdapterOperationError("cannot compare installed manifest") from exc
        if identical:
            return "already-installed", destination
        if not force:
            raise AdapterOperationError("different adapter version; pass --force to replace")

    staging: Optional[Path] = None
    backup: Optional[Path] = None
    try:
        plugins_dir.mkdir(mode=0o755, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".hsm-adapter-install-", dir=plugins_dir))
        os.chmod(staging, 0o755)
        for filename, data in files.items():
            target = staging / filename
            with target.open("wb") as handle:
                handle.write(data)
            os.chmod(target, 0o644)
        if replacing:
            _owned(destination, files)
            backup = Path(tempfile.mkdtemp(prefix=".hsm-adapter-backup-", dir=plugins_dir))
            try:
                os.replace(destination, backup)
            except OSError:
                backup.rmdir()  # Only the empty reservation, never a populated backup.
                raise
        try:
            os.replace(staging, destination)
        except OSError as exc:
            if backup is not None:
                try:
                    if os.path.lexists(destination):
                        raise FileExistsError(destination)
                    os.replace(backup, destination)
                except OSError:
                    raise AdapterOperationError(f"installation failed; restore backup at {backup}") from exc
            raise
        staging = None
        if backup is not None:
            try:
                _discard_owned(backup, files)
            except (OSError, AdapterOperationError) as exc:
                raise AdapterOperationError(f"adapter installed; inspect leftover backup at {backup}") from exc
    except OSError as exc:
        raise AdapterOperationError("adapter installation failed") from exc
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
    return "installed", destination


def remove_adapter(root: Path) -> tuple[str, Path]:
    """Remove only the adapter plugin directory; native config is untouched."""
    destination = _destination(root)
    if not _installed(destination):
        return "not-installed", destination
    try:
        _discard_owned(destination, _source_files())
    except OSError as exc:
        raise AdapterOperationError("adapter removal failed") from exc
    return "removed", destination
