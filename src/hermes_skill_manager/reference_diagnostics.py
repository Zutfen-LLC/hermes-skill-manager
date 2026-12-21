"""Read-only observations of references in one physical skill package.

This is an advisory diagnostic, not an admission or author-intent decision.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import stat
from urllib.parse import unquote_to_bytes, urlsplit

from .inventory_scan import DIR, FILE, open_dir, signature
from .proposal_source import ProposalRejected
from .proposal_transform import (MARKDOWN_DEFINITION_RE, MARKDOWN_LABEL_RE,
                                 MARKDOWN_LINK_RE, REFERENCE_RE, _normalized, _references)

MAX_ENTRIES = 2000
MAX_BYTES = 32 * 1024 * 1024
MAX_FILE = 8 * 1024 * 1024
MAX_DEPTH = 16
MAX_OCCURRENCES_PER_DOCUMENT = 2000
MAX_OCCURRENCES_PER_PACKAGE = 20000


class ObservationError(ValueError):
    pass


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


def _read_regular(directory, name, limit, expected, mount_id):
    if expected.st_size > limit or not stat.S_ISREG(expected.st_mode):
        raise ObservationError('unsupported or oversized file')
    fd = os.open(name, FILE, dir_fd=directory)
    try:
        if _mount_id(fd) != mount_id:
            raise ObservationError('nested mount is unsupported')
        if signature(os.fstat(fd)) != signature(expected):
            raise ObservationError('file changed during observation')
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
        if (len(data) != expected.st_size or signature(os.fstat(fd)) != signature(expected)
                or signature(os.stat(name, dir_fd=directory, follow_symlinks=False)) != signature(expected)):
            raise ObservationError('file changed during observation')
        return len(data), digest.hexdigest(), bytes(data)
    finally:
        os.close(fd)


def _observe(path: Path):
    if not path.is_absolute() or '..' in path.parts:
        raise ObservationError('package path must be absolute without traversal')
    try:
        fd = open_dir(path)
    except OSError as exc:
        raise ObservationError('package directory unavailable or contains a symlink') from exc
    entries = []
    files = {}
    signatures = []
    total = 0

    def walk(directory, relative, depth):
        nonlocal total
        if depth > MAX_DEPTH:
            raise ObservationError('package depth limit exceeded')
        before = signature(os.fstat(directory))
        signatures.append((relative, before))
        with os.scandir(directory) as iterator:
            names = sorted(item.name for item in iterator)
        if relative and 'SKILL.md' in names:
            raise ObservationError('nested package boundary is unsupported')
        if not relative:
            if 'SKILL.md' not in names:
                raise ObservationError('package marker changed during observation')
            names.remove('SKILL.md')
            names.insert(0, 'SKILL.md')
        for name in names:
            rel = f'{relative}/{name}' if relative else name
            if len(entries) >= MAX_ENTRIES:
                raise ObservationError('package entry limit exceeded')
            st = os.stat(name, dir_fd=directory, follow_symlinks=False)
            sig = signature(st)
            if rel == 'SKILL.md' and sig != signature(marker):
                raise ObservationError('package marker changed during observation')
            signatures.append((rel, sig))
            if stat.S_ISDIR(st.st_mode):
                entries.append((rel, 'directory', None))
                child = os.open(name, DIR, dir_fd=directory)
                try:
                    if _mount_id(child) != mount_id:
                        raise ObservationError('nested mount is unsupported')
                    if signature(os.fstat(child)) != sig:
                        raise ObservationError('directory changed during observation')
                    walk(child, rel, depth + 1)
                finally:
                    os.close(child)
            elif stat.S_ISREG(st.st_mode):
                size, digest, data = _read_regular(directory, name, MAX_FILE, st, mount_id)
                total += size
                if total > MAX_BYTES:
                    raise ObservationError('package byte limit exceeded')
                entries.append((rel, 'file', size, digest))
                files[rel] = bytes(data)
            elif stat.S_ISLNK(st.st_mode):
                target = os.readlink(name, dir_fd=directory)
                if signature(os.stat(name, dir_fd=directory, follow_symlinks=False)) != sig:
                    raise ObservationError('link changed during observation')
                entries.append((rel, 'symlink', target))
            else:
                raise ObservationError('package contains unsupported special entry')
        if signature(os.fstat(directory)) != before:
            raise ObservationError('directory changed during observation')

    try:
        identity = signature(os.fstat(fd))
        mount_id = _mount_id(fd)
        if _nested_mounts(path):
            raise ObservationError('nested mount is unsupported')
        # Establish the package marker before reading any unrelated sibling or
        # descendant; a directory without a regular SKILL.md is not a package.
        marker = os.stat('SKILL.md', dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(marker.st_mode):
            raise ObservationError('package has no regular SKILL.md')
        walk(fd, '', 0)
    except (OSError, UnicodeError) as exc:
        raise ObservationError('package cannot be observed safely') from exc
    finally:
        os.close(fd)
    if 'SKILL.md' not in files:
        raise ObservationError('package has no regular SKILL.md')
    encoded = json.dumps(entries, separators=(',', ':'), ensure_ascii=True).encode()
    return {'identity': identity, 'signatures': signatures, 'entries': entries,
            'files': files, 'digest': hashlib.sha256(encoded).hexdigest()}


def _target(url, document, package_relative=False):
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ('http', 'https', 'mailto') or (not parsed.path and parsed.fragment and not parsed.netloc):
            return None, 'external_or_fragment'
        if parsed.scheme or parsed.netloc or not parsed.path:
            return None, 'unsupported_url'
        if re.search(r'%(?![0-9a-fA-F]{2})', parsed.path):
            return None, 'invalid_encoding'
        raw = unquote_to_bytes(parsed.path).decode('utf-8', 'strict')
        if raw.startswith('/') or '\\' in raw or any(ord(ch) < 32 for ch in raw):
            return None, 'unsafe_path'
        if package_relative:
            raw = raw.removeprefix('./')
            if any(p in ('', '.', '..') for p in raw.rstrip('/').split('/')):
                return None, 'unsafe_path'
            resolved = raw.rstrip('/')
        else:
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(document), raw))
            if resolved in ('.', '..') or resolved.startswith('../'):
                return None, 'unsafe_path'
        return resolved, None
    except (ValueError, UnicodeError):
        return None, 'unsupported_url'


def _contexts(text):
    """Locate fenced lines and inline-code spans without claiming intent."""
    fences = set()
    offset = 0
    active = None
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        marker = re.match(r' {0,3}(`{3,}|~{3,})', line)
        if marker:
            token = marker.group(1)
            if active is None:
                active = (token[0], len(token))
            elif token[0] == active[0] and len(token) >= active[1]:
                active = None
            fences.add(number)
        elif active:
            fences.add(number)
        offset += len(line)
    return fences


def _classify_document(document, text, files, links, directories):
    findings = []
    # The proposal parser performs span comparisons; bound its input before
    # calling it, rather than permitting adversarial quadratic work.
    potential = text.count('](')
    if potential > MAX_OCCURRENCES_PER_DOCUMENT:
        raise ObservationError('reference occurrence limit exceeded')
    for expression in (MARKDOWN_DEFINITION_RE, MARKDOWN_LABEL_RE, MARKDOWN_LINK_RE, REFERENCE_RE):
        for _ in expression.finditer(text):
            potential += 1
            if potential > MAX_OCCURRENCES_PER_DOCUMENT:
                raise ObservationError('reference occurrence limit exceeded')
    line_starts = [0] + [m.end() for m in re.finditer(r'\r\n|\r|\n', text)]
    fences = _contexts(text)
    definitions = list(MARKDOWN_DEFINITION_RE.finditer(text))
    counts = {}
    definitions_by_label = {}
    for match in definitions:
        key = _normalized(match[1])
        counts[key] = counts.get(key, 0) + 1
        definitions_by_label[key] = match[2] or match[3]
    try:
        checker_targets = _references(text, document)
        checker_error = None
    except ProposalRejected as exc:
        checker_targets = set()
        checker_error = exc.reason
    occupied = []

    def emit(match, syntax, target, error=None, is_package=False, label_problem=None):
        start, end = match.span()
        line = bisect.bisect_right(line_starts, start)
        last = bisect.bisect_right(line_starts, max(start, end - 1))
        line_start = line_starts[line - 1]
        in_inline = text[line_start:start].count('`') % 2 == 1
        context = 'fenced_code' if line in fences else ('inline_code' if in_inline else 'prose')
        prefix = text[line_start:start].replace('`', '')
        example_cue = bool(re.search(r'\b(?:example|e\.g\.|for instance|such as)\b', prefix, re.I))
        directive_cue = bool(re.search(r'\b(?:read|load|view|open|see|consult|follow)\s+$', prefix, re.I))
        normalized, target_error = _target(target, document, is_package) if target else (None, error)
        reason = label_problem or target_error or error
        if label_problem and context in ('inline_code', 'fenced_code'):
            classification = 'apparent_literal_example'
            reason = label_problem + '_in_code_context'
        elif label_problem:
            classification = 'ambiguous_unbound_label'
        elif reason == 'external_or_fragment':
            classification = 'external_or_fragment'
        elif reason == 'unsafe_path':
            classification = 'unsafe_path'
        elif reason:
            classification = 'unsupported_syntax'
        elif normalized is not None and any(normalized == link or normalized.startswith(link + '/') for link in links):
            classification, reason = 'unsafe_path', 'target_is_or_crosses_symlink'
        elif normalized in directories:
            classification, reason = 'unsupported_syntax', 'target_is_a_directory'
        elif context == 'fenced_code' or (context == 'inline_code' and (example_cue or not directive_cue)):
            classification, reason = 'apparent_literal_example', 'code_context_does_not_establish_intent'
        elif normalized in files:
            classification, reason = 'resolved_dependency', 'observed_target_exists_not_proof_of_intent'
        else:
            classification, reason = 'confirmed_missing_target', 'target_absent_from_observed_package'
        if checker_error:
            rejected = True if label_problem and checker_error == 'unresolved_reference' else None
        elif normalized is not None:
            rejected = normalized in checker_targets and normalized not in files
        else:
            rejected = False if reason == 'external_or_fragment' else None
        findings.append({'source_document': document, 'lines': [line, last], 'syntax': syntax,
                         'context': context, 'normalized_target': normalized,
                         'classification': classification, 'reason': reason,
                         'checker_would_reject': rejected,
                         'uncertainty': 'syntax and file existence do not prove author intent'})

    for match in MARKDOWN_LINK_RE.finditer(text):
        occupied.append(match.span())
        emit(match, 'markdown_inline_link', match[1] or match[2])
    for match in definitions:
        occupied.append(match.span())
        label = _normalized(match[1])
        emit(match, 'markdown_definition', match[2] or match[3],
             label_problem='duplicate_label' if counts[label] > 1 else None)
    for match in MARKDOWN_LABEL_RE.finditer(text):
        label = _normalized(match[2] or match[1])
        count = counts.get(label, 0)
        if count != 1:
            emit(match, 'markdown_label', None,
                 label_problem='duplicate_label' if count else 'unbound_label')
        else:
            emit(match, 'markdown_label', definitions_by_label[label])
    for match in REFERENCE_RE.finditer(text):
        if any(start <= match.start() < end for start, end in occupied):
            continue
        raw = match[0].rstrip('.,;:)')
        if not raw.endswith('/'):
            emit(match, 'support_path_mention', raw, is_package=True)
    # An unrecognized opening is independently observable even if a prior error
    # prevents the proposal parser from reaching it.
    if text.count('](') != len(list(MARKDOWN_LINK_RE.finditer(text))):
        for match in re.finditer(r'\]\(', text):
            if not any(start <= match.start() < end for start, end in occupied):
                emit(match, 'unsupported_markdown_link', None, error='unsupported_link_syntax')
    return findings, checker_error


def diagnose(path: Path):
    try:
        before = _observe(path)
        files = before['files']
        links = {item[0] for item in before['entries'] if item[1] == 'symlink'}
        directories = {item[0] for item in before['entries'] if item[1] == 'directory'}
        occurrences = []
        errors = {}
        for name, data in files.items():
            if not name.lower().endswith('.md'):
                continue
            try:
                text = data.decode('utf-8-sig')
            except UnicodeError:
                errors[name] = 'unsupported_encoding'
                continue
            rows, error = _classify_document(name, text, files, links, directories)
            occurrences.extend(rows)
            if len(occurrences) > MAX_OCCURRENCES_PER_PACKAGE:
                raise ObservationError('package reference occurrence limit exceeded')
            if error:
                errors[name] = error
        after = _observe(path)
        if (before['identity'] != after['identity'] or before['signatures'] != after['signatures']
                or before['digest'] != after['digest']):
            raise ObservationError('source changed during diagnostic')
        return {'status': 'observed', 'package': str(path),
                'physical_identity': {'device': before['identity'][0], 'inode': before['identity'][1]},
                'package_digest': before['digest'],
                'file_manifest': [{'path': item[0], 'bytes': item[2], 'sha256': item[3]}
                                  for item in before['entries'] if item[1] == 'file'],
                'occurrences': occurrences,
                'checker_document_errors': errors,
                'limitations': ['point-in-time drift checks are not a writer lock',
                                'recognized syntax is a conservative subset, not full Markdown',
                                'physical selection does not establish native name uniqueness',
                                'observations do not grant admission or mutation authority']}
    except ObservationError as exc:
        return {'status': 'rejected', 'reason': str(exc), 'occurrences': []}
