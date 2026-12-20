"""Deterministic Hermes profile and root resolution.

Resolution precedence (highest first):
1. explicit ``--root PATH``
2. explicit ``--profile NAME`` (``default`` or ``<base>/profiles/<name>``)
3. ``HERMES_HOME`` environment variable
4. sticky ``<base>/active_profile`` file
5. default ``<base>`` (``$HOME/.hermes``)

This module never creates, modifies or imports anything from Hermes.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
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


def _home(env: Mapping[str, str]) -> Path:
    raw = env.get("HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home()


def default_hermes_base(env: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    return _home(env) / ".hermes"


def _expand_user(raw: str, home: Path) -> Path:
    if raw == "~":
        return home
    if raw.startswith("~/"):
        return home / raw[2:]
    return Path(raw)


def _absolute(path: Path) -> Path:
    # abspath preserves symlink spelling instead of resolving to a different tree.
    return Path(os.path.abspath(os.fspath(path)))


def validate_profile_name(name: str) -> str:
    if not isinstance(name, str):
        raise ProfileSelectionError("profile name must be a string")
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ProfileSelectionError("invalid profile name")
    if not PROFILE_NAME_RE.fullmatch(name):
        raise ProfileSelectionError(
            "invalid profile name; use letters, digits, '.', '_' or '-' "
            "(max 64 characters, starting with a letter or digit)"
        )
    return name


def _derive_name(root: Path, base: Path) -> Optional[str]:
    if root == base:
        return "default"
    profiles = base / "profiles"
    if root.parent == profiles:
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
    base = _absolute(_home(env) / ".hermes")

    if profile is not None and root is not None:
        raise ProfileSelectionError("--profile and --root are mutually exclusive")

    if root is not None:
        raw = str(root).strip()
        if not raw or "\x00" in raw:
            raise ProfileSelectionError("--root must be a non-empty path")
        path = _absolute(_expand_user(raw, _home(env)))
        return ProfileSelection(
            name=_derive_name(path, base),
            root=path,
            source="explicit-root",
            requested=True,
        )

    if profile is not None:
        name = validate_profile_name(profile)
        path = base if name == "default" else base / "profiles" / name
        return ProfileSelection(
            name=name,
            root=_absolute(path),
            source="explicit-profile",
            requested=True,
        )

    env_home = env.get("HERMES_HOME", "").strip()
    if env_home:
        if "\x00" in env_home:
            return ProfileSelection(
                name=None,
                root=None,
                source="hermes_home",
                requested=True,
                error="HERMES_HOME is invalid",
            )
        expanded = _expand_user(env_home, _home(env))
        if not expanded.is_absolute():
            return ProfileSelection(
                name=None,
                root=None,
                source="hermes_home",
                requested=True,
                error="HERMES_HOME must be an absolute path",
            )
        path = _absolute(expanded)
        return ProfileSelection(
            name=_derive_name(path, base),
            root=path,
            source="hermes_home",
            requested=True,
        )

    try:
        active = _read_active_profile(base)
    except ProfileSelectionError as exc:
        return ProfileSelection(
            name=None,
            root=None,
            source="active_profile",
            requested=True,
            error=str(exc),
        )
    if active is not None:
        path = base if active == "default" else base / "profiles" / active
        return ProfileSelection(
            name=active,
            root=_absolute(path),
            source="active_profile",
            requested=True,
        )

    return ProfileSelection(
        name="default",
        root=base,
        source="default",
        requested=False,
    )
