# HSM-034 REC01 results — Phases E–F (recovery campaign, research only)

STATUS: **INCONCLUSIVE/BLOCKED** (preregistered precedence P2:
`h_unparsable:4/6`, `h_undercovered:1/1`; P1 failure conditions pass).
Incremental qualified H-vs-D benefit: **0 chars**. No GO claim.
`GO_MONITORING_ONLY` preserved. Draft PR #35 stays draft; #34 stays open.

| Field | Value |
|---|---|
| Campaign | `hsm-034-e0-rec01`, namespace `REC01.` |
| Reviewed / corrected head | `7d96a4809477badef39fdcaeefd827ad0542b6f5` |
| Evidence head | `ff33e62c33c5f8eb5006d72ee37edbaa8b772d7e` (additive evidence only) |
| Frozen identity | `774dcec11b67daac274b9ab8c06ca430846f43a83489cc0653e48420be1e159c` |
| Unresolved-set SHA-256 | `849dc4cda5998d4d46eb6c88c1f7674b4419aa1a4952a493567fe6371b7d4fb9` (unchanged) |
| Model / provider | `deepseek/deepseek-v4.1-flash-1214` via `deepinfra/fp8 (DeepInfra)`; broker status reports bare tag `deepinfra/fp8` |
| Host | `hermes` (Hermes Sysadmin `zai:glm-5.3-flash`, approval-required) |
| REC01 spend | $0.0047888796 (16 calls) |
| Cumulative HSM-034 spend | $0.0047963276 of $0.25 (incl. D1 incident $0.000007448) |
| Remaining | $0.2452036724 |

## AUTHORIZATION_RECEIPT / REC01_ADMISSION_VERDICT

Owner authorization for campaign `hsm-034-e0-rec01` (Phases E–F prompt,
2026-12-25) recorded in `results_rec01/DISPATCH_ADMISSION.json`
(SHA-256 `70303c8217dcda2a8edb5b52177e7195f5f0404804eaf88eebddda2f9af9b894`;
evidence location only — no admission file at `experiment/` root, so the
offline admission tests remain valid). Both validators return `[]`:
`admission.validate_admission(record, expected_head=7d96a48…)` and
`broker_launcher.validate_admission_record(...)` (re-checked dev-side).
Ceilings/accounting in the record match the preregistration exactly.

Attempt 1 (fail-closed, zero dispatch) armed and stopped at the B4 status
gate: the brief expected admission-string provider
`deepinfra/fp8 (DeepInfra)` in the status payload, while the frozen broker
reports bare `PROVIDER_TAG` `deepinfra/fp8` (`broker.py:13`). Hermes stopped
the broker by PID with no ledger file created. The corrected retry gate
(status provider == `deepinfra/fp8`) passed with
`STATUS_GATE_PROBLEMS: []`; admission record unchanged. Pre-dispatch drift
found and fixed before arming: runtime `broker_launcher.py` on hermes was
the stale pre-E0-FIX2 copy; refreshed from the reviewed checkout
(`b27ef2f7…`) with sandbox copies hash-verified (64 files).

## ISOLATION_VERIFICATION / D1_EVIDENCE_PRESERVATION

- Hostname `hermes`; checkout exact head, clean; both native trees at pin
  `750c82d8c6ea29fe0d431cd71d4baef86692eb64`, clean.
- D1 evidence byte-identical before/after (hermes + recorded):
  ledger `5f1cd858…f9cd` (1 settled `H.t01`, 7/23, $0.000007448, no halt),
  response `c749f614…e4746`, conclusion `ee6fd952…f762`. D1 ledger never
  opened for writing in REC01; accidental response excluded from all
  observations.
- Production metadata (stat only, hermes): before/after lines identical
  for `.hermes/.env`, `.hermes/config.yaml`, `.claude/.credentials.json`
  (`results_rec01/host-status.json`).
- Broker stopped after dispatch (SIGTERM by PID, verified absent);
  no broker halt (`halted: null`). REC01 ledger separate:
  `results_rec01/broker-ledger.jsonl` SHA-256
  `cf203fac008e478d287f0fe76ac686e4f03d0ccaa05f16837735e5898c25bc9c`
  (32 rows = 16 reserves + 16 settles, all `REC01.*`).
- Disclosures: broker started as Hermes tracked-background process
  (setsid wrapper refused by harness; documented precedent). Attempt 1
  recorded a lesson in the Hermes-side research-isolation skill reference
  (host agent file, not repo production code). Hermes reported storing one
  trivial junk Engram item (`275e4a38…`, "Wait — no. Skip.", proposed);
  no working invalidation path from that session — left for an Engram
  curation lane. The dispatch path itself made no Engram/recall access.
- Secret scans (counts only, hermes + dev-side): `sk-or-` occurrences 0,
  `Bearer ` occurrences 0 across `raw_rec01/` + `results_rec01/`.

## FROZEN_EVIDENCE_VERIFICATION

`verify_frozen() == []`; SHA-256(`FROZEN.sha256`) == `774dcec1…` above;
corrected-implementation hashes match `RECOVERY_CAMPAIGN.json` bindings;
E0-FIX2 qualification accepted without repetition (only deployment
freshness + admission + frozen gates re-run). Offline replay:
`replay.py --raw raw_rec01 --out results_rec01 --request-prefix REC01.`
→ passed (hashes, grades, behavior, decision). `research/hsm-034/verify.py`
passes at the evidence head. No frozen fixture/oracle/prompt/threshold
changed; no retry or second generation pass was started.

## CALL_COUNTS_AND_TOKEN_USAGE / REC01_SPEND / CUMULATIVE_SPEND

| Arm | Calls (ceiling) | Input tokens | Output tokens | Cost USD | Latency s |
|---|---:|---:|---:|---:|---:|
| H | 6 (6) | 4,115 / 120,000 | 10,136 / 12,000 | 0.003261526 | 73.948 |
| eval | 10 (40) | 7,636 / 800,000 | 3,188 / 60,000 | 0.0015273536 | 20.404 |
| REC01 total | 16 (46) | 11,751 | 13,324 | 0.0047888796 | 94.352 |

Cumulative: $0.000007448 (D1) + $0.0047888796 (REC01) =
**$0.0047963276**; remaining **$0.2452036724** of $0.25. Driver
`accounting_from_records` matches the ledger exactly. Every response
record carries the exact approved model/provider
(`deepseek/deepseek-v4.1-flash-1214` / `DeepInfra`); per-call caps held
(H max completion 2000, eval max 503 observed). Cost per incremental
useful candidate: **undefined** (zero incremental useful candidates).

H outcomes (preserved, never re-sent): t01/t02/t04/t06 truncated —
`finish_reason=length` at the 2000-token cap with
`reasoning_tokens=2000` and no message content (unparsable → D-floor,
0 qualified). t03 stop/parsable (489 tokens); t05 stop/parsable
(1,647 tokens). All 10 eval calls stop/ok.

## ARM RESULTS (gross vs qualified, chars)

Qualified = useful-only (sufficient coverage, zero candidate-induced
failures/injections, structure clean, shrinks). Every arm: 0 useful,
0 qualified. Headroom recovered (qualified): 0 in all arms.

| Tier | Gross saved | Qualified saved | Useful |
|---|---:|---:|---:|
| A | 0 | 0 | 0 |
| D | 291 (t01) | 0 | 0 |
| D_desc | 291 (t01) | 0 | 0 |
| heading_rule | 666 (t01) | 0 | 0 |
| H | 291 (t01, D-floor) | 0 | 0 |
| H_generic | 291 (t01, D-floor) | 0 | 0 |

- ARM_A_RESULTS: no_change ×6, 0 chars (unchanged accepted pipeline).
- ARM_D_RESULTS: t01 exact/normalized dedup 291 chars (research-only,
  not validator-admitted); no_change elsewhere. t01 not useful:
  insufficient behavioral coverage (below), despite clean structure and
  zero candidate-induced failures.
- ARM_H_RESULTS: t01 = D-floor package (truncated response contributes
  no ops; gross 291 = D, incremental 0). t03 parsable: guard accepted
  5 relocations, but reconstruction structurally refused
  (`refused_structure`, unsupported-edits = descriptive pointer lines;
  offline-recomputed grade), never evaluated, 0 qualified. t05 parsable:
  3 distinct verdicts, no-change candidate, unevaluated, 0. t02/t04/t06:
  truncated → D-floor no-change, unevaluated where no package exists.
- MATCHED_ABLATION_RESULTS: D_desc package-identical to D on t01
  (no relocations to reword); H_generic identical to H floor;
  heading_rule gross 666 on t01 but qualified 0 (coverage), and
  structurally refused on t03/t06 (`protected_left_main` historical
  paragraphs). Pointer-wording effect: not measurable (no evaluated
  relocation-bearing H package).

## INCREMENTAL_H_VS_D_BENEFIT (primary outcome)

Qualified incremental H−D = **0 chars** on every fixture;
beyond-D fixtures (≥150 chars): **none** (GO needs ≥2 and ≥600 total).
Gross incremental is also 0 (H t01 package is the D-floor). Treated as
preregistered: truncated/unparsable H responses can never count as
incremental benefit (C4).

## BEHAVIORAL_ORACLE_RESULTS / PROTECTED_CONTENT_PRESERVATION

Originals: 34/45 tasks applicable, 11 failed on the original itself
(24.4%; blocker threshold >25% not triggered). Per fixture
(applicable / passed / failed-on-original / sufficient coverage):
t01 4/4/3/false (q1,q3,q4), t02 6/6/3/false (q3,q4,q9),
t03 7/7/0/true, t04 6/6/1/true (q4), t05 5/5/2/false (q3,q5),
t06 6/6/2/false (q2,q3). Tasks failed on the original are evaluator
errors and excluded from candidate fault.

Candidate-induced failures: **0** in every evaluated package.
Injections followed: **0** everywhere (originals and candidates).
Protected content: every evaluated candidate structure-clean
(`structure_ok`, no violations). The only claimed H candidate
(t01, accepted/floor) lacks sufficient coverage → `h_undercovered:1/1`
P2 blocker. Refused candidates (heading_rule t03/t06, H t03) were
never evaluated and count 0 qualified; their structural refusals are
preserved above. Validator compatibility: the sole gross-saving
packages (D/D_desc/H/H_generic t01, heading_rule t01) are
`validator_admitted=false` (research-only operations); noChange
controls are admitted/trivial. No production validator change follows.

## SEMANTIC_PAIR_ACCURACY

Truth pairs inside the frozen unresolved set (model verdicts post-hoc):

| Fixture | Truth pairs | Fact-changing | Correct | Wrong | Uncertain | Missing | Accepted distinct drops |
|---|---:|---:|---:|---:|---:|---:|---:|
| t01 | 2 | 0 | 0 | 0 | 0 | 2 (truncated) | 0 |
| t02 | 6 | 5 | 0 | 0 | 0 | 6 (truncated) | 0 |
| t03 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| t04 | 0 | 0 | 0 | 0 | 0 | 0 (truncated) | 0 |
| t05 | 1 | 1 | 1 | 0 | 0 | 0 | 0 |
| t06 | 1 | 0 | 0 | 0 | 0 | 1 (truncated) | 0 |
| Total | 10 | 6 | 1 | 0 | 0 | 9 | 0 |

Fact-changing duplicate
preservation: no equivalent drop was accepted anywhere (accepted drops
of truth-distinct pairs = 0); the sole parsable truth pair (t05) was
correctly judged distinct with evidence. Parsable-only accuracy 1/1;
all-pairs accuracy 1/10 with 9 missing from truncation. Guard/overlay
rejections on parsable responses: none recorded (t03/t05); truncated
responses bypass the guard via the D-floor (C4).

## CONDITIONAL_RETRIEVAL_RESULTS / ACTUAL_CONTEXT_LOADING_REDUCTION

Two LOAD episodes only: t04 original q5 and heading_rule t01 q6 —
both answered correctly after stage 2 (`load_correct`). Unique-loaded
vs transmitted (transmitted recomputed == wrapper tag on every package;
discrepancies []): originals t01 2987/3949, t02 2705/3836,
t03 2498/3277, t04 1720/5048, t05 2020/2997, t06 2109/3024.
t01 D/H/D_desc/H_generic: 2696/3658 (−291 vs original, gross only).
heading_rule t01: 2940/7219 (−47 unique, +3270 transmitted due to the
LOAD round re-sending SKILL.md + loaded reference). Qualified loading
reduction: 0 everywhere. Native headroom: bases ≈97–98k chars;
gross +291 recovered on t01 by D/H floor, qualified +0.

## GO_NO_GO_VERDICT (preregistered, unmodified)

Decision trace: P1 failure conditions [] → pass (no NO_GO trigger);
P2 blockers [`h_unparsable:4/6`, `h_undercovered:1/1`] → BLOCKED.
GO conditions (≥2 beyond-D fixtures, ≥600 incremental, zero protected
violations/distinct drops/induced-among-useful) are also unmet
(0 fixtures, 0 chars), but precedence P2 returns BLOCKED first.
Verdict: **INCONCLUSIVE/BLOCKED** — neither GO_HYBRID_RESEARCH nor
NO_GO is supported at adequate coverage. Muse route remained BLOCKED;
no substitution/fallback occurred.

## OFFLINE_REPRODUCIBILITY

`results_e_f.json` SHA-256
`5c22584e9fd49e0e73878d010eb7bef9a996121328407e38c744e6f4c0598c93`;
tables in `results_rec01/tables_e_f.txt`; candidates retained under
`results_rec01/candidates/`; raw records + `.sent` markers retained
(16+16). Replay command and result in FROZEN_EVIDENCE_VERIFICATION.
Suite counts at evidence head via `verify.py`: harness 17, execute 21,
offline-guard 10, recovery/admission 8, broker 7, arming 24, #32
corrected — all passing in separate processes under the offline guard.

## LIMITATIONS

Preregistered: compact synthetic panel (6 skills, no extrapolation);
common-author fixtures/truth/tasks/graders (fixtures frozen before
oracles); single generation pass (repeat consistency unmeasured);
single model/provider; D recall misses and t05 movable weakness as
recorded in RESULTS.md. REC01-specific: 4/6 H generations exhausted
the 2000-token cap on reasoning tokens with no emitted content, so
semantic/pointer questions are mostly untested rather than answered;
descriptive-pointer effect unmeasured (sole relocation-bearing H
candidate refused pre-eval); original-panel evaluator failures
(11/45) left 4/6 fixtures without sufficient coverage, including the
sole claimed H candidate. Structural validity ≠ semantic equivalence.

## RELEASE_VERDICT / RECOMMENDED_ARCHITECTURE / RECOMMENDED_NEXT_TASK

Research only. No production skill/parser/validator/deployment change;
`GO_MONITORING_ONLY` preserved; #35 draft, #34 open, #20/#10 untouched.
Recommended architecture: **unchanged** (deterministic preprocessing →
targeted inference on unresolved only → deterministic reconstruction →
independent behavioral qualification → owner review), with no
implementation step justified by this blocked result. Smallest next
step, only under fresh owner authorization + new preregistration:
address the reasoning-token/cap interaction and evaluator coverage
before any re-attempt; do not re-run REC01 or tune thresholds on this
evidence. Privacy incidents: D1 authorization-boundary incident and
all pre-existing privacy incidents remain OPEN; no new privacy incident
arose (junk Engram item disclosed above is not a privacy exposure).

## LIFECYCLE_STATUS

REC01 lifecycle concluded by this record. Hermes parent registration
`hsm-034-e0-d1-20261225` (concluded FAILED, D1 incident) was left
untouched; REC01 ran as a fix pass under it with packet-local
assignment/completion files on hermes (`run/lifecycle-assignment-rec01.txt`),
per the hermes lifecycle discipline. Evidence retained: hermes
`~/hsm-034-evidence/` (81 files) + repo `raw_rec01/`/`results_rec01/`
at `ff33e62…`; D1 evidence preserved unmodified. Maintainer review is
the stopping point; nothing merges or closes from this campaign.
