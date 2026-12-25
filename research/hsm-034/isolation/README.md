# HSM-034 isolation qualification (Phase 0)

Status: **broker offline-qualified; live sandbox requalification BLOCKED
pending recreation on host `hermes`**. No experimental inference may be
dispatched until every pre-dispatch item below passes on that host.

E0-FIX1 supersession: the pre-dispatch gate below is replaced by the
four-state runbook in `RUNBOOK_EF.md` (`OFFLINE_VERIFICATION` →
`ISOLATION_QUALIFICATION` → `QUALIFIED_NOT_ARMED` →
`AUTHORIZED_DISPATCH`). Qualification uses the additive
`broker_launcher.py --mode qualification` (non-forwarding) with the
F01 offline guard; the frozen `broker.py` alone must not be started
for qualification because it forwards whenever a receipt exists
(the D1 incident, see `../experiment/INCIDENT_E0_D1.md`).

## What was verified offline (this host, 2026-12-25)

- Corrected #32 broker tests pass (7 tests, 12 identity subtests):
  exact response-model identity only (`deepseek/deepseek-v4.1-flash-1214`
  or its permaslug `…-20261214`, provider DeepInfra) — prefix/suffix/case
  variants halt the broker and withhold output; worst-case reservation;
  call/token/spend ceilings; request-id reuse refused (no retries);
  halt persists across restart; failure charges the full reservation.
- New #34 broker instance (`broker.py` here) differs from the corrected
  #32 broker only in `ARMS` (H 6/120k/12k, eval 40/800k/60k),
  `MAX_SPEND` ($0.25) and `X-Title`. Its tests pass (7 tests). The #32
  broker file is preserved byte-for-byte at
  `research/hsm-032/isolation/broker.py`
  (SHA-256 `566f4041…`), as is its retained evidence under
  `research/hsm-032/evidence/`.
- Static sandbox configuration review: `research-config.yaml` (inherited
  from #32 assets) has memory off, user profile off, no memory provider,
  no MCP servers, toolsets terminal+file, curator/background/title
  generation off. `launch.sh` (inherited) uses bubblewrap with all
  namespaces unshared, cleared environment, read-only root, writable
  sandbox HOME + `/work`, and the broker socket as the only exit —
  controller requests are recall-free by construction (sandbox content
  only, saved by the broker as audit evidence).
- Credential handling is fail-closed in broker code: a missing
  `OPENROUTER_API_KEY` line or an expired controller OAuth token raises
  `Refused` before dispatch; no key was created for #32 and none is
  created here; the same single existing credential line is the only
  route when authorized.

## What is missing on this host (pre-dispatch gate)

`~/hsm-032-research/` (retained sandbox HOME, native pin checkout,
broker state) does not exist on this host (`Valinor`). The retained
#32 host broker with the superseded prefix check is therefore neither
present to preserve in place nor usable; the corrected repository
implementation above replaces it. Before any dispatch on host `hermes`:

1. Recreate the sandbox from the #32 assets: native Hermes at pin
   `750c82d8c6ea29fe0d431cd71d4baef86692eb64` (unmodified),
   `hermes profile create research --no-skills --no-alias` inside the
   sandbox HOME, `research-config.yaml` copied in, fake placeholder
   token in the profile `.env`. Review `/work` contents first; earlier
   artifacts persist across sessions.
2. Start the **#34** broker (`broker.py` here) with a fresh state
   directory and ledger; confirm `/experiment/status` reports the #34
   ceilings and approved model; run `test_broker034.py` against it.
3. Inside a clean session, verify no production skill content, no
   Engram tools and no recall surface are reachable (tool list +
   config readback), and that outbound network fails except via the
   broker socket.
4. Snapshot production metadata (mtimes/sizes of
   `~/.hermes/.env`, `~/.hermes/config.yaml`,
   `~/.claude/.credentials.json`) before and after the first dispatch;
   require byte-identical metadata (no reads of production skill
   content are needed or permitted).
5. Confirm the authorization receipt (`experiment/AUTHORIZATION.json`)
   matches the frozen preregistration hash, model and ceilings.

Any failure above stops dispatch (fail closed). Controller-model calls
inside the qualified session are accounted separately by the broker and
do not consume experiment ceilings.

## Retained limitations (from #32, unchanged)

Bubblewrap under the same Unix user (not a VM/separate account); system
`/usr` visible; broker trusts whoever opens its socket (mode-700
directory); OpenRouter account logging settings cannot be checked with
an inference key (owner confirmed both off for #32); OpenRouter screens
for CSAM even under ZDR. All recorded privacy incidents from earlier
issues remain OPEN and unresolved; nothing here closes or cleans them.
