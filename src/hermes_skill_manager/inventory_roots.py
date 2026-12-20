"""Conservative subset of pinned Hermes configured-root syntax (not a YAML loader)."""
from pathlib import Path
import os
import re

from .hermes import _UnknownYaml, _parse_inline_list, _strip_yaml_comment
from .inventory_scan import open_dir, read_file, signature

LITERAL = re.compile(r"[A-Za-z0-9_./ -]+\Z")


def _parse_config(text):
    # Do not interpret YAML aliases, merges, interpolation or path escapes.
    sections = [i for i, line in enumerate(text.splitlines()) if re.match(r'^skills\s*:', line)]
    if not sections:
        if re.search(r'''(?:\b(?:external_dirs|create_dir)|["']skills)["']?\s*:''', text):
            raise ValueError
        return []
    lines = text.splitlines()
    if len(sections) != 1:
        raise ValueError
    section = _strip_yaml_comment(lines[sections[0]]).strip()
    if section in ('skills: {}', 'skills: null'):
        return []
    if section != 'skills:':
        raise ValueError
    result = []
    seen = set()
    block = None
    indent = None
    block_count = 0
    for raw in lines[sections[0] + 1:]:
        line = _strip_yaml_comment(raw)
        if not line.strip():
            continue
        if not line.startswith(' '):
            if line.startswith(('\t', '---', '...')):
                raise ValueError
            break
        depth = len(line) - len(line.lstrip(' '))
        line = line.strip()
        if indent is None:
            indent = depth
        if block and depth >= indent and line.startswith('- '):
            result.append((line[2:].strip(), 'external'))
            block_count += 1
            continue
        if block and not block_count:
            raise ValueError
        block = None
        if depth > indent:
            continue
        match = re.fullmatch(r'([a-zA-Z_][a-zA-Z_0-9]*):\s*(.*)', line)
        if not match:
            raise ValueError
        field, value = match.groups()
        if field in seen:
            raise ValueError
        seen.add(field)
        if field == 'external_dirs':
            if not value:
                block, block_count = field, 0
            elif value.startswith('['):
                # Restrict quoting/escapes before processing the list.
                if not re.fullmatch(r"[\[\]A-Za-z0-9_./ ,'\"-]+", value):
                    raise ValueError
                result.extend((item, 'external') for item in sorted(_parse_inline_list(value)))
            else:
                result.append((value, 'external'))
        elif field == 'create_dir' and value not in ('', 'null', "''", '""'):
            result.append((value, 'create-dir'))
    if block and not block_count:
        raise ValueError
    return result


def configured_stores(root, profile_fd=None):
    try:
        fd = open_dir(root) if profile_fd is None else os.dup(profile_fd)
        try:
            try:
                initial = os.stat('config.yaml', dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return [], []
            data = read_file(fd, 'config.yaml', 2**20, signature(initial), capture=True)[2]
        finally:
            os.close(fd)
        entries = _parse_config(data.decode('utf-8'))
        if len(entries) > 8:
            raise ValueError
    except (ValueError, OSError, _UnknownYaml):
        return [], [{'path': 'config.yaml', 'reason': 'configured_roots_not_established'}]

    local = root / 'skills'
    result = {}
    errors = []
    for value, source in sorted(entries, key=lambda item: (item[1] != 'create-dir', item[0])):
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        path = root / value
        if path == local:
            continue
        if (not LITERAL.fullmatch(value) or '..' in path.parts or len(path.parts) < 3 or
                root.is_relative_to(path) or path.is_relative_to(root) or
                (root.parent.name == 'profiles' and path.is_relative_to(root.parent.parent)) or
                any(path != p and (p.is_relative_to(path) or path.is_relative_to(p)) for p in result)):
            errors.append({'path': 'config.yaml', 'reason': 'unsafe_or_unsupported_configured_root'})
            continue
        result.setdefault(path, source)
    return list(result.items()), errors
