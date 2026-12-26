# Public route verification (2026-12-26 UTC)

The anonymous listings recorded in `provider.json` identify `deepseek/deepseek-v4.1-flash-1214` and the standard DeepInfra fp8 endpoint `deepinfra/fp8`, name `DeepInfra | deepseek/deepseek-v4.1-flash-20261214`. The listing showed status 0 and 100% uptime in all three exposed windows at retrieval; this is discovery, not an authenticated availability, latency or execution test.[1][2]

- Reasoning: the listing says nonmandatory, default enabled at `high`, selectors `max`, `high`, `low`, `none`.[1] The exact endpoint advertises both reasoning and effort; the gateway documents `none` as off.[2][4]
  The model does not advertise `supports_max_tokens`, so do not use an explicit reasoning-token cap; lower effort is not a calibrated limit, and hiding reasoning does not turn off billed reasoning.[1][4] Exact-endpoint `none` behavior and zero reporting remain to be confirmed.
- Billing/allowance: 1,048,576 context and 393,216 maximum completion. $0.098/M uncached input, $0.294/M completion, $0.0029/M cache-hit input; no listed discount.[2]
  Reasoning draws on completion allowance and is billed even without a visible answer; the route has no separate reasoning price.[2][4][8]
  The public Chat Completions docs include an example where usage exceeded the requested cap by two tokens. Neither the requested cap nor the rate filter is a hard invoice cap.[4][5]
- Formats: the endpoint advertises `response_format` and `structured_outputs`. `json_object` constrains JSON form, whereas `json_schema` requests strict schema matching.[2][6][9] The exact endpoint's supported schema keywords and their interaction with reasoning were not tested. Use only `json_object` (REC01's wire format), with the same prompt and local schema across all fresh arms. No healing, tools, transformations, fallbacks or schema-mode A/B.
- Routing/privacy: use the complete slug in `provider.only`, restrict quantization to fp8 and service tier to `default`, set `allow_fallbacks:false`, `require_parameters:true`, `data_collection:deny`, `zdr:true`, and the endpoint's price ceilings.[5]
  The exact listing maps one standard fp8 route and separately lists ZDR with `safety_retention:false`.[2][3]
  Account and guardrail settings matter; in-memory prompt caching is not counted as retention, and published terms describe an exception for flagged content.[7] Use only synthetic content and stop if the available route is ambiguous or actual account settings cannot be verified later.
- Readback: require exact canonical response `model`, provider display name `DeepInfra`, unique generation ID, normalized/native finish and usage/cost fields. Display name does not attest the endpoint slug, so the operator must separately qualify exact route selection and reconcile routed endpoint evidence where available.[2][5][9]
  Reasoning and cost metadata can be absent; unknown is not zero, even for D. Visible is the completion-minus-reasoning residual for this text-only protocol, not an independently tokenized count.[4][8][9] Require non-BYOK, unaugmented single-turn accounting and guardrail checks before arming.

No model generation endpoint, account settings, API key, credential file, authenticated usage lookup or broker was accessed. Public capability checks are insufficient to establish that the combined settings work, that the endpoint honors a specific budget exactly, or that account policy leaves this precise route available.

## Sources

[1] https://openrouter.ai/api/v1/models
[2] https://openrouter.ai/api/v1/models/deepseek/deepseek-v4.1-flash-1214/endpoints
[3] https://openrouter.ai/api/v1/endpoints/zdr
[4] https://openrouter.ai/docs/guides/best-practices/reasoning-tokens
[5] https://openrouter.ai/docs/guides/routing/provider-selection
[6] https://openrouter.ai/docs/guides/features/structured-outputs
[7] https://openrouter.ai/docs/guides/features/zdr
[8] https://openrouter.ai/docs/cookbook/administration/usage-accounting
[9] https://openrouter.ai/docs/api_reference/overview
