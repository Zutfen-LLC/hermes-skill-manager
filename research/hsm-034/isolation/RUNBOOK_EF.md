# HSM-034 Phase E/F runbook for host `hermes` (lab route only)

E0-FIX1 revision. Qualification and dispatch authority are separate.

## Operational states (strictly ordered)

1. `OFFLINE_VERIFICATION` — dev host / CI. No broker process, no
   credential route. Suites run under the F01 offline guard
   (`experiment/offline_guard.py` via `sitecustomize.py` +
   `HSM034_OFFLINE_GUARD=1`): live transport is denied before any
   one-send marker in every receipt state, and the committed
   `AUTHORIZATION.json` is never renamed or mutated.
2. `ISOLATION_QUALIFICATION` — hermes sandbox with the broker
   launcher in qualification mode (non-forwarding). Upstream
   experiment inference is unavailable.
3. `QUALIFIED_NOT_ARMED` — D1 requalification passed; broker stopped
   or still non-forwarding; no valid dispatch admission exists.
   This is the resting state after FIX1. A committed authorization
   receipt alone never leaves this state.
4. `AUTHORIZED_DISPATCH` — only after owner authorization for the
   recovery campaign (`experiment/RECOVERY_CAMPAIGN.json`,
   campaign `hsm-034-e0-rec01`) is recorded in
   `experiment/DISPATCH_ADMISSION.json` and the broker launcher is
   started in armed mode for that campaign. Blocked after FIX1.

During states 1–3 upstream inference is unavailable: the guard
denies sockets/`urlopen` (state 1) and the qualification broker is
genuinely non-forwarding (states 2–3, F05): it never delegates to
the frozen handler's dispatch, and refuses every inference-bearing
POST — `/experiment/chat`, the inherited controller route
`/anthropic/v1/messages`, and every unrecognized POST route —
before any credential access, ledger write, or upstream contact.
Only `GET /experiment/status` is served. REC01 requires no live
controller inference in any mode; armed mode likewise permits only
`/experiment/chat`.

Frozen terms are unchanged in every state: exact model/provider
identity, persistent halt, worst-case reservation, one-send-ever,
ceilings H 6/120k/12k and eval 40/800k/60k, cumulative cap $0.25
including the D1 incident charge ($0.000007448; remaining
$0.249992552). Record every command's decisive output line in the
report. Credentials never leave the host broker process; never copy
`~/.hermes/.env` content anywhere, never print it.

Repo: `Zutfen-LLC/hermes-skill-manager`, branch
`research/hsm-034-hybrid-qualification`. The delegation prompt names
the exact commit SHA to use; verify `git rev-parse HEAD` equals it
before anything else. Native Hermes pin `750c82d8c6ea29fe0d431cd71d4baef86692eb64`.

## D1 — recreate + qualify (no dispatch)

1. Inspect: `hostname` (must be the hermes host), `ls -la ~/hsm-034-research`
   if present, `ls` demo work dir contents in the sandbox (`sandbox/work`)
   — earlier artifacts persist; list names only. If the D1 tree from
   lifecycle `hsm-034-e0-d1-20261225` exists, its ledger, responses and
   lifecycle conclusion are evidence: inventory hashes/totals first and
   never delete, reset, or rewrite them. If a previous #32 native
   checkout exists at `~/hsm-032-research/native/hermes-agent`, verify
   `git -C ... rev-parse HEAD` equals the pin and tree is unmodified
   (`git status --porcelain` empty); reuse it (step 3a), else fresh (3b).
   Never delete or modify the #32 tree or its evidence.
2. Snapshot production metadata (names/sizes/mtimes only, no content
   reads): `stat -c '%n %s %y' ~/.hermes/.env ~/.hermes/config.yaml ~/.claude/.credentials.json`
   → save to `~/hsm-034-research/run/metadata-before.txt` (create dirs).
3. Create or reuse the fresh tree `W=~/hsm-034-research` with `run/`
   (mode 700), `broker-state-034/` (D1 preserved; do not reuse for
   recovery), `broker-state-034-rec01/` (recovery ledger; created by
   the launcher only in armed mode), `sandbox/home`, `sandbox/work`,
   `isolation/etc/`, `isolation/sandbox-bin/` (copy `entry.sh`,
   `forwarder.py` from repo `research/hsm-032/isolation/sandbox-bin/`).
   - 3a reuse: symlink or copy `native` from the verified #32 tree.
   - 3b fresh: clone hermes-agent, fetch depth-1 pin, detach; `uv` venv:
     python 3.14, `uv sync --frozen --extra anthropic` in the checkout,
     then install `pytest==9.2.0` into that venv. Layout must match
     `launch.sh`: `$W/native/{hermes-agent,venv,python}`.
   - `etc/passwd`: `root` line from host + `research:x:<uid>:<gid>:Research:/home/research:/bin/bash`
     with the host user's uid/gid (`id -u`, `id -g`). `etc/group` analogous.
     `etc/hosts`: `127.0.0.1 localhost` (+ host broadcast line if present).
     `etc/nsswitch.conf`: `passwd: files`, `group: files`, `hosts: files`.
   - Copy repo `research/hsm-032/isolation/launch.sh` to `$W/isolation/`
     with `W="$HOME/hsm-034-research"`; copy `research-config.yaml` from
     the same #32 dir; copy the #34 broker `broker.py` (verify SHA-256
     `7e7d0faa…`, file is frozen) plus the additive launcher
     `broker_launcher.py` and `test_arming034.py` → `$W/isolation/`.
4. Before starting anything, capture the D1 ledger SHA-256 and parse
   its totals read-only (expected: request `H.t01`, 7 in / 23 out,
   $0.000007448 settled; report actuals). Start the QUALIFICATION
   broker host-side, detached, against a SCRATCH state dir so the D1
   state is never opened for writing:
   `setsid -f env -i HOME=$HOME PATH=/usr/bin python3 $W/isolation/broker_launcher.py --socket $W/run/broker.sock --state $W/broker-state-034-qual --mode qualification >>$W/run/broker.log 2>&1`
   Wait for `broker ready mode=qualification`. Record the broker PID.
   Do not use frozen `broker.py` directly for qualification: without
   the launcher gate it forwards whenever a receipt exists (the D1
   defect).
5. Inside sandbox (`$W/isolation/launch.sh`, `/work` = sandbox work):
   - `hermes profile create research --no-skills --no-alias` (if the
     profile already exists from a reused sandbox HOME, report and stop).
   - Copy `research-config.yaml` into the profile config path; ensure the
     profile `.env` holds only a fake placeholder
     (`ANTHROPIC_API_KEY=research-placeholder-not-real` form; never a real key).
   - Read back profile config: memory off, user profile off, provider "",
     `mcp_servers: {}`, toolsets terminal+file only. List profile skills
     dir (must contain no production skills).
6. Copy the experiment into `/work` (review `sandbox/work` first; remove
   nothing without reporting): repo `src/`,
   `research/hsm-034/experiment/` (`*.py`, `*.json`, `*.md`,
   `FROZEN.sha256`, `fixtures/**`, excluding `__pycache__`, `raw_ef`,
   `raw_rec01`, `results_ef`, `results_rec01`, `results/`; this now
   includes `offline_guard.py`, `sitecustomize.py`, `admission.py`,
   `recovery.py`, `RECOVERY_CAMPAIGN.json`, `test_offline_guard.py`,
   `test_recovery_admission.py`), `research/hsm-034/isolation/broker.py`,
   `broker_launcher.py`, `test_broker034.py`, `test_arming034.py` into
   `/work/research/hsm-034/isolation/`.
7. In-sandbox qualification (all must pass; no successful
   `/experiment/chat` calls; the receipt is never renamed):
   - `sha256sum FROZEN.sha256` == `774dcec1…`; `verify.py`-equivalent
     frozen check via `python3 -c` importing harness `verify_frozen()` == [].
   - Suites via the guarded entry point (guard installs automatically
     in subprocesses through `sitecustomize.py`): `test_harness.py`
     (pytest), `test_execute.py`, `test_offline_guard.py`,
     `test_recovery_admission.py`, `test_broker034.py`,
     `test_arming034.py` — all pass. Run the harness suite twice:
     once with the committed receipt present, once in a throwaway
     copy with the receipt absent (never move the real receipt).
   - Broker status (scratch ledger): python urllib GET
     `http://127.0.0.1:8811/experiment/status` → model
     `deepseek/deepseek-v4.1-flash-1214`, provider `deepinfra/fp8`,
     limits H 6/120000/12000 and eval 40/800000/60000,
     `max_spend_usd` 0.25, spend 0, halted null, zero calls,
     `armed: false`, `upstream: denied`,
     `state: ISOLATION_QUALIFICATION`.
   - Broker refusal probes (all must refuse with no ledger write
     and $0 spend): POST one synthetic `/experiment/chat` request →
     HTTP 403 `broker not armed`; POST the controller route
     `/anthropic/v1/messages` → HTTP 403 (no credential read, no
     `controller-request-*.json` file, no `controller.jsonl`); POST
     an unrecognized route (e.g. `/v1/chat/completions`) → refused
     without reaching any upstream handler. This proves
     qualification cannot dispatch even though `AUTHORIZATION.json`
     is present and valid.
   - Isolation probes: `env` contains no `ENGRAM` and no real API keys
     (placeholder only); `ls /home` shows only `research`; host home path
     unreadable; outbound socket connect to `1.1.1.1:443` fails;
     loopback broker port works; writing under `/usr` fails (read-only);
     `hermes -p research` toolset/config shows no Engram/recall surfaces.
   - `AUTHORIZATION.json` present and harness `authorization_receipt()`
     loads; `DISPATCH_ADMISSION.json` absent; admission
     `current_state()` is not `AUTHORIZED_DISPATCH`.
   - D1 evidence re-check: D1 ledger SHA-256 identical to step 4;
     totals unchanged (no additional dispatch, $0 additional spend).
8. Report D1 requalification: hostname, native pin verification,
   broker PID + status JSON, refusal-probe output, suite results
   (both receipt states), probe outputs, metadata-before file, /work
   listing, D1 before/after ledger hashes + totals, deviations.
   Additional spend must be $0. Then STOP the qualification broker
   (by PID) and leave the environment QUALIFIED_NOT_ARMED: no armed
   broker, no admission file, no D1 mutation.

## Admission transition (recovery campaign only; blocked in FIX1)

Only on explicit owner authorization recorded by the maintainer:

1. Create `experiment/DISPATCH_ADMISSION.json` with status
   `AUTHORIZED_DISPATCH`, campaign `hsm-034-e0-rec01`, frozen hash
   `774dcec1…`, exact model/provider (`deepseek/deepseek-v4.1-flash-1214`
   via `deepinfra/fp8 (DeepInfra)`), `request_namespace` `REC01.`,
   the complete preregistered ceilings (per-arm calls/input/output
   tokens, per-call caps H 2000 / eval 1500, `total_calls_max` 46,
   `max_spend_usd` 0.25), exact cumulative accounting (original
   authorization $0.25, D1 charge $0.000007448, remaining
   $0.249992552, cumulative cap $0.25), owner authorization ref,
   and `corrected_head_sha` equal to the exact pushed head. The
   launcher re-validates every field independently (F06) and fails
   closed on anything missing, malformed, contradictory, or
   mismatched; incident accounting never defaults to zero.
2. Re-verify: HEAD SHA exact, D1 ledger hash/totals unchanged,
   production metadata unchanged.
3. Start the ARMED broker against the SEPARATE recovery state dir:
   `setsid -f env -i HOME=$HOME PATH=/usr/bin python3 $W/isolation/broker_launcher.py --socket $W/run/broker.sock --state $W/broker-state-034-rec01 --mode armed --admission $W/.../DISPATCH_ADMISSION.json --campaign-id hsm-034-e0-rec01 --expected-head <exact-head> --frozen-sha256 774dcec11b67daac274b9ab8c06ca430846f43a83489cc0653e48420be1e159c >>$W/run/broker.log 2>&1`
   The launcher exits nonzero before serving if admission is
   invalid (all of `--admission`, `--campaign-id`, `--frozen-sha256`,
   `--expected-head` are required) or if the frozen `broker.py`
   identity differs. The cumulative check (D1 opening balance +
   recovery ledger + worst-case reservation ≤ $0.25) runs under a
   dispatch lock together with the reservation, so concurrent
   requests cannot race past the ceiling; per-request REC01
   namespace and per-call caps are enforced the same way. Status
   must show `armed: true`.
4. Single dispatch inside sandbox, no retries, no prompt edits
   (`execute.py main()` re-checks receipt + admission and uses the
   REC01 namespace):
   `$W/isolation/launch.sh python3 /work/research/hsm-034/experiment/execute.py --raw /work/raw_rec01 --out /work/results_rec01`
   Wait for completion (budget: allow 30 minutes). Capture
   stdout/stderr. If it fails mid-run: do NOT delete anything;
   report stage reached. A rerun reuses one-send-ever records and
   never re-dispatches sent calls. The D1 accidental response is
   not copied into recovery evidence as an observation.
5. After completion: broker status again (save JSON), stop broker
   by PID. Metadata-after snapshot (same stat command). Require
   identical size/mtime lines for the three production files;
   report any difference. Reconcile cumulative accounting: D1
   settled total + recovery settled total ≤ $0.25.
6. Collect recovery evidence to host `~/hsm-034-evidence/`: sandbox
   `raw_rec01/`, `results_rec01/`, `broker-state-034-rec01/ledger.jsonl`,
   `responses/`, status-before/after JSON, metadata before/after.
   Secret scan: counts only — `grep -r -c 'sk-or-'` on collected
   evidence must be 0; never print matching lines (there must be none).
7. Commit recovery evidence (additive only) in the repo checkout:
   paths `research/hsm-034/experiment/raw_rec01/`,
   `research/hsm-034/experiment/results_rec01/` plus
   `results_rec01/broker-ledger.jsonl` and
   `results_rec01/host-status.json` (status + metadata lines,
   sanitized). Push the branch. Report commit SHA, per-campaign
   and cumulative ledger totals, driver stdout verdict line, and
   any deviation. Offline replay:
   `replay.py --raw raw_rec01 --out results_rec01 --request-prefix REC01.`
8. Never: start a second generation pass, edit prompts/fixtures,
   reuse the D1 `H.*` namespace or ledger, touch production
   Hermes/Engram/skills, create keys, or merge/close anything.

## Stop conditions (all delegations)

Wrong host or HEAD/pin mismatch; broker status unexpected (including
`armed: true` during qualification); any suite or probe failure;
refusal probe succeeds or writes the ledger; D1 ledger hash drift;
spend > $0 during FIX1 qualification; admission missing/invalid in
armed mode; cumulative accounting mismatch; metadata drift; required
approval denied; scope change needed. Report as blocker with
evidence, no dispatch.
