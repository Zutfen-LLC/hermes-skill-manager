# HSM-002 · Hermes plugin compatibility

**Decision proposed for #2 / #1: make the report work without the plugin.** Use an optional native plugin to shorten detection latency and offer guidance. Do not put monitoring in the tool authorization path. A successful foreground delete had no skill lifecycle event; approval replay had no surrounding tool calls. Conversely, a successful tool result could mean only *pending*. There is no event here that can replace reading disk.

## Scope and reproduction

OBSERVED — Linux, CPython 3.14.9, installed Git source with Hermes PM-managed dependency environment. Install version 1.0.2; HEAD and [upstream release v1.0.2](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.2) resolve to `750c82d8c6ea29fe0d431cd71d4baef86692eb64`, not a development tip. Tracked source unchanged; unrelated untracked files present, not included. No second version qualified. HSM base `443a99d1a82a8f2e25825931fee404664a052146`. Manifest format 2, plugin **target** API 1 accepted. SOURCE_CONFIRMED — `hermes_cli/plugins_manifest.py` parses a separate optional generation, not a runtime compatibility guarantee; `hermes_cli/middleware.py` defines `hermes.observer.v1` and `hermes.middleware.v1`.

From the HSM repository root with an already provisioned matching Hermes checkout and its dependency venv (absolute paths, no trailing site-packages needed):

```sh
# HSM_IMPORTS = Hermes source root containing run_agent.py
# HSM_PYTHON = absolute path to that environment's bin/python, not bare store Python
: "${HSM_IMPORTS:?set Hermes source root}" "${HSM_PYTHON:?set venv Python}"
test "$(git -C "$HSM_IMPORTS" rev-parse HEAD)" = 750c82d8c6ea29fe0d431cd71d4baef86692eb64 || exit 1
HSM_IMPORTS="$HSM_IMPORTS" "$HSM_PYTHON" -IB -m unittest discover -s tests
```

The [test launcher](../../tests/test_hooks.py) needs only stdlib plus Hermes dependencies. Use a trusted clean installation without third-party entry points, a writable scratch directory and loopback. Run the launcher, not the worker or plugin alone. It creates a private temporary HOME, profile, config, working directory and synthetic packages. Fresh processes share that profile to test restarts; the environment is allowlisted, bytecode and lazy installs disabled. The harness copies a [local plugin](../../probes/hermes-hooks/hsm-probe), toggles the profile list, removes that copy, joins the local server/review and checks temporary directory removal. No marketplace, hot reload, real provider key, external inference, gateway or memory service required. This is process isolation, not a security sandbox. Keep raw diagnostics private.

[Worker](../../probes/hermes-hooks/worker.py) uses native discovery, tool dispatch, approval command handler and curator entry point. [Provider](../../probes/hermes-hooks/provider.py) returns scripted chat responses on loopback, not fabricated tool results or hooks. It declines non-chat model metadata probes. `AIAgent.run_conversation` runs a real read and finishes; `skills.creation_nudge_interval: 1` triggers Hermes' own review thread. No direct invocation of a review target is needed. Nine chat requests per agent scenario (two foreground, seven review); four scenarios, no paid inference. Assertions cover returned status, disk, usage ownership, delivery, wire markers and teardown. Internal Python entry points and thread name are **test bindings only**, not plugin dependencies. A different release must rerun the probe.

Evidence key: OBSERVED = native execution here; SOURCE_CONFIRMED = pinned source only; INFERRED = design judgment, not measured; UNAVAILABLE = no such contract on this version; BLOCKED = not safely or reproducibly exercised in scope. Source references below are relative to the [pinned tree](https://github.com/NousResearch/hermes-agent/tree/750c82d8c6ea29fe0d431cd71d4baef86692eb64). The [upstream guide checked on main](https://github.com/NousResearch/hermes-agent/blob/89d051cef4283d8006fb52186e751282c05f9d42/apps/docs/content/en/developer-guide/plugins/index.md) also describes turn context and the usage emitter. Compare the release's [observer exceptions](https://github.com/NousResearch/hermes-agent/blob/v1.0.2/apps/docs/content/en/developer-guide/observer-hooks.md) and [middleware](https://github.com/NousResearch/hermes-agent/blob/v1.0.2/apps/docs/content/en/developer-guide/middleware.md). Neither a hook name nor a guide's generic observer description establishes complete delivery.

## Native baseline — SOURCE_CONFIRMED unless marked

* `agent/skill_utils.py`, `tools/skills_tool{,_plugin,_dedup}.py`: discovery indexes metadata, not entire packages. Respect platform, disabled and tool gates, plugin namespaces and name collisions. Trusted project > profile-local > configured create directory > external directories for lookup across tiers; do not infer ownership from the winning name. External/project sources are not autonomous maintenance targets even if user-directed edits can reach them. Profile roots can share physical sources. `skill_view` loads the selected text with optional preprocessing and linked-file metadata; `file_path` separately resolves contained supporting text (binary placeholder for undecodable bytes). Deduplication and result handling mean bytes on disk are not billed tokens.
* `tools/skill_manager_tool.py:128–215,649–666,874–963`: name 64 characters; description hard maximum 1,024 and new/changed text must fit index budget (default 60 characters, unchanged legacy exception). SKILL.md **including frontmatter** 100,000 Python characters. Supporting `write_file` checks **both** 1,048,576 UTF-8 bytes and 100,000 characters; patch checks resulting character length. Do not interpret these as a total package cap. Advertised atomic operations: create, patch by text or whole content, write/remove supporting file, delete alone. Flat edit is legacy; OBSERVED full patch and flat edit succeeded, `operations` edit failed in an exploratory run. Prefer patch. Native guidance already prioritizes rule plus rationale, no incident chronology, topical reference reuse.
* `tools/skill_linter.py`, `_attach_lint_findings`: advisory body >24,000 characters, more than 60 counted Markdown references (underscore components excluded), at least four matching issue/PR references at density ≥0.5 per thousand prose characters outside code blocks. Also name/directory, description, metadata, marketing, author, platforms, shell utilities, expected section, dangling links and stray scaffolding checks. OBSERVED synthetic four-ID prose triggered incident-log-shape, missing metadata and missing section. Warnings are not a long-term growth history or semantic safety proof.
* `agent/{agent_init,review_signals,turn_finalizer,background_review}.py`, `run_agent.py:793–866`: default nudge interval 10 iterations, reset on management; eligible finished turns can fork a snapshot with inherited runtime/context. Disabled, delegated, interrupted, finite and deferred paths differ. Review already favors updating existing class-level procedures and conditional depth. Exact existing targets require a read in the review; external, bundled and hub protections differ from foreground. `tools/skill_manager_guards.py`: pin protects deletion and excludes automatic transitions, not all edits. Lock rejects mutations; a lock file used for serialization is not curator protection.
* `agent/curator.py`: enabled by default, interval seven days, two-hour idle default when idle measured, shared claim; manual runs bypass scheduling. Managed skills can go stale after 14 days and archive after 30, with activity, provenance, cron, pin and lock exceptions. Dry run skips transitions but writes a report; optional consolidation defaults off. Its skills-only agent uses platform `curator`, background guards and disabled recursive nudges. No reason to duplicate pruning or assume a dry run is a general write sandbox.
* `approval/write_approval.py`, `hermes_cli/write_approval_commands.py`: when enabled, skill writes stage for later approval/rejection; replay is distinct from the initiating call. `tools/skill_usage.py` records uses, views, modifications, provenance and reuse; foreground creation is learn, fork creation agent. Usage persistence gates lifecycle emission. `tools/skill_ledger.py` already provides best-effort mutation records, blobs and safety capture for rollback. `agent/curator_backup.py` supports retained snapshots and rollback; archive restore is separate. These do not guarantee history of arbitrary external edits or candidate-bound atomic compare-and-swap. Do not replicate raw content into inventory.

## Hook contract

OBSERVED registration through `ctx.register_hook(name, callback)` for the probe set. Plain synchronous callbacks here. SOURCE_CONFIRMED timing/return rules from `hermes_cli/{plugins,plugins_dispatch,lifecycle}.py`, `tools/calls.py`, `agent/{turn_context,turn_api_request,conversation_loop,turn_finalizer}.py`. Dispatch waits for results, even for bounded worker callbacks. Separate async dispatch exists; not tested. B = bounded observer (ordinary exception or timeout skipped), P = bounded policy (exception/timeout can veto), U = ordinary exceptions isolated but outside this timeout allowlist. Default bounded timeout 30 seconds per callback, configurable; abandoned work can continue and later calls can be suppressed. A callback must not wait for disk or network. Return None unless explicitly directing behavior.

|Hook|Timing and input; useful return|Class and delivery|
|---|---|---|
|pre_tool_call|Before authorization completes; tool fields below. block/message, approve/message (request human gate), modify/args (shallow merge). No advisory-only message directive.|P; foreground and fork. OBSERVED alias read redirected to a real fixture reference; never use this to silently edit a write.|
|on_tool_start|After guards, before handler; tool fields; observer.|B; foreground and fork, missing on veto.|
|post_tool_call|After dispatch, including failures; tool fields plus duration_ms, status, result, error_type/message. Observer, not a commit.|B; foreground and fork.|
|on_skill_lifecycle|After usage mutation: action, skill_name, provenance, task_id, session_id, use_count, reused, reuse_after_patch. No file or diff; facts can be null.|U; foreground, fork, approval replay and archive/restore.|
|pre_llm_call|Turn start: user_message, conversation_history, is_first_turn, model/platform, session/task/turn, parent_session_id, sender_id. String or context dict adds text; block/message can veto.|B; foreground only here. Fork disables persistence and skips this hook.|
|pre_api_request|Each request attempt: request, request_messages, system_prompt, history, user message, model/provider/base URL/mode, IDs, retry/call counts, sizes, limits, start time and middleware trace. Observer.|B; foreground and fork. Do not mutate shallow copies.|
|on_session_start / on_session_end|Around persisted turns, not process lifetime. Session, model, platform; end adds task/turn, completed, failed, interrupted, turn_exit_reason. Observers.|B; foreground only here.|
|on_session_finalize|CLI boundary: session_id, platform, reason; string/message can be displayed. `cli_session_mixin.py:494–510`.|U; SOURCE_CONFIRMED invocation only, absent from embedded runs.|
|post_curator_run|After reports exist: run_dir, run_json_path, report_md_path, dry_run. Observer.|U; deterministic curator only here.|
|pre_approval_request / post_approval_response|General human approval surface, not pending-skill replay. No feedback relied upon.|U for Python callback cap; registered, neither observed on staging or disposition.|

Tool fields: tool_name, args, middleware_trace, session_id, task_id, turn_id, tool_call_id, conversation_id, api_request_id. Observer schema marker also present. IDs can be empty; forks may share a session. Treat args, content, results, paths and history as sensitive, **not redacted**; field names are not proof of completeness. Operations may name multiple skills or relative paths; inspect only necessary routing metadata and re-resolve on disk. No operation identity spanning stage/replay, no exactly-once contract. Multiple operations, retries, loads and multiple hooks per change can inflate counts.

## Coverage and sanitized evidence — OBSERVED except where noted

Read `T(x)` as pre_tool_call → on_tool_start → lifecycle action x → post_tool_call; `T(–)` omits lifecycle. Expected contract: persist valid writes, protect rejected targets, leave staged changes pending and report successful usage. Hook ordering and filesystem readback were measured separately; **placement** of the native write before lifecycle/post is SOURCE_CONFIRMED, not an fsync measurement. No hook supplies authoritative prior bytes. Every mutation row needs reconciliation against a previously saved snapshot, including apparent failures; a read alone is not growth. Disk outcomes below are visible state, not crash durability.

|Case / expected effect|Trace|Readback and qualification|
|---|---|---|
|Create / new package|T(created)|Main file present.|
|Patch / change text; patch with content / replace; legacy edit / replace|T(patched), T(patched), T(edited)|beta, gamma, alpha respectively. Action does not distinguish both patch forms.|
|Reference add, overwrite, remove|T(edited) each|one → two → absent. Same action as legacy edit.|
|Load body or reference / no content mutation|T(loaded)|Text retrieved. Usage can change.|
|Foreground delete / remove|T(–)|File gone. No deleted fact.|
|Locked patch, invalid edit, unmatched patch, pinned delete / deny|T(–) each|Failed, protected body retained. Same trace as successful delete.|
|Pinned patch / permit|T(patched)|Changed despite pin.|
|Approval enabled / defer twice|T(–) each|Success with staged and pending_id; original remained.|
|Reject / discard; approve / replay|none; patched alone|Queue empty after each, only approval changed body. Same under start-hook exception.|
|Automatic review / create, read, update existing body, add, read and overwrite reference|T(created), T(loaded), T(patched), T(edited), T(loaded), T(edited)|Agent ownership, learned body and revised detail persisted. Existing target created earlier in same review, not a historical user skill.|
|Interleaved foreground write during review / retain both|Extra T(edited) between body read and patch|Second session added other.md while next fork request was held. Both references survived. Not simultaneous same-file contention.|
|Native dry run / retain aged fixture; deterministic maintenance / archive; restore / recover|post_curator_run; archived → post_curator_run; restored|Adopted synthetic usage with old timestamps. Main present → absent → present. No tool wrappers.|
|Direct edit, atomic replacement, out-of-band package add/remove / bypass Hermes|none|Intermediate body differed; original bytes returned and transient package disappeared. Endpoints alone miss both.|
|Installed but disabled → enabled → restarted → disabled → removed|none → T → T → none → none|Fresh processes found and changed the same skill; post-removal agent also learned.|

Foreground agent: start → pre_llm_call → request → T(loaded) → request → end. Fork: request before each tool group and final response, **no second pre_llm_call, start, end or finalize**. No per-turn ordering guarantee across threads. BLOCKED: interactive finalization, actual idle timer, same-file collision and model-driven curator consolidation/edit (separate auxiliary runtime not routed to the isolated server). Archive was real, not a proxy claim for consolidation. SOURCE_CONFIRMED `agent/curator.py:_run_llm_review` uses a distinct agent; INFERRED ordinary tool hooks may recur there. No coverage claim for other processes, transports or providers.

### Failure isolation and performance

OBSERVED: absent, healthy, raising and removed plugin scenarios all finished the same scripted conversation with nine chat requests and one learned package each. Healthy restart additionally interleaved a non-model foreground edit. `on_tool_start` RuntimeError, missing state parent and simulated database ConnectionError did not prevent view or write. Only the generic exception was also tested through learning and staged decisions. A 150 ms sleep with 50 ms cap timed out; a subsequent start notification was skipped but the write persisted. In contrast, **pre_tool_call exception or timeout → pre_tool_call → post_tool_call, no start, no change**. Later processes still loaded and wrote. No extra model attempts in measured learning arms; policy-induced model retries, hung unbounded callbacks and actual DB locks untested. Do not infer all failures are safe.

OBSERVED representative clean run, elapsed milliseconds per native `skill_view`, `perf_counter_ns` around dispatch, five warm-ups discarded then 60 per mode, ordinary median and nearest-rank p95:

|Mode|Median|p95|
|---|---:|---:|
|Disabled|3.551|3.935|
|Enabled recorder|5.545|8.524|

Median difference +1.994 ms. Full path including usage, worker scheduling, JSON event append and repeated-view behavior, not bare callback CPU. Sequential processes, different cache/usage history, no randomization, startup excluded. Not an SLO or model latency estimate. INFERRED: prefer a bounded, non-waiting queue or dirty bit, coalesce by source, drop on overflow with a full scan due; no synchronous storage, inference or waits. This recorder deliberately writes events for testing only.

## Growth prevention

OBSERVED transport, **not semantic effectiveness**: targeted `pre_llm_call` context reached both foreground messages sent to the provider and persisted in all seven fork requests via inherited history. Disabled/removed: no hint. This does not establish a dedicated fork callback. The supported `ctx.register_middleware("llm_request", ...)` request replacement added a synthetic topic marker only on matching tool results: absent on requests 1–3 and present on 4–9. This demonstrates a channel after creation, not reliable recognition before the first autonomous write. No tool argument changes in the guidance experiment. The separate alias-read test is a negative design control, not guidance.

|Moment|Foreground|Automatic review|Curator|Cost and recommendation (INFERRED)|
|---|---|---|---|---|
|Before authoring|Explicit maintenance intent or opt-in command can select context.|No independent turn hook observed; inherited hints may be stale.|Deterministic pass has no model. Consolidator platform filter untested.|No new call; tokens when selected and possibly on subsequent turns. Do not expand every prompt.|
|During request|Request middleware can replace outgoing payload.|Observed after known result, not a reliable origin flag.|BLOCKED for consolidation.|No extra call; CPU per dispatch, tokens on matches, provider-specific role/cache risk. Do not ship fixture matching or synthetic user messages.|
|Immediately before write|Policy can veto, escalate or modify, not advise the already completed generation.|Same policy risk.|UNAVAILABLE for deterministic archive.|Blocking or rewriting violates #6. No transparent advisory contract.|
|After success|Observe and queue local feedback for the next relevant turn.|Same, subject to missed events.|Report hook marks dirty.|No calls or unrelated tokens. SOURCE_CONFIRMED transform_tool_result could replace a string after post; avoid corrupting native output.|
|Native policy|Use authoring schema and lint first.|Prefer built-in review instructions and exact reads.|Retain native guards, pruning and opt-in consolidation.|No added inference. Nudge frequency and approval are not custom prompt controls.|

INFERRED guidance for an explicit maintenance turn: locate the existing step, replace superseded advice with the general rule and reason, keep required checks, approvals, exceptions and recovery inline, and extend a topic reference for optional detail. Leave incidents and globally supplied rules out. Measure rule retention and genuine new learning separately from bytes. No evidence that the scripted provider makes better editorial decisions. UNAVAILABLE: guaranteed pre-generation skill targeting across all three paths with no collateral prompt changes. Defer this rather than patch Hermes.

## Decision record — INFERRED from the matrix

Use a local read-only utility with optional plugin. Reconcile at first use/startup, on demand and periodically even when Hermes is stopped. Hash regular files by profile, source root and relative package/path, not display name or timestamps. Record full file bytes, decoded body characters excluding metadata, supporting counts/bytes and total bytes separately. Compare stable snapshots; check identity/stat before and after read and resample changed packages. Partial access is unknown, not deletion. Skip symlink escapes and ambiguous aliases, identify shared roots, never write through links. Treat bundled, external, locked and unknown ownership as report-only, record pin separately. Keep private per-profile state outside skills. Hook hints may accelerate scans; notifications add rename, overflow and platform complexity without complete history. Defer watchers unless measured scan latency warrants them. Hash equality detects net state only, not intermediate versions.

A public interface; B independent local mechanism; C partial; D would require upstream support or unsupported interception; E insufficient evidence. These are recommendations, not implemented features.

|Capability|Grade|Basis / safe fallback|
|---|---|---|
|Plugin registration|A|Native manifest, hook and middleware registration.|
|Event monitoring|C|Missing delete and external events; scan.|
|Inventory and growth|B|Local snapshots and hashes; no inference.|
|Targeted guidance|C|Opt-in foreground; native guidance elsewhere until qualified.|
|Learning preservation|A|Leave native review intact; avoid policy hooks.|
|Background coverage|C|Observed tool events, not all turn hooks; reconcile.|
|Universal before-authoring injection|D|No guaranteed intent signal; defer, request upstream metadata if needed.|
|Distillation proposals|B|Separate deterministic dry run; opt-in bounded model only.|
|Approved application|C|Native gate exists, no qualified stale-source transaction; proposal-only.|
|Backup and rollback|C|Native ledger/snapshots overlap; require verified private package recovery before enabling writes.|
|Recurring maintenance|B|Local report schedule; experimental register_idle_task is not a durable timer.|
|Optional Engram|E|No integration exercised. Default off, local-only, later fake adapter.|

|Option|Reliability|Maintenance|Compatibility|Overhead|Learning|User experience|
|---|---|---|---|---|---|---|
|Plugin only|Misses changes|Least code|Hook dependent|Per call|Policy risk|Immediate but incomplete|
|Plugin with internal reconciliation|Converges while running|Runtime and scanner coupled|Requires compatible host|Callbacks + scans|Safe if isolated|Single install, gaps offline|
|Utility plus optional plugin|Converges independently|CLI and thin adapter|File contract survives plugin changes|Scheduled reads, optional hints|No mandatory callbacks|Report works offline; extra schedule setup|

Roadmap for review, not scope changes: #3 qualify optional adapter against this pin and absent hooks; #4 separate physical identity and protection from display; #5 schedule authoritative scans and test missed/duplicate hints, not just thresholds; #6 gate by explicit intent, test fork leakage and no-hint controls; #7 dry-run rule mapping and whole-package diff; #8 stay proposal-only until stale, interrupted, approval and rollback races pass; #9 measure actual repeated learning, offline operation and optional idle scheduling; #10 defer and require fake-backend privacy tests. Maintainers should decide whether to make the CLI independently installable and whether request middleware merits an opt-in experiment. No fork, production install or downstream implementation proposed here.
