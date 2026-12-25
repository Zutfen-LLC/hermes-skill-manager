# Isolated Hermes `research` profile (host `hermes`)

For explicitly authorized isolated research only.

## Creation
- Native Hermes checked out at 750c82d8c6ea29fe0d431cd71d4baef86692eb64 into `native/hermes-agent` (unmodified),
  with its own Python 3.14 (`native/python`) and venv (`native/venv`, `uv sync --frozen --extra anthropic`, plus pytest).
- Inside the sandbox: `hermes profile create research --no-skills --no-alias` (no clone).
  It lives in the sandbox HOME (`sandbox/home/.hermes/profiles/research`), NOT in the production `~/.hermes`;
  production `hermes -p research` does not see it.
- Config: `research-config.yaml` copied to the profile. Profile `.env` holds only a fake placeholder token.

## Launch
1. Broker (host side, foreground of a tracked job, not a service; stop it afterwards):
   `env -i HOME=$HOME PATH=/usr/bin python3 isolation/broker.py --socket ~/hsm-032-research/run/broker.sock --state ~/hsm-032-research/broker-state`
2. `isolation/launch.sh bash -c 'cd /work && hermes -p research -t terminal,file --ignore-rules -z "$(cat /work/TASK.md)"'`
3. Put only static, sanitized instructions in `sandbox/work`. Review that directory before each new project:
   earlier sessions and artifacts persist in the sandbox HOME and `/work`.

## Effective configuration
Memory and user profile off, no memory provider, no MCP servers, no plugins, curator/background review/title
generation off, toolsets terminal + file, `--ignore-rules`. Controller: anthropic / claude-sonnet-5-6 via the broker.
One "essential" built-in skill ships with native Hermes and is present on disk; with these toolsets it was not
in the model request.

## Containment
bubblewrap: all namespaces unshared (no network), empty root remounted read-only, cleared environment.
Visible: system /usr (with /usr/local hidden), a few /etc files (synthetic passwd/group/hosts/nsswitch),
the pinned source/venv/Python (read-only), the sandbox HOME and /work (writable), the broker socket.

## Credentials
Real credentials exist only in the host broker process. It reads the one `OPENROUTER_API_KEY` line of
`~/.hermes/.env`, and the Claude Code OAuth access token read-only (never refreshed). Nothing is copied into
the sandbox. No new key was created.

## Response identity (FIX1)
The broker accepts only `deepseek/deepseek-v4.1-flash-1214` or its recorded permaslug
`deepseek/deepseek-v4.1-flash-20261214`, from DeepInfra. Anything else is charged, halts the broker and has its
output withheld. The host copy of the broker that ran HSM-032 (`~/hsm-032-research/isolation/broker.py`) was left
as it ran and still matches by prefix: copy in this one, and requalify, before any further authorized dispatch.

## Limitations
- The boundary is bubblewrap under the same Unix user, not a VM or separate account. A kernel or bwrap
  escape is out of scope, and host processes run by this user can read the sandbox.
- System `/usr` is visible.
- The broker trusts whoever can open its socket (mode 700 directory).
- Controller requests (sandbox content only) are saved in `broker-state` as audit evidence.
- The broker's limits and approved model are specific to HSM-032; change them for any new authorization.
- The controller token expires; sessions fail closed when it does.
- `run/`, `broker-state/`, `sandbox/{home,work}` and `etc/{passwd,group,hosts,nsswitch.conf}` are host-local and
  not in the repository; `etc` holds a synthetic `research` user entry, `127.0.0.1 localhost` and `files`-only lookups.
- OpenRouter account logging settings cannot be checked with an inference key (owner confirmed both off for HSM-032).
- OpenRouter screens requests for CSAM even under zero data retention.
