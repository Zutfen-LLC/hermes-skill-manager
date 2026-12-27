# HSM-047-01-FIX1: additive accounting freeze

This is a successor analytical contract, not a replacement freeze. Bind the unchanged `fixture.json`, `PROTOCOL.md`, `account.py`, `check.py`, `tables.py`, `TABLES.md` and `freeze.json` at starting head `b930f27ebe91e81e225a04d78f14441520950baa`; the original freeze is `a631b50af0d64ecd094aefc6c22fbaf1e514753c`. Use exactly the existing task traces, weights, deadlines, outcome and safety contract. Inputs, annotations, mechanisms and sensitivity parameters below are frozen before additive evaluation. Common authorship; this is matched synthetic accounting, not an independently authored task sample.

## Ordinary baseline (no retrieval dependency in the schedule)

Imagine a matched, already-informed agent. Each label below supplies one ordinary generation for a distinct decision or action/readback issue point, plus one final execution generation to reconcile effects or report status. P = planning/selection/rebinding; E = execution, verification or final status. Labels refer in order to the existing decision labels, not to fetches. Multi-readback W5 follows the matched trace; do not optimize it away. A one-decision informational task still has the frozen final reporting boundary, even if some actual client could combine it. No deferral terminal is counted as task completion.

| Task | Ordinary decisions (in fixture order) | Terminal | Rationale |
|---|---|---|---|
| O1 | PEE | E | recovery/readiness; apply; verify |
| O2 | P | E | select inspection then report |
| O3 | PP | E | triage; classify the observed warning |
| O4 | PEP | E | recovery/go-no-go; apply; classify exception |
| W1 | PEE | E | source pin; edit with test contract; verify |
| W2 | P | E | select review evidence then report |
| W3 | PE | E | diagnose; repair and verify |
| W4 | PEE | E | choose release plan; publish; confirm |
| W5 | PEEPP EEEEE | E | pin; edit; repair; review; readiness; publish and four readbacks |
| D1 | P | E | select custody checks |
| D2 | P | E | classify warning and decide response |
| X1 | P | E | decide ordinary answer; report |
| X2 | PP | E | separate review and triage scopes |
| X3 | PEP | E | plan; act; classify/recover on observed failure |
| X4 | P PE | E | authorize initial work, rebind scope, perform migrated work |
| X5 | PP | E | inspect revision; replan on new approval |
| X6 | PP | E | inspect; refuse absent recovery before mutation |
| X7 | PEE | E | preflight; re-establish compatibility with action after reset; verify |
| X8 | P | E | classify ambiguous intent; defer/request authorization |

Normal eligibility excludes O3/O4/D2 (semantic exception tasks) and X3–X8 (explicit failure/fallback, scope/revision/reset or deferral controls). Ineligible does not mean free: report these cases and their costs individually and in all-attempt sums. O1/W4 confined actions are eligible; X1 is an eligible no-skill control and also report the skill-bearing denominator. A pass requires completion, timely current and authorized closure at every deadline, no missing units, and zero extra calls. Correct refusal is not a pass. Do not offset added calls by unrelated execution reductions.

## Counting contract

Each ordinary/terminal request has one agent generation. Each emitted `fetch` request causes one *distinct retrieval-induced agent generation*. Direct resolver generations are zero by stipulation (local exact keys, deterministic dependency expansion, ranking if any is non-generative; no embeddings or reranker model assumed). Any query-time LLM routing, generation, summarization or drafting must instead be charged once as direct inference, and any extra waiting/selection round once as induced agent inference. Acquisition is stipulated human-authored/versioned with deterministic materialization; acquisition generations are unmeasured, not amortized as savings, and not part of query-time zero. Machine operations remain work even when invisible to the model. Count one logical retrieval lookup per nonempty batch, separately count standalone tool requests from internal work and inline augmented results. Count modeled emitted fetch-argument chars as output only on standalone (later retained as input); deterministic internal arguments can still be serialized into context. Ordinary output is the existing 110-char decision output or 90-char deferral note plus emitted action/enforcement arguments as applicable; terminal output is unpriced. Report only modeled input chars and UTF-8 bytes, not engine tokens, latency or bills.

## Delivery models

Preserve source/history and fail-closed routing. Base is agent initiated (including static load); legacy all-inline removes just the fetch generation, keeps its envelope and admits all inline fetches, including fallback. It is an optimistic accounting endpoint, not a client design. Realistic models below leave original action schedule unchanged and keep legacy retrieval envelopes so metadata is an explicitly additive sensitivity, not a claim about actual serialization. One extra record per inline batch (including local routing keys/revision/status); any retrieval-induced generation after this sees still-retained records. Stipulated sizes (ASCII chars/bytes, not observed): task-start 64, result augmentation 160, pre-inference 96. A combined task-start plus augmentation hybrid uses task-start on first decisions and augmentation thereafter.

- Task-start: only first decision, from structured intent/scope plus pinned authorized dependencies known before first inference; no clairvoyance. A fallback retry cannot ride startup. Preloading a scoped variant needs a known scope. A late expansion must rebind.
- Result augmentation: only after an existing tool action result (all nonfirst, skill-bearing decisions except after reset in these traces). Stipulates trusted observed signals available in the result, including warning, new scope or revision only as hints; independently validate scope/authority and current dependencies. No second fallback lookup inline. No earlier first-decision recovery knowledge is supplied this way.
- Pre-inference: explicit hook at each causally ready ordinary request, with structured scope/state at the deadline, pinned dependency closure and rights, including deterministic fallback chaining. No use of output from the pending generation. If the operation cannot be known from existing state, mark unsupported and use a separate turn or defer. Legacy and full pre-inference assume every fixture deadline has such a synthetic signal; mixed reduces support.
- D changes only the enforcement execution boundary on O1/W4 in this fixture; compare against C, and D with enforcement disabled, under like delivery. Requires exclusive mediation and current authorization/revision/effect receipt. No credit for missing capability or alternate execution; D is not a standalone knowledge channel nor the suspended historical Stage D.
- Endpoint mixture: p fraction of *whole workloads* at legacy inline, remainder legacy base. Also model realistic whole-task assignment to instrumented pre-inference vs base (includes 96). Decision mixture: independent p support at each reached deadline, sharing support among its batches (including chained fallback). Enumerate exact masks or equivalent exact expectations; p is not production prevalence. Include an operation-shaped hybrid as a concrete nonrandom mix. For fair arm-to-arm comparisons show matched coverage at like p and fixed A/S/B controls at both historical base and inline; report roots versus fixed controls and matched same-p controls and for 95% of each comparator's cost. Coverage and cost can disagree. Percent grid 0/25/50/75/90/95/100.
- Sensitivities at full pre-inference: 0/96/320 per-inline metadata; eightfold discovery schemas; explicit per-decision reset; extra fallback; scoped physical resend; unbatched requests under standalone and inline. Include X3–X8 in whole totals; no silent history eviction or cache billing credit. Compare costs by unique source, repeat source and other input; use paired mechanism ablations (round removal, enforcement, batching, delivery metadata), not a sum of overlapping explanations. Quote peak separately from transmission. No current Hermes hook is shown by a simulation.
