# Hermes Skill Manager

Keep [Hermes Agent](https://github.com/NousResearch/hermes-agent) skills concise as the agent learns from new tasks.

The standalone Python CLI (`hermes-skill-manager`) provides diagnostics, filesystem inventory, advisory growth and maintenance reports from profile-local inventory history, and reviewable local compaction proposals directly from eligible physical packages. Proposals do not require inventory history or the optional observer-only adapter. [Experimental authoring guidance](docs/experimental-guidance.md) is separate from the adapter and disabled by default.

The release verdict is **`GO_MONITORING_ONLY`**. Monitoring, ranking and native headroom reporting are qualified. Proposal generation remains experimental; zero proposals were validated on the actual profile. Native application, staging, recovery and rollback remain unsupported and depend on [#20](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/20). This is not an automated skill compactor. Start with the [release guide](docs/release-guide.md) and the [release recommendation](docs/release-recommendation.md).

No Hermes installation, initialization, model, API credentials or network access is required for the standalone CLI. The optional adapter is removable without changing native Hermes skill files.

## Why skill size matters

Hermes loads the full `SKILL.md` when it uses a skill. A troubleshooting procedure that accumulates a new incident report after every run can eventually bury the instructions the agent needs. [Hermes already supports on-demand references and advisory linting](https://hermesagent.com/docs/user-guide/features/skills). This project will track changes over time and help maintainers decide where to consolidate.

For example, three reports about failed CI retries might all teach the same rule.

> Before accepting a retried CI run, identify the original failure and verify that the retry covered every required test.

Keep that rule beside the verification step. Put provider-specific commands in a linked reference and leave individual run histories in the issue tracker. If a particular failure requires a different recovery step, preserve that exception.

## Install and remove the standalone CLI

Supported Python versions: Python 3.11 and later (declared `>=3.11`; locally exercised on CPython 3.11, 3.13 and 3.14; automated CI runs standalone tests on 3.13 and native Hermes integration on 3.14). Runtime dependencies: none beyond the standard library.

```sh
git clone https://github.com/Zutfen-LLC/hermes-skill-manager
cd hermes-skill-manager
python -m venv .venv
. .venv/bin/activate
python -m pip install .
hermes-skill-manager --version
hermes-skill-manager doctor
```

Remove the CLI:

```sh
python -m pip uninstall hermes-skill-manager
rm -rf .venv
```

`python -m hermes_skill_manager` is an equivalent module entry point.

## CLI commands

```sh
hermes-skill-manager --help
hermes-skill-manager --version

hermes-skill-manager doctor
hermes-skill-manager doctor --json
hermes-skill-manager doctor --profile coder
hermes-skill-manager doctor --root /path/to/profile --json

hermes-skill-manager inventory scan --profile coder
hermes-skill-manager inventory report --profile coder --json
hermes-skill-manager inventory reconcile --profile coder
hermes-skill-manager inventory maintenance --profile coder --json
hermes-skill-manager inventory migrate --root /path/to/profile --json

hermes-skill-manager adapter install --profile coder
hermes-skill-manager adapter remove --profile coder

hermes-skill-manager references --package /absolute/path/to/synthetic-package --json
hermes-skill-manager proposal generate --profile coder --skill demo
hermes-skill-manager proposal generate --profile coder --skill demo --json
hermes-skill-manager proposal generate --profile coder --skill demo --artifact-dir /path/to/review/proposal-1
hermes-skill-manager proposal validate --root /absolute/profile --skill demo --artifact-dir /path/to/review/proposal-1 --json
hermes-skill-manager proposal apply --root /absolute/profile --skill demo --artifact-dir /path/to/review/proposal-1 --reviewed-digest DIGEST --json  # always refuses
```

Examples use synthetic profile names and paths. The CLI never modifies native Hermes `config.yaml`; `adapter install` and `adapter remove` only manage `<profile-root>/plugins/hermes-skill-manager`. `proposal generate` never modifies native skills: it is a dry run unless `--artifact-dir` (outside all observed native skill stores) is given.

Inventory is read-only with respect to Hermes. A scan writes only manager-owned SQLite state, and a report never scans. See [inventory scope, JSON, storage and migration recovery](docs/inventory.md), the [read-only preview, ranking and daily reconciliation guide](docs/maintenance.md), [reference diagnostics](docs/reference-diagnostics.md), [compact manifest qualification](docs/qualification/hsm-023.md), and [reviewable compaction proposals](docs/proposals.md).

## Diagnostics and exit codes

`doctor` is read-only. It does not create profile, manager or state directories. With `--json` it emits a stable document (`schema_version: 1`) containing:

- `manager`: package version, Python runtime and compatibility.
- `profile`: selected profile name/root, selection source, availability, readability/writability, skills directory and manager paths.
- `config`: manager configuration path, status (`missing`, `valid`, `invalid`, `unreadable`, `unavailable`) and schema version.
- `hermes`: presence (`detected`, `not_found`, `unknown`), install root, version/revision (from `install-stamp.json` when present), compatibility and native plugin-list parse status. Hermes is detected read-only at `${HERMES_HOME:-$HOME/.hermes}/hermes-agent` (and the derived Hermes root's `hermes-agent`); nothing from Hermes is imported or executed. Plugin names are not echoed.
- `adapter`: installation state, manifest validity, configured enablement and `runtime_loaded: "unverified"`.
- `checks`: named checks with statuses `ok`, `unknown`, `unavailable`, `incompatible` or `error`.
- `status` and `exit_code`.

Exit codes:

- `0`: diagnostics completed; the state is supported. An absent Hermes installation, absent adapter, or uninitialized default profile is a supported standalone state.
- `1`: actionable problem — invalid/unreadable manager configuration, invalid adapter installation, or an unavailable/inaccessible explicitly selected profile (`--profile`, `--root`, `HERMES_HOME`, sticky `active_profile`), or an incompatible component.
- `2`: command-line usage error.

The adapter is never reported as operational merely because files exist. Diagnostics distinguishes verified compatibility with the tested Hermes revision from `untested`, `unknown`, `unavailable` and `incompatible` states. No credentials, unrelated environment variables or private file contents are included.

## Profiles and configuration

Profile selection precedence (highest first):

1. `--root PATH` (explicit profile root).
2. `--profile NAME` (`default` or `<hermes-root>/profiles/<name>`).
3. `HERMES_HOME` (must be an absolute path).
4. Sticky `<hermes-root>/active_profile` file (Hermes convention).
5. Default `<hermes-root>` (`$HOME/.hermes` when `HERMES_HOME` is unset).

`<hermes-root>` follows Hermes's rules: when `HERMES_HOME` is unset it is `$HOME/.hermes`; a `HERMES_HOME` under `$HOME/.hermes` keeps that native root; a custom absolute `HERMES_HOME` is the root itself (or the parent of its `profiles/` directory when it points at `<root>/profiles/<name>`). Profile names are normalized like Hermes: `default` is case-insensitive, other names are lowercased and must match `[a-z0-9][a-z0-9_-]{0,63}` without reserved names (`hermes`, `default`, `test`, `tmp`, `root`, `sudo`). Named profile directories must exist with a Hermes identity marker (`config.yaml`, `.env`, `SOUL.md`, `profile.yaml`, `auth.json` or `state.db`) and not be tombstoned to count as available. Example:

```sh
# custom deployment root: named profiles live under /srv/team-hermes/profiles/
HERMES_HOME=/srv/team-hermes hermes-skill-manager doctor --profile coder --json
```

Manager-owned files are profile-local and separate from native Hermes files:

```text
<profile-root>/skill-manager/config.json   # optional manager configuration
<profile-root>/skill-manager/state/        # inventory.sqlite3, created by inventory scan
```

The current minimal configuration schema is:

```json
{"schema_version": 1}
```

Missing configuration is valid and means defaults. Malformed JSON, a non-object, unknown keys, a missing/invalid `schema_version`, an oversized file or a symlink are reported as invalid. Nothing is created or modified during diagnostics, profiles do not share manager configuration, and native Hermes configuration is never written implicitly.

## Optional Hermes adapter

Install the adapter files:

```sh
hermes-skill-manager adapter install --profile coder
```

This copies `plugin.yaml`, `__init__.py` and `notifications.py` into `<profile-root>/plugins/hermes-skill-manager`. It does **not** enable the plugin or edit `config.yaml`. Enable it through Hermes's supported plugin configuration, for example:

```sh
HERMES_HOME="$HOME/.hermes/profiles/coder" hermes plugins enable hermes-skill-manager
```

or add `hermes-skill-manager` under `plugins.enabled` and remove it from `plugins.disabled` in the profile's native `config.yaml`. Restart Hermes sessions/gateway processes after changing plugin enablement.

Use the exact guidance printed by the manager for your selected root, not the
example path above. Commands bind the absolute, shell-quoted `HERMES_HOME`. A
named `profiles/<name>` root needs no `-p` flag; other roots explicitly use
`-p default` so a sticky `active_profile` cannot redirect the command. This
also preserves custom bases and an explicit default selection when the ambient
`HERMES_HOME` points at a named profile. Verified against the pinned v1.0.2
profile pre-parser, not inferred from the profile name.

Hermes itself expands `$VAR` in `HERMES_HOME` even after shell quoting. For
literal dollar signs (and paths containing backticks or line breaks that make
printed commands ambiguous), no native command is offered: the output names
the exact target `config.yaml` and the manual enable/cleanup edits instead.

Disable it with:

```sh
HERMES_HOME="$HOME/.hermes/profiles/coder" hermes plugins disable hermes-skill-manager
```

Remove it:

```sh
HERMES_HOME="$HOME/.hermes/profiles/coder" hermes plugins remove hermes-skill-manager
```

`hermes plugins remove` also cleans the native enable/disable lists while the
adapter files still exist. Alternatively,
`hermes-skill-manager adapter remove --profile coder` deletes only the adapter
directory and warns if native config still references it. Pinned Hermes
v1.0.2 refuses `plugins remove` after those files are gone, so the warning
provides a root-bound `hermes config edit` command plus the exact target file
and instructions to remove `hermes-skill-manager` from both `plugins.enabled`
and `plugins.disabled`. This opens your editor; it is not automatic list
cleanup. If a reliable command cannot be offered, the same target-file
instructions are printed without a command. The manager never edits native
configuration itself. Native skills and their files remain untouched in all
removal paths.

### Mutation safety and recovery

Doctor and both manager mutations check the selected directory before use.
A path ending in `profiles/<name>` is a named profile even via `--root` or
`HERMES_HOME`. Use the real path, not a symlink. A regular identity file
and a clear deletion check are required; a link alone is not identity.
If refused, verify the selection and restore the profile through Hermes;
do not clear tombstones to bypass the check. Other existing standalone
roots need neither identity files nor a Hermes install or enabled plugin.

The manager recognizes the three bundled files byte-for-byte except for
the manifest version value. `--force` permits that version change only.
Only regular bytecode files under `__pycache__` matching the current
interpreter and recompilation of the bundled modules are disposable.
Preserve and move aside caches from other interpreters. Extra files,
links, local edits and unknown builds block
removal and replacement even if doctor reports a structurally valid manifest.
Stop other writers before changing plugins. Back up and move an unrecognized
directory outside `plugins/`, inspect it for user data, then install afresh.
If publication fails the manager tries to restore the previous directory.
If rollback fails, keep the reported `.hsm-adapter-backup-*` directory;
move any conflicting destination aside before renaming the backup to
`hermes-skill-manager`. A cleanup warning after publication instead means
the new adapter is installed; inspect the leftover backup before disposal.

### Adapter contract and compatibility boundary

Tested target: **Hermes Agent v1.0.2** at revision `750c82d8c6ea29fe0d431cd71d4baef86692eb64`. Other releases are reported as `untested` or `unknown`; no compatibility beyond this tested revision is claimed.

The adapter uses supported plugin registration only and registers two observer hooks:

- `on_skill_lifecycle`: keeps bounded routing metadata (`action`, `skill_name`, `provenance`).
- `post_tool_call`: keeps only `tool_name` and `status` for `skill_manage` / `skill_view`.

It does **not** register policy/directive hooks, request middleware, tools, commands, lifecycle persistence or authoring guidance. It performs no inference calls, network access, synchronous database operations or filesystem inventory scans inside callbacks. Notification payloads never retain raw tool arguments, skill bodies, results or session content.

### Notification boundary and limitations

Notifications are **advisory, transient and process-local**. This slice deliberately has no durable notification transport. The adapter uses a thread-safe bounded ring buffer (default capacity 64, maximum 1024; overflow evicts the oldest cached notification and increments a dropped counter). An optional injected consumer (used in tests) is isolated: consumer exceptions are counted and contained. This is sufficient for a future inventory reconciler to treat hints as dirty signals, but callbacks must never be treated as authoritative persistence.

### Failure behavior

- Callback exceptions and consumer exceptions are contained and counted; they do not propagate into native operation.
- Missing hook registration or missing optional payload fields are tolerated; each hook registers independently and each callback accepts missing fields.
- Saturation drops notifications rather than growing without bound.
- Missing/invalid manager configuration or unavailable manager state does not affect the adapter or native skill operations.
- Only observer hooks are used: native foreground/background writes, usage ownership and autonomous skill learning continue with the adapter absent, disabled, healthy, failing or removed. The repository's integration suite exercises actual persisted native skill operations and reuses the deterministic background-review fixture from the research spike.

### Retained local state

- `doctor` creates and retains no files.
- Adapter installation retains only the plugin files under `<profile-root>/plugins/hermes-skill-manager`.
- Adapter notifications retain no files; the in-memory buffer disappears with the process.
- Inventory history under `<profile-root>/skill-manager/state/` survives adapter removal and CLI uninstall.

## Development and tests

Standalone tests need only Python's standard library plus optional packaging tools for the wheel/clean-install test:

```sh
python -m unittest discover -s tests/standalone -p 'test_*.py' -v
```

Native integration tests require an already provisioned pinned Hermes v1.0.2 checkout and dependency environment. They stay separate from standalone tests and never touch production profiles:

```sh
HSM_IMPORTS=/path/to/hermes-agent-at-750c82d8 \
HSM_PYTHON=/path/to/that-runtime/bin/python \
python -m unittest discover -s tests -v
```

The existing HSM-002 research probe and tests under `probes/hermes-hooks/` and `tests/test_hooks.py` are preserved. GitHub Actions runs a standalone job without Hermes and a pinned Hermes integration job in disposable profiles, using job logs only (no successful-run artifacts, no secrets, no external inference).

## Design commitments

- Use supported Hermes plugin hooks and periodic scans. Keep native learning enabled without patching Hermes.
- Keep data local by default. Ordinary skill use and diagnostics require no model calls; no remote proposal provider is enabled without a verified billing bound.
- Let Hermes continue if monitoring fails. Keep the adapter optional, independently removable, and observer-only.
- Preserve required checks, permissions, approvals and recovery steps. Never truncate a file to meet a size target.
- Keep native skill files usable after uninstall. No Engram account, service or dependency.

## Roadmap boundaries

- **#5** read-only inventory history, growth and advisory ranking; no inferred permission to mutate skills.
- **#6** [opt-in foreground guidance experiment and advisory capacity API](docs/experimental-guidance.md), off by default and independent of proposals and the observer adapter.
- **#7** [reviewable compaction previews](docs/proposals.md), dry run by default with offline deterministic/fake providers. Network generation is refused because no remote billing bound is qualified. No apply or rollback.
- **#17** separate automatic-review and curator guidance research.
- **#8** independent proposal validation. Apply, staging, recovery and rollback are unsupported and deferred to **#20**.
- **#9** recurring maintenance qualification, [release guide](docs/release-guide.md) and [release recommendation](docs/release-recommendation.md) with the reproducible [qualification harness](qualification/README.md).
- **#45** [procedural decomposition and selective loading](docs/research/045-procedural-loading-addendum.md) is the primary offline hypothesis; the [original assessment and historical estimates](docs/research/045-compaction-architecture-assessment.md) are retained. No change to `GO_MONITORING_ONLY`.
- **#10** optional Engram integration, deferred until after the standalone release.

## License

[MIT](LICENSE) © 2026 Zutfen-LLC
