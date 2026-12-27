# HSM-047-01-FIX1: zero-additional-inference assessment

**Decision: retain scoped static as the reference and `GO_MONITORING_ONLY`.** The original conclusion against implementing C/D still holds; its base-turn economics do not rule out C/D under timely, deterministic inline delivery. Demonstrating that delivery boundary—not a new candidate, runtime probe, or model call—is the next gate. Stage D remains suspended, no C4, all privacy and authorization incidents remain open.

This is the additive response to the updated [HSM #47](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/47) and [Engram #730](https://github.com/Zutfen-LLC/engram/issues/730). The original [assessment](README.md), [results](TABLES.md) and freeze `a631b50af0d64ecd094aefc6c22fbaf1e514753c` are preserved. Definitions and ordinary schedules were committed before expanded calculations at `1f8350d4d91e4e738f957b0502e0d10b79e70a48`; see [additive protocol](FIX1-PROTOCOL.md), [inputs](fix1_inputs.json) and [generated tables](FIX1-TABLES.md). All costs below are input characters unless stated. They are deterministic synthetic lengths, not measured tokens, latency, billing, efficacy or client availability.

## Matched baseline and zero counts

The already-informed counterfactual needs 47 ordinary decision and 19 terminal generations per arm (28 planning, 38 execution/verification/reporting). The per-task baseline and every decision's excess generation vector are published. Direct resolver calls are zero **by design**, not by measurement: fixed local routing/dependency closure has no generative query, embedding or reranking stage. A hidden model call would invalidate zero and must be charged directly; its separate agent continuation must also be counted if it adds a generation. There is no subtraction for a faster unrelated execution path. Established instructions are stipulated human-authored and versioned, with deterministic acquisition/materialization; acquisition-time inference if present would be separately unmeasured and is not a query-time savings credit.

In A/B/C/D/S order, standard retrieval adds **22/28/38/38/24** agent calls, giving **88/94/104/104/90** total. It passes 1/10 eligible normal tasks (only X1, the no-skill control), 0/9 skill-bearing normal, and 1/19 overall for every arm. Full legacy or instrumented pre-inference adds zero for all arms (66 total); passes 10/10 normal and 9/9 skill-bearing normal, but only **17/19** overall. X6 lacks current mandatory pre-mutation recovery material; X8 has no publication authority. Both defer even when they use no additional inference. O3/O4/D2 warning paths and X3–X8 failure/scope/revision/reset/deferral controls are not normal; all costs stay included. X3 and X5 incur full-original fallback in B/C/D and admit only after current closure; their modeled fallback can be zero-call only with deterministic pre-deadline chaining. Neither stale retained bytes nor a late successful read earns credit.

A logical lookup is different from a tool request in the model loop: in the full-inline endpoints all 22/28/38/38/24 lookups still take place, but none forces a standalone request/generation. They are internal fetch work or augmentation of an existing result, not free CPU/I/O. Standard fetch arguments account for 1,870/2,940/5,320/5,320/2,280 modeled output characters; after serialization these also contribute to later input. Instrumented pre-inference adds 6,720/7,968/13,152/13,152/7,104 input characters to already-required requests versus legacy inline, with zero additional output generation. Under matched schedule D adds 160 modeled ordinary output characters compared with C (action argument delta); no final output price or tokenizer is modeled.

## Delivery comparison and capabilities

| Channel | What must be true before use | Result in the fixture |
| --- | --- | --- |
| Agent-initiated | The model requests a lookup and resumes after its result; current closure checked before the governed decision. | Baseline round counts above; retrieval failure/late discovery can still force fallback or deferral. |
| Task-start preloading | Structured task intent and authorized scope known before first inference; feed the approved pinned closure into the first request. | Additional calls 4/10/20/20/6. Passes 9/9/4/4/9 of 10 normal and 14/10/5/5/12 of 19 overall. Later decisions cannot depend on knowing the future at task start. |
| Existing tool-result augmentation | A result is already required; a trusted observation identifies context in time for the *next* ordinary request. Distinguish observed state from a grant; confirm revision, scope and provenance. | Adds 19/21/21/21/19 calls; first decisions still need standalone retrieval, and a reset removes the augmentation channel this model assumes. 1/10 normal and 1/19 overall. |
| Pre-inference context injection | A hook before the relevant request receives explicit, causally available typed operation/phase/scope state, validates authority and current transitive closure, and can chain a bounded deterministic fallback before serialization. | With 96 characters per batch, A/B/C/D/S = 977,410 / 790,398 / 787,607 / 785,777 / 847,154. B/C/D save 6.70% / 7.03% / 7.25% vs matched S, and 19.13% / 19.42% / 19.61% vs matched A. |
| Deterministic execution | An exclusive enforcement boundary can bind the effect, authorization, version and verified receipt; planning and interpretive evidence stay visible. | D delegates exact check mechanics at just O1/W4. It does not eliminate any of the 66 ordinary generations. Missing capability and alternate paths get no credit. |
| Mixed startup + augmentation | Both hooks exist where applicable, but reset or retry can still force a separate turn. | 1/3/3/3/1 additional calls, 10/10 normal and 16/14/14/14/16 overall. D saves 3.68% vs S (16.47% vs A), below 5% vs S despite meeting normal-path zero. |

These are modeled capabilities, not statements of current Hermes support. An agent-generated tool call is not evidence that the resolver ran before the same agent decision; pre-tool veto is not pre-inference delivery and is not exclusive mediation. An injected revision or hint must not grant access by itself. Scope expansion needs renewed authority and dependency validation, not optimistic inheritance. O1's first decision needs recovery readiness already present; the successful action receipt cannot supply it retrospectively. A task already known to need no skill carries neither retrieval schema nor fetch work.

The original inline-batch counts reconcile byte-for-byte at the input ledger level: **A 970,690; B 782,430; C 774,455; D 772,625; S 840,050**. Relative to matched A, B/C/D/S save 19.39%/20.22%/20.40%/13.46%; relative to matched S, B/C/D save 6.86%/7.81%/8.03%. D's marginal legacy gain over B is only 9,805 characters (**1.25%**), distinct from 67,425 (**8.03%**) over S. With 96-character metadata D's marginal B gain falls to 4,621 (**0.58%**), against 61,377 (**7.25%**) over S. The generated tables preserve both units and both comparators even when rankings differ by UTF-8 width.

## Partial support and break-even

The generated tables sweep 0/25/50/75/90/95/100% for all five arms. A workload endpoint mix puts all retrieval in one arm's task on one delivery path; the per-decision mix instead gives every reached lookup-bearing decision its own support draw, grouping its retry chain. A task requiring *k* such decisions clears zero with probability *pᵏ* (unless it cannot complete). Earlier metadata is retained even when a later decision needs a new request: the decision mix has a cross-term, and is not an interpolation of endpoint costs. The same aggregate expected number of extra calls can conceal materially different task passes. At 50% coverage, D gives 9/19 expected zero passes in the instrumented whole-task mix vs 5.641/19 in the decision mix, with 19 expected extra calls in both. At 95%, D gives 16.2/19 vs 15.417/19, and still has 1.9 expected extra calls. Under the decision mix at 95%, D passes 9.098/10 eligible normal in expectation, not 10/10. The operation-shaped hybrid above shows why an actual capability map matters more than any random percentage.

**Decision-mix character parity / 5% screen (coverage):**

| Arm vs comparator | Fixed historical base comparator | Fixed legacy-inline comparator | Matched decision coverage |
| --- | --- | --- | --- |
| C vs full static | already below / 5.28% | 25.87% / 45.64% | already below / 8.49% |
| D vs full static | already below / 5.28% | 25.71% / 45.33% | already below / 8.46% |
| B vs scoped static | already below / 18.93% | 66.71% / 94.88% | already below / 66.25% |
| C vs scoped static | 30.67% / 50.18% | 78.90% / 95.81% | 56.15% / 87.91% |
| D vs scoped static | 30.47% / 49.84% | 78.33% / 95.11% | 55.43% / 86.80% |
| C vs modular B | 38.80% / 57.87% | never / never | 97.20% / never |
| D vs modular B | 38.54% / 57.47% | never / never | 95.45% / never |

These are input-character thresholds, **not** zero-call thresholds. Byte roots and both endpoint-mix variants are in the tables. For D vs matched scoped static, frictionless whole-workload parity / screen is 52.66% / 82.87%, versus 55.43% / 86.80% in the instrumented decision mix. Fixed base S is a visibly weaker economic control than matched S. Full-static-only comparison would favor designs that lose to scoped static or modular. At the 95% grid point with decision-level support, matched B still costs less than both C and D.

## What causes the savings, and when they reverse

- **Fewer inference rounds dominates the delivery reversal.** Removing fetch rounds alone removes 104,010/156,550/259,370/261,310/118,880 characters from A/B/C/D/S. This includes fixed envelopes, retained history, repeated source text and discovery, not just the lookup payload. In standalone C selects 5,000 fewer unique source characters than B yet transmits 94,845 more; eliminating the induced rounds reverses that. Round removal and fewer retransmissions on those rounds are overlapping explanations, not additive savings.
- **Less unique information and fewer repeats explain much of B vs static.** In legacy-inline B vs S, 26,550 fewer unique and 40,170 fewer repeated source characters are partially offset by 9,100 more retrieval overhead, yielding 57,620 fewer input characters. With instrumented C vs B, 5,000 fewer unique and 35,500 fewer repeated characters are offset by 37,709 extra retrieval/metadata characters, leaving just 2,791. Lower instantaneous context does not imply lower total transmission: instrumented worst peak is 30,483 for B, 26,728 for C/D, and 19,667 for S. Long history (W5), fallback duplicate text and stale revisions are charged; no automatic pruning, cache or billing effect is assumed. The original warm/cold replay remains separate historical sensitivity.
- **Deterministic execution is a capability, not the primary economy.** Under instrumented inline, switching confinement on in D saves 5,070 over D with enforcement disabled; its net margin vs C is only 1,830 after enforcing D's schemas, larger arguments/results and unsupported-path costs. D's two admitted substitutions remove 1,950 unique and 3,900 repeated source characters vs C, offset by a 4,020 net envelope increase. The controlled comparison does not establish real confinement or justify a separate feature.
- **Batching dominates if round trips fragment.** Unbatching standalone C grows it from 1,033,825 to 1,944,885; even instrumented inline C grows from 787,607 to 919,914 without additional generations, since extra arguments, navigation, result framing and metadata survive. B wins again at 320 metadata characters per inline batch (808,990 vs C 818,295 and D 816,465); larger discovery/tool schemas make C/D more costly than S. Real transfer sizes are unknown. Resending scoped packages on expansion increases S to 881,634; extra fallback makes full static cheapest; explicit per-decision reset lowers repeat costs but needs redelivery, not silent forgetting. The base/inline differences therefore cannot be ascribed to token discounts or millisecond gains. Non-generative latency, ranking CPU/I/O and last-mile serialization overhead need their own receipts.

## Minimum next measurement (not authorized here)

Do not implement C or D, resume Stage D, or run a live trial. Do not categorically reject C/D on the standalone accounting alone: when pre-decision delivery truly adds zero calls, both can cross 5% vs S in these fixtures, but their incremental improvement over B remains small. The realistic hybrid meets zero additional calls on every modeled normal task without clearing the S cost screen. Keep full static for dense or uncertain cases where warranted; prefer scoped static for the comparison and intact modules as the lowest-complexity alternative to test.

Use Engram #730's independently sourced client/authority matrix to identify **one** source-backed request boundary where typed operation, revision and grant are available early. Do not duplicate its client-portability/authority study or wait to close this accounting work. For that one boundary, next authorize only an offline paired serialization trace: independently label mandatory deadlines on a narrow case and an operation that expands or produces an unexpected failure; retain a dense control and a missing/stale dependency negative. Start with S and B, then add a C timing witness only if B left enough residual overhead to challenge the screen. Capture what is known before each request, complete authorized closure, explicit additional-generation counters, actual serialized bytes and result/history growth (including a refusal). Hold matched ordinary calls constant. Revisit D only if #730 identifies an exclusive, fail-closed execution boundary and there is incremental value over B/C on the same trace. Stop if no source-backed hook can deliver before the deadline without a new generation, if required scope/freshness is unresolved, or if even optimistic savings fail 5% vs S. No claim of runtime behavior follows from the proposed measurement.

## Reproduce

From `research/hsm-047`, with Python 3.10+ and stdlib only:

```sh
python3 -B check.py
python3 -B tables.py --check
python3 -B check_fix1.py
python3 -B fix1.py --check
# Optional, writes to a new path only:
python3 -B fix1.py --ledger ./fix1-ledger.json
```

The independent check transforms the historical request stream, then reconciles per-request rows, per-decision deadlines, aggregate costs, mixture expectations and missing/stale/late negative controls. It does not execute a model or infer actual deployment capabilities.
