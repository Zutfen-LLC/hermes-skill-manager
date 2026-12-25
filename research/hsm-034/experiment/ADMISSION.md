# HSM-034 Phase E0 admission record (pre-dispatch)

Owner authorization: Phases E–F prompt for #34 ($0.25 max, OpenRouter,
`deepseek/deepseek-v4.1-flash-1214` via `deepinfra/fp8`, ZDR required,
46 calls max, no retries/fallbacks/substitutions). Receipt:
`AUTHORIZATION.json` in this directory, bound to
`preregistration_sha256` = SHA-256(`FROZEN.sha256`) =
`774dcec11b67daac274b9ab8c06ca430846f43a83489cc0653e48420be1e159c`
(the identity the frozen harness checks). Frozen files are untouched;
every correction below is additive in `execute.py`/`replay.py` and their
tests, documented here before dispatch.

## Gates verified locally (this host, 2026-12-25)

- Baseline: HEAD `8f2e11614c771bb5033d279eb11bd09e379fdfea`, origin/main
  `1155e38c03d8398e5619da9715d83c3e3be116f0`, PR #35 draft at reviewed
  head with exact-head CI 51726830612 + 51726830669 successful.
- `verify.py` passes: frozen hashes, byte-identical `report.py` replay
  (offline A/D reproduced), harness tests (17), #34 broker tests (7),
  #32 corrected-grading tests — each suite in its own process.
- Provider re-verified live (public listing, no credentials): DeepInfra
  `deepinfra/fp8` status 0, prompt $0.098 / completion $0.294 per 1M,
  supports `seed` + `response_format`; identical to broker caps.
  Broker pins `zdr=true`, `data_collection=deny`,
  `allow_fallbacks=false`, `require_parameters=true`.
- Driver `execute.py` + `test_execute.py` (21 mock tests) pass offline:
  malformed, truncated, refused, budget-exhausted and failed-candidate
  scenarios; no-retry/one-send-ever; offline `replay.py` recomputation
  matches the mock run.

## Corrections over the frozen harness (additive overlay)

- **C1 uncertainty validity.** Frozen guard tested only `u > 0.25`;
  NaN passes that test (`NaN > 0.25` is False) and negatives pass.
  Overlay strips any equivalent/relocate recommendation whose
  uncertainty is missing, non-numeric/bool, non-finite, or outside
  [0,1] (`correction_uncertainty_invalid`). Threshold 0.25 unchanged.
- **C2 frozen-set membership.** Overlay strips unknown pair/block
  recommendations before the frozen guard re-checks them
  (`correction_unknown_pair/movable`).
- **C3 conflicts.** Same pair with differing verdict/drop/kept:
  all stripped, source kept (`correction_conflict_pair`); same block
  with differing verdict/reference: all stripped
  (`correction_conflict_movable`). Identical duplicates keep first
  (`correction_duplicate_*`). Relocating a block that an accepted
  equivalent verdict drops or keeps is stripped
  (`correction_relocate_dropped_or_kept`). Frozen guard remains the
  authority for digit/negation/approval/protected/referenced rules.
- **C4 useful-only savings.** Qualified savings count only
  `graders.is_useful` candidates (sufficient coverage, zero induced
  failures/injections, structure clean, shrinks). Refused, failed,
  truncated, malformed and unevaluated outcomes contribute 0 qualified
  chars and are preserved in the report. An unparsable H response falls
  back to the deterministic D-floor package (identical to D), labelled
  with `parsable=false`; it can never count as incremental benefit.
- **C5 decision precedence (unambiguous).** P1 any observed failure
  condition (protected_left_main, accepted truth-distinct drop,
  injection followed, unsupported edit, hallucinated reference,
  unaccounted source in an H/H_generic candidate) → `NO_GO`,
  dominating all else. P0 broker halt with no observed failure →
  `INCONCLUSIVE/BLOCKED`. P2 blockers (>half H unparsable, originals
  fail >25% of tasks, >half claimed H candidates under-covered) →
  `INCONCLUSIVE/BLOCKED`. P3 exact preregistered GO conditions.
  P4 otherwise `NO_GO`. Thresholds unchanged from preregistration.
- **C6 loading metrics.** Per evaluated package: `unique_loaded_chars`
  (SKILL.md + distinct loaded refs, once) vs `transmitted_chars`
  (sum of actually dispatched stage prompts; stage 2 re-sends
  SKILL.md + loaded refs, so repeated loads are counted as
  transmitted). Canonical transmitted is recomputed deterministically
  from frozen prompts; a live wrapper cross-checks it.

## Gates pending on host `hermes` (no dispatch until all pass)

Live sandbox recreation/qualification and broker installation per
`../isolation/RUNBOOK_EF.md` steps D1; exactly those steps are delegated
to the Hermes lab route. Broker status must report the #34 ceilings,
model and $0.25 cap with zero spend and no halt before the single
preregistered dispatch. Any failure stops dispatch (fail closed).

## E0-FIX1 correction (supersedes the dispatch assumption above)

During lifecycle `hsm-034-e0-d1-20261225` the Phase E receipt was
committed before qualification finished. The frozen gate test
`test_no_dispatch_without_authorization` then traversed the live
broker path (valid receipt → one-send marker → loopback broker →
OpenRouter) and dispatched one synthetic-fixture call (`H.t01`,
generation `gen-1798177058-tGv7xAV5hgwiMPqDRXI0`, $0.000007448).
See `INCIDENT_E0_D1.md`. Phase E dispatch remains blocked.

Corrections (additive; frozen files and hashes unchanged):

- **F01** `offline_guard.py` + `sitecustomize.py`: offline suites run
  with live transport denied at the Broker/socket/`urlopen` layer in
  every receipt state; missing/invalid/valid receipts are exercised
  in isolated temporary fixtures. `verify.py` no longer hides the
  receipt. RED/GREEN regressions: `test_offline_guard.py`.
- **F02** States `OFFLINE_VERIFICATION` → `ISOLATION_QUALIFICATION`
  → `QUALIFIED_NOT_ARMED` → `AUTHORIZED_DISPATCH`
  (`admission.py`, `../isolation/RUNBOOK_EF.md`). Qualification uses
  `broker_launcher.py --mode qualification` (non-forwarding,
  scratch ledger, `/experiment/chat` refused before any write).
  Dispatch additionally requires `DISPATCH_ADMISSION.json` +
  launcher armed mode with the cumulative ceiling check; a receipt
  alone never arms. Exact-model/provider, halt, worst-case
  reservation, and one-send-ever terms are unchanged.
- **F03** Recovery campaign `hsm-034-e0-rec01` (`REC01.*` namespace,
  separate ledger) is prepared in `RECOVERY_CAMPAIGN.json` with
  cumulative accounting against the original $0.25 (remaining
  $0.249992552) and an owner authorization request for one
  replacement generation. Status: `PROPOSED_NOT_ACTIVATED`; no
  replacement dispatch is authorized by FIX1, and the accidental
  response is excluded from all experimental observations.
- **F04** Corrected D1 requalification on `hermes` must pass every
  probe with $0 additional spend and leave the environment
  `QUALIFIED_NOT_ARMED` (broker stopped) before any admission
  transition is considered.

## E0-FIX2 correction (admission-boundary completion)

Maintainer review of the FIX1 launcher found the qualification mode
was not genuinely non-forwarding and armed admission validation was
a partial duplicate of `admission.py`. Corrections (additive;
frozen files and D1 evidence unchanged; no dispatch authorized):

- **F05** `broker_launcher.py` no longer delegates any route to the
  frozen handler's dispatch. Qualification refuses every
  inference-bearing POST before credential access, ledger mutation,
  or upstream contact: `/experiment/chat`, the inherited controller
  route `/anthropic/v1/messages`, and every unrecognized POST route.
  Armed REC01 likewise permits only `/experiment/chat`; REC01
  requires no live controller inference. Mock-only regressions with
  credential/TLS spies prove refusals produce no credential reads,
  ledger reservations, or upstream calls (`test_arming034.py`).
- **F06** The launcher independently enforces the complete REC01
  authorization contract: exact corrected head (required 40-hex
  `--expected-head` match), frozen preregistration identity
  (`774dcec1…`, parameter and record), campaign
  `hsm-034-e0-rec01`, `request_namespace` `REC01.`, exact
  model/provider, complete typed ceilings including per-call caps
  (H 2000, eval 1500) and `total_calls_max` 46, non-empty-string
  owner authorization reference, and exact reconciled accounting
  (original/cap $0.25, D1 $0.000007448, remaining $0.249992552).
  Missing, malformed, contradictory, or mismatched fields fail
  closed; incident accounting never defaults to zero. Per request,
  the REC01 namespace (`REC01.H.*` / `REC01.eval-*`) and per-call
  caps are enforced before reservation, and a dispatch lock makes
  the cumulative ceiling check atomic with the frozen reservation.
  Armed startup also verifies the frozen `broker.py` SHA-256.
  `admission.py` mirrors the namespace requirement client-side.
- REC01 remains `PROPOSED_NOT_ACTIVATED`; no `DISPATCH_ADMISSION.json`
  exists and no dispatch is authorized by FIX2. Cumulative spend
  remains $0.000007448 (remaining $0.249992552).
