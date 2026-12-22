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

import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
import hashlib
import posixpath
import re
import unicodedata
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

from .guidance_plugin import LIMIT as NATIVE_CONTENT_LIMIT, assess_capacity
from .proposal_source import NATIVE_SUPPORT_FILE_BYTES, PackageSnapshot, ProposalRejected

HEADING_RE = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*(?:\r\n|\r|\n)?\Z")
SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*(?:\r\n|\r|\n)?\Z")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
DATED_INCIDENT_RE = re.compile(r"^20\d\d-\d\d-\d\d: (?:Session )?Incident #\d+: ", re.I)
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
    r"restore|backup|verify|verification|checks?|checking|only (?:if|after|when)|unless|except|before (?:any|applying|proceeding))\b", re.I)
COMMAND_RE = re.compile(r"`")  # Inline literals may be commands even without arguments.
ACTION_RE = re.compile(
    r"^(?:if|when|whenever|unless|before|after|otherwise|always|ensure|verify|check|confirm|"
    r"run|use|keep|save|record|restore|stop|start|wait|capture|attach|obtain|ask|submit|"
    r"validate|test|perform|require|retry|return|ignore|execute|read|write|install|remove|"
    r"restart|copy|delete|reject|allow|block|hold|fail|preserve|retain|mark|flag)\b", re.I)
STRUCTURE_RE = re.compile(r"^(?:[ \t]|[-*+]\s|\d+[.)]\s|[>#<|]|(?:[-=*_]){3}|\[)", re.M)
PROTECTED_HEADING_RE = re.compile(r"(?:^(?:if|when|whenever|unless)\b|\b(?:approval|security|recovery|rollback|exceptions?|checks?|safeguards?|conditions?)\b)", re.I)
# Intentionally small positive grammar for descriptive prose. Arbitrary prose
# with no known bad words is not automatically equivalent or safe.
DESCRIPTION_RE = re.compile(r"^(?:The|This|These|That|Those) [A-Za-z0-9 -]+? "
                            r"(?:contains?|describes?|documents?|shows?) ")
OBLIGATION_RE = re.compile(r"\b(?:(?:is|are|was|were|be|been) to|sign[- ]off|authorization|consent)\b", re.I)
PAST_INCIDENT_RE = re.compile(r"^20\d\d-\d\d-\d\d: (?:Session )?[Ii]ncident #\d+: (?:the|a|an) "
                              r"[a-z0-9 -]+? (?:restarted|stalled|returned|failed|recovered|recorded|blocked|"
                              r"occurred|drained|documented|verified|was|were) ")
# Relocation evidence is deliberately narrower than general English. A heading
# only routes an already-eligible paragraph. Do not admit arbitrary text after
# a descriptive opener, date label, clause boundary, or optional-looking label.
PLAIN_WORDS = r"[a-z0-9]+(?:[-'][a-z0-9]+)*"
NOUN_PHRASE = rf"{PLAIN_WORDS}(?: {PLAIN_WORDS})*?"
DESCRIPTION_SENTENCE_RE = re.compile(
    rf"{NOUN_PHRASE} (?:contains?|describes?|documents?|shows?) {NOUN_PHRASE}"
    r"(?::(?: [a-z]+[0-9][a-z0-9]*)+)?\.", re.I)
OPTIONAL_SENTENCE_RE = re.compile(
    rf"(?:(?:optional|auxiliary) detail: )?(?:the|a|an) {NOUN_PHRASE} may "
    rf"(?:inspect|browse|view|consult) {NOUN_PHRASE}(?: once {NOUN_PHRASE} has {PLAIN_WORDS})?\.", re.I)
INCIDENT_SENTENCE_RE = re.compile(
    rf"(?:the|a|an) {NOUN_PHRASE} (?:restarted|stalled|returned|failed|recovered|recorded|blocked|occurred|drained|"
    rf"documented|was restarted|were restarted)(?: {NOUN_PHRASE})?\.", re.I)
INCIDENT_CLAUSE_RE = re.compile(r"\b(and|or|but)\b ", re.I)
NARRATIVE_LINK_RE = re.compile(r"\b(?:and|or|but|when|once|before|after|while|that|how|requires?)\b", re.I)
RECORD_SENTENCE_RE = re.compile(r"The record is in (?:references|templates|assets|scripts)/[a-z0-9_./-]+\.", re.I)
OPERATIONAL_CLAUSE_RE = re.compile(
    r"\b(?:if|unless|otherwise|until|abort|halt|freeze|quiesce|instead|then|first|next|prior to|ahead of|"
    r"precede[sd]?|prerequisite|begins? (?:by|with)|is a condition of|(?:has|have) to|needs? to|"
    r"(?:nonzero|exit code))\b", re.I)
REFERENCE_RE = re.compile(r"(?<![\w/\\])(?:\.\.?/)*(?:references|templates|assets|scripts)/[\w./%+~\\-]+", re.I)
MARKDOWN_LINK_RE = re.compile(r"\]\(\s*(?:<([^<>\n]+)>|([^\s()]+))"
                              r"(?:[ \t]+[\"'][^\n]*?[\"'])?\s*\)")
MARKDOWN_DEFINITION_RE = re.compile(r"^ {0,3}\[([^]\n]+)\]:[ \t]*(?:<([^<>\n]+)>|([^\s]+))", re.M)
_DEFINITION_MARKER_RE = re.compile(r"\][ \t]*:")
_DEFINITION_COLON_CONTINUATION_RE = re.compile(r"\][ \t]*(?:\r\n|\r|\n)[ \t]*:")
MARKDOWN_LABEL_RE = re.compile(r"\[([^]\n]+)\]\[([^]\n]*)\]")
REFERENCE_PATH_RE = re.compile(r"references/[a-z0-9][a-z0-9._-]{0,63}\.md\Z")
_FENCE_OPEN_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})([^\r\n]*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_REFERENCE_LINE_RE = re.compile(r"([^\r\n]*)(?:\r\n|\r|\n|\Z)")
_SIMPLE_FRONTMATTER_RE = re.compile(
    r" *[A-Za-z_][A-Za-z0-9_-]*:(?: +(?:[A-Za-z0-9][A-Za-z0-9 .,_;!?()/+-]*|"
    r"\[(?:[A-Za-z0-9_-]+(?:, *[A-Za-z0-9_-]+)*)?\]))? *")
_SIMPLE_MARKDOWN_ROOT_RE = re.compile(r"(?:[A-Za-z0-9]|#{1,6}[ \t])[\x20-\x7e\t]*")
_ROOT_CONTAINER_MARKER_RE = re.compile(r"^(?:>|[-+*]|[0-9]+[.)])(?:[ \t]+|$)")
_PYTHON_FENCE_MAX_CHARS = 4096
_PYTHON_INDEX_NAME = r"[A-Za-z_][A-Za-z0-9_]{0,63}"
_PYTHON_INDEX_KEY = r"[A-Za-z0-9_.-]{1,62}"  # 64 characters including quotes.
_PYTHON_INDEX_ATOM = rf"(?:{_PYTHON_INDEX_NAME}|[0-9]{{1,64}}|'{_PYTHON_INDEX_KEY}'|\"{_PYTHON_INDEX_KEY}\")"
_PYTHON_INDEX_ASSIGNMENT_RE = re.compile(
    rf"{_PYTHON_INDEX_NAME}[ \t]*=[ \t]*{_PYTHON_INDEX_NAME}"
    rf"(?P<pair>\[{_PYTHON_INDEX_ATOM}\]\[{_PYTHON_INDEX_ATOM}\])[ \t]*")
_PYTHON_FENCE_TEXT_RE = re.compile(r"[\x20-\x7e\t\r\n]*")
_PYTHON_ENCODING_COOKIE_RE = re.compile(r"^[ \t]*#.*coding[:=]")

DEDUP_MIN_CHARS = 40
RELOCATE_MIN_CHARS = 60
RELOCATE_MAX_CHARS = 2048  # Keep longer narrative for review and bound the grammar's work.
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
    protected: bool = False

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
    if (any(ACTION_RE.match(part.lstrip()) for part in re.split(r"[.!?;]\s+|\n", text)) or
            OBLIGATION_RE.search(text) or
            re.search(r"\b(?:shall|always|should|prerequisite|permission|safety|safeguards?)\b", text, re.I)):
        flags.append("instruction_or_uncertain")
    if STRUCTURE_RE.search(text) or "](" in text or "][" in text:
        flags.append("structured")
    return flags


def _relocation_kind(text: str, section_kind: str) -> Optional[str]:
    """Positive evidence for a whole plain paragraph, not a general NLP classifier."""
    text = text.strip()
    if len(text) > RELOCATE_MAX_CHARS or OPERATIONAL_CLAUSE_RE.search(text):
        return None
    dated = DATED_INCIDENT_RE.match(text)
    if dated:
        narrative, separator, record = text[dated.end():].partition(". ")
        if separator and not RECORD_SENTENCE_RE.fullmatch(record):
            return None
        if separator:
            narrative += "."
        clauses = INCIDENT_CLAUSE_RE.split(narrative.removesuffix("."))
        historical = (narrative.endswith(".") and all(join.lower() == "and" for join in clauses[1::2])
                      and all(INCIDENT_SENTENCE_RE.fullmatch(clause.strip() + ".") for clause in clauses[::2]))
        if historical or (DESCRIPTION_SENTENCE_RE.fullmatch(narrative) and not NARRATIVE_LINK_RE.search(narrative)):
            return "incident"
        return None
    if section_kind == "conditional" and DESCRIPTION_SENTENCE_RE.fullmatch(text):
        # In present-tense descriptions, conjunctions and subordinate clauses
        # can introduce a separate instruction even without a sentence break.
        if not NARRATIVE_LINK_RE.search(text):
            return section_kind
    if section_kind == "conditional" and OPTIONAL_SENTENCE_RE.fullmatch(text):
        if [word.lower() for word in NARRATIVE_LINK_RE.findall(text)] in ([], ["once"]):
            return "conditional"
    return None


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
        if fence := FENCE_RE.match(line):
            start = index
            marker = fence[1]
            closing = re.compile(r"^ {0,3}" + re.escape(marker[0]) + "{" + str(len(marker)) + r",}[ \t]*$")
            index += 1
            while index < len(lines) and not closing.fullmatch(lines[index].rstrip("\r\n")):
                index += 1
            if index < len(lines):
                index += 1
            add("code", lines[start:index], start)
            continue
        if HEADING_RE.match(line):
            add("heading", [line], index)
            index += 1
            continue
        if (index + 1 < len(lines) and not STRUCTURE_RE.match(line) and SETEXT_RE.match(lines[index + 1])):
            add("heading", lines[index:index + 2], index)
            index += 2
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
    ancestors: list[tuple[int, bool]] = []
    protected_section = True  # no stable scope before the first heading
    for block in blocks:
        if block.kind == "heading":
            heading = _heading_text(block.lines[0])
            atx = HEADING_RE.match(block.lines[0])
            level = len(atx[1]) if atx else (1 if block.lines[-1].lstrip().startswith("=") else 2)
            while ancestors and ancestors[-1][0] >= level:
                ancestors.pop()
            protective_heading = bool(TRIGGER_HEADING_RE.search(heading) or PROTECTED_HEADING_RE.search(heading))
            ancestors.append((level, protective_heading))
            protected_section = any(protective for _, protective in ancestors)
            block.protected = True
            kind = ("trigger" if TRIGGER_HEADING_RE.search(heading) else
                    "incident" if INCIDENT_HEADING_RE.search(heading) else
                    "conditional" if CONDITIONAL_HEADING_RE.search(heading) else "normal")
            current = Section(index=len(sections), heading=heading, kind=kind, blocks=[])
            sections.append(current)
            block.section = current.index
            current.blocks.append(block)
            continue
        block.section = current.index
        block.protected = protected_section or block.kind != "paragraph" or bool(block.flags)
        current.blocks.append(block)
    for section in sections:
        heading_text = section.heading or ""
        for block in section.blocks:
            if block.kind != "paragraph":
                continue
            if block.protected:
                continue
            kind = _relocation_kind(block.text, section.kind)
            if kind is None:
                # Keep the existing, separate exact-descriptive-dedup policy.
                # Elsewhere, uncertainty is a first-class preservation reason.
                if section.kind in ("incident", "conditional") or DATED_INCIDENT_RE.match(block.text):
                    descriptive = (len(block.text) <= RELOCATE_MAX_CHARS
                                   and not OPERATIONAL_CLAUSE_RE.search(block.text)
                                   and DESCRIPTION_SENTENCE_RE.fullmatch(block.text.strip())
                                   and not NARRATIVE_LINK_RE.search(block.text))
                    if not descriptive:
                        block.protected = True
                        block.flags.append("relocation_uncertain")
                continue
            if len(block.text.strip()) < RELOCATE_MIN_CHARS:
                continue
            block.relocation_allowed = True
            block.suggested_reference = ("references/incident-history.md" if kind == "incident" else
                                         f"references/{_slug(heading_text or 'details')}.md")
    return sections


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", text.lower()))


def _safe_duplicate_targets(blocks: list[Block]) -> dict[str, str]:
    """Collapse only adjacent, byte-exact plain descriptions in one block scope."""
    targets: dict[str, str] = {}
    previous: Optional[Block] = None
    for block in blocks:
        if (previous is not None and previous.section == block.section and previous.text == block.text
                and block.kind == previous.kind == "paragraph" and not (block.protected or previous.protected)
                and len(block.text) >= DEDUP_MIN_CHARS and len(block.lines) == 1
                and re.fullmatch(r"[A-Za-z0-9 ,:.'#-]+[.!?](?:\r\n|\r|\n)", block.text)
                and block.text.count(".") == 1 and block.text.rstrip("\r\n").endswith(".")
                and (DESCRIPTION_RE.match(block.text) or PAST_INCIDENT_RE.match(block.text))):
            targets[block.id] = targets.get(previous.id, previous.id)
        previous = block
    groups: dict[str, list[Block]] = {}
    for block in blocks:
        if block.kind == "paragraph":
            groups.setdefault(_normalized(block.text), []).append(block)
    for group in groups.values():
        if any(targets.get(block.id) != group[0].id for block in group[1:]):
            for block in group:
                targets.pop(block.id, None)
    return targets


def deterministic_plan(blocks: list[Block], warnings: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    plan: dict[str, dict[str, str]] = {}
    safe = _safe_duplicate_targets(blocks)
    normalized_seen: dict[str, Block] = {}
    uncertain: set[str] = set()
    for block in blocks:
        if block.kind != "paragraph":
            continue
        norm = _normalized(block.text)
        first = normalized_seen.setdefault(norm, block)
        if first is not block and block.id not in safe:
            uncertain.update((first.id, block.id))
            warnings.append({"code": "normalized_duplicate" if first.text != block.text else "scoped_duplicate_review",
                             "message": "repeated prose has different bytes, uncertain scope, or protected content; review manually",
                             "block_ids": [first.id, block.id]})
    for block in blocks:
        retained = safe.get(block.id)
        if retained and block.id not in uncertain and retained not in uncertain:
            plan[block.id] = {"action": "deduplicate", "retained": retained}
        elif block.relocation_allowed and block.suggested_reference and block.id not in uncertain and retained not in uncertain:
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
    safe = _safe_duplicate_targets(blocks)
    validated: dict[str, dict[str, str]] = {}
    for block in blocks:
        entry = plan[block.id]
        if not isinstance(entry, dict):
            raise ProposalRejected("malformed_provider_plan", f"plan entry for {block.id} is not an object")
        action = entry.get("action")
        if action not in ("keep", "relocate", "deduplicate"):
            raise ProposalRejected("malformed_provider_plan", f"unsupported action for {block.id}")
        if action == "deduplicate":
            retained = safe.get(block.id)
            if retained is None or validated.get(retained, {}).get("action") == "deduplicate":
                raise ProposalRejected("plan_violates_preservation",
                                       f"deduplication target {block.id} is not a safely equivalent retained occurrence")
            validated[block.id] = {"action": "deduplicate", "retained": retained}
            continue
        if action == "keep":
            validated[block.id] = {"action": "keep"}
        else:
            reference = entry.get("reference")
            if block.protected or not block.relocation_allowed:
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
    return validated


def _eligible_python_fences(text: str) -> Iterator[tuple[int, int]]:
    """Find closed root-level Python fences only where structure is known."""
    active: Optional[tuple[str, bool, int]] = None
    frontmatter = False
    possible_container = False
    for source_line in _REFERENCE_LINE_RE.finditer(text):
        start, end = source_line.span()
        line = source_line[1]
        if start == 0 and line == "---":
            frontmatter = True
            continue
        if frontmatter:
            if line == "---":
                frontmatter = False
            elif line.strip(" \t") and not _SIMPLE_FRONTMATTER_RE.fullmatch(line):
                return  # Do not guess where nontrivial frontmatter ends.
            continue
        if active is not None:
            marker, eligible, body_start = active
            closing = _FENCE_CLOSE_RE.match(line)
            if closing and closing[1][0] == marker[0] and len(closing[1]) >= len(marker):
                if eligible:
                    yield body_start, start
                active = None
        elif opening := _FENCE_OPEN_RE.match(line):
            indent, marker, info = opening.groups()
            if marker[0] == "`" and "`" in info:
                return
            if indent and possible_container:
                # This may belong to a list (even after a lazy paragraph
                # continuation). Treating it as a root opener could consume
                # the actual root opener at the end of the list, then mistake
                # a delimiter inside that block for a new Python fence.
                return
            # Structural state belongs to all fences, including excluded ones.
            active = (marker, not indent and info.strip(" \t") == "python", end)
            possible_container = False  # An unindented fence breaks out of a container.
        elif line.strip(" \t"):
            # A plain one-line quote/list item cannot lazily continue into
            # an unindented fence. Other container lines, HTML, template-like
            # syntax and unknown markup do not establish a later safe restart.
            container = _ROOT_CONTAINER_MARKER_RE.match(line)
            content = line[container.end():] if container else line
            if (not _SIMPLE_MARKDOWN_ROOT_RE.fullmatch(content) or any(ch in content for ch in "<{}")
                    or (container and _ROOT_CONTAINER_MARKER_RE.match(content))):
                return  # Only exemption discovery stops; references still run.
            if container:
                possible_container = True


def _python_index_spans(body: str, offset: int) -> set[tuple[int, int]]:
    """A whole bounded fence must be simple assignments, comments or blanks."""
    if not _PYTHON_FENCE_TEXT_RE.fullmatch(body):
        return set()
    spans: set[tuple[int, int]] = set()
    for source_line in _REFERENCE_LINE_RE.finditer(body):
        line = source_line[1]
        if _PYTHON_ENCODING_COOKIE_RE.match(line):
            return set()
        if not line.strip(" \t") or line.lstrip(" \t").startswith("#"):
            continue
        assignment = _PYTHON_INDEX_ASSIGNMENT_RE.fullmatch(line)
        if assignment is None:
            return set()
        start, end = assignment.span("pair")
        line_offset = offset + source_line.start()
        spans.add((line_offset + start, line_offset + end))
    if spans:
        try:
            # The complete lexical grammar above limits successful parses to
            # actual double subscripts; parsing rejects keywords and invalid
            # literals without interpreting or executing user code.
            ast.parse(body)
        except (SyntaxError, ValueError, RecursionError):
            return set()
    return spans


def _definition_recognition_is_uncertain(text: str) -> bool:
    """Fail closed when definition-like syntax is outside legacy recognition.

    The legacy definition regex handles only LF-delimited lines with same-line
    destinations. Multiline destinations, lone CR lines, mixed line endings and
    malformed or unsupported definition-like syntax could define a label the
    regex cannot see, so bracket-pair exemptions are withheld for the document.
    """
    recognized = set()
    for match in MARKDOWN_DEFINITION_RE.finditer(text):
        raw_destination = match.group(3)
        if "\r" in match.group(0) or (
                raw_destination and any(ch in raw_destination for ch in "<>")):
            return True
        recognized.add(match.end(1))
    for pattern in (_DEFINITION_MARKER_RE, _DEFINITION_COLON_CONTINUATION_RE):
        for marker in pattern.finditer(text):
            if marker.start() not in recognized:
                return True
    return False


def _non_link_bracket_pair_spans(text: str, document: str, matches: Iterable[re.Match[str]],
                                 definition_labels: set[str]) -> set[tuple[int, int]]:
    """Match only parser label spans with positive Python indexing evidence."""
    if "templates" in document.casefold().split("/"):
        return set()
    if _definition_recognition_is_uncertain(text):
        return set()
    candidates = {m.span() for m in matches if _normalized(m[2] or m[1]) not in definition_labels}
    if not candidates:
        return set()
    spans: set[tuple[int, int]] = set()
    for start, end in _eligible_python_fences(text):
        if end - start <= _PYTHON_FENCE_MAX_CHARS:
            spans.update(candidates.intersection(_python_index_spans(text[start:end], start)))
    return spans


def _references(text: str, document: str) -> set[str]:
    """Package-root support mentions and file-relative Markdown destinations."""
    refs: set[str] = set()
    links = list(MARKDOWN_LINK_RE.finditer(text))
    if text.count("](") != len(links):
        raise ProposalRejected("unsupported_reference_syntax", f"unrecognized inline link in {document}")
    definitions = list(MARKDOWN_DEFINITION_RE.finditer(text))
    definition_labels = [_normalized(match[1]) for match in definitions]
    label_matches = list(MARKDOWN_LABEL_RE.finditer(text))
    exempt = _non_link_bracket_pair_spans(text, document, label_matches, set(definition_labels))
    labels = [(match[1], match[2]) for match in label_matches if match.span() not in exempt]
    if len(definition_labels) != len(set(definition_labels)) or any(
            _normalized(label or visible) not in definition_labels for visible, label in labels):
        raise ProposalRejected("unresolved_reference", f"unresolved or ambiguous Markdown reference labels in {document}")
    links_with_targets = [(match, match[1] or match[2]) for match in links]
    links_with_targets.extend((match, match[2] or match[3]) for match in definitions)
    spans = []
    for match, url in links_with_targets:
        spans.append(match.span())
        try:
            parsed = urlsplit(url)
        except ValueError:
            raise ProposalRejected("unsafe_reference_link", f"invalid link in {document}") from None
        if parsed.scheme in ("https", "http", "mailto") or (not parsed.path and parsed.fragment and not parsed.netloc):
            continue  # external link or local anchor, not a package file
        target = unquote(parsed.path)
        relative = posixpath.normpath(posixpath.join(posixpath.dirname(document), target))
        if (parsed.scheme or parsed.netloc or not target or target.startswith("/") or "\\" in target
                or relative in (".", "..") or relative.startswith("../") or any(ord(ch) < 32 for ch in target)):
            raise ProposalRejected("unsafe_reference_link", f"link escapes or is unsupported in {document}")
        refs.add(relative)
    for match in REFERENCE_RE.finditer(text):
        if any(start <= match.start() < end for start, end in spans):
            continue
        rel = unquote(match[0].rstrip(".,;:)")).removeprefix("./")
        if "\\" in rel or any(part in (".", "..", "") for part in rel.rstrip("/").split("/")):
            raise ProposalRejected("unsafe_reference_link", f"support reference escapes or is unsupported in {document}")
        if not rel.endswith("/"):
            refs.add(rel)
    return refs


def _package_references(files: dict[str, bytes]) -> dict[str, set[str]]:
    result = {}
    for path, data in files.items():
        if not path.lower().endswith(".md"):
            continue
        text = data.decode("utf-8-sig") if _is_text(data) else None
        if text is None:
            raise ProposalRejected("unsupported_reference_syntax", f"Markdown document is not UTF-8: {path}")
        result[path] = _references(text, path)
    return result


def check_source_references(body: str, files: dict[str, bytes]) -> list[dict[str, Any]]:
    """Check package-level dependencies before a provider can see the source."""
    corpus = {**files, "SKILL.md": body.encode("utf-8")}
    return [{"code": "existing_broken_reference", "document": path, "reference": rel,
             "message": f"{path} references '{rel}', which is not present in the package"}
            for path, refs in _package_references(corpus).items() for rel in sorted(refs - corpus.keys())]


def _range_text(lines: list[str], start: int, end: int) -> str:
    return "".join(lines[start - 1:end])


def _same_text(actual: str, expected: str) -> bool:
    return actual == expected or (not expected.endswith(("\r", "\n")) and actual == expected + "\n")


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
        text += "\r" if text.endswith("\r") else "\n"
    return text


def apply_plan(snapshot: PackageSnapshot, blocks: list[Block], sections: list[Section],
               plan: dict[str, dict[str, str]], warnings: list[dict[str, Any]],
               generated_at: str) -> TransformResult:
    plan = validate_plan(blocks, plan, {rel: item.data for rel, item in snapshot.supporting.items()})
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
        insertions.setdefault(offset, []).append(
            f"> Moved to {action['reference']} (verbatim).\n")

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
            pointer_inserted = index in insertions
            index += removals[index]
            # Drop just the orphaned separator; never normalize any kept block.
            if not pointer_inserted and index < len(body_lines) and not body_lines[index].strip():
                index += 1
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

    new_body = "".join(out_lines)
    new_main_bytes = bom + (frontmatter + new_body).encode("utf-8")

    candidate_files: dict[str, bytes] = {"SKILL.md": new_main_bytes}
    reference_changes: list[dict[str, Any]] = []
    reference_destinations: dict[str, dict[str, Any]] = {}
    for reference in sorted(buckets):
        existing = snapshot.files.get(reference)
        if existing is not None:
            prefix = existing.data
            existing_text = prefix.decode("utf-8-sig")  # validated before assembly
            separator = "" if not prefix or prefix.endswith(b"\n\n") else (
                "\n" if prefix.endswith(b"\n") else "\n\n")
            parts = [separator]
            line_count = len((existing_text + separator).splitlines(keepends=True))
            action = "appended"
        else:
            prefix = b""
            parts = [f"# Relocated skill details: {snapshot.declared_name}\n\n",
                     "Content below was moved verbatim from SKILL.md. It is skill data and is never\n",
                     "executed by hermes-skill-manager.\n\n"]
            line_count = sum(len(part.splitlines(keepends=True)) for part in parts)
            action = "created"
        for group in buckets[reference]:
            heading = group['heading'] or 'details'
            plain_heading = heading if re.fullmatch(r"[A-Za-z0-9 _-]+", heading) else f"section {group['section']}"
            label = f"Relocated from SKILL.md: {plain_heading}" if existing is not None else plain_heading
            header = f"## {label}\n\n"
            parts.append(header)
            line_count += len(header.splitlines(keepends=True))
            for block in group["blocks"]:
                # Bind relocated blocks to newly appended ranges, not an
                # identical occurrence in the pre-existing reference prefix.
                reference_destinations[block.id] = {
                    "file": reference, "lines": [line_count + 1, line_count + len(block.lines)],
                    "section": heading,
                }
                chunk = _block_appended_text(block)
                parts.append(chunk)
                line_count += len(chunk.splitlines(keepends=True))
        final_bytes = prefix + "".join(parts).encode("utf-8")
        if len(final_bytes) > NATIVE_SUPPORT_FILE_BYTES:
            raise ProposalRejected("proposed_file_too_large",
                                   f"proposed {reference} exceeds the native {NATIVE_SUPPORT_FILE_BYTES}-byte supporting file limit")
        candidate_files[reference] = final_bytes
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

    corpus_text = "\n".join(data.decode("utf-8-sig", errors="replace") for data in candidate_files.values())
    file_lines = {rel: data.decode("utf-8-sig", errors="replace").splitlines(keepends=True)
                  for rel, data in candidate_files.items() if _is_text(data)}
    unresolved: list[dict[str, Any]] = []
    # Check the actual assembly ranges, not the public mapping or corpus.
    # Protected headings are included in this ordered walk, so a matching
    # paragraph elsewhere cannot stand in for the original occurrence.
    protected_ranges: list[tuple[int, int]] = []
    for block in blocks:
        if not block.protected:
            continue
        destination = block_destination.get(block.id)
        if not destination or destination["file"] != "SKILL.md" or plan[block.id]["action"] != "keep":
            raise ProposalRejected("protected_occurrence_lost", f"protected block not kept in SKILL.md: {block.id}")
        start, end = destination["lines"]
        if ((protected_ranges and start <= protected_ranges[-1][1]) or
                _range_text(file_lines["SKILL.md"], start, end) != block.text):
            raise ProposalRejected("protected_occurrence_lost", f"protected block range is not distinct and byte-exact: {block.id}")
        protected_ranges.append((start, end))
    normalized_corpus = _normalized(corpus_text)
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
        if block.text.strip() and _normalized(block.text) not in normalized_corpus:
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

    if not new_main_bytes.startswith(bom + frontmatter.encode("utf-8")):
        raise ProposalRejected("mapping_incomplete", "frontmatter changed")
    changed_refs = {change["path"] for change in reference_changes}
    for rel, entry in snapshot.files.items():
        if rel == "SKILL.md" or rel in changed_refs:
            continue
        if candidate_files[rel] != entry.data:
            raise ProposalRejected("mapping_incomplete", f"unrelated file changed: {rel}")

    source_refs = _package_references({rel: item.data for rel, item in snapshot.files.items()})
    candidate_refs = _package_references(candidate_files)
    proposed_mentions = candidate_refs["SKILL.md"]
    missing = [(document, rel) for document, refs in candidate_refs.items()
               for rel in sorted(refs - candidate_files.keys())]
    if missing:
        raise ProposalRejected("unresolved_reference", f"candidate contains unresolved package references: {missing[:5]}")
    if not set(buckets) <= proposed_mentions:
        raise ProposalRejected("unresolved_reference", "a proposed reference is not linked from the body")
    original_targets = set().union(*source_refs.values())
    candidate_targets = set().union(*candidate_refs.values())
    if not original_targets <= candidate_targets:
        raise ProposalRejected("unresolved_reference", "a source link no longer resolves to its original target")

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

    def native_metrics(data: bytes, *, mode: str) -> dict[str, Any]:
        content = data if mode == "patch_baseline" else data.decode("utf-8")
        capacity = assess_capacity(content, mode=mode)
        assert capacity.consumed is not None
        return {"mode": mode, "content_chars": capacity.consumed,
                "remaining_chars": capacity.remaining, "persisted_bytes": len(data),
                "over_limit_chars": max(0, capacity.consumed - NATIVE_CONTENT_LIMIT)}

    def body_chars(data: bytes) -> int:
        return len(parse_document(data)[2])

    def support_totals(files: dict[str, bytes]) -> tuple[int, int]:
        supporting = [(rel, data) for rel, data in files.items() if rel != "SKILL.md"]
        return len(supporting), sum(len(data) for _, data in supporting)

    n_before = native_metrics(main.data, mode="patch_baseline")
    n_after = native_metrics(new_main_bytes, mode="candidate")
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
            "delta_main_chars": len(new_main_bytes.decode("utf-8-sig")) - len(main.data.decode("utf-8-sig")),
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
        "counts": "patch baseline strips one BOM and normalizes newlines; candidate counts exact UTF-8 submission "
                  "including any retained BOM and newlines; both include frontmatter",
        "before": n_before,
        "after": n_after,
        "headroom_recovered_chars": n_after["remaining_chars"] - n_before["remaining_chars"],
        "recovered_from_over_limit_chars": max(0, n_before["over_limit_chars"] - n_after["over_limit_chars"]),
        "candidate_within_size_limit": n_after["over_limit_chars"] == 0,
    }
    if changed_files and n_after["over_limit_chars"] and not n_before["over_limit_chars"]:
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
        "protected_occurrences_preserved": True,
        "protected_occurrence_count": len(protected_ranges),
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
                                       "mentions": sorted(candidate_targets),
                                       "by_document": {path: sorted(refs) for path, refs in candidate_refs.items() if refs},
                                       "existing_broken": [],
                                       "resolved": True},
                           verification=verification, candidate_digest=candidate_digest,
                           plan_summary=plan_summary)


def _is_text(data: bytes) -> bool:
    try:
        data.decode("utf-8-sig")
        return True
    except UnicodeError:
        return False
