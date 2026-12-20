"""Read-only, descriptor-relative observation of the profile skill store."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat

DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
MAIN_LIMIT = 2**22
FILE_LIMIT = 2**26
BUDGET = 2**29
ENTRY_LIMIT = 50000
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')
TOOL_NAME = re.compile(r'[a-z0-9][a-z0-9_.-]{0,63}\Z')
NON_PACKAGE_DIRS = frozenset({'__pycache__', 'node_modules', 'venv', 'site-packages'})
SUPPORT_DIRS = frozenset({'references', 'templates', 'assets', 'scripts'})


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def signature(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def open_dir(path):
    """Never resolve an ancestor symlink, including during a rename race."""
    fd = os.open('/', DIR)
    try:
        for item in path.parts[1:]:
            child = os.open(item, DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def read_file(fd, name, limit, expected=None, capture=False):
    before = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if (not stat.S_ISREG(before.st_mode) or before.st_size > limit or
            (expected is not None and signature(before) != expected)):
        raise OSError('unsupported, oversized or changed file')
    digest = hashlib.sha256()
    data = bytearray()
    size = 0
    with os.fdopen(os.open(name, FILE, dir_fd=fd), 'rb') as stream:
        if signature(os.fstat(stream.fileno())) != signature(before):
            raise OSError('file changed')
        while chunk := stream.read(min(65536, limit - size + 1)):
            size += len(chunk)
            if size > limit:
                raise OSError('file grew beyond limit')
            digest.update(chunk)
            if capture:
                data.extend(chunk)
        if (size != before.st_size or signature(os.fstat(stream.fileno())) != signature(before)
                or signature(os.stat(name, dir_fd=fd, follow_symlinks=False)) != signature(before)):
            raise OSError('file changed')
    return size, digest.hexdigest(), data


def parse_main(data):
    from .maintenance import analyze
    try:
        text = data.decode('utf-8')
    except UnicodeError:
        return 'invalid_utf8', None, None, None, None
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip('\r\n') != '---':
        return 'no_frontmatter', None, len(text), None, analyze(text)
    end = next((i for i, line in enumerate(lines[1:], 1)
                if line.rstrip('\r\n') == '---'), None)
    if end is None:
        return 'unterminated_frontmatter', None, None, None, None
    names = re.findall(r'^name:[ \t]*([^\r\n]*?)[ \t]*\r?$', ''.join(lines[1:end]), re.M)
    token = names[0] if len(names) == 1 else ''
    quoted = len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'"
    if quoted:
        token = token[1:-1]
    name = token if NAME.fullmatch(token) else None
    # Keep display parsing independent of the much narrower identity subset.
    # Hermes reads only 4000 characters and its curator strips indentation
    # before selecting the first name; the manager also parses YAML.
    header = lines[1:end]
    significant = [line for line in header if line.strip() and not line.lstrip().startswith('#')]
    native_name = name if (
        name and len(''.join(lines[:end + 1]).replace('\r\n', '\n')) <= 4000
        and all(line.endswith('\n') for line in lines[:end + 1])
        and not any(line.strip() == '---' for line in header)
        and sum(line.strip().startswith('name:') for line in header) == 1
        and any(line.startswith('name: ') and not following[0].isspace()
                for line, following in zip(significant, [*significant[1:], '---']))
        and all(line[0] in ' \t' or re.match(r'[A-Za-z_][\w.-]*:', line) for line in significant)
        and (quoted or
             (name[0].isalpha() and name.lower() not in {'null', 'true', 'false', 'yes', 'no', 'on', 'off'}))
    ) else None
    body = ''.join(lines[end + 1:])
    return ('delimited_frontmatter' if name else 'unknown_name', name,
            len(body), native_name, analyze(body))


def metadata(fd, errors):
    def load(name):
        try:
            return read_file(fd, name, MAIN_LIMIT, capture=True)[2].decode('utf-8')
        except FileNotFoundError:
            return ''
        except (OSError, UnicodeError):
            errors.append({'path': name, 'reason': 'metadata_unavailable'})
            return ''

    usage_text = load('.usage.json')
    manifest = load('.bundled_manifest')
    try:
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError
                result[key] = value
            return result
        usage = json.loads(usage_text or '{}', object_pairs_hook=unique)
        if not isinstance(usage, dict):
            raise ValueError
    except (ValueError, RecursionError):
        errors.append({'path': '.usage.json', 'reason': 'invalid_metadata'})
        usage = {}
    bundled = {line.partition(':')[0].strip() for line in manifest.splitlines() if ':' in line}
    return usage, bundled, (usage_text, manifest)


def _archive(package):
    return package == '.archive' or package.startswith('.archive/')


def _native_markers(packages, aliases, usage, bundled):
    """Observe persisted markers, not native lookup precedence or authorization."""
    names = {path: main[3][3] if main else None for path, main in packages.items()
             if not _archive(path)}
    # An unsupported header can hide a second claimant to any declared key.
    if None in names.values():
        return {}
    claims = {}
    spellings = {}
    for path, name in names.items():
        assert name is not None  # checked collectively above
        keys = {name}
        for route in (path or 'skills', *aliases.get(path, ())):
            keys.update((route, PurePosixPath(route).name))
        spellings[path] = keys
        for key in keys:
            claims.setdefault(key, set()).add(path)

    def field(key, attr):
        record = usage.get(key, {})
        return record.get(attr) if isinstance(record, dict) else None

    result = {}
    for path, name in names.items():
        keys = spellings[path]
        bound = {key for key in keys if len(claims[key]) == 1}

        def protection(attr):
            # The native name guard and pin checks can consume different
            # spellings. An independently bound positive is worth retaining;
            # an alternate false is never a substitute for the declared key.
            if any(field(key, attr) is True for key in bound if key == name or
                   attr == 'locked' or TOOL_NAME.fullmatch(PurePosixPath(key).name)):
                return True
            if (bound == keys and field(name, attr) is False and
                    all(isinstance(usage[key], dict) and
                        (attr not in usage[key] or field(key, attr) is False)
                        for key in keys if key in usage)):
                return False
            return None

        ownership = 'unknown'
        if name in bound:
            created_by = field(name, 'created_by')
            agent = created_by == 'agent' or field(name, 'agent_created') is True
            builtin = name in bundled
            ownership = ('conflicting' if agent and (builtin or created_by == 'installed') else
                         'bundled' if builtin else 'agent-managed' if agent else
                         'installed' if created_by == 'installed' else 'unknown')
        result[path] = (protection('locked'), protection('pinned'), ownership)
    return result


class Walker:
    def __init__(self, measure, include_archive):
        self.measure = measure
        self.include_archive = include_archive
        self.entries = {}
        self.packages = {}
        self.links = {}
        self.errors = []
        self.remaining = BUDGET

    def issue(self, path, reason):
        self.errors.append({'path': path, 'reason': reason})

    def walk(self, fd, path='', package=None, depth=0, ancestors=(), discover=True):
        info = signature(os.fstat(fd))
        self.entries[path] = info
        if depth > 48 or info[:2] in ancestors:
            self.issue(path, 'directory_cycle_or_depth_limit')
            return
        try:
            with os.scandir(fd) as items:
                names = []
                for item in items:
                    names.append(item.name)
                    if len(names) + len(self.entries) > ENTRY_LIMIT:
                        self.issue(path, 'entry_limit')
                        return
            if discover and 'SKILL.md' in names:
                if package is not None:
                    self.issue(path, 'nested_package_boundary')
                package = path
                self.packages[path] = []
            for name in sorted(names):
                if (name.startswith('.') and not (self.include_archive and not path and name == '.archive')
                        or name in NON_PACKAGE_DIRS):
                    continue
                relative = f'{path}/{name}' if path else name
                try:
                    st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    self.entries[relative] = signature(st)
                    if stat.S_ISDIR(st.st_mode):
                        child = os.open(name, DIR, dir_fd=fd)
                        try:
                            if signature(os.fstat(child)) != signature(st):
                                raise OSError('directory changed')
                            self.walk(child, relative, package, depth + 1, (*ancestors, info[:2]),
                                      discover and not (package is not None and name in SUPPORT_DIRS))
                        finally:
                            os.close(child)
                    elif stat.S_ISLNK(st.st_mode) and package is None:
                        self.links[relative] = os.readlink(name, dir_fd=fd)
                    elif package is not None and stat.S_ISREG(st.st_mode):
                        if self.measure:
                            main = relative == (f'{package}/SKILL.md' if package else 'SKILL.md')
                            size, digest, data = read_file(fd, name,
                                min(self.remaining, MAIN_LIMIT if main else FILE_LIMIT),
                                signature(st), capture=main)
                            self.remaining -= size
                            self.packages[package].append((relative, size, digest,
                                                           parse_main(data) if main else None))
                    elif package is not None:
                        self.issue(relative, 'unsupported_package_entry')
                except OSError:
                    self.issue(relative, 'unreadable_oversized_or_changed')
            if signature(os.fstat(fd)) != info:
                self.issue(path, 'directory_changed')
        except OSError:
            self.issue(path, 'directory_unreadable')


def _observe_store(root, store, timestamp, source, budget, profile_fd):
    local = source == 'profile'
    def open_store():
        return (os.open('skills', DIR, dir_fd=profile_fd) if local and profile_fd is not None
                else open_dir(store))

    walk = Walker(True, local)
    walk.remaining = budget
    usage, bundled = {}, set()
    unstable = False
    try:
        fd = open_store()
        try:
            if local:
                usage, bundled, raw_metadata = metadata(fd, walk.errors)
            walk.walk(fd)
        finally:
            os.close(fd)
        fd = open_store()
        try:
            check = Walker(False, local)
            check.walk(fd)
            if local and raw_metadata != metadata(fd, [])[2]:
                usage, bundled = {}, set()
                walk.issue('.usage.json', 'metadata_unavailable')
        finally:
            os.close(fd)
        unstable = (walk.entries != check.entries or walk.links != check.links or
                    set(walk.packages) != set(check.packages))
        if unstable:
            walk.issue('', 'tree_changed_during_scan')
    except OSError:
        unstable = True
        walk.issue('', 'skills_root_missing_unsafe_or_unreadable')

    aliases = {}
    for alias, target in sorted(walk.links.items()):
        absolute = store
        lexical = Path(os.path.normpath(os.path.join(absolute, PurePosixPath(alias).parent, target)))
        try:
            relative = '/'.join(lexical.relative_to(absolute).parts)
        except ValueError:
            relative = None
        # Never open the link, nor treat 'component/../' as a verified alias.
        if (relative is None or relative not in walk.packages or '..' in PurePosixPath(target).parts or
                relative.startswith('.archive/') or alias.startswith('.archive/')):
            walk.issue(alias, 'unsupported_alias')
        else:
            aliases.setdefault(relative, []).append(alias)

    mains = {package: next((f for f in files if f[3] is not None), None)
             for package, files in walk.packages.items()}
    rows = []
    unique_coverage = all(issue['reason'] in {'invalid_metadata', 'metadata_unavailable'}
                          for issue in walk.errors)
    markers = _native_markers(mains, aliases, usage, bundled) if local and unique_coverage else {}
    for package, files in sorted(walk.packages.items()):
        key = PurePosixPath(package).name or 'skills'
        main = mains[package]
        parsed, name, chars = main[3][:3] if main else ('unavailable', None, None)
        if unstable:
            main, parsed, name, chars = None, 'unavailable', None, None
        ok = main is not None and not any(
            not package or not p['path'] or p['path'] == package or p['path'].startswith(package + '/')
            for p in walk.errors if p['reason'] not in ('metadata_unavailable', 'invalid_metadata'))
        archive = _archive(package)
        locked, pinned, ownership = markers.get(package, (None, None, 'unknown'))
        supporting = [f for f in files if f[3] is None]
        prefix = len(package) + 1 if package else 0
        digest = hashlib.sha256(json.dumps(
            sorted((p[prefix:], n, h) for p, n, h, _ in files),
            separators=(',', ':'), ensure_ascii=True).encode()).hexdigest() if ok else None
        physical = store / package
        location = str(physical)
        rows.append(dict(id=hashlib.sha256(os.fsencode(location)).hexdigest(),
            path=location, relative_path=str(physical.relative_to(root)) if physical.is_relative_to(root) else None,
            declared_name=name, display_name=name or key, aliases=aliases.get(package, []),
            source='archive' if archive else source, ownership=ownership if local else 'externally-managed',
            locked=locked, pinned=pinned,
            observed_at=timestamp, parse_status=parsed, readability='observed' if ok else 'incomplete',
            main_digest=main[2] if main else None, main_bytes=main[1] if main else None,
            body_chars=chars, supporting_count=len(supporting) if ok else None,
            supporting_bytes=sum(f[1] for f in supporting) if ok else None,
            package_bytes=sum(f[1] for f in files) if ok else None, package_digest=digest,
            continuity='location-only', analysis=main[3][4] if main else None))
    return rows, [dict(issue, root=str(store)) for issue in walk.errors], walk.remaining


def observe(root: Path, profile_fd=None):
    from .inventory_roots import configured_stores

    timestamp = utcnow()
    stores, config_errors = configured_stores(root, profile_fd)
    errors = list(config_errors)
    rows = []
    remaining = BUDGET
    for store, source in [(root / 'skills', 'profile'), *stores]:
        found, issues, remaining = _observe_store(root, store, timestamp, source, remaining, profile_fd)
        rows.extend(found)
        errors.extend(issues)
    if configured_stores(root, profile_fd) != (stores, config_errors):
        errors.append({'path': 'config.yaml', 'reason': 'configured_roots_changed'})
    complete = not any(p['reason'] not in ('invalid_metadata', 'metadata_unavailable') for p in errors)
    observed = sum(r['readability'] == 'observed' for r in rows)
    return dict(observed_at=timestamp, scope='profile-skills-archive-and-supported-configured-roots',
                native_coverage='not_evaluated', coverage='complete' if complete else 'partial',
                status='complete' if complete and observed == len(rows) and not errors
                and all(r['body_chars'] is not None for r in rows) else 'partial',
                discovered=len(rows), observed=observed, unobservable=len(rows) - observed,
                roots=[str(root / 'skills'), *(str(store) for store, _ in stores)], errors=errors, skills=rows)
