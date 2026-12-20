# HSM-006: Experimental skill editorial guidance

Status: draft experiment, disabled by default. The existing observer adapter,
standalone CLI, inventory, and maintenance scoring do not enable it. Use only
with an isolated test profile and Hermes v1.0.2 at
`750c82d8c6ea29fe0d431cd71d4baef86692eb64`. Installing the manager wheel makes
the plugin files available; it does not install or enable a Hermes plugin.
For a disposable profile, copy `guidance_plugin` from the package into
`<profile>/plugins/hsm-experimental-guidance` and opt in via native
`plugins.enabled: [hsm-experimental-guidance]`. Disable in the same profile
and restart the isolated process to revert; no skill rollback is required.
Do not pilot this against a production profile.

## What is delivered

Start an explicit foreground CLI skill-maintenance request with the exact
first line `HSM: guide this skill update`, followed by a newline and the task.
On the first Chat Completions request only, if its latest user message still
has that opt-in and the native `skill_manage` tool is unambiguous, the plugin
adds one short paragraph to that tool's outbound description. It preserves the
normal description, all messages, tool names, schemas, arguments and results.
The provider gets the advice before it can generate a tool call. The advice
is not persisted or forwarded to later requests. This is per-turn consent,
not authorization to write, and is not inferred from keywords or skill names.

Pinned source binding: `agent/turn_context.py:_collect_pre_llm_call_context`
provides the original user turn and identities before the request. We return
no prompt context or policy directive from that hook. `agent/turn_api_request.py`
passes the assembled request and matching identity into `llm_request`; the
native `hermes_cli/middleware.py` dispatch copies/accepts replacement kwargs.
The callback consumes a short-lived eligibility marker keyed by session/task/turn;
only identifiers and a timestamp are retained (at most 32 records, no prompt
text). No extra model calls, synthesized messages, tool argument rewriting or
native patches. Missing scope, ambiguous tool schema, non-CLI, non-Chat
Completions, and later requests get native behavior. There is no delivery
promise for retries, context transformations, other providers/transports, or
other plugins that rewrite the same request. Enabled-but-unrelated requests
still pay native middleware dispatch/copy overhead.

The native automatic review fork skips the foreground turn hook, and can
share the parent's session ID; never treat that ID or a historical opt-in as
consent. The observed background path is deliberately inert, including the
fork following an opted-in turn. Native review still creates and revises
skills and references. Curator consolidation, deferred, delegated, and other
non-qualified paths are not supported delivery targets. We leave native lint,
capacity errors, guardrails and approval output untouched; capacity advice
is not injected as a second warning.

## Independent advisory capacity assessment

Call `assess_capacity(data, mode=...)` in `hermes_skill_manager.guidance_plugin`.
It reports status, consumed characters and nonnegative remaining headroom.
It does not read disk, claim write eligibility, modify inventory/ranking, or
predict an uncomputed patch result. Use a complete main-file observation:

- `candidate`: exact proposed Python string including frontmatter, delimiters,
  whitespace, BOM if present, and original newline code points. Pinned
  `tools/skill_manager_tool.py:_validate_content_size` uses Python `len`,
  not bytes, tokens, grapheme clusters, or rendered body. Astral code points
  count once; combining marks count separately. Create and legacy full edit
  check the submitted text after independent structural validation.
- `patch_baseline`: complete stored bytes as native targeted patch reads them:
  strict UTF-8 with one leading BOM removed and universal newline conversion.
  This is the starting text, not the size of the replacement result. Native
  checks the resulting string, as it also does for full-content patch through
  the edit path. Persisted file measurements can differ from candidate size.
- Unsupported mode, wrong data type, absent/partial observation (pass `None`),
  or undecodable/unencodable text: `unknown`, with no synthetic zero count.

Inclusive bands: 80,000 approaching; 90,000 urgent; 95,000 imminent;
100,000 at or over (zero headroom). Exactly 100,000 is subsequently allowed
by the native size check; 100,001 is rejected. Other native prerequisites
still apply. Supporting files and package bytes are distinct: native reference
creation also checks a byte limit; this API is not a package cap.

## Qualification

The dedicated native test starts three disposable profiles with a scripted
loopback provider: scoped enabled, scoped disabled, and unrelated enabled.
Two foreground and seven real automatic-review requests per arm. Checks wire
delivery separately from persisted results, repeat edits, reference reuse,
mandatory rule presence, lock refusal, size refusal, rejection and approval
replay. The script chooses identical edits; equal growth measures preservation
of scripted behavior, not editorial improvement. No paid inference was used.
Live-model A/B editorial qualification remains outstanding and needs separate
authorization. See PR qualification evidence for measured results.
