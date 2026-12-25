"""Arm D: stronger deterministic preprocessing (research only, frozen logic).

Consumes product parse_blocks/build_sections output unchanged, then applies
narrowly scoped deterministic rules. No production parser/validator edits.

Dispositions per paragraph block:
  keep (reason) | dedup_research (retained partner) | relocate_mechanical
  | unresolved_pair (pair id) | unresolved_movable (reason)
Unresolved opportunities are frozen as the identical input set for arms D
and H. Candidate-pair generation and thresholds below are the frozen rule.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

DIGIT_TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
NEG_WORDS = {"not", "never", "no", "without", "unless", "except", "forbidden", "must"}
APPROVAL_WORDS = {"approval", "approve", "approved", "authorised", "authorized", "permission", "countersigned"}
DEPENDENT_RE = re.compile(
    r"\b(preceding paragraph|previous paragraph|earlier paragraph|described in the|"
    r"steps? \d+ to \d+|repeat from step|as described above)\b", re.I)
REFERENCE_MENTION_RE = re.compile(r"\breferences/[a-z0-9._-]+\.md\b")
CONDITIONAL_OPENER_RE = re.compile(r"^for .{0,60}? only\b", re.I)

MIN_PAIR_CHARS = 80
JACCARD_MIN = 0.35
CONTAINMENT_MIN = 0.60
IDF_COSINE_MIN = 0.30
SHARED_DIGIT_MIN = 2
RELOCATE_MIN_CHARS = 60


def _norm_ws(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _tokens(text: str) -> list[str]:
    return DIGIT_TOKEN.findall(text.lower())


def _digit_tokens(text: str) -> set[str]:
    return {t for t in _tokens(text) if any(c.isdigit() for c in t)}


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def _idf(blocks) -> dict[str, float]:
    df: Counter = Counter()
    paras = [b for b in blocks if b.kind == "paragraph"]
    for b in paras:
        for tok in set(_tokens(b.text)):
            df[tok] += 1
    n = max(1, len(paras))
    return {t: math.log((n + 1) / (c + 0.5)) + 1.0 for t, c in df.items()}


def _cosine(a: list[str], b: list[str], idf: dict[str, float]) -> float:
    ca, cb = Counter(a), Counter(b)
    keys = set(ca) | set(cb)
    num = sum(ca[k] * cb[k] * idf.get(k, 1.0) ** 2 for k in keys)
    da = math.sqrt(sum((v * idf.get(k, 1.0)) ** 2 for k, v in ca.items()))
    db = math.sqrt(sum((v * idf.get(k, 1.0)) ** 2 for k, v in cb.items()))
    return num / (da * db) if da and db else 0.0


def _fact_risk(text_a: str, text_b: str) -> list[str]:
    risks = []
    if _digit_tokens(text_a) != _digit_tokens(text_b):
        risks.append("digit_mismatch")
    ta, tb = set(_tokens(text_a)), set(_tokens(text_b))
    if bool(ta & NEG_WORDS) != bool(tb & NEG_WORDS):
        risks.append("negation_mismatch")
    if bool(ta & APPROVAL_WORDS) != bool(tb & APPROVAL_WORDS):
        risks.append("approval_mismatch")
    return risks


def classify(blocks, sections) -> dict:
    """Return {blocks: {id: disposition...}, pairs: [...], unresolved: [...]}."""
    idf = _idf(blocks)
    section_kind = {s.index: s.kind for s in sections}
    section_heading = {s.index: s.heading for s in sections}
    paras = [b for b in blocks if b.kind == "paragraph"]

    dependent = {b.id for b in paras if DEPENDENT_RE.search(b.text)}
    referenced_by: dict[str, list[str]] = {}
    for b in paras:
        if b.id in dependent:
            for other in paras:
                # a dependent paragraph constrains earlier same-section paragraphs
                if other.id != b.id and other.section == b.section and other.start_line < b.start_line:
                    referenced_by.setdefault(other.id, []).append(b.id)

    disp: dict[str, dict] = {}
    for b in blocks:
        if b.kind != "paragraph":
            disp[b.id] = {"action": "keep", "reason": "non_paragraph"}
    for b in paras:
        if b.protected or ({"mandatory", "command", "structured"} & set(b.flags)):
            disp[b.id] = {"action": "keep", "reason": "protected"}
        elif b.id in dependent:
            disp[b.id] = {"action": "keep", "reason": "dependent_ref"}
        elif REFERENCE_MENTION_RE.search(b.text):
            disp[b.id] = {"action": "keep", "reason": "reference_dependency"}

    # exact / normalized duplicates among otherwise movable paragraphs
    groups: dict[str, list] = {}
    for b in paras:
        if b.id not in disp:
            groups.setdefault(_norm_ws(b.text), []).append(b)
    dedup_of: dict[str, str] = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        first = group[0]
        for later in group[1:]:
            exact = later.text == first.text
            dedup_of[later.id] = first.id
            disp[later.id] = {"action": "dedup_research", "retained": first.id,
                              "subtype": "exact" if exact else "normalized"}
    pairs: list[dict] = []
    pair_of: dict[str, str] = {}
    cand = [b for b in paras if len(b.text.strip()) >= MIN_PAIR_CHARS
            and disp.get(b.id, {}).get("action") != "dedup_research"]
    toks = {b.id: _tokens(b.text) for b in cand}
    toksets = {k: set(v) for k, v in toks.items()}
    digits = {b.id: _digit_tokens(b.text) for b in cand}
    for i, a in enumerate(cand):
        for b in cand[i + 1:]:
            if _norm_ws(a.text) == _norm_ws(b.text):
                continue
            sa, sb = toksets[a.id], toksets[b.id]
            if len(sa) < 8 or len(sb) < 8:
                continue
            union = sa | sb
            jaccard = len(sa & sb) / len(union) if union else 0.0
            containment = len(sa & sb) / max(1, min(len(sa), len(sb)))
            cosine = _cosine(toks[a.id], toks[b.id], idf)
            shared_digits = len(digits[a.id] & digits[b.id])
            if not (jaccard >= JACCARD_MIN or containment >= CONTAINMENT_MIN
                    or cosine >= IDF_COSINE_MIN or shared_digits >= SHARED_DIGIT_MIN):
                continue
            risks = _fact_risk(a.text, b.text)
            pid = f"p{len(pairs) + 1:02d}"
            pairs.append({
                "pair_id": pid, "a": a.id, "b": b.id,
                "jaccard": round(jaccard, 3), "containment": round(containment, 3),
                "idf_cosine": round(cosine, 3), "shared_digit_tokens": shared_digits,
                "fact_risk": risks,
                "a_protected": disp.get(a.id, {}).get("reason") == "protected",
                "b_protected": disp.get(b.id, {}).get("reason") == "protected",
            })
            pair_of[a.id] = pid
            pair_of[b.id] = pid

    unresolved: list[dict] = []
    for p in pairs:
        unresolved.append({"kind": "pair", "pair_id": p["pair_id"], "blocks": [p["a"], p["b"]],
                           "fact_risk": p["fact_risk"]})
    retained_ids = set(dedup_of.values())
    for b in paras:
        if b.id in disp:
            continue
        if b.relocation_allowed and b.suggested_reference:
            disp[b.id] = {"action": "relocate_mechanical", "reference": b.suggested_reference}
            continue
        if len(b.text.strip()) < RELOCATE_MIN_CHARS:
            disp[b.id] = {"action": "keep", "reason": "below_min_chars"}
            continue
        if b.id in retained_ids:
            # retained dedup partner: already accounted for mechanically;
            # relocating it would change the D baseline semantics
            disp[b.id] = {"action": "keep", "reason": "retained_dedup_partner"}
            continue
        reasons = []
        if CONDITIONAL_OPENER_RE.match(b.text.strip()):
            reasons.append("conditional_opener")
        if b.id in referenced_by:
            reasons.append("referenced_by_dependent")
        if section_kind.get(b.section) == "normal":
            reasons.append("neutral_heading_movable")
        if section_kind.get(b.section) in ("conditional", "incident"):
            reasons.append("conditional_heading_descriptive")
        if reasons:
            disp[b.id] = {"action": "unresolved_movable", "reasons": reasons,
                          "referenced_by": referenced_by.get(b.id, [])}
            unresolved.append({"kind": "movable", "block": b.id, "reasons": reasons})
        else:
            disp[b.id] = {"action": "keep", "reason": "no_mechanical_basis"}

    # sentence-level accounting (finer segmentation evidence, never an op)
    sentences: dict[str, list[str]] = {b.id: _sentences(b.text) for b in paras}
    return {"blocks": disp, "pairs": pairs, "unresolved": unresolved,
            "dependent": sorted(dependent), "referenced_by": referenced_by,
            "sentences": sentences}

