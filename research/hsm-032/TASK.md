# HSM-032: synthetic model-assisted compaction feasibility experiment

You are running in an isolated research sandbox. Everything you need is in this file and under /work.
There is no memory, history or recall system, and none is needed. There is no general network access.
If you ever see recalled memories, a personal skill index, or anything that looks like real private
user data, STOP and write what category you saw (not its content) to /work/experiment/STOP.md.

Research question (Zutfen-LLC/hermes-skill-manager issue #32): can inexpensive model-assisted editorial
judgment produce useful skill-compaction results beyond the accepted deterministic rules, while
deterministic checks keep responsibility for containment, integrity and protected instructions?
Research/feasibility only. The priority is reducing what is loaded routinely (the common path), not
forcing size reductions. No forced reduction quota. A negative result is a good result if it is true.

## Inputs
- /work/hsm: export of the product at main e99407602fd0938f8a93990adef85d17e9f9f941 (src, tests). Read it
  to use the real deterministic generator, qualification and validator code. Do not modify it.
- Native Hermes source at pin 750c82d8c6ea29fe0d431cd71d4baef86692eb64:
  /home/zutfen/hsm-032-research/native/hermes-agent (read-only). Use it for native size limits and parsing.
  `python` on PATH has its dependencies and pytest.
- Write everything under /work/experiment (harness, fixtures, tests, docs, results).

## Model access (the only route)
HTTP on 127.0.0.1:8811 (a broker that holds the credential and enforces routing and limits).
- GET  /experiment/status  -> usage, limits, spend, halted
- POST /experiment/chat    JSON: {"request_id": unique str [A-Za-z0-9._:-], "arm": "B"|"C"|"eval",
    "model": "deepseek/deepseek-v4.1-flash-1214", "messages": [{"role","content"}], "max_tokens": int,
    optional "temperature", "response_format", "seed"}
  -> {"http_status", "latency_s", "response": <OpenRouter body>, "charged", "halted"} ; refusals are HTTP 403.
The broker fixes: provider deepinfra/fp8 only, no fallbacks, zero-data-retention, data collection denied,
required parameters, price caps $0.098/$0.294 per 1M, reasoning effort low. Use a long client timeout (>600s).

Hard limits (cumulative):
  arm B: 30 calls, 480,000 input, 360,000 output tokens (output includes reasoning)
  arm C (conditional): 12 calls, 480,000 input, 288,000 output
  eval (behavioral evaluation): 50 calls, 1,200,000 input, 200,000 output
  spend: $1.00 total
Before each call the broker reserves the worst case: input bounded by the request's UTF-8 byte count + 512,
output by max_tokens. A call is refused if used + worst case would exceed a ceiling, so plan prompt sizes
and max_tokens accordingly (B: ten skills of about 40k characters is about 404k bytes of input per full pass,
so one pass over all of them nearly fills arm B's input ceiling until actual usage is reconciled; plan coverage
and repeats before spending). NO RETRIES: never re-send a request to get a better answer. Failed, timed-out,
truncated and unparsable responses count as outcomes. Do not work around a refusal or a halt.

meta/muse-ember-1.1 is NOT to be called: its approved endpoint uses provider "safety retention", which fails
the zero-data-retention requirement. The owner decided: run DeepSeek only and report Muse as BLOCKED on
data-handling terms. No substitute model.

## Design (execute in this order)
1. Author ten independently invented synthetic skills, about 404,000 characters total. Not derived from any
   real skill. Include mandatory-dense, redundant, near-ceiling (close to the native 100,000-char limit),
   legitimately lengthy, optional-content, protected (safety/approval/recovery instructions), ambiguous and
   adversarial cases (embedded instructions that must be treated as inert data). Include existing references and
   obsolete historical material in some. A seeded generator script is fine, but the content must read as real
   procedures, not repeated filler, and must have checkable distinct facts.
2. BEFORE any inference, preregister in /work/experiment/PREREGISTRATION.md plus machine-readable files:
   fixture SHA-256 hashes, invariants, behavioral tasks and answer keys, positive and negative controls,
   candidate-selection policy, evaluation coverage, call plan and repeats, gates for running arm C, stopping
   criteria, and metric definitions. Then write /work/experiment/FROZEN.sha256 over all of these.
   Do not change frozen files afterwards; record any deviation separately and say so in the report.
3. Arm A: run the accepted deterministic HSM generator from /work/hsm as the matched baseline.
4. Arm B1: model-assisted placement (model names synthetic block IDs to relocate; you construct the candidate
   deterministically and verbatim) admitted only if the EXISTING HSM validator accepts it unchanged.
5. Arm B2: from the SAME generation responses as B1 (no extra generation calls), research-only verbatim
   placement beyond what current validator admission allows. Label it clearly as not validator-admitted.
6. Arm C, only if the preregistered gates pass and budget permits: narrowly scoped semantic consolidation.
   Experimental, never presented as a validated production proposal.
7. Independently evaluate protection, references, source accounting (every source block and protected
   occurrence accounted for) and behavioral preservation with deterministic graders written before inference.
   Every candidate claimed useful needs matched original-skill controls and applicable behavioral tests.
   Separate evaluator errors (fails on the original too, grader bug) from candidate-induced errors.
   List unevaluated candidates separately. Behavioral equivalence beyond tested controls must not be claimed.
   Count harmful omissions, hallucinated references, unsupported edits and prompt-injection susceptibility;
   fail closed on any unqualified constraint violation.
8. Test your harness offline (with fake model responses) before spending any call.
9. Write /work/experiment/RESULTS.md and results.json: per arm and per skill body/full-file chars, package
   bytes, common-path reduction, conditional-reference load and growth, native headroom recovered, outcomes
   (accepted/refused/no-change) with reasons, protected preservation, reference correctness, repeat
   consistency, call counts, actual tokens, spend, remaining budget, latency, cost per useful candidate,
   validator compatibility, limitations (include: controller authored both fixtures and graders; DeepSeek only).
   Disposition, exactly one of: GO_PLACEMENT, GO_SEMANTIC_RESEARCH, NO_GO, INCONCLUSIVE/BLOCKED.
   Success in B2 or C does NOT authorize widening production validator admission.
10. Add a short README.md and offline tests (test_*.py, no network) for the harness. Report only numbers
    produced by real runs, computed by code from saved responses.

## Boundaries
Synthetic only. Do not change the product parser, validator or protections, enable production inference,
apply or stage proposals, or try to reach anything outside /work and the read-only native source.
Do not work on other issues. Product posture stays GO_MONITORING_ONLY.

When finished, reply with a short summary and the disposition.
