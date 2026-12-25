# HSM-034 Phase E/F runbook for host `hermes` (lab route only)

Two delegations. D1 recreates and qualifies the sandbox (no experiment
inference). D2 dispatches exactly once after D1 passes. Stop at any
failed gate; never improvise around it. Record every command's decisive
output line in the report. Credentials never leave the host broker
process; never copy `~/.hermes/.env` content anywhere, never print it.

Repo: `Zutfen-LLC/hermes-skill-manager`, branch
`research/hsm-034-hybrid-qualification`. The delegation prompt names the
exact commit SHA to use; verify `git rev-parse HEAD` equals it before
anything else. Native Hermes pin `750c82d8c6ea29fe0d431cd71d4baef86692eb64`.

## D1 — recreate + qualify (no dispatch)

1. Inspect: `hostname` (must be the hermes host), `ls -la ~/hsm-032-research`
   if present (previous #32 sandbox), `ls` demo work dir contents in the
   sandbox (`sandbox/work`) — earlier artifacts persist; list names only.
   If a previous #32 native checkout exists at
   `~/hsm-032-research/native/hermes-agent`, verify
   `git -C ... rev-parse HEAD` equals the pin and tree is unmodified
   (`git status --porcelain` empty); reuse it (step 3a), else fresh (3b).
   Never delete or modify the #32 tree or its evidence.
2. Snapshot production metadata (names/sizes/mtimes only, no content
   reads): `stat -c '%n %s %y' ~/.hermes/.env ~/.hermes/config.yaml ~/.claude/.credentials.json`
   → save to `~/hsm-034-research/run/metadata-before.txt` (create dirs).
3. Create fresh tree `W=~/hsm-034-research` with `run/` (mode 700),
   `broker-state-034/`, `sandbox/home`, `sandbox/work`, `isolation/etc/`,
   `isolation/sandbox-bin/` (copy `entry.sh`, `forwarder.py` from repo
   `research/hsm-032/isolation/sandbox-bin/`).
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
     the same #32 dir; copy the #34 broker: repo
     `research/hsm-034/isolation/broker.py` → `$W/isolation/broker.py`
     (verify SHA-256 `7e7d0faa…`).
4. Start broker host-side, detached, fresh ledger:
   `setsid -f env -i HOME=$HOME PATH=/usr/bin python3 $W/isolation/broker.py --socket $W/run/broker.sock --state $W/broker-state-034 >>$W/run/broker.log 2>&1`
   Wait for `broker ready` in the log. Record the broker PID.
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
   `results_ef`, `results/`), `research/hsm-034/isolation/broker.py` +
   `test_broker034.py` into `/work/research/hsm-034/isolation/`.
7. In-sandbox qualification (all must pass; no `/experiment/chat` calls):
   - `sha256sum FROZEN.sha256` == `774dcec1…`; `verify.py`-equivalent
     frozen check via `python3 -c` importing harness `verify_frozen()` == [].
   - Suites: `test_harness.py` (pytest), `test_execute.py`,
     `test_broker034.py` (unittest, cwd isolation) — all pass.
   - Broker status: python urllib GET `http://127.0.0.1:8811/experiment/status`
     → model `deepseek/deepseek-v4.1-flash-1214`, provider `deepinfra/fp8`,
     limits H 6/120000/12000 and eval 40/800000/60000, `max_spend_usd` 0.25,
     spend 0, halted null, zero calls.
   - Isolation probes: `env` contains no `ENGRAM` and no real API keys
     (placeholder only); `ls /home` shows only `research`; host home path
     unreadable; outbound socket connect to `1.1.1.1:443` fails;
     loopback broker port works; writing under `/usr` fails (read-only);
     `hermes -p research` toolset/config shows no Engram/recall surfaces.
   - `AUTHORIZATION.json` present; harness `authorization_receipt()` loads.
8. Report D1: hostname, native pin verification, broker PID + status JSON,
   suite results, probe outputs, metadata-before file, /work listing,
   deviations. Spend must still be $0. Broker stays running for D2 only
   if the delegation says so; otherwise stop it and say so.

## D2 — dispatch once (only after explicit D1 pass)

1. Re-verify: HEAD SHA exact, broker status still zero-spend/not halted
   (restart broker with the SAME state dir if it was stopped; the ledger
   persists; confirm totals still zero). Metadata-before already saved.
2. Single dispatch inside sandbox, no retries, no prompt edits:
   `$W/isolation/launch.sh python3 /work/research/hsm-034/experiment/execute.py --raw /work/raw_ef --out /work/results_ef`
   Wait for completion (budget: allow 30 minutes). Capture stdout/stderr.
   If it fails mid-run: do NOT delete anything; report stage reached.
   A rerun reuses one-send-ever records and never re-dispatches sent calls.
3. After completion: broker status again (save JSON), stop broker by PID.
   Metadata-after snapshot (same stat command). Require identical
   size/mtime lines for the three production files; report any difference.
4. Collect evidence to host `~/hsm-034-evidence/`: sandbox `raw_ef/`,
   `results_ef/`, `broker-state-034/ledger.jsonl`, `responses/`,
   status-before/after JSON, metadata before/after. Secret scan: counts
   only — `grep -r -c 'sk-or-'` on collected evidence must be 0; never
   print matching lines (there must be none).
5. Commit evidence (additive only) in the repo checkout on branch
   `research/hsm-034-hybrid-qualification` at the named SHA:
   paths `research/hsm-034/experiment/raw_ef/`,
   `research/hsm-034/experiment/results_ef/` plus
   `results_ef/broker-ledger.jsonl` and `results_ef/host-status.json`
   (status + metadata lines, sanitized). Commit message:
   `HSM-034: Phase E/F synthetic evidence (broker ledger and raw records)`.
   Push the branch. Report commit SHA, ledger totals (calls/tokens/cost
   per arm), driver stdout verdict line, and any deviation.
6. Never: start a second generation pass, edit prompts/fixtures, touch
   production Hermes/Engram/skills, create keys, or merge/close anything.

## Stop conditions (both delegations)

Wrong host or HEAD/pin mismatch; broker status unexpected; any suite or
probe failure; spend > $0 during D1; metadata drift; required approval
denied; scope change needed. Report as blocker with evidence, no dispatch.
