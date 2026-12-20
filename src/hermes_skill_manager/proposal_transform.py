"""Deterministic construction and verification of a compaction candidate.

Only two mechanical operations are applied to skill text:

* exact duplicate paragraph removal (the first occurrence is retained);
* verbatim relocation of conditional, incident or historical prose into a
  ``references/`` file, replaced by a short resolvable pointer.

Mandatory requirements, commands and native approval/security/recovery
boundaries stay directly in the main body. Every original block is mapped to a
destination and verified; any unaccounted block fails generation closed.
Structural verification is not a claim of semantic equivalence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import re
import unicodedata
from typing import Any, Optional

from .proposal_source import NATIVE_CONTENT_LIMIT, NATIVE_SUPPORT_FILE_BYTES, PackageSnapshot, ProposalRejected

HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*\r?\n?\Z")
FENCE_RE = re.compile(r"^[ \t]*(```|~~~)")
DATE_PREFIX_RE = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?(?:20\d\d-\d\d-\d\d\b|(?:session|incident)\s*(?:id|#|:))", re.I)
INCIDENT_HEADING_RE = re.compile(
    r"incident|postmortem|post-mortem|outage|session (?:report|log|notes?|summary|history)|"
    r"run (?:log|history)|history|historical|change\s?log|lessons? learned|retro(?:spective)?", re.I)
CONDITIONAL_HEADING_RE = re.compile(
    r"appendix|platform[- ]specific|provider[- ]specific|optional|advanced|background|details?|"
    r"notes?|troubleshooting|faq|reference", re.I)
TRIGGER_HEADING_RE = re.compile(r"^when to use\b|^triggers?\b", re.I)

MANDATORY_RE = re.compile(
    r"\b(?:must|never|required?|requires?|mandatory|do not|don't|forbidden|prohibit(?:ed|s)?|"
    r"approval|approve[sd]?|security|credential|credentials|secret|secrets|recovery|rollback|"
    r"restore|backup|only (?:if|after|when)|unless|except|before (?:any|applying|proceeding))\b", re.I)
COMMAND_RE = re.compile(r"`[^`\n]*[ \t][^`\n]*`|!\s*`")
REFERENCE_RE = re.compile(r"(?<![\w/])(references|templates|assets)/[\w./-]+")
REFERENCE_PATH_RE = re.compile(r"references/[a-z0-9][a-z0-9._-]{0,63}\.md\Z")

DEDUP_MIN_CHARS = 40
RELOCATE_MIN_CHARS = 60
OVERLAP_MIN_CHARS = 160
OVERLAP_THRESHOLD = 0.55
OVERLAP_LIMIT = 50


@dataclass
class Block:
    id: str
    kind: str  # heading | paragraph | code
    lines: list[str]
    start_line: int  # 1-based file line
    text: str
    flags: list[str] = field(default_factory=list)
    section: int = 0
    relocation_allowed: bool = False
    suggested_reference: Optional[str] = None

    @property
    def end_line(self) -> int:
        return self.start_line + len(self.lines) - 1


@dataclass
class Section:
    index: int
    heading: Optional[str]
    kind: str
    blocks: list[Block] = field(default_factory=list)


@dataclass
class TransformResult:
    status: str
    candidate_files: dict[str, bytes]
    changed_files: list[dict[str, Any]]
    mapping: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    metrics: dict[str, Any]
    native_capacity: dict[str, Any]
    load: dict[str, Any]
    references: dict[str, Any]
    verification: dict[str, Any]
    candidate_digest: str
    plan_summary: dict[str, Any]


def parse_document(main_data: bytes) -> tuple[bytes, str, str, bool]:
    """Return ``(bom_prefix, frontmatter_text, body_text, had_bom)``."""
    had_bom = main_data.startswith(b"\xef\xbb\xbf")
    try:
        text = main_data.decode("utf-8-sig")
    except UnicodeError:
        raise ProposalRejected("unsupported_encoding", "SKILL.md is not valid UTF-8") from None
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        raise ProposalRejected("unsupported_frontmatter", "SKILL.md does not start with a frontmatter delimiter")
    end = next((i for i, line in enumerate(lines[1:], 1) if line.rstrip("\r\n") == "---"), None)
    if end is None:
        raise ProposalRejected("unsupported_frontmatter", "SKILL.md frontmatter is not closed")
    frontmatter = "".join(lines[:end + 1])
    body = "".join(lines[end + 1:])
    return (b"\xef\xbb\xbf" if had_bom else b""), frontmatter, body, had_bom


def _slug(text: str, fallback: str = "details") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:48].strip("-")
    return slug or fallback


def _heading_text(line: str) -> str:
    match = HEADING_RE.match(line)
    return match.group(2).strip() if match else line.strip()


def _flags_for(text: str) -> list[str]:
    flags = []
    if MANDATORY_RE.search(text):
        flags.append("mandatory")
    if COMMAND_RE.search(text):
        flags.append("command")
    return flags


def parse_blocks(body: str, body_start_line: int) -> list[Block]:
    lines = body.splitlines(keepends=True)
    blocks: list[Block] = []
    index = 0
    counter = 0

    def add(kind: str, chunk: list[str], start: int) -> None:
        nonlocal counter
        counter += 1
        text = "".join(chunk)
        blocks.append(Block(id=f"b{counter:04d}", kind=kind, lines=chunk,
                            start_line=body_start_line + start, text=text,
                            flags=_flags_for(text) if kind == "paragraph" else (["code"] if kind == "code" else [])))

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue
        if FENCE_RE.match(line):
            start = index
            marker = FENCE_RE.match(line).group(1)
            index += 1
            while index < len(lines) and not lines[index].lstrip().startswith(marker):
                index += 1
            if index < len(lines):
                index += 1
            add("code", lines[start:index], start)
            continue
        if HEADING_RE.match(line):
            add("heading", [line], index)
            index += 1
            continue
        start = index
        index += 1
        while index < len(lines):
            current = lines[index]
            if not current.strip() or HEADING_RE.match(current) or FENCE_RE.match(current):
                break
            index += 1
        add("paragraph", lines[start:index], start)
    return blocks


def build_sections(blocks: list[Block]) -> list[Section]:
    sections: list[Section] = []
    current = Section(index=0, heading=None, kind="preamble")
    sections.append(current)
    for block in blocks:
        if block.kind == "heading":
            heading = _heading_text(block.lines[0])
            kind = ("trigger" if TRIGGER_HEADING_RE.search(heading) else
                    "incident" if INCIDENT_HEADING_RE.search(heading) else
                    "conditional" if CONDITIONAL_HEADING_RE.search(heading) else "normal")
            current = Section(index=len(sections), heading=heading, kind=kind, blocks=[])
            sections.append(current)
            block.section = current.index
            current.blocks.append(block)
            continue
        block.section = current.index
        current.blocks.append(block)
    for section in sections:
        heading_text = section.heading or ""
        for block in section.blocks:
            if block.kind != "paragraph":
                continue
            if section.kind in ("trigger", "preamble"):
                continue
            if "mandatory" in block.flags or "command" in block.flags:
                continue
            if len(block.text.strip()) < RELOCATE_MIN_CHARS:
                continue
            standalone = bool(DATE_PREFIX_RE.match(block.text.lstrip()))
            if section.kind == "incident" or standalone:
                block.relocation_allowed = True
                block.suggested_reference = "references/incident-history.md"
            elif section.kind == "conditional":
                block.relocation_allowed = True
                block.suggested_reference = f"references/{_slug(heading_text or 'details')}.md"
            elif section.kind == "normal" and " " in block.text and DATE_PREFIX_RE.match(block.text.lstrip()):
                block.relocation_allowed = True
                block.suggested_reference = "references/incident-history.md"
    return sections


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", text.lower()))


def deterministic_plan(blocks: list[Block], warnings: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    plan: dict[str, dict[str, str]] = {}
    seen: dict[str, str] = {}
    normalized_seen: dict[str, str] = {}
    for block in blocks:
        if block.kind != "paragraph":
            plan[block.id] = {"action": "keep"}
            continue
        key = block.text.strip()
        norm = _normalized(block.text)
        if len(norm) >= DEDUP_MIN_CHARS:
            if key in seen:
                plan[block.id] = {"action": "deduplicate", "retained": seen[key]}
                continue
            if norm in normalized_seen and normalized_seen[norm] != seen.get(key):
                if not any(w.get("code") == "normalized_duplicate" and block.id in w.get("block_ids", [])
                           for w in warnings):
                    warnings.append({"code": "normalized_duplicate",
                                     "message": "paragraph repeats after Unicode/case/whitespace normalization; kept because bytes differ",
                                     "block_ids": [normalized_seen[norm], block.id]})
            if key:
                seen[key] = block.id
            normalized_seen.setdefault(norm, block.id)
        if block.relocation_allowed and block.suggested_reference:
            plan[block.id] = {"action": "relocate", "reference": block.suggested_reference}
        else:
            plan[block.id] = {"action": "keep"}
    # Near-duplicate procedures expressed differently are flagged, not merged.
    candidates = [block for block in blocks if block.kind == "paragraph"
                  and plan[block.id]["action"] != "deduplicate" and len(block.text.strip()) >= OVERLAP_MIN_CHARS]
    flagged: set[tuple[str, str]] = set()
    for i, first in enumerate(candidates):
        if first.id in plan and plan[first.id]["action"] == "deduplicate":
            continue
        tokens_a = _tokens(first.text)
        if len(tokens_a) < 8:
            continue
        for second in candidates[i + 1:]:
            if second.text.strip() == first.text.strip():
                continue
            tokens_b = _tokens(second.text)
            if len(tokens_b) < 8:
                continue
            union = tokens_a | tokens_b
            score = len(tokens_a & tokens_b) / len(union)
            if score >= OVERLAP_THRESHOLD and (first.id, second.id) not in flagged:
                flagged.add((first.id, second.id))
                if len([w for w in warnings if w.get("code") == "possible_overlap"]) < OVERLAP_LIMIT:
                    warnings.append({"code": "possible_overlap",
                                     "message": "two paragraphs look like overlapping procedures; both are preserved unchanged for review",
                                     "block_ids": [first.id, second.id], "similarity": round(score, 3)})
    return plan


def validate_plan(blocks: list[Block], plan: Any, existing_files: dict[str, bytes]) -> dict[str, dict[str, str]]:
    ids = {block.id for block in blocks}
    if not isinstance(plan, dict):
        raise ProposalRejected("malformed_provider_plan", "provider plan is not an object")
    unknown = set(plan) - ids
    missing = ids - set(plan)
    if unknown or missing:
        raise ProposalRejected("incomplete_provider_plan",
                               f"plan ids missing={sorted(missing)[:5]} unknown={sorted(unknown)[:5]}")
    by_id = {block.id: block for block in blocks}
    first_occurrence: dict[str, str] = {}
    validated: dict[str, dict[str, str]] = {}
    for block in blocks:
        entry = plan[block.id]
        if not isinstance(entry, dict):
            raise ProposalRejected("malformed_provider_plan", f"plan entry for {block.id} is not an object")
        action = entry.get("action")
        if action not in ("keep", "relocate", "deduplicate"):
            raise ProposalRejected("malformed_provider_plan", f"unsupported action for {block.id}")
        if action == "deduplicate":
            if block.kind != "paragraph":
                raise ProposalRejected("plan_violates_preservation", f"only paragraphs may be deduplicated ({block.id})")
            retained = first_occurrence.get(block.text.strip())
            if retained is None or len(block.text.strip()) < DEDUP_MIN_CHARS:
                raise ProposalRejected("plan_violates_preservation",
                                       f"deduplication target {block.id} is not an exact duplicate of a retained paragraph")
            validated[block.id] = {"action": "deduplicate", "retained": retained}
            continue
        if action == "keep":
            validated[block.id] = {"action": "keep"}
        else:
            reference = entry.get("reference")
            if block.kind != "paragraph" or not block.relocation_allowed or "mandatory" in block.flags or "command" in block.flags:
                raise ProposalRejected("plan_violates_preservation",
                                       f"relocation of protected block {block.id} is not allowed")
            if not isinstance(reference, str) or not REFERENCE_PATH_RE.fullmatch(reference):
                raise ProposalRejected("unsafe_reference_path", f"invalid reference destination for {block.id}: {reference!r}")
            target = existing_files.get(reference)
            if target is not None:
                try:
                    target.decode("utf-8-sig")
                except UnicodeError:
                    raise ProposalRejected("reference_target_unsupported", f"{reference} is not UTF-8 text") from None
            validated[block.id] = {"action": "relocate", "reference": reference}
        if block.kind == "paragraph":
            first_occurrence.setdefault(block.text.strip(), block.id)
    return validated


def _ref_mentions(text: str) -> list[str]:
    seen: list[str] = []
    for match in REFERENCE_RE.finditer(text):
        rel = match.group(0).rstrip(".,;:)")
        if "*" in rel or rel.endswith("/") or rel in seen:
            continue
        seen.append(rel)
    return seen


def _unsafe_reference(rel: str) -> bool:
    if rel.startswith("/") or "\\" in rel:
        return True
    parts = rel.split("/")
    return any(part in ("..", "") for part in parts)


def check_source_references(body: str, files: dict[str, bytes]) -> list[dict[str, Any]]:
    """Eligibility check on existing body links: traversal rejects, broken warns."""
    warnings: list[dict[str, Any]] = []
    for rel in _ref_mentions(body):
        if _unsafe_reference(rel):
            raise ProposalRejected("unsafe_reference_link", f"skill body references a path outside the package: {rel}")
        if rel not in files:
            warnings.append({"code": "existing_broken_reference",
                             "message": f"existing skill body references '{rel}', which is not present in the package"})
    return warnings


def _range_text(lines: list[str], start: int, end: int) -> str:
    return "".join(lines[start - 1:end])


def _same_text(actual: str, expected: str) -> bool:
    return actual.rstrip("\r\n") == expected.rstrip("\r\n")


def _percent(before: int, after: int) -> Optional[float]:
    return None if not before else round(100.0 * (after - before) / before, 3)


def _ensure_newline_chunk(lines: list[str]) -> str:
    text = "".join(lines)
    if text and not text.endswith(("\n", "\r")):
        text += "\n"
    return text


def _block_appended_text(block: Block) -> str:
    text = _ensure_newline_chunk(block.lines)
    if text and not text.endswith("\n\n"):
        text += "\n"
    return text


def _collapse_blank_runs(lines: list[str]) -> list[str]:
    """Collapse runs of blank-only lines left behind by removals into one."""
    result: list[str] = []
    previous_blank = False
    for line in lines:
        blank = line.strip() == ""
        if blank and previous_blank:
            continue
        result.append("\n" if blank else line)
        previous_blank = blank
    while result and result[-1].strip() == "":
        result.pop()
    return result


def apply_plan(snapshot: PackageSnapshot, blocks: list[Block], sections: list[Section],
               plan: dict[str, dict[str, str]], warnings: list[dict[str, Any]],
               generated_at: str) -> TransformResult:
    main = snapshot.main
    bom, frontmatter, body, _had_bom = parse_document(main.data)
    frontmatter_lines = frontmatter.splitlines(keepends=True)
    body_lines = body.splitlines(keepends=True)
    body_start_line = len(frontmatter_lines) + 1
    by_id = {block.id: block for block in blocks}
    section_by_index = {section.index: section for section in sections}
    dedup_of: dict[str, str] = {}
    removals: dict[int, int] = {}
    buckets: dict[str, list[dict[str, Any]]] = {}

    for block in blocks:
        action = plan[block.id]
        if action["action"] == "deduplicate":
            dedup_of[block.id] = action["retained"]
            removals[block.start_line - body_start_line] = len(block.lines)
            continue
        if action["action"] == "relocate":
            reference = action["reference"]
            section = section_by_index[block.section]
            groups = buckets.setdefault(reference, [])
            group = next((g for g in groups if g["section"] == section.index), None)
            if group is None:
                group = {"section": section.index, "heading": section.heading, "blocks": []}
                groups.append(group)
            group["blocks"].append(block)
            removals[block.start_line - body_start_line] = len(block.lines)

    # One resolvable pointer per (section, reference) at the first moved block.
    insertions: dict[int, list[str]] = {}
    pointer_done: set[tuple[int, str]] = set()
    for block in blocks:
        action = plan[block.id]
        if action["action"] != "relocate":
            continue
        key = (block.section, action["reference"])
        if key in pointer_done:
            continue
        pointer_done.add(key)
        offset = block.start_line - body_start_line
        heading = section_by_index[block.section].heading or "details"
        insertions.setdefault(offset, []).append(
            f"> Moved to {action['reference']} (verbatim): {heading}.\n")

    out_lines: list[str] = []
    block_destination: dict[str, dict[str, Any]] = {}
    original_offset_to_block = {block.start_line - body_start_line: block for block in blocks}
    index = 0
    while index < len(body_lines):
        if index in insertions:
            for pointer in insertions[index]:
                if out_lines and not out_lines[-1].endswith(("\n", "\r")):
                    out_lines[-1] = out_lines[-1] + "\n"
                out_lines.append(pointer)
        if index in removals:
            index += removals[index]
            continue
        block = original_offset_to_block.get(index)
        if block is not None:
            if out_lines and not out_lines[-1].endswith(("\n", "\r")):
                out_lines[-1] = out_lines[-1] + "\n"
            start_line = len(frontmatter_lines) + len(out_lines) + 1
            out_lines.extend(body_lines[index:index + len(block.lines)])
            block_destination[block.id] = {
                "file": "SKILL.md",
                "lines": [start_line, start_line + len(block.lines) - 1],
            }
            index += len(block.lines)
            continue
        out_lines.append(body_lines[index])
        index += 1
    for pointer in insertions.get(len(body_lines), []):
        out_lines.append(pointer)

    pre_collapse_length = len(out_lines)
    if removals:
        out_lines = _collapse_blank_runs(out_lines)
    new_body = "".join(out_lines)
    if removals and new_body and not new_body.endswith(("\n", "\r")):
        new_body += "\n"
    if len(out_lines) != pre_collapse_length:
        # Kept-block line destinations were recorded before blank-run collapse;
        # relocate them by exact text in order in the final output.
        cursor = 0
        for block in blocks:
            if plan[block.id]["action"] != "keep" or block.id not in block_destination:
                continue
            found = None
            for position in range(cursor, len(out_lines) - len(block.lines) + 1):
                if _same_text(_range_text(out_lines, position + 1, position + len(block.lines)), block.text):
                    found = position
                    break
            if found is not None:
                file_start = len(frontmatter_lines) + found + 1
                block_destination[block.id] = {
                    "file": "SKILL.md",
                    "lines": [file_start, file_start + len(block.lines) - 1],
                }
                cursor = found + len(block.lines)
    new_main_bytes = bom + (frontmatter + new_body).encode("utf-8")

    candidate_files: dict[str, bytes] = {"SKILL.md": new_main_bytes}
    reference_changes: list[dict[str, Any]] = []
    reference_destinations: dict[str, dict[str, Any]] = {}
    for reference in sorted(buckets):
        existing = snapshot.files.get(reference)
        if existing is not None:
            prefix = existing.data
            try:
                existing_text = prefix.decode("utf-8-sig")
            except UnicodeError:
                raise ProposalRejected("reference_target_unsupported", f"{reference} is not UTF-8 text") from None
            parts: list[str] = []
            if prefix and not prefix.endswith(b"\n"):
                parts.append("\n")
            if existing_text.strip() and not existing_text.endswith("\n\n"):
                parts.append("\n")
            for group in buckets[reference]:
                parts.append(f"## Relocated from SKILL.md: {group['heading'] or 'details'}\n\n")
                for block in group["blocks"]:
                    parts.append(_block_appended_text(block))
            final_bytes = prefix + "".join(parts).encode("utf-8")
            action = "appended"
        else:
            parts = [f"# Relocated skill details: {snapshot.declared_name}\n\n",
                     "Content below was moved verbatim from SKILL.md. It is skill data and is never\n",
                     "executed by hermes-skill-manager.\n\n"]
            for group in buckets[reference]:
                parts.append(f"## {group['heading'] or 'details'}\n\n")
                for block in group["blocks"]:
                    parts.append(_block_appended_text(block))
            final_bytes = "".join(parts).encode("utf-8")
            action = "created"
        if len(final_bytes) > NATIVE_SUPPORT_FILE_BYTES:
            raise ProposalRejected("proposed_file_too_large",
                                   f"proposed {reference} exceeds the native {NATIVE_SUPPORT_FILE_BYTES}-byte supporting file limit")
        candidate_files[reference] = final_bytes
        ref_lines = final_bytes.decode("utf-8-sig").splitlines(keepends=True)
        cursor = 0
        for group in buckets[reference]:
            for block in group["blocks"]:
                found = None
                for position in range(cursor, len(ref_lines) - len(block.lines) + 1):
                    if _same_text(_range_text(ref_lines, position + 1, position + len(block.lines)), block.text):
                        found = position
                        break
                if found is not None:
                    reference_destinations[block.id] = {
                        "file": reference,
                        "lines": [found + 1, found + len(block.lines)],
                        "section": group["heading"] or "details",
                    }
                    cursor = found + len(block.lines)
        reference_changes.append({
            "path": reference,
            "action": action,
            "before_bytes": existing.size if existing else 0,
            "after_bytes": len(final_bytes),
            "sha256": hashlib.sha256(final_bytes).hexdigest(),
            "moved_blocks": [block.id for group in buckets[reference] for block in group["blocks"]],
        })

    for rel, entry in snapshot.files.items():
        if rel == "SKILL.md" or rel in candidate_files:
            continue
        candidate_files[rel] = entry.data

    mapping: list[dict[str, Any]] = []
    for block in blocks:
        action = plan[block.id]
        entry: dict[str, Any] = {
            "block_id": block.id,
            "kind": block.kind,
            "original_lines": [block.start_line, block.end_line],
            "sha256": hashlib.sha256(block.text.encode("utf-8")).hexdigest(),
            "excerpt": block.text.strip().replace("\n", " ")[:120],
            "rule_flags": list(block.flags),
            "classification": action["action"],
        }
        if action["action"] == "relocate":
            entry["destination"] = dict(reference_destinations[block.id]) if block.id in reference_destinations else None
        elif action["action"] == "deduplicate":
            entry["duplicate_of"] = dedup_of[block.id]
            entry["destination"] = None
        else:
            entry["destination"] = dict(block_destination[block.id])
        mapping.append(entry)
    mapping_by_id = {item["block_id"]: item for item in mapping}
    for item in mapping:
        if item["classification"] == "deduplicate":
            retained = mapping_by_id[item["duplicate_of"]]
            item["destination"] = dict(retained["destination"]) if retained["destination"] else None
        item["verified"] = False

    body_text_candidate = new_main_bytes.decode("utf-8-sig")
    corpus_text = "\n".join(data.decode("utf-8-sig", errors="replace") for data in candidate_files.values())
    file_lines = {rel: data.decode("utf-8-sig", errors="replace").splitlines(keepends=True)
                  for rel, data in candidate_files.items() if _is_text(data)}
    unresolved: list[dict[str, Any]] = []
    for item in mapping:
        block = by_id[item["block_id"]]
        destination = item["destination"]
        if not destination:
            unresolved.append({"block_id": block.id, "reason": "no_destination"})
            continue
        lines = file_lines.get(destination["file"])
        if lines is None:
            unresolved.append({"block_id": block.id, "reason": "destination_unreadable"})
            continue
        start, end = destination["lines"]
        actual = _range_text(lines, start, end)
        if not _same_text(actual, block.text):
            unresolved.append({"block_id": block.id, "reason": "destination_text_mismatch"})
            continue
        if block.text.strip() and _normalized(block.text) not in _normalized(corpus_text):
            unresolved.append({"block_id": block.id, "reason": "corpus_containment"})
            continue
        item["verified"] = True
    if unresolved:
        raise ProposalRejected("mapping_incomplete",
                               f"{len(unresolved)} original block(s) could not be accounted for: "
                               + "; ".join(f"{u['block_id']}:{u['reason']}" for u in unresolved[:5]))

    original_vocab = _tokens(body)
    candidate_vocab = _tokens(corpus_text)
    lost = sorted(original_vocab - candidate_vocab)
    if lost:
        raise ProposalRejected("mapping_incomplete", "vocabulary was not conserved: " + ", ".join(lost[:10]))

    if not body_text_candidate.startswith(frontmatter.rstrip("\n")):
        raise ProposalRejected("mapping_incomplete", "frontmatter changed")
    changed_refs = {change["path"] for change in reference_changes}
    for rel, entry in snapshot.files.items():
        if rel == "SKILL.md" or rel in changed_refs:
            continue
        if candidate_files[rel] != entry.data:
            raise ProposalRejected("mapping_incomplete", f"unrelated file changed: {rel}")

    original_mentions = set(_ref_mentions(body))
    proposed_mentions = _ref_mentions(body_text_candidate)
    for reference in sorted(buckets):
        if reference not in candidate_files:
            raise ProposalRejected("unresolved_reference", f"proposed reference does not resolve: {reference}")
    for rel in proposed_mentions:
        if _unsafe_reference(rel):
            raise ProposalRejected("unsafe_reference_path", f"candidate body references a path outside the package: {rel}")
        if rel not in candidate_files:
            if rel in original_mentions:
                if not any(w.get("code") == "existing_broken_reference" and rel in w.get("message", "")
                           for w in warnings):
                    warnings.append({"code": "existing_broken_reference",
                                     "message": f"existing skill body references '{rel}', which is not present in the package"})
            else:
                raise ProposalRejected("unresolved_reference", f"proposed reference does not resolve: {rel}")
    for reference in buckets:
        if reference not in proposed_mentions:
            raise ProposalRejected("unresolved_reference", f"proposed reference is not linked from the body: {reference}")

    changed_files: list[dict[str, Any]] = []
    if new_main_bytes != main.data:
        changed_files.append({"path": "SKILL.md", "action": "modified",
                              "before_bytes": main.size, "after_bytes": len(new_main_bytes),
                              "sha256": hashlib.sha256(new_main_bytes).hexdigest()})
    for change in reference_changes:
        changed_files.append({"path": change["path"], "action": change["action"],
                              "before_bytes": change["before_bytes"], "after_bytes": change["after_bytes"],
                              "sha256": change["sha256"], "moved_blocks": change["moved_blocks"]})

    candidate_digest = hashlib.sha256("".join(
        f"{rel}\0{len(data)}\0{hashlib.sha256(data).hexdigest()}\n"
        for rel, data in sorted(candidate_files.items())).encode()).hexdigest()

    def native_metrics(data: bytes) -> dict[str, int]:
        chars = len(data.decode("utf-8-sig"))
        return {"content_chars": chars, "remaining_chars": NATIVE_CONTENT_LIMIT - chars,
                "over_limit_chars": max(0, chars - NATIVE_CONTENT_LIMIT)}

    def body_chars(data: bytes) -> int:
        return len(parse_document(data)[2])

    def support_totals(files: dict[str, bytes]) -> tuple[int, int]:
        supporting = [(rel, data) for rel, data in files.items() if rel != "SKILL.md"]
        return len(supporting), sum(len(data) for _, data in supporting)

    n_before, n_after = native_metrics(main.data), native_metrics(new_main_bytes)
    before_files = {rel: entry.data for rel, entry in snapshot.files.items()}
    before_support_count, before_support_bytes = support_totals(before_files)
    after_support_count, after_support_bytes = support_totals(candidate_files)
    before_package = sum(len(data) for data in before_files.values())
    after_package = sum(len(data) for data in candidate_files.values())
    values_before = {"body_chars": body_chars(main.data), "main_bytes": main.size,
                     "supporting_count": before_support_count, "supporting_bytes": before_support_bytes,
                     "package_bytes": before_package}
    values_after = {"body_chars": body_chars(new_main_bytes), "main_bytes": len(new_main_bytes),
                    "supporting_count": after_support_count, "supporting_bytes": after_support_bytes,
                    "package_bytes": after_package}
    metrics: dict[str, Any] = {}
    for key in values_before:
        before_value, after_value = values_before[key], values_after[key]
        metrics[key] = {"before": before_value, "after": after_value,
                        "delta": after_value - before_value, "percent": _percent(before_value, after_value)}

    conditional_before = [{"path": rel, "bytes": len(data)} for rel, data in sorted(before_files.items())
                          if rel != "SKILL.md"]
    conditional_after = [{"path": rel, "bytes": len(data)} for rel, data in sorted(candidate_files.items())
                         if rel != "SKILL.md"]
    load = {
        "common_path": {
            "definition": "SKILL.md is loaded whole on skill_view; body_chars excludes frontmatter",
            "before": {"main_bytes": main.size, "main_chars": len(main.data.decode("utf-8-sig")),
                       "body_chars": values_before["body_chars"]},
            "after": {"main_bytes": len(new_main_bytes), "main_chars": len(new_main_bytes.decode("utf-8-sig")),
                      "body_chars": values_after["body_chars"]},
            "delta_main_bytes": len(new_main_bytes) - main.size,
            "delta_main_chars": n_after["content_chars"] - n_before["content_chars"],
            "body_chars_delta": values_after["body_chars"] - values_before["body_chars"],
            "body_chars_percent": metrics["body_chars"]["percent"],
        },
        "conditional_references": {
            "definition": "supporting files load only on an explicit second skill_view(file_path=...) call",
            "before": {"count": len(conditional_before), "bytes": sum(item["bytes"] for item in conditional_before),
                       "files": conditional_before},
            "after": {"count": len(conditional_after), "bytes": sum(item["bytes"] for item in conditional_after),
                      "files": conditional_after},
            "delta_bytes": sum(item["bytes"] for item in conditional_after) - sum(item["bytes"] for item in conditional_before),
        },
    }
    native_capacity = {
        "limit": NATIVE_CONTENT_LIMIT,
        "counts": "len(full SKILL.md text) in Unicode code points after utf-8-sig decoding; "
                  "pinned Hermes v1.0.2 skill_manager_tool.MAX_SKILL_CONTENT_CHARS",
        "before": n_before,
        "after": n_after,
        "headroom_recovered_chars": n_after["remaining_chars"] - n_before["remaining_chars"],
        "recovered_from_over_limit_chars": max(0, n_before["over_limit_chars"] - n_after["over_limit_chars"]),
        "writable_after": n_after["over_limit_chars"] == 0,
    }
    if n_after["content_chars"] > NATIVE_CONTENT_LIMIT and n_before["content_chars"] <= NATIVE_CONTENT_LIMIT:
        raise ProposalRejected("candidate_exceeds_native_limit", "proposal would push SKILL.md over the native limit")
    if n_after["over_limit_chars"]:
        warnings.append({"code": "candidate_still_over_native_limit",
                         "message": f"candidate SKILL.md remains {n_after['over_limit_chars']} chars over the native 100,000 limit"})
    if not changed_files:
        warnings.append({"code": "no_changes_proposed",
                         "message": "no exact duplicate or relocatable conditional/incident prose was found; content preserved"})

    verification = {
        "paragraph_containment": True,
        "vocabulary_conservation": True,
        "byte_exact_destinations": True,
        "frontmatter_unchanged": True,
        "supporting_unchanged_except_proposed": True,
        "references_resolved": True,
        "semantic_equivalence": "not_proven",
        "note": "Structural mapping, verbatim containment and reference resolution do not prove semantic equivalence; human review is required.",
    }
    status = "proposed" if changed_files else "no_changes"
    plan_summary = {"actions": {action: sum(1 for value in plan.values() if value["action"] == action)
                                for action in ("keep", "relocate", "deduplicate")}}
    return TransformResult(status=status, candidate_files=candidate_files, changed_files=changed_files,
                           mapping=mapping, warnings=warnings, metrics=metrics, native_capacity=native_capacity,
                           load=load,
                           references={"proposed": reference_changes,
                                       "mentions": sorted(proposed_mentions),
                                       "existing_broken": sorted({rel for rel in proposed_mentions
                                                                  if rel not in candidate_files}),
                                       "resolved": True},
                           verification=verification, candidate_digest=candidate_digest,
                           plan_summary=plan_summary)


def _is_text(data: bytes) -> bool:
    try:
        data.decode("utf-8-sig")
        return True
    except UnicodeError:
        return False
