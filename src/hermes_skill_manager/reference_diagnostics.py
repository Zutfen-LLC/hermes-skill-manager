"""Read-only observations of references in one physical skill package.

This is an advisory diagnostic, not an admission or author-intent decision.
"""
from __future__ import annotations

import bisect
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import platform
import posixpath
import re
import stat
from urllib.parse import unquote, unquote_to_bytes, urlsplit

from .inventory_scan import DIR, signature
from .proposal_source import ProposalRejected
from .proposal_transform import (MARKDOWN_DEFINITION_RE, MARKDOWN_LABEL_RE,
                                 MARKDOWN_LINK_RE, REFERENCE_RE, _normalized, _references,
                                 _non_link_bracket_pair_spans)

MAX_ENTRIES = 2000
MAX_BYTES = 32 * 1024 * 1024
MAX_FILE = 8 * 1024 * 1024
MAX_DEPTH = 16
MAX_DOCUMENT_LINES = 65536
MAX_OCCURRENCES_PER_DOCUMENT = 2000
MAX_OCCURRENCES_PER_PACKAGE = 20000


class ObservationError(ValueError):
    pass


# Linux UAPI, restricted to the two known 64-bit syscall ABIs. Never fall
# back to walking content paths from a descendant fd which could be moved.
class _OpenHow(ctypes.Structure):
    _fields_ = [('flags', ctypes.c_uint64), ('mode', ctypes.c_uint64), ('resolve', ctypes.c_uint64)]


_OPENAT2 = 437 if (platform.system() == 'Linux' and platform.machine() in ('x86_64', 'aarch64')
                   and ctypes.sizeof(ctypes.c_void_p) == 8) else None
_RESOLVE_NO_XDEV, _RESOLVE_NO_SYMLINKS, _RESOLVE_BENEATH = 0x01, 0x04, 0x08
if _OPENAT2 is not None:
    _syscall = ctypes.CDLL(None, use_errno=True).syscall
    _syscall.restype = ctypes.c_long


@contextmanager
def _beneath(root, relative, flags, *, select_root=False):
    if _OPENAT2 is None:
        raise ObservationError('kernel-scoped package lookup unavailable')
    resolve = _RESOLVE_BENEATH | _RESOLVE_NO_SYMLINKS
    if not select_root:
        resolve |= _RESOLVE_NO_XDEV
    how = _OpenHow(flags | os.O_CLOEXEC, 0, resolve)
    fd = _syscall(ctypes.c_long(_OPENAT2), ctypes.c_int(root), ctypes.c_char_p(os.fsencode(relative)),
                  ctypes.byref(how), ctypes.c_size_t(ctypes.sizeof(how)))
    if fd < 0:
        error = ctypes.get_errno()
        if error in (errno.ENOSYS, errno.EINVAL, errno.EPERM):
            raise ObservationError('kernel-scoped package lookup unavailable')
        if error == errno.EXDEV and not select_root:
            raise ObservationError('nested mount is unsupported')
        raise OSError(error, os.strerror(error))
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _package_fd(path):
    if path.anchor != '/' or '..' in path.parts or len(path.parts) < 2 or '\x00' in str(path):
        raise ObservationError('package path must be absolute without traversal')
    root = os.open('/', DIR)
    try:
        with _beneath(root, '/'.join(path.parts[1:]), DIR, select_root=True) as fd:
            yield fd
    finally:
        os.close(root)


def _signature(st):
    return (*signature(st), st.st_nlink)


def _stat_at(root, relative):
    # O_PATH|O_NOFOLLOW admits the final symlink object, never its referent.
    with _beneath(root, relative, os.O_PATH | os.O_NOFOLLOW) as fd:
        return os.fstat(fd)


def _mount_id(fd):
    try:
        with open(f'/proc/self/fdinfo/{fd}', encoding='utf-8') as info:
            for line in info:
                if line.startswith('mnt_id:'):
                    return int(line.split(':', 1)[1].strip())
    except (OSError, ValueError):
        pass
    raise ObservationError('mount identity unavailable')


def _nested_mounts(path):
    try:
        with open('/proc/self/mountinfo', encoding='utf-8', errors='surrogateescape') as info:
            for line in info:
                parts = line.split(' ')
                if len(parts) < 6:
                    raise ObservationError('mount information unavailable')
                target = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), parts[4])
                mount = Path(target)
                if mount != path and path in mount.parents:
                    return True
    except (OSError, UnicodeError):
        raise ObservationError('mount information unavailable') from None
    return False


def _read_regular(root, name, limit, expected, mount_id):
    if expected.st_size > limit or not stat.S_ISREG(expected.st_mode):
        raise ObservationError('unsupported or oversized file')
    if expected.st_nlink != 1:
        raise ObservationError('hard-linked files are unsupported')
    sig = _signature(expected)
    # Pin type and inode before opening for I/O: a replaced entry could be a
    # device or FIFO. The procfd reopen has no user-controlled path component.
    with _beneath(root, name, os.O_PATH | os.O_NOFOLLOW) as pinned:
        if _signature(os.fstat(pinned)) != sig:
            raise ObservationError('file changed during observation')
        if _mount_id(pinned) != mount_id:
            raise ObservationError('nested mount is unsupported')
        stream = open(f'/proc/self/fd/{pinned}', 'rb', buffering=0)
    with stream:
        fd = stream.fileno()
        if _signature(os.fstat(fd)) != sig or _signature(_stat_at(root, name)) != sig:
            raise ObservationError('file changed before reading')
        data = bytearray()
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, min(65536, limit - len(data) + 1))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > limit:
                raise ObservationError('file grew beyond observation limit')
            digest.update(chunk)
        if len(data) != expected.st_size or _signature(os.fstat(fd)) != sig or _signature(_stat_at(root, name)) != sig:
            raise ObservationError('file changed during observation')
        return len(data), digest.hexdigest(), bytes(data)


def _observe(path: Path, *, expected_root=None):
    with _package_fd(path) as fd:
        identity = _signature(os.fstat(fd))
        mount_id = _mount_id(fd)
        if expected_root is not None and (identity, mount_id) != expected_root:
            raise ObservationError('package identity changed during diagnostic')
        if _nested_mounts(path):
            raise ObservationError('nested mount is unsupported')
        # No other source payload may be read before the package marker is pinned.
        marker = _stat_at(fd, 'SKILL.md')
        if not stat.S_ISREG(marker.st_mode):
            raise ObservationError('package has no regular SKILL.md')
        entries = []
        files = {}
        signatures = {}
        total = 0

        def walk(directory, relative, depth):
            nonlocal total
            before = _signature(os.fstat(directory))
            names = []
            with os.scandir(directory) as iterator:
                for item in iterator:
                    names.append(item.name)
                    if len(names) + len(entries) > MAX_ENTRIES:
                        raise ObservationError('package entry limit exceeded')
            if relative and 'SKILL.md' in names:
                raise ObservationError('nested package boundary is unsupported')
            if not relative and 'SKILL.md' not in names:
                raise ObservationError('package marker changed during observation')
            for name in sorted(names, key=lambda n: (bool(relative) or n != 'SKILL.md', n)):
                rel = f'{relative}/{name}' if relative else name
                if len(entries) >= MAX_ENTRIES:
                    raise ObservationError('package entry limit exceeded')
                st = _stat_at(fd, rel)
                sig = _signature(st)
                if rel == 'SKILL.md' and sig != _signature(marker):
                    raise ObservationError('package marker changed during observation')
                signatures[rel] = sig
                if stat.S_ISDIR(st.st_mode):
                    if depth >= MAX_DEPTH:
                        raise ObservationError('package depth limit exceeded')
                    entries.append((rel, 'directory', None))
                    with _beneath(fd, rel, DIR) as child:
                        if _signature(os.fstat(child)) != sig:
                            raise ObservationError('directory changed during observation')
                        walk(child, rel, depth + 1)
                elif stat.S_ISREG(st.st_mode):
                    size, digest, data = _read_regular(fd, rel, min(MAX_FILE, MAX_BYTES - total), st, mount_id)
                    total += size
                    entries.append((rel, 'file', size, digest))
                    if expected_root is None:
                        files[rel] = data
                elif stat.S_ISLNK(st.st_mode):
                    with _beneath(fd, rel, os.O_PATH | os.O_NOFOLLOW) as link:
                        if _signature(os.fstat(link)) != sig:
                            raise ObservationError('link changed during observation')
                        entries.append((rel, 'symlink', os.readlink('', dir_fd=link)))
                else:
                    raise ObservationError('package contains unsupported special entry')
            if _signature(os.fstat(directory)) != before:
                raise ObservationError('directory changed during observation')

        walk(fd, '', 0)
    encoded = json.dumps(entries, separators=(',', ':'), ensure_ascii=True).encode()
    return {'identity': identity, 'mount_id': mount_id, 'signatures': signatures, 'entries': entries,
            'files': files, 'digest': hashlib.sha256(encoded).hexdigest()}


def _recheck(path, observed):
    """Revisit every entry's signature after the final payload read."""
    with _package_fd(path) as fd:
        if _mount_id(fd) != observed['mount_id'] or _signature(os.fstat(fd)) != observed['identity']:
            raise ObservationError('package identity changed during diagnostic')
        for name, expected in observed['signatures'].items():
            if _signature(_stat_at(fd, name)) != expected:
                raise ObservationError('source changed during diagnostic')
    # Detect replacement of the selected pathname while the entries were checked.
    with _package_fd(path) as fd:
        if _mount_id(fd) != observed['mount_id'] or _signature(os.fstat(fd)) != observed['identity']:
            raise ObservationError('package identity changed during diagnostic')


_UNSAFE_PATH_CHARS = re.compile(r'[\x00-\x1f\x7f\x85\u2028\u2029]')


def _target(url, document, package_relative, files, links, directories):
    """Resolve the supported HSM/Markdown dialect against observed entries only."""
    try:
        if _UNSAFE_PATH_CHARS.search(url) or '\\' in url:
            return None, 'unsafe_path'
        parsed = urlsplit(url)
        if parsed.scheme in ('http', 'https', 'mailto') or (not parsed.path and parsed.fragment and not parsed.netloc):
            return None, 'external_or_fragment'
        if parsed.scheme or parsed.netloc or not parsed.path:
            return None, 'unsupported_url'
        if len(parsed.path) > 4096:
            return None, 'target_path_limit_exceeded'
        if re.search(r'%(?![0-9a-fA-F]{2})', parsed.path):
            return None, 'invalid_encoding'
        raw = unquote_to_bytes(parsed.path).decode('utf-8', 'strict')
        if raw.startswith('/') or '\\' in raw or _UNSAFE_PATH_CHARS.search(raw):
            return None, 'unsafe_path'
        parts = raw.split('/')
        stack = document.split('/')[:-1] if not package_relative else []
        if package_relative:
            parts = raw.removeprefix('./').split('/')
            if any(p in ('', '.', '..') for p in parts):
                return None, 'unsafe_path'
        for index, part in enumerate(parts):
            if part == '..':
                if not stack:
                    return None, 'unsafe_path'
                if '/'.join(stack) not in directories:
                    return None, 'unobserved_parent_traversal'
                stack.pop()
            elif part not in ('', '.'):
                stack.append(part)
                member = '/'.join(stack)
                if member in links:
                    return None, 'target_is_or_crosses_symlink'
                if index < len(parts) - 1 and member in files:
                    return None, 'non_directory_path_component'
        if not stack or raw.endswith('/') or parts[-1] == '.':
            return None, 'target_is_a_directory_path'
        return '/'.join(stack), None
    except UnicodeError:
        return None, 'invalid_encoding'
    except ValueError:
        return None, 'unsupported_url'


_TICKS = re.compile(r'`+')
_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
_EXAMPLE = re.compile(r'\b(?:for example\b|example(?: (?:path|command|invocation))?\s*:|'
                      r'e\.g\.(?:,|\s)|for instance\b|such as\b)', re.I)
_DIRECTIVE = re.compile(r'\b(?:read|load|view|open|see|consult|follow)\s+$', re.I)
_CLAUSE = re.compile(r'(?<!\be\.g)(?<!\bi\.e)[.!?;][ \t]+', re.I)
_INDENT_OR_QUOTE = re.compile(r'^(?: {4}| {0,3}\t| {0,3}>)')
_ACTUAL_LINK_LABEL = re.compile(r'\[[^\[\]\r\n]*$')


def _escaped(text, index):
    start = index
    while start and text[start - 1] == '\\':
        start -= 1
    return (index - start) % 2 != 0


def _contexts(text, starts):
    """Conservative block and matched-run context, not a Markdown renderer."""
    blocks = {}
    inline = []
    paragraph = []
    active = None

    def flush():
        if paragraph:
            # Pair equal-length delimiter runs, never across block/paragraph
            # boundaries. A backslash can escape an opener in prose, but has
            # no escaping role inside a code span.
            by_width = {}
            for start, end in paragraph:
                by_width.setdefault(end - start, []).append(start)
            skip = -1
            for start, end in paragraph:
                if start < skip or _escaped(text, start):
                    continue
                positions = by_width[end - start]
                next_at = bisect.bisect_right(positions, start)
                if next_at < len(positions):
                    close = positions[next_at]
                    inline.append((start, end, close))
                    skip = close + (end - start)
            paragraph.clear()

    for number, start in enumerate(starts):
        end = starts[number + 1] if number + 1 < len(starts) else len(text)
        line = text[start:end].rstrip('\r\n')
        if len(line) > 16384 and any(token in line for token in ('[', '](', '`')):
            raise ObservationError('reference syntax line limit exceeded')
        marker = _FENCE.match(line)
        if active is not None:
            blocks[number] = 'fenced_code'
            if (marker and marker[1][0] == active[0] and len(marker[1]) >= active[1]
                    and not marker[2].strip(' \t')):
                active = None
        elif marker and (marker[1][0] == '~' or '`' not in marker[2]):
            flush()
            active = (marker[1][0], len(marker[1]))
            blocks[number] = 'fenced_code'
        elif special := _INDENT_OR_QUOTE.match(line):
            flush()
            blocks[number] = 'unsupported_context' if special[0].endswith('>') else 'indented_code'
        elif not line.strip():
            flush()
        elif '`' in line:
            paragraph.extend((start + m.start(), start + m.end()) for m in _TICKS.finditer(line))
    flush()
    positions = [start for start, _, _ in inline]

    def context(start, end):
        line = bisect.bisect_right(starts, start) - 1
        last = bisect.bisect_right(starts, max(start, end - 1)) - 1
        if line in blocks:
            return ('unsupported_context' if last != line else blocks[line]), None
        i = bisect.bisect_right(positions, start) - 1
        if i >= 0 and inline[i][1] <= start < inline[i][2]:
            if end <= inline[i][2]:
                return 'inline_code', inline[i]
            return 'unsupported_context', None
        return 'prose', None

    return context


def _checker_target(url, document, package_relative):
    # Called only for occurrences actually parsed by the unchanged checker.
    if package_relative:
        rel = unquote(url).removeprefix('./')
        return None if rel.endswith('/') else rel
    parsed = urlsplit(url)
    if parsed.scheme in ('http', 'https', 'mailto') or (not parsed.path and parsed.fragment and not parsed.netloc):
        return None
    return posixpath.normpath(posixpath.join(posixpath.dirname(document), unquote(parsed.path)))


def _label_definitions(definitions, normalize):
    by_label = {}
    for match in definitions:
        by_label.setdefault(normalize(match[1]), []).append(match)
    return by_label


def _classify_document(document, text, files, links, directories):
    findings = []
    # The proposal parser performs span comparisons; bound its input before
    # calling it, rather than permitting adversarial quadratic work.
    potential = text.count('](')
    if potential > MAX_OCCURRENCES_PER_DOCUMENT or text.count('[') > 8192 or text.count('`') > 65536:
        raise ObservationError('reference occurrence limit exceeded')
    line_starts = [0]
    for match in re.finditer(r'\r\n|\r|\n', text):
        if len(line_starts) >= MAX_DOCUMENT_LINES:
            raise ObservationError('reference document line limit exceeded')
        line_starts.append(match.end())
    context_at = _contexts(text, line_starts)
    # Keep character indexes intact while recognizing lone CR as a line break
    # in the diagnostic. The unchanged checker receives the original text.
    syntax_text = re.sub(r'\r(?!\n)', '\n', text)

    def normalized_label(label):
        return ' '.join(label.casefold().split())

    matches = {}
    for expression in (MARKDOWN_DEFINITION_RE, MARKDOWN_LABEL_RE, MARKDOWN_LINK_RE, REFERENCE_RE):
        spans = matches[expression] = []
        for match in expression.finditer(syntax_text):
            spans.append(match)
            potential += 1
            if potential > MAX_OCCURRENCES_PER_DOCUMENT:
                raise ObservationError('reference occurrence limit exceeded')
    definitions = matches[MARKDOWN_DEFINITION_RE]
    label_matches = matches[MARKDOWN_LABEL_RE]
    definitions_by_label = _label_definitions(
        (m for m in definitions if context_at(*m.span())[0] == 'prose'), normalized_label)
    legacy_definitions = list(MARKDOWN_DEFINITION_RE.finditer(text))
    legacy_by_label = _label_definitions(legacy_definitions, _normalized)
    legacy_label_matches = list(MARKDOWN_LABEL_RE.finditer(text))
    # Exemptions use the same raw occurrence spans and definitions as admission,
    # not the diagnostician's line-normalized scan for display.
    exempt_labels = _non_link_bracket_pair_spans(text, document, legacy_label_matches, set(legacy_by_label))
    legacy_links = list(MARKDOWN_LINK_RE.finditer(text))
    legacy_spans = [m.span() for m in (*legacy_links, *legacy_definitions)]
    legacy_matches = {
        'markdown_inline_link': {m.span(): m[1] or m[2] for m in legacy_links},
        'markdown_definition': {m.span(): m[2] or m[3] for m in legacy_definitions},
        'support_path_mention': {m.span(): m[0].rstrip('.,;:)') for m in REFERENCE_RE.finditer(text)
                                 if not any(a <= m.start() < b for a, b in legacy_spans)},
    }
    legacy_labels = {m.span(): _normalized(m[2] or m[1]) for m in legacy_label_matches
                     if m.span() not in exempt_labels}
    try:
        missing = _references(text, document) - files.keys()
        checker_error = None
    except ProposalRejected as exc:
        missing = set()
        checker_error = exc.reason
    if checker_error == 'unresolved_reference':
        causes = {('markdown_definition', m.span()) for ms in legacy_by_label.values() if len(ms) > 1 for m in ms}
        causes.update(('markdown_label', span) for span, label in legacy_labels.items() if label not in legacy_by_label)
    elif checker_error == 'unsupported_reference_syntax':
        legacy_openings = {link.start() for link in legacy_links}
        causes = {('unsupported_markdown_link', m.span()) for m in re.finditer(r'\]\(', text)
                  if m.start() not in legacy_openings}
    else:
        causes = set()

    represented_causes = set()
    represented_missing = set()
    occupied = []

    def emit(match, syntax, target, error=None, is_package=False, label_problem=None, label_start=None,
             exempt=False):
        span = start, end = match.span()
        if label_start is not None:
            start = label_start
        line = bisect.bisect_right(line_starts, start)
        last = bisect.bisect_right(line_starts, max(start, end - 1))
        line_start = line_starts[line - 1]
        context, code = context_at(start, end)
        prefix = text[line_start:(code[0] if code and code[0] >= line_start else start)]
        clause = _CLAUSE.split(prefix)[-1]
        example_cue = context in ('prose', 'inline_code') and bool(_EXAMPLE.search(clause))
        read_cue = bool(_DIRECTIVE.search(clause))
        directive_cue = bool(code and code[0] >= line_start and target and syntax == 'support_path_mention'
                             and text[code[1]:code[2]].strip() == target and read_cue)
        # A legacy mention may be only the first token of an explicitly
        # requested path with spaces or other unsupported characters.
        if (code and read_cue and not example_cue and not directive_cue and target and is_package
                and text[code[1]:code[2]].lstrip().startswith(target)):
            error, target = 'inline_target_not_fully_recognized', None
        supported_code = context in ('inline_code', 'fenced_code', 'indented_code')
        normalized, target_error = _target(target, document, is_package, files, links, directories) if target else (None, None)
        evidence = ('example_wording' if example_cue else
                    'explicit_read_cue' if (directive_cue or context == 'prose' and read_cue) else
                    'code_context_only' if supported_code else 'syntax_only')
        if exempt:
            classification, reason = 'apparent_literal_example', 'fenced_code_non_link_bracket_pair'
        elif target_error in ('unsafe_path', 'target_is_or_crosses_symlink'):
            classification, reason = 'unsafe_path', target_error
        elif target_error == 'external_or_fragment':
            classification, reason = 'external_or_fragment', target_error
        elif target_error or error or context == 'unsupported_context':
            classification, reason = 'unsupported_syntax', target_error or error or 'unsupported_markup_context'
        elif label_problem and not supported_code:
            classification, reason = 'ambiguous_unbound_label', label_problem
        elif normalized in directories:
            classification, reason = 'unsupported_syntax', 'target_is_a_directory'
        elif example_cue or (supported_code and not directive_cue):
            classification = 'apparent_literal_example'
            reason = ('example_wording_not_intent_proof' if example_cue else 'code_context_does_not_establish_intent')
        elif normalized in files:
            classification, reason = 'resolved_dependency', 'observed_target_exists_not_proof_of_intent'
        else:
            classification, reason = 'confirmed_missing_target', 'target_absent_from_observed_package'
        cause = (syntax, span)
        if exempt:
            # Positive non-link recognition: the shared parser no longer treats
            # this bracket pair as a Markdown reference label or rejection cause.
            rejected = False
        elif checker_error:
            rejected = True if cause in causes else None
            if rejected:
                represented_causes.add(cause)
        else:
            checked_url = legacy_matches.get(syntax, {}).get(span)
            if syntax == 'markdown_label' and span in legacy_labels:
                definition = legacy_by_label[legacy_labels[span]][0]
                checked_url = definition[2] or definition[3]
            checked = _checker_target(checked_url, document, is_package) if checked_url else None
            rejected = checked in missing
            if rejected:
                represented_missing.add(checked)
        findings.append({'source_document': document, 'lines': [line, last], 'syntax': syntax,
                         'character_range': [start, end], 'intent_evidence': evidence,
                         'context': context, 'normalized_target': normalized,
                         'classification': classification, 'reason': reason,
                         'checker_would_reject': rejected,
                         'uncertainty': 'syntax and file existence do not prove author intent'})

    for match in matches[MARKDOWN_LINK_RE]:
        occupied.append(match.span())
        start = line_starts[bisect.bisect_right(line_starts, match.start()) - 1]
        label = _ACTUAL_LINK_LABEL.search(text, start, match.start())
        if label is None or _escaped(text, label.start()):
            emit(match, 'markdown_inline_link', None, error='unsupported_inline_link_label')
        else:
            emit(match, 'markdown_inline_link', match[1] or match[2], label_start=label.start())
    for match in definitions:
        occupied.append(match.span())
        label = normalized_label(match[1])
        bindings = definitions_by_label.get(label, ())
        emit(match, 'markdown_definition', match[2] or match[3],
             label_problem='duplicate_label' if len(bindings) > 1 and match in bindings else None)
    for match in matches[MARKDOWN_LABEL_RE]:
        label = normalized_label(match[2] or match[1])
        bindings = definitions_by_label.get(label, ())
        if match.span() in exempt_labels:
            emit(match, 'markdown_label', None, exempt=True)
        elif _escaped(text, match.start()):
            emit(match, 'markdown_label', None, error='escaped_label_syntax')
        elif len(bindings) != 1:
            emit(match, 'markdown_label', None,
                 label_problem='duplicate_label' if bindings else 'unbound_label')
        else:
            emit(match, 'markdown_label', bindings[0][2] or bindings[0][3])
    for match in matches[REFERENCE_RE]:
        if any(start <= match.start() < end for start, end in occupied):
            continue
        raw = match[0].rstrip('.,;:)')
        if not raw.endswith('/'):
            emit(match, 'support_path_mention', raw, is_package=True)
    # An unrecognized opening is independently observable even if a prior error
    # prevents the proposal parser from reaching it.
    if text.count('](') != len(matches[MARKDOWN_LINK_RE]):
        for match in re.finditer(r'\]\(', text):
            if not any(start <= match.start() < end for start, end in occupied):
                emit(match, 'unsupported_markdown_link', None, error='unsupported_link_syntax')
    unattributed = bool(missing - represented_missing or (checker_error and (not causes or causes - represented_causes)))
    return findings, checker_error, unattributed


def diagnose(path: Path):
    try:
        before = _observe(path)
        files = before['files']
        links = {item[0] for item in before['entries'] if item[1] == 'symlink'}
        directories = {item[0] for item in before['entries'] if item[1] == 'directory'}
        occurrences = []
        errors, incomplete, unattributed = {}, {}, []
        for name, data in files.items():
            if not name.lower().endswith('.md'):
                continue
            try:
                text = data.decode('utf-8-sig')
            except UnicodeError:
                errors[name] = 'unsupported_encoding'
                incomplete[name] = 'unsupported_encoding'
                continue
            rows, error, unknown = _classify_document(name, text, files, links, directories)
            occurrences.extend(rows)
            if len(occurrences) > MAX_OCCURRENCES_PER_PACKAGE:
                raise ObservationError('package reference occurrence limit exceeded')
            if error:
                errors[name] = error
            if unknown:
                unattributed.append(name)
        after = _observe(path, expected_root=(before['identity'], before['mount_id']))
        if before['signatures'] != after['signatures'] or before['digest'] != after['digest']:
            raise ObservationError('source changed during diagnostic')
        report = {'status': 'partial' if incomplete else 'observed', 'package': str(path),
                  'physical_identity': {'device': before['identity'][0], 'inode': before['identity'][1],
                                        'mount_id': before['mount_id']},
                  'package_digest': before['digest'],
                  'file_manifest': [{'path': item[0], 'bytes': item[2], 'sha256': item[3]}
                                    for item in before['entries'] if item[1] == 'file'],
                  'occurrences': occurrences, 'checker_document_errors': errors,
                  'checker_unattributed_documents': unattributed, 'incomplete_documents': incomplete,
                  'limitations': ['point-in-time drift checks are not a writer lock or an atomic snapshot',
                                  'recognized syntax is a conservative subset, not full Markdown',
                                  'physical selection does not establish native name uniqueness',
                                  'checker attribution is document-local, not a proposal admission verdict',
                                  'observations do not grant admission or mutation authority']}
        _recheck(path, before)
        return report
    except ObservationError as exc:
        return {'status': 'rejected', 'reason': str(exc), 'occurrences': []}
    except (OSError, UnicodeError):
        return {'status': 'rejected', 'reason': 'package unavailable or changed during safe observation', 'occurrences': []}
