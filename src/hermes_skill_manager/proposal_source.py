"""Independent, descriptor-relative revalidation of one physical skill package.

This module establishes eligibility for compaction proposals directly from the
profile's physical skill store. It never reads the manager's SQLite inventory,
adapter hints or historical events. Observed local aliases constrain identity
and protection; they never grant selection or ownership.

Protection and ownership observations conservatively reconcile pinned Hermes v1.0.2 guards
at commit 750c82d8c6ea29fe0d431cd71d4baef86692eb64:

* ``locked`` (``skills/.usage.json``) refuses every mutating ``skill_manage``
  action and is a strict read (a corrupt sidecar is unknown, never unlocked).
* ``pinned`` blocks deletion only; ``ESSENTIAL_SKILLS`` are permanently pinned.
* ``created_by == "agent"`` / ``agent_created is True`` is the curator
  management opt-in, not proof of authorship. Bundled (``.bundled_manifest``
  and ``.curator_suppressed``) and hub-installed (``.hub/lock.json``) markers
  take precedence. External dirs are read-only to curation.
* ``skills.write_approval: true`` stages every skill mutation for out-of-band
  review; proposals treat an active or unreadable gate as a protection
  boundary and skip the source.

Only regular files are admitted. Symlinks, hidden package entries and path
escapes are rejected rather than followed.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from .inventory_scan import DIR, FILE, MAIN_LIMIT, NON_PACKAGE_DIRS, SUPPORT_DIRS, open_dir, parse_main, read_file, signature
from .profiles import profile_eligibility
from .inventory_roots import _parse_config
from .hermes import _UnknownYaml

PINNED_HERMES_REVISION = "750c82d8c6ea29fe0d431cd71d4baef86692eb64"
NATIVE_SUPPORT_FILE_BYTES = 1_048_576
ESSENTIAL_SKILLS = frozenset({"hermes-agent"})

SELECTOR_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}){0,8}\Z")
STORE_DEPTH_LIMIT = 16
STORE_ENTRY_LIMIT = 20_000
PACKAGE_FILES_LIMIT = 2_000
PACKAGE_BYTES_LIMIT = 32 * 2**20
SUPPORT_FILE_LIMIT = 8 * 2**20

TRUTHY = frozenset({"on", "true", "yes", "1", "approve", "enabled"})
FALSY = frozenset({"off", "false", "no", "0", "disabled", ""})


class ProposalRejected(ValueError):
    """Fail-closed rejection with a stable machine reason code."""

    def __init__(self, reason: str, detail: Optional[str] = None):
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class FileEntry:
    rel: str
    size: int
    sha256: str
    data: bytes

    @property
    def text(self) -> str:
        return self.data.decode("utf-8-sig")


@dataclass
class PackageSnapshot:
    root: Path
    store: Path
    relative: str
    dir_name: str
    declared_name: Optional[str]
    files: dict[str, FileEntry]
    package_digest: str

    @property
    def main(self) -> FileEntry:
        return self.files["SKILL.md"]

    @property
    def supporting(self) -> dict[str, FileEntry]:
        return {k: v for k, v in self.files.items() if k != "SKILL.md"}


@dataclass
class PackageEntry:
    relative: str
    dir_name: str
    declared_name: Optional[str]
    parse_status: str


@dataclass
class StoreIndex:
    packages: dict[str, PackageEntry]
    aliases: dict[str, str]
    errors: list[dict[str, str]] = field(default_factory=list)


@dataclass
class NativeState:
    usage: Optional[dict[str, Any]]
    bundled: set[str]
    hub_names: set[str]
    hub_paths: set[str]
    suppressed: set[str]
    approval_gate: str  # on | off | unknown
    inline_shell: str  # on | off | unknown
    configured_stores: Optional[tuple[Path, ...]] = None
    errors: list[dict[str, str]] = field(default_factory=list)
    configuration_digest: Optional[str] = None


def _read_bounded(fd: int, name: str, limit: int, *, required: bool = False) -> Optional[bytes]:
    try:
        before = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        if required:
            raise ProposalRejected("metadata_unavailable", f"missing {name}")
        return None
    try:
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ProposalRejected("metadata_unavailable", f"unsupported {name}")
        size, _digest, data = read_file(fd, name, limit, signature(before), capture=True)
        if size != before.st_size:
            raise ProposalRejected("metadata_unavailable", f"changed {name}")
        return bytes(data)
    except OSError as exc:
        raise ProposalRejected("metadata_unavailable", f"unreadable {name}: {exc}") from exc


def _unique_json(pairs):
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _load_usage(store_fd: int, errors: list[dict[str, str]]) -> Optional[dict[str, Any]]:
    data = _read_bounded(store_fd, ".usage.json", 2**22)
    if data is None:
        return {}

    try:
        usage = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_json)
        if not isinstance(usage, dict):
            raise ValueError("not an object")
        return usage
    except (ValueError, UnicodeError, RecursionError):
        errors.append({"path": ".usage.json", "reason": "metadata_unavailable"})
        return None


def _load_lines(store_fd: int, name: str, errors: list[dict[str, str]]) -> Optional[set[str]]:
    try:
        data = _read_bounded(store_fd, name, 2**22)
    except ProposalRejected:
        errors.append({"path": name, "reason": "metadata_unavailable"})
        return None
    if data is None:
        return set()
    try:
        return {line.split(":", 1)[0].strip() if name == ".bundled_manifest" else line.strip()
                for line in data.decode("utf-8").splitlines()
                if line.strip()
                and not line.startswith("#") and line.strip()}
    except UnicodeError:
        errors.append({"path": name, "reason": "metadata_unavailable"})
        return None


def _load_hub(store_fd: int, store: Path, errors: list[dict[str, str]]) -> tuple[Optional[set[str]], Optional[set[str]]]:
    try:
        lock_dir = os.open(".hub", DIR, dir_fd=store_fd)
    except FileNotFoundError:
        return set(), set()
    except OSError:
        errors.append({"path": ".hub/lock.json", "reason": "metadata_unavailable"})
        return None, None
    try:
        data = _read_bounded(lock_dir, "lock.json", 4 * 2**20)
    except ProposalRejected:
        errors.append({"path": ".hub/lock.json", "reason": "metadata_unavailable"})
        return None, None
    finally:
        os.close(lock_dir)
    if data is None:
        return set(), set()
    try:
        parsed = json.loads(data.decode("utf-8-sig", errors="replace"), object_pairs_hook=_unique_json)
        installed = parsed.get("installed", {}) if isinstance(parsed, dict) else None
        if not isinstance(installed, dict):
            raise ValueError("installed is not an object")
        paths = set()
        for entry in installed.values():
            if not isinstance(entry, dict):
                raise ValueError("installed entry is not an object")
            if "install_path" in entry:
                candidate = entry["install_path"]
                if not isinstance(candidate, str) or not candidate.strip():
                    raise ValueError("malformed install path")
                path = Path(candidate.strip())
                if path.is_absolute():
                    if not path.is_relative_to(store):
                        raise ValueError("unverified absolute install path")
                    path = path.relative_to(store)
                if ".." in path.parts or not SELECTOR_RE.fullmatch(path.as_posix()):
                    raise ValueError("unsupported install path")
                paths.add(path.as_posix())
        return set(installed), paths
    except (ValueError, RecursionError):
        errors.append({"path": ".hub/lock.json", "reason": "metadata_unavailable"})
        return None, None


def _scan_config_line(line: str) -> tuple[str, str]:
    """Return the literal line and a parallel view with quoted bytes masked."""
    masked = list(line)
    i = 0
    quote = None
    while i < len(line):
        char = line[i]
        if quote:
            masked[i] = "x"
            if quote == '"' and char == "\\":
                i += 1
                if i == len(line) or line[i] not in '0abtnvfre "/\\N_LPxuU':
                    raise ValueError("native_config_malformed_quote")
                masked[i] = "x"
                digits = {"x": 2, "u": 4, "U": 8}.get(line[i], 0)
                if digits:
                    escaped = line[i + 1:i + 1 + digits]
                    if len(escaped) != digits or not re.fullmatch(r"[0-9a-fA-F]+", escaped):
                        raise ValueError("native_config_malformed_quote")
                    codepoint = int(escaped, 16)
                    if codepoint > 0x10ffff or 0xd800 <= codepoint <= 0xdfff:
                        raise ValueError("native_config_malformed_quote")
                    masked[i + 1:i + 1 + digits] = ["x"] * digits
                    i += digits
            elif char == quote:
                if quote == "'" and line[i + 1:i + 2] == "'":
                    i += 1
                    masked[i] = "x"
                else:
                    quote = None
                    tail = line[i + 1:]
                    if tail and not (tail[0] in " \t,]}:" and
                                     (not tail.strip() or tail.lstrip()[0] in "#,]}:")):
                        raise ValueError("native_config_malformed_quote")
        elif char == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i], "".join(masked[:i])
        elif char in "\"'" and (not line[:i].strip() or line[:i].rstrip()[-1] in ":[{,-"):
            quote = char
            masked[i] = "x"
        i += 1
    if quote:
        raise ValueError("native_config_malformed_quote")
    return line, "".join(masked)


def _strip_comment(value: str) -> str:
    return _scan_config_line(value)[0]


def _skills_setting(text: str, key: str) -> str:
    """Return on/off/unknown for a scalar under the top-level ``skills:`` mapping."""
    lines = text.splitlines()
    section_indexes = [i for i, line in enumerate(lines) if re.match(r"^skills\s*:", line)]
    if not section_indexes:
        # An inline or alternate declaration could hide the key; be conservative.
        if re.search(r"skills", text):
            return "unknown"
        return "off"
    if len(section_indexes) != 1:
        return "unknown"
    head = _strip_comment(lines[section_indexes[0]]).strip()
    if head in ("skills: {}", "skills: null"):
        return "off"
    if head != "skills:":
        return "unknown"
    found: list[str] = []
    child_indent: Optional[int] = None
    field = None
    nested_allowed = False
    for raw in lines[section_indexes[0] + 1:]:
        line = _strip_comment(raw)
        if not line.strip():
            continue
        depth = len(line) - len(line.lstrip(" "))
        if depth == 0:
            break
        if child_indent is None:
            child_indent = depth
        if depth != child_indent:
            if (depth < child_indent or field == key or not nested_allowed or
                    re.match(r"\s*(?:write_approval|inline_shell|external_dirs|create_dir)\s*:", line)):
                return "unknown"
            continue
        if field == "external_dirs" and line.lstrip().startswith("- "):
            # Valid indentless block sequence, already validated by _native_config.
            continue
        match = re.fullmatch(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)", line)
        if not match:
            return "unknown"
        field, value = match.groups()
        nested_allowed = not value.strip()
        if field != key:
            continue
        value = value.strip()
        quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"
        if quoted:
            if key == "inline_shell":
                return "unknown"  # native Python truthiness is not YAML boolean coercion
            value = value[1:-1].strip()
        lowered = value.lower()
        if not quoted and lowered in {"0", "1"}:
            return "unknown"  # native approval only treats quoted numeric strings as booleans
        if key == "inline_shell" and lowered not in {"true", "false", "yes", "no", "on", "off"}:
            return "unknown"
        found.append("on" if lowered in TRUTHY else "off" if lowered in FALSY else "unknown")
    if not found:
        return "off"
    if len(found) != 1:
        return "unknown"
    return found[0]


def _native_config(root_fd: int, root: Path) -> tuple[str, tuple[Path, ...], str]:
    """Recognize literal native roots only; never guess through YAML indirection."""
    data = _read_bounded(root_fd, "config.yaml", 2**20)
    text = data.decode("utf-8-sig") if data is not None else ""
    top_keys = set()
    for raw in text.splitlines():
        line, syntax = _scan_config_line(raw)
        if not line.strip():
            continue
        if "\t" in line[:len(line) - len(line.lstrip())]:
            raise ValueError("native_config_unsupported_indentation")
        node = syntax.lstrip()
        # Peel block sequence and mapping prefixes before checking the node
        # indicator. Punctuation farther into a plain scalar is content.
        while True:
            prefix = re.match(r"(?:-\s+|[A-Za-z_][A-Za-z0-9_.-]*:\s+)", node)
            if not prefix:
                break
            node = node[prefix.end():]
        if (re.match(r"(?:<<\s*:|[&*!])", node) or
                node.startswith(("[", "{")) and re.search(r"(?:[\s\[\]{},:]|^)(?:<<\s*:|[&*!])", node)):
            raise ValueError("native_config_yaml_indirection")
        if not line.startswith(" "):
            top = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_.-]*):(?:\s.*)?", line)
            if not top:
                raise ValueError("native_config_unsupported_mapping")
            if top[1] in top_keys:
                raise ValueError("native_config_duplicate_mapping")
            top_keys.add(top[1])
    try:
        entries = _parse_config(text)
    except (ValueError, _UnknownYaml):
        raise ValueError("native_config_ambiguous_skills_mapping") from None
    paths = []
    for value, _ in entries:
        quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"
        if quoted:
            value = value[1:-1]
        value = value.strip()
        if (not re.fullmatch(r"[A-Za-z0-9_./ -]+", value)
                or not quoted and (value.lower() in TRUTHY | FALSY | {"null"}
                                   or re.match(r"^[+-]?[0-9]", value) and "/" not in value)):
            raise ValueError("native_config_unsupported_store_path")
        paths.append((root / value).resolve())
    digest = hashlib.sha256(b"absent" if data is None else b"present\0" + data).hexdigest()
    return text, tuple(paths), digest


def read_native_state(root: Path) -> NativeState:
    root_fd = open_dir(root)
    configuration_digest = None
    errors: list[dict[str, str]] = []
    try:
        try:
            text, configured, digest = _native_config(root_fd, root)
            approval = _skills_setting(text, "write_approval")
            inline_shell = _skills_setting(text, "inline_shell")
            if inline_shell == "unknown":
                raise ValueError("native_config_inline_shell_ambiguous")
            configuration_digest = digest
        except (OSError, ValueError, ProposalRejected, RuntimeError, _UnknownYaml) as exc:
            reason = str(exc) if type(exc) is ValueError and str(exc).startswith("native_config_") else "native_config_unreadable"
            errors.append({"path": "config.yaml", "reason": reason})
            configured = None
            approval = inline_shell = "unknown"
        try:
            store_fd = os.open("skills", DIR, dir_fd=root_fd)
        except OSError:
            raise ProposalRejected("skill_store_unavailable", "profile skills store is missing or unsafe") from None
        try:
            usage = _load_usage(store_fd, errors)
            bundled = _load_lines(store_fd, ".bundled_manifest", errors)
            suppressed = _load_lines(store_fd, ".curator_suppressed", errors)
            hub_names, hub_paths = _load_hub(store_fd, root / "skills", errors)
        finally:
            os.close(store_fd)
    finally:
        os.close(root_fd)
    return NativeState(
        usage=usage,
        bundled=bundled if bundled is not None else set(),
        hub_names=hub_names if hub_names is not None else set(),
        hub_paths=hub_paths if hub_paths is not None else set(),
        suppressed=suppressed if suppressed is not None else set(),
        approval_gate=approval,
        inline_shell=inline_shell,
        configured_stores=configured,
        errors=errors,
        configuration_digest=configuration_digest,
    )


def enumerate_store(store_fd: int) -> StoreIndex:
    packages: dict[str, PackageEntry] = {}
    aliases: dict[str, str] = {}
    errors: list[dict[str, str]] = []
    entries = 0

    def walk(fd: int, rel: str, depth: int, in_package: bool, ancestors: tuple) -> None:
        nonlocal entries
        info = signature(os.fstat(fd))
        if depth > STORE_DEPTH_LIMIT or info[:2] in ancestors:
            errors.append({"path": rel, "reason": "directory_cycle_or_depth_limit"})
            return
        try:
            with os.scandir(fd) as items:
                names = sorted(item.name for item in items)
        except OSError:
            errors.append({"path": rel, "reason": "directory_unreadable"})
            return
        entries += len(names)
        if entries > STORE_ENTRY_LIMIT:
            errors.append({"path": rel, "reason": "entry_limit"})
            return
        if "SKILL.md" in names:
            declared, parse_status = _declared_name(fd)
            packages[rel] = PackageEntry(relative=rel, dir_name=PurePosixPath(rel).name,
                                         declared_name=declared, parse_status=parse_status)
            in_package = True
        for name in names:
            if name.startswith(".") or name in NON_PACKAGE_DIRS:
                continue
            relative = f"{rel}/{name}" if rel else name
            if in_package and name in SUPPORT_DIRS:
                # Support directories belong to the package, not to discovery.
                continue
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                errors.append({"path": relative, "reason": "entry_unreadable"})
                continue
            if stat.S_ISDIR(st.st_mode):
                try:
                    child = os.open(name, DIR, dir_fd=fd)
                except OSError:
                    errors.append({"path": relative, "reason": "directory_unreadable"})
                    continue
                try:
                    if signature(os.fstat(child)) != signature(st):
                        errors.append({"path": relative, "reason": "directory_changed"})
                        continue
                    walk(child, relative, depth + 1, in_package, (*ancestors, info[:2]))
                finally:
                    os.close(child)
            elif stat.S_ISLNK(st.st_mode) and name != "SKILL.md":
                try:
                    aliases[relative] = os.readlink(name, dir_fd=fd)
                except OSError:
                    errors.append({"path": relative, "reason": "alias_unreadable"})
            elif in_package and name == "SKILL.md":
                continue
            elif in_package and name in NON_PACKAGE_DIRS:
                continue

    walk(store_fd, "", 0, False, ())
    return StoreIndex(packages=packages, aliases=aliases, errors=errors)


def _parse_identity(data: bytes):
    # Match the native frontmatter read (BOM handling and universal newlines)
    # while retaining the accepted inventory parser's conservative name subset.
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return parse_main(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))


def _declared_name(fd: int) -> tuple[Optional[str], str]:
    try:
        entry = read_file(fd, "SKILL.md", MAIN_LIMIT, capture=True)
        parsed = _parse_identity(entry[2])
    except OSError:
        return None, "unreadable"
    return parsed[3], parsed[0]


def _physical_keys(entry: PackageEntry) -> set[str]:
    return {key for key in (entry.declared_name, entry.dir_name, entry.relative) if key}


def _identity_claims(index: StoreIndex, store: Path):
    claims: dict[str, set[str]] = {}
    keys = {rel: _physical_keys(entry) for rel, entry in index.packages.items()}
    assigned_aliases: dict[str, set[str]] = {}
    for alias, target in index.aliases.items():
        # No dereferencing source aliases. Only direct lexical routes through
        # enumerated physical directories, without internal parent traversals.
        parts = PurePosixPath(target).parts
        first = next((i for i, part in enumerate(parts) if part not in ("/", "..")), len(parts))
        if first == len(parts) or ".." in parts[first:]:
            raise ProposalRejected("ambiguous_alias", "observed alias target is not a supported direct route")
        if target.startswith("/"):
            path = Path(target)
            if not path.is_relative_to(store) or ".." in path.parts:
                raise ProposalRejected("ambiguous_alias", "observed alias is outside the local store")
            rel = path.relative_to(store).as_posix()
        else:
            rel = posixpath.normpath(posixpath.join(posixpath.dirname(alias), target))
        if rel not in keys or not SELECTOR_RE.fullmatch(alias):
            raise ProposalRejected("ambiguous_alias", "cannot bind an observed alias to one physical package")
        assigned_aliases.setdefault(rel, set()).add(alias)
        keys[rel].update((alias, PurePosixPath(alias).name))
    for rel, spellings in keys.items():
        for key in spellings:
            claims.setdefault(key, set()).add(rel)
    return keys, claims, assigned_aliases


def select_package(index: StoreIndex, selector: str, *, store: Path) -> PackageEntry:
    if not isinstance(selector, str) or not SELECTOR_RE.fullmatch(selector):
        raise ProposalRejected("selection_invalid", "selector must be a simple name or a relative category/name path")
    if index.errors:
        raise ProposalRejected("store_observation_incomplete", "the skills store could not be fully observed")
    _, claims, _ = _identity_claims(index, store)
    owners = claims.get(selector, set())
    if len(owners) > 1:
        raise ProposalRejected("ambiguous_selection", "selector matches competing native spellings")
    if selector in index.aliases or any(PurePosixPath(alias).name == selector for alias in index.aliases):
        raise ProposalRejected("unsupported_alias_selection", "aliases are not selectable physical packages")
    if not owners:
        raise ProposalRejected("selection_not_found", "no active local physical package matches the selector")
    entry = index.packages[next(iter(owners))]
    if entry.declared_name is None:
        raise ProposalRejected("unsupported_identity", "selected package has no supported declared name")
    if any(not peer.declared_name or not SELECTOR_RE.fullmatch(peer.relative) for peer in index.packages.values()):
        raise ProposalRejected("unsupported_peer_identity", "cannot establish uniqueness across active local packages")
    return entry


def _step_dir(store_fd: int, relative: str) -> int:
    fd = os.dup(store_fd)
    try:
        for part in PurePosixPath(relative).parts:
            child = os.open(part, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def snapshot_package(store_fd: int, store: Path, root: Path, entry: PackageEntry) -> PackageSnapshot:
    package_fd = _step_dir(store_fd, entry.relative)
    files: dict[str, FileEntry] = {}
    total = 0
    errors: list[str] = []

    def walk(fd: int, prefix: str, depth: int, ancestors: tuple) -> None:
        nonlocal total
        info = signature(os.fstat(fd))
        if depth > STORE_DEPTH_LIMIT or info[:2] in ancestors:
            errors.append("package_cycle_or_depth_limit")
            return
        try:
            with os.scandir(fd) as items:
                names = sorted(item.name for item in items)
        except OSError:
            errors.append("package_unreadable")
            return
        for name in names:
            if name.startswith("."):
                errors.append("unsupported_package_entry")
                continue
            if name in NON_PACKAGE_DIRS:
                continue
            relative = f"{prefix}/{name}" if prefix else name
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                errors.append("package_unreadable")
                continue
            if stat.S_ISDIR(st.st_mode):
                if "/" not in relative and relative in SUPPORT_DIRS:
                    child = os.open(name, DIR, dir_fd=fd)
                elif "/" in relative and PurePosixPath(relative).parts[0] in SUPPORT_DIRS:
                    child = os.open(name, DIR, dir_fd=fd)
                else:
                    child = os.open(name, DIR, dir_fd=fd)
                try:
                    if signature(os.fstat(child)) != signature(st):
                        errors.append("package_changed")
                        continue
                    walk(child, relative, depth + 1, (*ancestors, info[:2]))
                finally:
                    os.close(child)
            elif stat.S_ISLNK(st.st_mode):
                errors.append("unsafe_package_entry")
            elif stat.S_ISREG(st.st_mode):
                if relative != "SKILL.md" and (name == "SKILL.md" or PurePosixPath(relative).name == "SKILL.md"):
                    errors.append("nested_package_boundary")
                    continue
                if len(files) >= PACKAGE_FILES_LIMIT:
                    errors.append("package_too_many_files")
                    continue
                limit = MAIN_LIMIT if relative == "SKILL.md" else SUPPORT_FILE_LIMIT
                if st.st_size > limit:
                    errors.append("package_too_large")
                    continue
                try:
                    size, digest, data = read_file(fd, name, limit, signature(st), capture=True)
                except OSError:
                    errors.append("package_changed")
                    continue
                total += size
                if total > PACKAGE_BYTES_LIMIT:
                    raise ProposalRejected("package_too_large", "package exceeds the supported 32 MiB observation bound")
                files[relative] = FileEntry(rel=relative, size=size, sha256=digest, data=bytes(data))
            else:
                errors.append("unsupported_package_entry")

    try:
        walk(package_fd, "", 0, ())
    finally:
        os.close(package_fd)
    if errors:
        raise ProposalRejected(errors[0], "package contains unsupported or unstable entries")
    if "SKILL.md" not in files:
        raise ProposalRejected("package_missing_skill_md", "package has no SKILL.md")
    main = files["SKILL.md"]
    parse = _parse_identity(main.data)
    if parse[1] is None or parse[3] is None:
        raise ProposalRejected("unsupported_identity", f"SKILL.md frontmatter name is unsupported ({parse[0]})")
    try:
        main.data.decode("utf-8-sig")
    except UnicodeError:
        raise ProposalRejected("unsupported_encoding", "SKILL.md is not valid UTF-8") from None
    digest = hashlib.sha256(json.dumps(
        sorted((rel, item.size, item.sha256) for rel, item in files.items()),
        separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    return PackageSnapshot(root=root, store=store, relative=entry.relative, dir_name=entry.dir_name,
                           declared_name=parse[3], files=files, package_digest=digest)


def _protection_flag(records: dict[str, Any], key: str) -> Optional[bool]:
    """Missing is native absence; explicitly malformed is never an unlocked observation."""
    invalid = any(not isinstance(record, dict) or (key in record and type(record[key]) is not bool)
                  for record in records.values())
    if invalid:
        return None
    return any(record.get(key) is True for record in records.values())


def _ownership_claim(record: dict[str, Any]) -> Optional[str]:
    """Classify explicit ownership markers; a protection-only record makes no claim."""
    created_by = record.get("created_by")
    agent = record.get("agent_created")
    if (("agent_created" in record and type(agent) is not bool) or
            ("created_by" in record and created_by not in (None, "agent", "installed", "learn"))):
        return "malformed"
    if created_by == "agent":
        return "conflicting" if agent is False else "agent-managed"
    if created_by in ("installed", "learn"):
        return "conflicting" if agent is True else ("installed" if created_by == "installed" else "user-owned")
    if agent is True:
        return "agent-managed"  # legacy native opt-in without a source label
    if "created_by" in record or "agent_created" in record:
        return "user-owned"
    return None


def evaluate_native_state(snapshot: PackageSnapshot, index: StoreIndex, state: NativeState) -> dict[str, Any]:
    """Return protection observations and eligibility for the selected package."""
    warnings: list[dict[str, Any]] = []
    name = snapshot.declared_name
    assert name is not None
    dir_name = snapshot.dir_name
    relative = snapshot.relative

    usage = state.usage
    if usage is None or state.errors:
        return {
            "eligible": False,
            "reason": "metadata_unavailable",
            "detail": "native skill metadata could not be read reliably",
            "reasons": ["metadata_unavailable"],
            "protection": {"locked": None, "pinned": None, "essential": None, "ownership": "unknown",
                           "approval_gate": state.approval_gate, "inline_shell": state.inline_shell},
            "warnings": warnings,
        }

    keys, claims, aliases = _identity_claims(index, snapshot.store)
    entry = index.packages.get(relative)
    if entry is None or entry.declared_name != name:
        raise ProposalRejected("source_changed", "package identity changed during observation")
    reasons: list[str] = []
    spellings = keys[relative]
    bound = {key for key in spellings if claims[key] == {relative}}
    if bound != spellings:
        peers = [entry for rel, entry in index.packages.items() if rel != relative]
        if any(peer.declared_name == name for peer in peers):
            reasons.append("duplicate_declared_name")
        if any(peer.dir_name == dir_name for peer in peers):
            reasons.append("duplicate_directory_basename")
        reasons.append("ambiguous_identity_claim")

    records = {key: usage[key] for key in bound if key in usage}
    locked = _protection_flag(records, "locked")
    pinned = _protection_flag(records, "pinned")
    essential = bool(bound & ESSENTIAL_SKILLS)
    bundled = bool(bound & (state.bundled | state.suppressed))
    hub = bool(bound & (state.hub_names | state.hub_paths))
    ownership_claims = {key: _ownership_claim(record) if isinstance(record, dict) else "malformed"
                        for key, record in records.items()}
    canonical = ownership_claims.get(name)
    alternates = {claim for key, claim in ownership_claims.items() if key != name and claim is not None}
    if "malformed" in ownership_claims.values():
        ownership = "unknown"
    elif ("conflicting" in ownership_claims.values() or
          (canonical is not None and alternates - {canonical}) or
          (bundled and hub) or ((bundled or hub) and canonical in ("agent-managed", "installed"))):
        ownership = "conflicting"
    elif bundled:
        ownership = "bundled"
    elif hub:
        ownership = "hub-installed"
    else:
        ownership = canonical or "unknown"  # never grant ownership from an alias

    if dir_name != name:
        warnings.append({"code": "name_directory_mismatch",
                         "message": "frontmatter name differs from the physical directory name"})

    if locked is None:
        reasons.append("lock_state_unknown")
    elif locked:
        reasons.append("locked")
    if pinned is None:
        reasons.append("pin_state_unknown")
    elif pinned:
        reasons.append("pinned")
    if essential:
        reasons.append("essential_skill")
    if state.approval_gate == "on":
        reasons.append("native_write_approval_active")
    elif state.approval_gate == "unknown":
        reasons.extend([error["reason"] for error in state.errors if error["path"] == "config.yaml"]
                       or ["native_write_approval_unknown"])
    if state.inline_shell == "on":
        warnings.append({"code": "native_inline_shell_enabled",
                         "message": "skills.inline_shell is enabled; skill text may contain executable snippets that this tool never runs"})
    if ownership != "agent-managed":
        reasons.append("ownership_not_agent_managed" if ownership in ("bundled", "hub-installed", "installed",
                                                                     "user-owned", "conflicting") else "ownership_unknown")

    protection = {
        "locked": locked,
        "pinned": pinned,
        "essential": essential,
        "ownership": ownership,
        "approval_gate": state.approval_gate,
        "inline_shell": state.inline_shell,
        "hub_installed": hub,
        "bundled": bundled,
        "bound_keys": sorted(bound),
        "record_keys_observed": sorted(set(usage) & spellings),
        "aliases_observed": sorted(aliases.get(relative, ())),
    }
    eligible = not reasons
    return {
        "eligible": eligible,
        "reason": reasons[0] if reasons else None,
        "detail": "; ".join(reasons) if reasons else None,
        "reasons": reasons,
        "protection": protection,
        "warnings": warnings,
    }


def open_session(root: Path) -> tuple[int, StoreIndex, NativeState]:
    eligibility = profile_eligibility(root)
    if eligibility.reason:
        raise ProposalRejected("profile_unavailable", eligibility.reason)
    root_fd = open_dir(root)
    try:
        try:
            store_fd = os.open("skills", DIR, dir_fd=root_fd)
        except OSError:
            raise ProposalRejected("skill_store_unavailable", "profile skills store is missing or unsafe") from None
    finally:
        os.close(root_fd)
    try:
        state = read_native_state(root)
        index = enumerate_store(store_fd)
    except BaseException:
        os.close(store_fd)
        raise
    return store_fd, index, state
