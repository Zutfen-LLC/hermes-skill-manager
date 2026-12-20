"""Deterministic Hermes profile and root resolution.

Resolution precedence (highest first):
1. explicit ``--root PATH``
2. explicit ``--profile NAME`` (``default`` or ``<root>/profiles/<name>``)
3. ``HERMES_HOME`` environment variable
4. sticky ``<root>/active_profile`` file
5. default ``<root>`` (``$HOME/.hermes`` when ``HERMES_HOME`` is unset)

The Hermes root follows Hermes's own rules: a custom ``HERMES_HOME`` names the
root itself (or the grandparent when it points at ``<root>/profiles/<name>``),
while a value under ``$HOME/.hermes`` keeps ``$HOME/.hermes`` as the root.
Profile ids are normalized and validated like Hermes (lowercase letters,
digits, ``_`` and ``-``; ``default`` is case-insensitive; reserved system
names are refused). This module never creates, modifies or imports anything
from Hermes.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

PROFILE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
RESERVED_PROFILE_NAMES = frozenset({"hermes", "default", "test", "tmp", "root", "sudo"})
PROFILE_IDENTITY_MARKERS = ("config.yaml", ".env", "SOUL.md", "profile.yaml", "auth.json", "state.db")
MAX_ACTIVE_PROFILE_BYTES = 1024


class ProfileSelectionError(ValueError):
    """Invalid explicit or environment-provided profile selection."""


@dataclass(frozen=True)
class ProfileSelection:
    name: Optional[str]
    root: Optional[Path]
    source: str
    requested: bool = False
    error: Optional[str] = None
    named: bool = False


def _home(env: Mapping[str, str]) -> Path:
    raw = env.get("HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home()


def _expand_user(raw: str, home: Path) -> Path:
    if raw == "~":
        return home
    if raw.startswith("~/"):
        return home / raw[2:]
    return Path(raw)


def _absolute(path: Path) -> Path:
    # abspath preserves symlink spelling instead of resolving to a different tree.
    return Path(os.path.abspath(os.fspath(path)))


def default_hermes_base(env: Optional[Mapping[str, str]] = None) -> Path:
    """Native Hermes home when HERMES_HOME is unset: ``$HOME/.hermes``."""
    env = os.environ if env is None else env
    return _absolute(_home(env) / ".hermes")


def hermes_env_home(env: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """Expanded absolute ``HERMES_HOME`` value, or None when unset."""
    env = os.environ if env is None else env
    raw = env.get("HERMES_HOME", "").strip()
    if not raw:
        return None
    if "\x00" in raw:
        raise ProfileSelectionError("HERMES_HOME is invalid")
    expanded = _expand_user(raw, _home(env))
    if not expanded.is_absolute():
        raise ProfileSelectionError("HERMES_HOME must be an absolute path")
    return _absolute(expanded)


def hermes_base_root(env: Optional[Mapping[str, str]] = None) -> Path:
    """Hermes root that owns named profiles and the install checkout.

    Mirrors Hermes: a ``HERMES_HOME`` under the native ``$HOME/.hermes`` keeps
    the native root; another absolute value names the root itself, stripping a
    ``<root>/profiles/<name>`` suffix when present.
    """
    env = os.environ if env is None else env
    native = default_hermes_base(env)
    env_path = hermes_env_home(env)
    if env_path is None:
        return native
    try:
        env_path.resolve().relative_to(native.resolve())
        return native
    except (ValueError, OSError):
        pass
    if env_path.parent.name == "profiles":
        return _absolute(env_path.parent.parent)
    return env_path


def normalize_profile_name(name: str) -> str:
    """Canonical lowercase profile id; ``default`` is matched case-insensitively."""
    if not isinstance(name, str):
        raise ProfileSelectionError("profile name must be a string")
    stripped = name.strip()
    if not stripped:
        raise ProfileSelectionError("profile name cannot be empty")
    if stripped.casefold() == "default":
        return "default"
    return stripped.lower()


def validate_profile_name(name: str) -> str:
    """Normalize and validate a profile id, returning the canonical name."""
    canon = normalize_profile_name(name)
    if canon == "default":
        return canon
    if not PROFILE_NAME_RE.fullmatch(canon):
        raise ProfileSelectionError(
            "invalid profile name; use lowercase letters, digits, '_' or '-' "
            "(max 64 characters, starting with a letter or digit)"
        )
    if canon in RESERVED_PROFILE_NAMES:
        raise ProfileSelectionError("profile name is reserved")
    return canon


def profile_has_identity(root: Path) -> bool:
    """Hermes named-profile identity markers, read-only."""
    try:
        if not root.is_dir():
            return False
        return any((root / marker).is_file() or (root / marker).is_symlink()
                   for marker in PROFILE_IDENTITY_MARKERS)
    except OSError:
        return False


def profile_is_tombstoned(root: Path) -> bool:
    try:
        return (root.parent / ".deleted" / root.name).exists()
    except OSError:
        return False


def _derive_name(root: Path, base: Path) -> Optional[str]:
    if root == base:
        return "default"
    if root.parent == base / "profiles":
        return root.name
    return None


def _read_active_profile(base: Path) -> Optional[str]:
    path = base / "active_profile"
    try:
        if not path.exists():
            return None
        if path.is_symlink() or not path.is_file():
            raise ProfileSelectionError("active_profile is not a regular file")
        with path.open("rb") as handle:
            data = handle.read(MAX_ACTIVE_PROFILE_BYTES + 1)
        if len(data) > MAX_ACTIVE_PROFILE_BYTES:
            raise ProfileSelectionError("active_profile is too large")
        text = data.decode("utf-8-sig").strip()
    except ProfileSelectionError:
        raise
    except OSError:
        raise ProfileSelectionError("active_profile could not be read") from None
    except UnicodeDecodeError:
        raise ProfileSelectionError("active_profile is not valid UTF-8") from None
    if not text:
        return None
    return validate_profile_name(text)


def resolve_profile(
    profile: Optional[str] = None,
    root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> ProfileSelection:
    """Resolve a profile selection without touching the filesystem."""
    env = os.environ if env is None else env
    native_base = default_hermes_base(env)

    if profile is not None and root is not None:
        raise ProfileSelectionError("--profile and --root are mutually exclusive")

    if root is not None:
        raw = str(root).strip()
        if not raw or "\x00" in raw:
            raise ProfileSelectionError("--root must be a non-empty path")
        try:
            base = hermes_base_root(env)
        except ProfileSelectionError:
            base = native_base
        path = _absolute(_expand_user(raw, _home(env)))
        name = _derive_name(path, base)
        return ProfileSelection(
            name=name,
            root=path,
            source="explicit-root",
            requested=True,
            named=bool(name and name != "default"),
        )

    if profile is not None:
        name = validate_profile_name(profile)
        base = hermes_base_root(env)
        path = base if name == "default" else base / "profiles" / name
        return ProfileSelection(
            name=name,
            root=_absolute(path),
            source="explicit-profile",
            requested=True,
            named=name != "default",
        )

    try:
        env_home = hermes_env_home(env)
    except ProfileSelectionError as exc:
        return ProfileSelection(
            name=None,
            root=None,
            source="hermes_home",
            requested=True,
            error=str(exc),
        )
    if env_home is not None:
        try:
            base = hermes_base_root(env)
        except ProfileSelectionError as exc:
            return ProfileSelection(
                name=None,
                root=None,
                source="hermes_home",
                requested=True,
                error=str(exc),
            )
        name = _derive_name(env_home, base)
        return ProfileSelection(
            name=name,
            root=env_home,
            source="hermes_home",
            requested=True,
            named=bool(name and name != "default"),
        )

    try:
        active = _read_active_profile(native_base)
    except ProfileSelectionError as exc:
        return ProfileSelection(
            name=None,
            root=None,
            source="active_profile",
            requested=True,
            error=str(exc),
        )
    if active is not None:
        path = native_base if active == "default" else native_base / "profiles" / active
        return ProfileSelection(
            name=active,
            root=_absolute(path),
            source="active_profile",
            requested=True,
            named=active != "default",
        )

    return ProfileSelection(
        name="default",
        root=native_base,
        source="default",
        requested=False,
    )
