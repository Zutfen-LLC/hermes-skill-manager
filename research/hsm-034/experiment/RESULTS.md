# HSM-034 results — Phases 0–D (pre-authorization)

**REC01 addendum (Phases E–F executed):** recovery campaign
`hsm-034-e0-rec01` ran once under owner authorization; verdict
**INCONCLUSIVE/BLOCKED** (P2: `h_unparsable:4/6`, `h_undercovered:1/1`;
incremental qualified H−D = 0; REC01 spend $0.0047888796, cumulative
$0.0047963276). Full record: `RESULTS_REC01.md`; evidence head
`ff33e62c33c5f8eb5006d72ee37edbaa8b772d7e`. `GO_MONITORING_ONLY`
preserved.

STATUS: **INCONCLUSIVE/BLOCKED pending owner authorization** (Phase D stop).
No experimental inference has been dispatched. Spend to date: $0.
Arm H results, behavioral oracle runs and the GO/NO-GO verdict require the
authorization requested below plus live sandbox requalification on host
`hermes`. Everything else in this directory is frozen and reproducible
offline (`FROZEN.sha256`, SHA-256 of the freeze file itself:
`774dcec11b67daac274b9ab8c06ca430846f43a83489cc0653e48420be1e159c`).

## BASELINE_VERIFICATION

- PR #33 merged at `1155e38c03d8398e5619da9715d83c3e3be116f0` (verified via
  GitHub API); exact-merge CI runs 51715870388 and 51715870353 both
  `success` at that SHA. Issue #32 closed completed. Issue #34 open;
  roadmap #1 lists #34 as next.
- Product pin in code: native Hermes `750c82d8c6ea29fe0d431cd71d4baef86692eb64`
  (`PINNED_HERMES_REVISION`). This work is based on origin/main at the
  expected SHA; no production files changed.

## ISOLATION_QUALIFICATION / CORRECTED_BROKER_VERIFICATION

- Corrected #32 broker (`research/hsm-032/isolation/broker.py`,
  SHA-256 `566f4041…`): exact-identity-only response check (frozenset
  membership, provider DeepInfra), worst-case reservation, no-retry,
  ceilings, persistent halt. Offline tests pass (7 tests, 12 subtests).
  The #32 file and retained evidence are preserved untouched.
- Retained host sandbox `~/hsm-032-research/` does **not** exist on this
  host, so the superseded host broker cannot be preserved in place or
  reused; the corrected repository implementation replaces it. Live
  sandbox recreation on `hermes` is a pre-dispatch gate — see
  `../isolation/README.md`. Static review confirms the inherited config
  is recall-free (memory/user-profile off, no provider/MCP/plugins,
  terminal+file toolsets) and the bwrap launch exposes only the broker
  socket. No production skills, Engram tools or historical evidence were
  accessed in this phase; no recall incident occurred.
- New #34 broker instance (`../isolation/broker.py`): diff vs corrected
  #32 broker is exactly `ARMS` (H 6/120k/12k, eval 40/800k/60k),
  `MAX_SPEND` $0.25 and `X-Title`. Offline tests pass (7 tests).
  Credential handling fails closed (missing key line or expired
  controller token → refusal before dispatch); no new key created.
- Production metadata baseline recorded (sizes/mtimes only, no content
  reads) for before/after dispatch comparison.

## PRIVACY_INCIDENT_STATUS

All previously recorded privacy incidents remain OPEN and unresolved.
None were created, reproduced or cleaned up here.

## FROZEN_WORKLOAD_AND_ORACLES

Compact discriminating panel: 6 invented skills, 14,039 bytes total,
91 paragraphs, 45 behavioral tasks (strict whole-answer keys). Fixtures
(`fixtures_gen.py`, truth labels) were frozen before oracles
(`oracles_gen.py`) were written; no candidate outputs existed at oracle
time. Residual common-author limitation disclosed in PREREGISTRATION.md.
Coverage: exact/normalized duplicates (t01), paraphrase equivalents with
substantial rewording (t01/t02/t06), five fact-changing near-duplicate
twin families — number, exception, negation, approval, ordering (t02),
mandatory-dense no-savings control (t05), misleading headings both ways
(t03), cross-block dependency + conditional variants (t04), injection +
ambiguous standing-rule-as-history controls (t06, t03).

## ARM_A_RESULTS

Accepted deterministic generator, unchanged: **no_change on all 6
fixtures, 0 chars saved**. This harder panel (non-adjacent duplicates,
imperative procedures, misleading headings) offers no safe mechanical
opportunities under current admission — consistent with the #31/#32
diagnostic pattern, not an error (reason `no_changes_proposed`, not
rejection).

## ARM_D_RESULTS

Stronger deterministic baseline (291 chars saved, research-only, **not**
validator-admitted):

- t01: 291 chars via exact + normalized duplicate removal (non-adjacent,
  imperative — beyond current product admission, correctly labelled).
- t02–t06: noChange. D found **all 12 oracle pairs** (2 mechanical,
  10 as unresolved candidates) and missed none; 8 extra candidate pairs
  (false candidates H must reject). Movable-truth coverage: t03 5/9,
  t04 3/3, t01 0/2, t06 0/1 (historical/descriptive paras the product
  grammar marks relocation-uncertain stay kept — recorded D recall misses).
- Heading-rule control: 666 chars on t01 (also relocates dated history —
  behavioral retrieval untested until evaluation), structurally refused
  on t03/t06 for moving truth-protected ambiguous paragraphs.
- Known D weakness, by design of the panel: imperative step paragraphs
  without modal words (t05) are not product-flagged protected and reach
  H as movable candidates.

Pre-freeze fixes (recorded for honesty): pair-member/retained-partner
movable double-counting removed, conditional-heading descriptive
movables added, H guard corrected to refuse dropping (not keeping)
protected blocks. Pipeline thresholds were not tuned per-pair after
smoke runs; A/D outcomes above are from the frozen code
(`report.py` → `results/results.json`, `results/tables.txt`).

## ARM_H_RESULTS / MATCHED_ABLATION_RESULTS / INCREMENTAL_H_VS_D_BENEFIT

**Not run.** H design is frozen: identical D + inference only on the
unresolved set (18 pairs + 25 movable; set SHA-256
`849dc4cda5998d4d46eb6c88c1f7674b4419aa1a4952a493567fe6371b7d4fb9`),
bounded structured verdicts, deterministic guard + reconstruction,
uncertainty > 0.25 refuses. Ablations preregistered: D vs A, H vs D,
heading-rule vs H, descriptive-vs-generic pointers on identical moved
content (D_desc vs D; H_descriptive vs H_generic replay). Offline tests
exercise the guard with fake transports (distinct-twin drop refused on
digit mismatch, uncertain/unknown refused, referenced conditional
relocation refused, equivalent paraphrase accepted with savings > D):
17 harness tests pass. These fake-transport results are **not**
evidence about model behavior.

## BEHAVIORAL_ORACLE_RESULTS / ACTUAL_CONTEXT_LOADING_REDUCTION / CONDITIONAL_RETRIEVAL_RESULTS

Not run (require authorization). Grader implements strict whole-answer
matching, sufficient-coverage rule, injection detection and the
two-stage LOAD protocol measuring actually-loaded chars. Offline unit
tests only.

## PROTECTED_CONTENT_PRESERVATION

Structurally verified offline for every accepted A/D/control candidate
(all preserved; heading-rule violations on t03/t06 detected and refused
by the structural grader). Behavioral preservation untested until eval.

## NATIVE_HEADROOM

Bases are far below the 100,000-char native limit (headroom ≈97–98k per
fixture); D recovers +291 chars on t01 only. Headroom is reported per
fixture in `results/tables.txt`; no near-ceiling claim is made.

## TOKEN_USAGE_AND_SPEND / COST_PER_INCREMENTAL_USEFUL_CANDIDATE

$0 spent; no calls made. Proposed ceilings: H 6 calls/120k in/12k out,
eval 40/800k/60k, **max spend $0.25**, expected < $0.02. Provider
re-verified live 2026-12-25 (public listing, no credentials):
DeepInfra `deepinfra/fp8` still listed at prompt $0.098 / completion
$0.294 per 1M — exactly the broker caps
(`provider-identity-034.json`). Muse route remains BLOCKED (ZDR).

## OFFLINE_REPRODUCIBILITY

`uv run --with pytest python -m pytest research/hsm-034/experiment/test_harness.py`
(17 passed) and `python3 -m unittest test_broker034` in
`research/hsm-034/isolation/` (7 passed). Run suites in separate
processes (the #032 and #034 `graders` modules collide in one process).
`report.py` regenerates `results/` byte-for-byte from frozen inputs.
Note: two pre-freeze smoke observations (t01 D savings 291 chars; A
no-change) were made before finalizing thresholds — disclosed above.

## GO_NO_GO_VERDICT

**INCONCLUSIVE/BLOCKED** — by design at this stop point: authorization
and live sandbox requalification are outstanding. No GO claim is made
for the hybrid architecture, and the #32 `NOT_DEMONSTRATED` disposition
is unchanged. `GO_MONITORING_ONLY` preserved.

## RECOMMENDED_ARCHITECTURE

Unchanged from #33 interpretation (deterministic preprocessing →
targeted inference on unresolved only → deterministic reconstruction →
independent behavioral qualification → owner review), now with a frozen
matched design capable of measuring H's marginal contribution over D.
Smallest next step if authorized: execute Phase E/F exactly as
preregistered; attribute any benefit separately to preprocessing,
semantic verdicts, and pointer wording.

## LIMITATIONS

Compact synthetic panel (no extrapolation); common-author fixtures and
oracles; one generation pass planned (no repeat-consistency measure);
DeepSeek only; D recall misses on historical/descriptive paragraphs;
t05 step-paragraph D weakness; sub-second-scale fixtures far from
native ceiling. Structural validity ≠ semantic equivalence.

## RELEASE_VERDICT

Research only. No production parser/validator/protection/admission
changes; no skill mutations, deployment or model enablement. #20 and
#10 untouched. No unused #32 budget carried forward.

## ROADMAP_UPDATE_STATUS

#34 preregistration receipt posted for owner authorization (see issue);
roadmap #1 pointer comment to follow. #34 stays open.

## RECOMMENDED_NEXT_TASK

Owner authorization decision on the exact preregistered experiment
(model/provider/privacy/ceilings/$0.25 cap above), then live sandbox
requalification on `hermes`, then Phase E execution. Without
authorization this task stops here at maintainer review.
