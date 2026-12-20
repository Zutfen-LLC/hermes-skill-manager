"""Read-only inspection of an installed Hermes Agent and its profile config.

Nothing here imports Hermes or executes any file from a Hermes installation.
Version/revision come from the install's ``install-stamp.json`` when present.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from .profiles import ProfileSelectionError, default_hermes_base, hermes_base_root, hermes_env_home

TESTED_VERSION = "1.0.2"
TESTED_REVISION = "750c82d8c6ea29fe0d431cd71d4baef86692eb64"
MAX_STAMP_BYTES = 65536
MAX_HERMES_CONFIG_BYTES = 1048576

_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,31}$")
_REVISION_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


class _UnknownYaml(Exception):
    pass


@dataclass(frozen=True)
class HermesConfigReport:
    path: Optional[str]
    status: str  # missing | readable | unreadable | unknown | unavailable
    lists_known: bool
    enabled_names: Optional[list]
    disabled_names: Optional[list]
    detail: Optional[str]

    def to_dict(self) -> dict:
        # Plugin names are not echoed: diagnostics only needs to judge adapter state.
        return {
            "path": self.path,
            "status": self.status,
            "lists_known": self.lists_known,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class HermesReport:
    presence: str  # detected | not_found | unknown
    install_root: Optional[str]
    version: Optional[str]
    revision: Optional[str]
    stamp_status: str  # valid | missing | invalid | unavailable
    compatibility: str  # supported | untested | unknown | unavailable | incompatible
    detail: str
    config: HermesConfigReport

    def to_dict(self) -> dict:
        return {
            "presence": self.presence,
            "install_root": self.install_root,
            "version": self.version,
            "revision": self.revision,
            "stamp_status": self.stamp_status,
            "compatibility": self.compatibility,
            "tested_version": TESTED_VERSION,
            "tested_revision": TESTED_REVISION,
            "detail": self.detail,
            "config": self.config.to_dict(),
        }


def _strip_yaml_comment(text: str) -> str:
    out: list[str] = []
    quote: Optional[str] = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            out.append(ch)
            if ch == quote:
                if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                    out.append(text[i + 1])
                    i += 1
                else:
                    quote = None
        elif ch in "'\"":
            quote = ch
            out.append(ch)
        elif ch == "#" and (i == 0 or text[i - 1].isspace()):
            break
        else:
            out.append(ch)
        i += 1
    if quote is not None:
        raise _UnknownYaml("unterminated quote")
    return "".join(out).rstrip()


def _parse_scalar(token: str) -> str:
    token = token.strip()
    if not token:
        raise _UnknownYaml("empty scalar")
    if token[0] in "'\"":
        if len(token) < 2 or token[-1] != token[0]:
            raise _UnknownYaml("malformed quoted scalar")
        inner = token[1:-1]
        if token[0] == "'" and inner.replace("''", "").find("'") != -1:
            raise _UnknownYaml("malformed single-quoted scalar")
        return inner.replace("''", "'") if token[0] == "'" else inner
    if token[0] in "[{":
        raise _UnknownYaml("unexpected collection scalar")
    return token


def _parse_inline_list(rest: str) -> set[str]:
    rest = rest.strip()
    if not rest.startswith("["):
        raise _UnknownYaml("not an inline list")
    items: list[str] = []
    quote: Optional[str] = None
    current: list[str] = []
    i = 1
    closed = False
    while i < len(rest):
        ch = rest[i]
        if quote is not None:
            current.append(ch)
            if ch == quote:
                if quote == "'" and i + 1 < len(rest) and rest[i + 1] == "'":
                    current.append(rest[i + 1])
                    i += 1
                else:
                    quote = None
        elif ch in "'\"":
            quote = ch
            current.append(ch)
        elif ch == ",":
            items.append("".join(current))
            current = []
        elif ch == "]":
            items.append("".join(current))
            closed = True
            i += 1
            break
        elif ch == "[" or ch == "{":
            raise _UnknownYaml("nested collection")
        else:
            current.append(ch)
        i += 1
    if not closed or quote is not None:
        raise _UnknownYaml("unclosed inline list")
    if "".join(rest[i:]).strip():
        raise _UnknownYaml("trailing content after inline list")
    result: set[str] = set()
    if len(items) == 1 and not items[0].strip():
        return result
    for raw in items:
        result.add(_parse_scalar(raw))
    return result


def _indent_of(line: str) -> int:
    count = 0
    for ch in line:
        if ch == " ":
            count += 1
        elif ch == "\t":
            raise _UnknownYaml("tab indentation")
        else:
            break
    return count


def parse_plugin_lists(text: str) -> tuple[set[str], set[str]]:
    """Parse top-level ``plugins.enabled`` / ``plugins.disabled`` list entries.

    Supports inline lists and block sequences, and ignores unrelated keys.
    Raises ``_UnknownYaml`` for shapes this conservative parser cannot verify.
    """
    lines = text.splitlines()
    plugins_index: Optional[int] = None
    inline_value: Optional[str] = None
    for index, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if _indent_of(line) != 0:
            continue
        stripped = _strip_yaml_comment(line)
        match = re.match(r"^plugins\s*:\s*(.*)$", stripped)
        if match:
            if plugins_index is not None:
                raise _UnknownYaml("duplicate top-level plugins key")
            plugins_index = index
            inline_value = match.group(1).strip()

    if plugins_index is None:
        return set(), set()
    if inline_value:
        if inline_value == "{}":
            return set(), set()
        raise _UnknownYaml("unsupported inline plugins value")

    section: list[str] = []
    for line in lines[plugins_index + 1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            section.append("")
            continue
        if _indent_of(line) == 0:
            break
        section.append(line)

    content = [line for line in section if line.strip() and not line.lstrip().startswith("#")]
    if not content:
        return set(), set()
    base_indent = min(_indent_of(line) for line in content)
    if base_indent == 0:
        raise _UnknownYaml("malformed plugins block")

    enabled: set[str] = set()
    disabled: set[str] = set()
    seen: set[str] = set()
    index = 0
    while index < len(section):
        raw_line = section[index]
        index += 1
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = _indent_of(raw_line)
        if indent != base_indent:
            if indent < base_indent:
                raise _UnknownYaml("inconsistent plugins indentation")
            continue
        line = _strip_yaml_comment(raw_line).strip()
        match = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*(.*)$", line)
        if not match:
            raise _UnknownYaml("malformed plugins key")
        key, rest = match.group(1), match.group(2).strip()
        if key not in ("enabled", "disabled"):
            continue
        if key in seen:
            raise _UnknownYaml("duplicate plugins list key")
        seen.add(key)
        values: set[str]
        if rest:
            values = _parse_inline_list(rest)
        else:
            values = set()
            consumed = 0
            probe = index
            while probe < len(section):
                item_line = section[probe]
                if not item_line.strip() or item_line.lstrip().startswith("#"):
                    probe += 1
                    continue
                item_indent = _indent_of(item_line)
                if item_indent < base_indent:
                    raise _UnknownYaml("inconsistent plugins list indentation")
                stripped_item = _strip_yaml_comment(item_line).strip()
                if not stripped_item.startswith("-"):
                    break
                if item_indent < base_indent:
                    raise _UnknownYaml("malformed list item indentation")
                item_text = stripped_item[1:].strip()
                if not item_text:
                    raise _UnknownYaml("empty list item")
                if re.match(r"^[A-Za-z0-9_.-]+\s*:", item_text):
                    raise _UnknownYaml("mapping in list")
                values.add(_parse_scalar(item_text))
                consumed += 1
                probe += 1
            if consumed == 0:
                raise _UnknownYaml("null plugins list")
            index = probe
        if key == "enabled":
            enabled = values
        else:
            disabled = values
    return enabled, disabled


def inspect_hermes_config(profile_root: Optional[Path]) -> HermesConfigReport:
    if profile_root is None:
        return HermesConfigReport(None, "unavailable", False, None, None, "profile root unavailable")
    path = profile_root / "config.yaml"
    try:
        root_ok = profile_root.is_dir()
    except OSError:
        root_ok = False
    if not root_ok:
        return HermesConfigReport(str(path), "unavailable", False, None, None, "profile root unavailable")
    try:
        if not path.exists() and not path.is_symlink():
            return HermesConfigReport(str(path), "missing", True, [], [], None)
        if not path.is_file():
            return HermesConfigReport(str(path), "unknown", False, None, None,
                                      "Hermes config path is not a regular file")
        if path.stat().st_size > MAX_HERMES_CONFIG_BYTES:
            return HermesConfigReport(str(path), "unknown", False, None, None,
                                      "Hermes config file is too large for inspection")
        text = path.read_bytes().decode("utf-8")
    except OSError:
        return HermesConfigReport(str(path), "unreadable", False, None, None,
                                  "Hermes config file could not be read")
    except UnicodeDecodeError:
        return HermesConfigReport(str(path), "unknown", False, None, None,
                                  "Hermes config is not valid UTF-8")
    try:
        enabled, disabled = parse_plugin_lists(text)
    except _UnknownYaml:
        return HermesConfigReport(str(path), "unknown", False, None, None,
                                  "plugin lists could not be parsed safely")
    return HermesConfigReport(str(path), "readable", True, sorted(enabled), sorted(disabled), None)


def _read_stamp(root: Path) -> tuple[str, Optional[str], Optional[str]]:
    path = root / "install-stamp.json"
    try:
        if not path.exists() and not path.is_symlink():
            return "missing", None, None
        if path.is_symlink() or not path.is_file():
            return "invalid", None, None
        if path.stat().st_size > MAX_STAMP_BYTES:
            return "invalid", None, None
        document = json.loads(path.read_bytes())
    except (OSError, ValueError, UnicodeDecodeError):
        return "invalid", None, None
    if not isinstance(document, dict):
        return "invalid", None, None
    version = document.get("baseVersion") or document.get("displayVersion")
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        version = None
    revision = document.get("commit")
    if not isinstance(revision, str) or not _REVISION_RE.fullmatch(revision):
        revision = None
    return "valid", version, revision


def _candidate_roots(env: Mapping[str, str]) -> list[Path]:
    candidates: list[Path] = []
    try:
        env_home = hermes_env_home(env)
        if env_home is not None:
            candidates.append(env_home / "hermes-agent")
    except ProfileSelectionError:
        env_home = None
    try:
        candidates.append(hermes_base_root(env) / "hermes-agent")
    except ProfileSelectionError:
        pass
    candidates.append(default_hermes_base(env) / "hermes-agent")
    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.abspath(os.fspath(candidate))
        if key not in seen:
            seen.add(key)
            unique.append(Path(key))
    return unique


def inspect_hermes(profile_root: Optional[Path], env: Optional[Mapping[str, str]] = None) -> HermesReport:
    env = os.environ if env is None else env
    config = inspect_hermes_config(profile_root)
    first_unrecognized: Optional[Path] = None
    for candidate in _candidate_roots(env):
        try:
            if not candidate.is_dir():
                continue
            if not (candidate / "hermes_cli").is_dir():
                if first_unrecognized is None:
                    first_unrecognized = candidate
                continue
        except OSError:
            continue
        required = [
            candidate / "hermes_cli" / "plugins.py",
            candidate / "hermes_cli" / "plugins_manifest.py",
            candidate / "hermes_constants.py",
        ]
        required_ok = all(path.is_file() for path in required)
        stamp_status, version, revision = _read_stamp(candidate)
        if not required_ok:
            return HermesReport(
                presence="detected",
                install_root=str(candidate),
                version=version,
                revision=revision,
                stamp_status=stamp_status,
                compatibility="incompatible",
                detail="Hermes installation lacks required plugin interface files",
                config=config,
            )
        if version == TESTED_VERSION and revision == TESTED_REVISION:
            compatibility = "supported"
            detail = "matches the tested Hermes release and revision"
        elif version is None or revision is None:
            compatibility = "unknown"
            detail = "Hermes version or revision could not be determined"
        else:
            compatibility = "untested"
            detail = "Hermes release differs from the tested compatibility target"
        return HermesReport(
            presence="detected",
            install_root=str(candidate),
            version=version,
            revision=revision,
            stamp_status=stamp_status,
            compatibility=compatibility,
            detail=detail,
            config=config,
        )
    if first_unrecognized is not None:
        return HermesReport(
            presence="unknown",
            install_root=str(first_unrecognized),
            version=None,
            revision=None,
            stamp_status="invalid",
            compatibility="unknown",
            detail="candidate path does not look like a Hermes installation",
            config=config,
        )
    return HermesReport(
        presence="not_found",
        install_root=None,
        version=None,
        revision=None,
        stamp_status="unavailable",
        compatibility="unavailable",
        detail="Hermes installation not found; standalone operation is supported",
        config=config,
    )
