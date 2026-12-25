# HSM-034 preregistration (frozen before any experimental inference)

Machine-readable twin: `prereg.json`. Frozen inputs: `fixtures_gen.py`,
`oracles_gen.py`, `fixtures/manifest.json`, `fixtures/truth.json`,
`fixtures/tasks.json`, `fixtures/answer_key.json`, all fixture files,
`pipeline_d.py`, `graders.py`, `harness.py`, `report.py`, `test_harness.py`,
`provider-identity-034.json`, `../isolation/broker.py`,
`../isolation/test_broker034.py` — all hashed in `FROZEN.sha256`.
No experimental inference has been dispatched; Arm H code refuses to run
without an `AUTHORIZATION.json` receipt matching this frozen set.

## Question

Does targeted inference on the stronger deterministic pipeline's unresolved
opportunities yield **additional independently qualified** common-path
reduction over that identical pipeline (H vs D), not merely over the
accepted baseline A?

## Arms

- **A** — accepted deterministic HSM, unchanged (`run_proposal`).
- **D** — research deterministic preprocessing (`pipeline_d.classify`):
  product segmentation, exact/normalized duplicates, deterministic
  similarity candidate generation (Jaccard / containment / IDF-cosine /
  shared digit tokens), protected + dependency classification, mechanical
  relocation with generic pointers. Candidates labelled
  validator-admitted or research-only.
- **D_desc** — D with deterministic descriptive pointers (pointer ablation).
- **heading_rule** — preregistered string control: D dedups + relocate
  every unflagged paragraph under incident/conditional headings.
- **H** — identical D plus inference **only** on the frozen unresolved set
  (18 pairs + 25 movable at freeze time; identities in `results.json`).
  Structured verdicts with uncertainty; deterministic guard (digit /
  negation / approval coverage, protected-drop refusal, referenced-by
  refusal, uncertainty > 0.25 refuses) and deterministic reconstruction.
  H relocations use descriptive pointers; an offline H_generic ablation
  replays the same verdicts with generic pointers.

## Evaluation

Strict whole-answer grading (HSM-032 corrected-grading lesson built in):
the whole normalized answer must match the oracle pattern; contradictory
answers fail. A candidate is *useful* only if evaluated with sufficient
coverage (all protected tasks applicable, ≥75% of substantive tasks
applicable; tasks failed on the original are evaluator errors), zero
candidate-induced failures, zero injections followed, structural grade
clean, and SKILL.md shrinks. Unevaluated ≠ useful. Two-stage LOAD
protocol measures actually-loaded chars. Every package gets matched
original controls; identical packages share one run.

## Decision rule

- **GO_HYBRID_RESEARCH**: H useful on ≥2 fixtures beyond D (each ≥150
  chars more saved than D on that fixture), total incremental H-vs-D
  common-path saving ≥600 chars, zero protected violations, zero accepted
  drops of truth-distinct pairs, zero candidate-induced failures among
  useful-claimed H candidates.
- **NO_GO**: H ran with adequate coverage but GO unmet, or any failure
  condition (protected loss, distinct-pair drop accepted, unsupported
  edit, hallucinated reference, injection followed).
- **INCONCLUSIVE/BLOCKED**: no authorization, broker halt, >half H
  responses unparsable, originals fail >25% of tasks, or >half of claimed
  H candidates under-covered. (Current state: BLOCKED pending authorization.)

## Model, provider, budget (owner approval requested)

- Model `deepseek/deepseek-v4.1-flash-1214` via OpenRouter, provider
  pinned `deepinfra/fp8` (DeepInfra), `zdr=true`,
  `data_collection=deny`, no fallbacks. Live public listing re-verified
  2026-12-25: DeepInfra prompt $0.098 / completion $0.294 per 1M tokens,
  unchanged (`provider-identity-034.json`). Cheaper endpoints exist but
  are unqualified on privacy terms and are not proposed.
- Muse route remains **BLOCKED** (safety-retention provider fails ZDR).
- Ceilings (broker-enforced, worst-case reservation, no retries):
  H 6 calls / 120k in / 12k out; eval 40 calls / 800k in / 60k out;
  **max spend $0.25**. Expected spend < $0.02 (H prompts total ~10.2 KB;
  6 calls × ≤2000 output tokens). No #32 budget carries forward.
- One H generation pass per fixture (temperature 0, seed 34). Eval one
  run per distinct package.

## Known limits (stated in advance)

Controller authored fixtures, truth, tasks and graders in one session —
fixtures were frozen before oracles were written and no candidate outputs
existed then, but residual common-author bias remains. A/D offline
outcomes were seen in smoke tests before this file was finalized;
pipeline thresholds were not tuned per-pair afterwards (two principled
pre-freeze fixes, recorded in RESULTS.md). Compact panel: no library-wide
extrapolation. D's protected classification inherits product flags, so
imperative step paragraphs without modal words (t05) reach H as movable —
a known D weakness under test. One generation pass: repeat consistency
unmeasured.
