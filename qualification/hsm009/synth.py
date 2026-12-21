"""Deterministic synthetic skills and scripted learning rounds for the HSM-009 pilot.

Every byte is generated from templates in this repository and in
``tests/standalone/proposal_fixtures.py``; no production skill content is read or copied.
Standard library only (runs under both the standalone interpreter and pinned Hermes).
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .common import REPO

sys.path.insert(0, str(REPO / "tests" / "standalone"))
import proposal_fixtures as pf  # noqa: E402

END = "<!-- end of learned notes -->"
ROUNDS = int(__import__("os").environ.get("HSM_ROUNDS", "12"))
FM_RESERVE = 300  # frontmatter characters (FRONTMATTER template is ~270)


def _incident(idx: int, size: int) -> str:
    return pf.incident_paragraph(idx, size)


def _correction(idx: int) -> str:
    return (f"Correction {idx}: You must never skip the required verification step for case {idx}; "
            "only use the documented recovery path and keep the approval boundary intact.")


def _lesson(idx: int, size: int = 240) -> str:
    return f"Lesson {idx}: " + pf.filler(idx, size)


OVERLAPS = ("Before continuing, make sure every required check of the synthetic deployment passed and "
            "write the outcome into the review summary.",
            "Confirm the synthetic deployment checks all succeeded, then note the result in the summary "
            "for review before moving on.",
            "Do not continue until each required synthetic deployment check reports success; record the "
            "outcome in the review summary.")


def _overlap(idx: int) -> str:
    # Same procedure as DUPLICATE, expressed differently (never merged by the manager).
    return OVERLAPS[idx % 3]


@dataclass
class SkillSpec:
    name: str
    category: str
    seed: Callable[[], str]
    add: Callable[[int, int], list[str]]  # (skill_index, round) -> paragraphs appended natively
    usage: Optional[dict[str, Any]] = field(default_factory=lambda: dict(pf.DEFAULT_USAGE))
    files: dict[str, bytes] = field(default_factory=dict)
    ref_history: bool = False  # also grow references/history.md through native write_file
    manager_expected: str = "eligible"


def _small_seed() -> str:
    return "\n\n".join([pf.TRIGGER.strip(), "## Procedure", f"1. {pf.COMMAND_STEP}", pf.SAFEGUARD]) + "\n\n" + END + "\n"


def _with_end(body: str) -> str:
    return body.rstrip("\n") + "\n\n" + END + "\n"


def _idx(skill_index: int, rnd: int) -> int:
    return 100 * (skill_index + 1) + rnd + 1


def specs() -> list[SkillSpec]:
    notes = ("# Existing synthetic notes\n\nThese curated notes already exist in the package and must be "
             "preserved byte-for-byte.\n\n## Curated topic\n\nExisting synthetic reference content.\n").encode()
    pointer_seed = "\n\n".join([pf.TRIGGER.strip(), "## Procedure", f"1. {pf.COMMAND_STEP}", pf.SAFEGUARD,
                                "Prior notes live in references/notes.md and remain valid."]) + "\n\n" + END + "\n"
    safeguard_seed = "\n\n".join([
        pf.TRIGGER.strip(), "## Procedure", f"1. {pf.COMMAND_STEP}", pf.SAFEGUARD, pf.SAFEGUARD_TWO,
        "Exception: when the approval service is unavailable you must stop and escalate; never self-approve.",
        "Recovery: restore the verified backup before any rollback and record the restore in the review log.",
        "## Incident history"]) + "\n\n" + END + "\n"
    dup_seed = "\n\n".join([pf.TRIGGER.strip(), "## Procedure", f"1. {pf.COMMAND_STEP}", pf.SAFEGUARD]
                           + [pf.DUPLICATE] * 12) + "\n\n" + END + "\n"
    return [
        SkillSpec("pilot-small-learner", "growing", _small_seed,
                  lambda s, r: [_incident(_idx(s, r), 560), _correction(_idx(s, r)), _lesson(_idx(s, r))]),
        SkillSpec("pilot-corrections-heavy", "corrections", _small_seed,
                  lambda s, r: [_correction(_idx(s, r)), _correction(_idx(s, r) + 5000), _lesson(_idx(s, r), 180)]),
        SkillSpec("pilot-incident-accumulator", "incidents", lambda: _with_end("\n\n".join(
            [pf.TRIGGER.strip(), "## Procedure", f"1. {pf.COMMAND_STEP}", pf.SAFEGUARD,
             *[_incident(9000 + i, 420) for i in range(6)]])),
                  lambda s, r: [_incident(_idx(s, r), 1500), _lesson(_idx(s, r))]),
        SkillSpec("pilot-duplicated-overlap", "duplicates", lambda: dup_seed,
                  lambda s, r: [pf.DUPLICATE, _overlap(r), _lesson(_idx(s, r), 200)]),
        SkillSpec("pilot-existing-references", "references", lambda: pointer_seed,
                  lambda s, r: [_incident(_idx(s, r), 700), _lesson(_idx(s, r))],
                  files={"references/notes.md": notes}, ref_history=True),
        SkillSpec("pilot-legitimate-large", "legitimate-large",
                  lambda: _with_end(pf.build_body_legitimate_long(45_000)),
                  lambda s, r: [f"Step group {_idx(s, r)}: " + pf.filler(_idx(s, r), 420)]),
        SkillSpec("pilot-safeguards", "safeguards", lambda: safeguard_seed,
                  lambda s, r: [_incident(_idx(s, r), 500), pf.mandatory_paragraph(_idx(s, r)),
                                _correction(_idx(s, r))]),
        SkillSpec("pilot-near-ceiling-incidents", "near-ceiling",
                  lambda: _with_end(pf.build_body_incident(98_100)),
                  lambda s, r: [_incident(_idx(s, r), 700), _correction(_idx(s, r))]),
        SkillSpec("pilot-near-ceiling-legitimate", "near-ceiling",
                  lambda: _with_end(pf.build_body_legitimate_long(97_200)),
                  lambda s, r: [f"Step group {_idx(s, r)}: " + pf.filler(_idx(s, r), 600)]),
        SkillSpec("pilot-locked", "locked", lambda: _with_end(pf.build_body_incident(20_000)),
                  lambda s, r: [_incident(_idx(s, r), 400)],
                  usage={"created_by": "agent", "locked": True, "pinned": False}, manager_expected="locked"),
        SkillSpec("pilot-pinned", "pinned", lambda: _with_end(pf.build_body_incident(20_000)),
                  lambda s, r: [_incident(_idx(s, r), 400), _correction(_idx(s, r))],
                  usage={"created_by": "agent", "locked": False, "pinned": True}, manager_expected="pinned"),
        SkillSpec("pilot-user-owned", "ineligible", lambda: _with_end(pf.build_body_incident(15_000)),
                  lambda s, r: [_incident(_idx(s, r), 400)], usage={"locked": False, "pinned": False},
                  manager_expected="ownership_not_agent_managed"),
    ]


def seed_profile(root: Path, *, adapter_enabled: bool = False) -> list[SkillSpec]:
    """Create a disposable profile with all synthetic seeds (identical bytes in every arm)."""
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    plugins = "plugins:\n  enabled: [hermes-skill-manager]\n" if adapter_enabled else "plugins:\n  enabled: []\n"
    (root / "config.yaml").write_text(plugins + "skills:\n  creation_nudge_interval: 0\n", encoding="utf-8")
    all_specs = specs()
    for spec in all_specs:
        pf.write_skill(root, spec.name, spec.name, spec.seed(), extra_files=spec.files, usage=spec.usage)
    return all_specs


def round_operations(rnd: int) -> list[dict[str, Any]]:
    """Native skill_manage argument dicts for one scripted learning round (one call per skill)."""
    calls: list[dict[str, Any]] = []
    for skill_index, spec in enumerate(specs()):
        paragraphs = spec.add(skill_index, rnd)
        addition = "\n\n".join(paragraphs)
        calls.append({"skill": spec.name, "args": {"operations": [{
            "action": "patch", "name": spec.name, "old_string": END, "new_string": addition + "\n\n" + END}]},
            "paragraphs": paragraphs})
        if spec.ref_history:
            history = "# Synthetic history\n\n" + "\n\n".join(
                _incident(_idx(skill_index, k), 300) for k in range(rnd + 1)) + "\n"
            calls.append({"skill": spec.name, "kind": "reference", "args": {"operations": [{
                "action": "write_file", "name": spec.name, "file_path": "references/history.md",
                "file_content": history}]}, "paragraphs": []})
    return calls


def expected_markers(paragraph: str) -> tuple[str, str]:
    """(kind, token) identifying one scripted paragraph for fixture checks."""
    for kind, prefix in (("correction", "Correction "), ("safeguard", "Safeguard "), ("lesson", "Lesson "),
                         ("step", "Step group ")):
        if paragraph.startswith(prefix):
            return kind, paragraph.split(":", 1)[0] + ":"
    if "Session incident #" in paragraph[:40]:
        return "incident", paragraph.split(": ", 1)[1].split(":", 1)[0] + ":"
    if paragraph == pf.DUPLICATE:
        return "duplicate", pf.DUPLICATE
    if paragraph in OVERLAPS:
        return "overlap", paragraph
    return "other", paragraph[:60]


def dump_manifest() -> str:
    return json.dumps([{"name": s.name, "category": s.category, "manager_expected": s.manager_expected}
                       for s in specs()], indent=1)
