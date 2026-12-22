# Hermes Skill Manager release guide (monitoring-only qualification)

HSM-009 (#9) reached **`GO_MONITORING_ONLY`**. Monitoring, ranking and native headroom reporting are qualified.
Proposal generation remains experimental; zero proposals were validated on the actual profile. Synthetic proposal
results do not qualify actual-profile effectiveness. See [the release recommendation](release-recommendation.md).

This release is a local **monitor** for Hermes skill packages. The experimental preview can build and independently
re-validate a reviewable compaction proposal for one skill, but the tool is **not an automated skill compactor**.
Native application, staging, recovery and rollback remain unsupported. They depend on a supported native
intervention contract that does not yet exist ([#20](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/20)).

## Contents

1. [Installation and clean removal](#installation-and-clean-removal)
2. [Supported Hermes versions and compatibility checks](#supported-hermes-versions-and-compatibility-checks)
3. [Standalone operation and the optional adapter](#standalone-operation-and-the-optional-adapter)
4. [Explicit profile selection](#explicit-profile-selection)
5. [Inventory, reconciliation and maintenance reporting](#inventory-reconciliation-and-maintenance-reporting)
6. [Daily report-only reconciliation setup](#daily-report-only-reconciliation-setup)
7. [Threshold and retention configuration](#threshold-and-retention-configuration)
8. [Deterministic proposal generation](#deterministic-proposal-generation)
9. [Private artifacts and independent validation](#private-artifacts-and-independent-validation)
10. [Review digest limitations](#review-digest-limitations)
11. [Unsupported: apply, staging, recovery and rollback](#unsupported-apply-staging-recovery-and-rollback)
12. [Privacy and resource overhead](#privacy-and-resource-overhead)
13. [Troubleshooting](#troubleshooting)
14. [Disable procedures](#disable-procedures)
15. [Experimental foreground guidance (disabled by default)](#experimental-foreground-guidance-disabled-by-default)
16. [Upstream autonomous-learning limitations](#upstream-autonomous-learning-limitations)
17. [Native intervention dependency #20](#native-intervention-dependency-20)
18. [The deployed scheduler versus this release candidate](#the-deployed-scheduler-versus-this-release-candidate)

## Installation and clean removal

Requirements: Python 3.11 or later and nothing else. The package has no runtime dependencies, needs no Hermes
installation, no credentials, no model and no network. Install from a checkout or a prebuilt wheel into a virtual
environment that you control.

```sh
git clone https://github.com/Zutfen-LLC/hermes-skill-manager
cd hermes-skill-manager
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
hermes-skill-manager --version
```

To build a wheel offline (needs only `setuptools>=68` and `wheel` in the build environment) and install it into a
fresh environment without any index access:

```sh
PIP_NO_INDEX=1 python -m pip wheel --no-deps --no-build-isolation --wheel-dir dist .
python3 -m venv /path/to/private-venv
PIP_NO_INDEX=1 /path/to/private-venv/bin/pip install --no-deps dist/hermes_skill_manager-*.whl
```

Do not replace an executable that a scheduler already uses until you have repeated the checks in this guide with the
new build in a separate environment. Use a different virtual environment first.

**Clean removal.** Uninstalling the package removes the command only:

```sh
python -m pip uninstall hermes-skill-manager
rm -rf .venv
```

Native Hermes skill files, configuration and usage metadata are never touched by the CLI, so they need no cleanup. The
manager's own history stays in `<profile>/skill-manager/` (see [Disable procedures](#disable-procedures)); delete that
directory yourself when you no longer want the history. The qualification harness verified that uninstalling leaves native
skill files byte-identical and the manager state in place.

## Supported Hermes versions and compatibility checks

| Component | Tested | Claim |
| --- | --- | --- |
| Hermes Agent | v1.0.2, `750c82d8c6ea29fe0d431cd71d4baef86692eb64` | Only this revision is verified. Other releases report `untested` or `unknown`; nothing is claimed for them. |
| Python | 3.11 and later (CPython 3.11, 3.13 and 3.14 exercised) | CI runs the standalone suite on 3.13 and native integration on 3.14. |
| Operating system | Linux (POSIX) | Uses no-follow descriptors; Linux is the only tested platform. |

Check compatibility for a profile before relying on any output:

```sh
hermes-skill-manager doctor --root $PROFILE
hermes-skill-manager doctor --root $PROFILE --json
```

`doctor` reads only; it never creates directories. Exit `0` means supported (absent Hermes and an absent adapter are
supported standalone states), `1` an actionable problem or an incompatible component, `2` a usage error. The `hermes`
section of the JSON reports presence, version, revision and a compatibility label. A revision other than the tested one
is not a failure of the CLI, but you should not assume proposal protection checks match that Hermes release.

## Standalone operation and the optional adapter

Everything in this guide works without Hermes installed and without the adapter. Inventory, maintenance reports and
proposals read the profile's files directly. The qualification harness runs the whole reconciliation suite with no
Hermes on the path.

The optional adapter is an observer-only Hermes plugin that holds a small in-memory ring of "something changed" hints.
It performs no inference, no network access, no filesystem scans and no database writes, and it is never a source of
truth: reconciliation reads the filesystem and ignores hints. Install or remove its files with:

```sh
hermes-skill-manager adapter install --root $PROFILE
hermes-skill-manager adapter remove --root $PROFILE
```

The manager never edits native `config.yaml`; follow the exact `hermes plugins enable/disable` guidance it prints. In the
synthetic pilot, native learning produced byte-identical skill packages with the adapter absent, enabled and faulting
(see the [release recommendation](release-recommendation.md)). Most operators should not need the adapter.

## Explicit profile selection

Always name the profile explicitly in scripts and schedules. Precedence, highest first: `--root PATH`, `--profile NAME`,
`HERMES_HOME`, the sticky `<base>/active_profile` file, then `$HOME/.hermes`. Reconciliation (`inventory reconcile`)
refuses to run without `--root` or `--profile`. Example:

```sh
PROFILE=/home/operator/.hermes
hermes-skill-manager doctor --root $PROFILE
```

Use the real path of the profile, not a symlink. State is bound to the profile root and its identity; a database copied to
another profile is refused.

## Inventory, reconciliation and maintenance reporting

`inventory reconcile` (and its synonym `inventory scan`) observes every skill package on disk and records one snapshot in
`<profile>/skill-manager/state/inventory.sqlite3`. Reports read saved snapshots and never scan.

```sh
hermes-skill-manager inventory reconcile --root $PROFILE --retain-scans 90
hermes-skill-manager inventory report --root $PROFILE --json
hermes-skill-manager inventory maintenance --root $PROFILE
hermes-skill-manager inventory maintenance --root $PROFILE --json
hermes-skill-manager inventory maintenance --root $PROFILE --location $LOCATION_ID --json
```

Exit codes for `reconcile`, `scan`, `report` and `maintenance`: `0` complete, `3` partial (some package could not be read; the last
complete baseline is preserved and absence is never inferred), `1` unavailable or storage error (the database is left as
found), `2` invalid arguments. Body characters, main-file bytes, supporting-file bytes and counts are measured
separately, and values are code points or logical bytes, never billed tokens. See [maintenance](maintenance.md) and
[inventory](inventory.md) for the data model.

The report also lets you watch **native headroom**. Hermes refuses a skill write that would take `SKILL.md` past 100,000
characters including frontmatter. The maintenance output ranks size bands; the proposal report states exact full-file
capacity before and after.

## Daily report-only reconciliation setup

Scheduled maintenance is **report-only**: it records an observation and nothing else. It does not generate proposals,
validate them or apply anything, and this release adds no unattended batch or apply path.

Copy the example units in [`docs/examples/`](examples/), replace the two placeholders (`@HSM_BIN@` for the installed
executable and `@PROFILE@` for the profile root), and install them as user units:

```sh
mkdir -p ~/.config/systemd/user
sed -e "s|@HSM_BIN@|$HOME/path/to/venv/bin/hermes-skill-manager|" -e "s|@PROFILE@|$PROFILE|" \
    docs/examples/hermes-skill-manager-reconcile.service > ~/.config/systemd/user/hermes-skill-manager-reconcile.service
cp docs/examples/hermes-skill-manager-reconcile.timer ~/.config/systemd/user/
systemd-analyze --user verify ~/.config/systemd/user/hermes-skill-manager-reconcile.service \
    ~/.config/systemd/user/hermes-skill-manager-reconcile.timer
hermes-skill-manager inventory reconcile --root $PROFILE   # first run by hand: creates the state directory
systemctl --user daemon-reload
systemctl --user enable --now hermes-skill-manager-reconcile.timer
systemctl --user list-timers hermes-skill-manager-reconcile.timer
```

The example service keeps the native profile read-only (`ProtectSystem=strict`), makes only `skill-manager/` writable, has
no network (`PrivateNetwork=yes`), runs at low CPU and I/O priority, discards output (the default text report contains skill
names and paths), and treats exit `3` (partial) as success so a partly unreadable package is recorded rather than alarming.
The first reconcile must be run by hand because the unit cannot create the state directory inside a read-only profile.
A plain cron entry also works:

```cron
15 3 * * * /home/operator/venv/bin/hermes-skill-manager inventory reconcile --root /home/operator/.hermes --retain-scans 90
```

Check scheduler health independently of the manager: the unit's exit status and `inventory maintenance` (its snapshot
timestamps and signed age) show whether reconciliation is current. Timestamps describe freshness, not service health.

## Threshold and retention configuration

Size bands are inclusive lower bounds in body characters, defaulting to 12,000 (elevated), 16,000 (maintenance candidate),
24,000 (high priority) and 40,000 (critical review). Growth flags default to 1,000 characters per day or 20 percent per day.

```sh
hermes-skill-manager inventory maintenance --root $PROFILE --body-thresholds 12000 16000 24000 40000 \
    --rapid-chars-per-day 1000 --rapid-percent-per-day 20 --json
```

Retention defaults to the 90 newest attempts plus the two newest complete snapshots if they fall outside that window
(`--retain-scans N`, 2 to 365). Use the same value in manual and scheduled runs. Retention is not a hard database size
cap: SQLite reuses freed pages but does not shrink the file. A complete baseline survives any number of later partial
attempts (verified by the qualification harness).

## Deterministic proposal generation

```sh
hermes-skill-manager proposal generate --root $PROFILE --skill demo --json
```

This is a **dry run**: it revalidates the selected package directly from the physical store (independent of the inventory
database and adapter), builds a deterministic candidate, reports it and writes nothing. Outcomes:

| Status | Meaning | Exit |
| --- | --- | --- |
| `proposed` | A candidate exists. It must still be reviewed by a human. | 0 |
| `no_changes` | No safe mechanical change was found. This is a legitimate result and nothing is forced. | 0 |
| `rejected` | The package is ineligible or unverifiable. A stable `reason` code explains why. | 1 |

The generator only deduplicates adjacent byte-identical plain paragraphs and relocates positively identified descriptive,
optional or dated incident prose verbatim into `references/<topic>.md`, leaving a pointer. It never rewrites rule text, never
moves headings, triggers, code, or paragraphs carrying mandatory, approval, security, recovery or exception language, and never
merges overlapping procedures. It can legitimately propose nothing for a large, well-structured skill.

Eligibility is deliberately conservative. A package is skipped when it is locked or pinned, essential, bundled, hub-installed,
not agent-managed (or ownership is conflicting or unknown), when native write approval is active or **cannot be determined from
`config.yaml`**, when it holds unresolved or unsupported package references, or when it falls outside the supported source
limits. Missing information is treated as a reason to refuse, not to guess.

> **Known limitation.** The native config reader accepts only literal YAML. A `config.yaml` containing a quoted value that
> includes a token starting with `*`, `&` or `!` is treated as "YAML indirection", approval state becomes unknown and every proposal
> for that profile is rejected as `native_write_approval_unknown`. This fails safe but can make the generator inert on real
> profiles (it did on the qualified owner profile; see the release recommendation).

Remote inference is refused. `--provider openai-compatible` fails before reading credentials; no source content is ever
transmitted and the default provider makes zero calls at zero cost.

## Private artifacts and independent validation

Pass `--artifact-dir` (a new or empty private directory **outside** every skill store) to keep the proposal:

```sh
hermes-skill-manager proposal generate --root $PROFILE --skill demo --artifact-dir $REVIEW/demo-1 --json
hermes-skill-manager proposal validate --root $PROFILE --skill demo --artifact-dir $REVIEW/demo-1 --json
hermes-skill-manager proposal validate --root $PROFILE --skill demo --artifact-dir $REVIEW/demo-1 --reviewed-digest $DIGEST --json
```

Artifacts are created `0700`/`0600` and contain the full proposal report, a unified diff, a summary and the candidate files.
They include skill text, so keep them private and do not publish them. `validate` independently re-derives the transform
from the physical source, checks every candidate byte, the exact membership, the protected-occurrence mapping and reference
resolution, and rejects stale artifacts. The qualification harness confirmed rejection when the source changed after
generation, when protection changed (locked) and when a candidate or diff byte was altered. `validated` is exit `0`;
`rejected` is exit `1`.

## Review digest limitations

`status: validated` returns a `review_digest` binding the profile, selector, source manifest, configuration fingerprint,
observed protections and the exact candidate, report and summary bytes. Re-supplying it checks the same binding. It is **not**
a signature, **not** approval, **not** a lock on other writers, **not** proof that the live Hermes process sees the same
configuration, and **not** evidence of semantic equivalence: reports always say `semantic_equivalence: not_proven`. A person must
read the diff before the content could ever be used. Structural containment (every original block accounted for verbatim) is
what is checked, not whether the shorter skill still teaches the same thing.

## Unsupported: apply, staging, recovery and rollback

`proposal apply` exists only to say no:

```sh
hermes-skill-manager proposal apply --root $PROFILE --skill demo --artifact-dir $REVIEW/demo-1 --reviewed-digest $DIGEST --json
```

It runs the same checks, then returns `status: unsupported` (exit `1`, `persisted: false`,
`native_approval_staged: false`) **before** any native mutation or approval staging, for every input, including a valid
proposal with a matching digest. There is no backup format, journal, recovery command or rollback command, and none should be
inferred. At the pinned Hermes revision the native write path has no expected-state precondition, approval staging replays
saved arguments (a synthetic replay overwrote a later edit), and ledger rollback does not condition on the exact post-apply state.
Do not apply a proposal by hand-editing skill files while Hermes may also be writing them: there is no supported way to do that
safely. If you decide to change a skill from a proposal, treat it as an ordinary human edit through Hermes's own tools, with
Hermes's own review and approval policy. Track [#20](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/20).

## Privacy and resource overhead

* No network, model or credential is used by any command, and `--allow-skill-transmission` does not enable a provider.
* Manager state (`skill-manager/`) is owner-only; reports contain names and paths, so treat them as private. The text report is
  not suitable for a shared journal; keep scheduled output discarded or sanitized.
* Qualification measured, on the owner's actual profile (407 packages, 191 active, 3,183 files), a fresh reconcile of about 0.86 to 0.9 s
  wall and CPU and about 31 MiB peak memory, stored-report and maintenance reads of about 0.1 to 0.15 s at about 25 to 30 MiB,
  and a dry-run proposal of about 0.5 s (median) to 1.1 s (maximum) at about 26 to 32 MiB. Each synthetic 12-skill scan cost about
  0.12 s and about 23 MiB.
* **Database growth is the main cost.** Each retained snapshot stores the whole file manifest: about 1.6 MB per additional daily
  snapshot on that 3,183-file profile (measured on an isolated copy), so roughly 150 MB at the default 92-snapshot retention.
  Growth scales with the number of files, not with the number of changed skills. Plan the disk accordingly or lower
  `--retain-scans`; retention bounds snapshot count, not file size, and SQLite does not shrink the file.
  New databases use compact schema-2 manifest storage and existing schema-1 databases stay unchanged until an explicit
  `inventory migrate`; see [inventory](inventory.md#explicit-migration-backup-and-recovery) for the verified backup,
  migration prerequisites, disk-space needs and measured synthetic tradeoffs.
* Inference requests, tokens and spend added by the manager are zero.

## Troubleshooting

| Symptom | Likely cause and action |
| --- | --- |
| `doctor` exit 1 | Selected profile missing, tombstoned or unreadable, invalid `skill-manager/config.json`, or an incompatible component. Read the printed check. |
| `reconcile` exit 3 | Partial observation: an unreadable or unstable package. Fix the permissions; the previous complete baseline is intact. |
| `reconcile` exit 1, "different profile binding" | The database belongs to another profile identity. Do not copy databases between profiles. |
| `reconcile` exit 1, "preserve database and sidecars" | Corrupt or unexpected database, sidecar or journal. Stop all writers, keep the files together, and if restoring a verified backup follow the clean-state procedure in [inventory](inventory.md#explicit-migration-backup-and-recovery) (displace the entire database and sidecar set together; never overwrite the database while sidecars remain). The manager never repairs in place. |
| `reconcile` busy | Another writer holds the database; the manager waits briefly then exits 1 without changing anything. Retry later. |
| proposal `rejected`, `native_write_approval_unknown` | `config.yaml` could not be read literally (see the known limitation). Nothing was written. |
| proposal `rejected`, `unresolved_reference` | The source package already refers to a missing or unsupported package file or link. Fix the skill first; the generator will not paper over it. |
| proposal `rejected`, `locked`, `pinned`, `essential_skill`, `ownership_not_agent_managed`, `ownership_unknown` | Native protection or ownership; honour it. |
| proposal `no_changes` | Nothing safely movable. Not an error. |
| `validate` rejected (`source_changed`, `protection_changed`, `configuration_changed`, `artifact_changed_during_review`, ...) | The world moved since generation. Generate again. |
| `apply` returns `unsupported` | Expected. See above. |

Run `hermes-skill-manager doctor --root $PROFILE --json` first when in doubt; it is read-only.

## Disable procedures

* **Scheduled reconciliation:** `systemctl --user disable --now hermes-skill-manager-reconcile.timer`, then remove the unit files
  and run `systemctl --user daemon-reload`. Or delete the cron line. Retained history is unaffected.
* **Adapter:** `hermes plugins disable hermes-skill-manager` for the profile, restart Hermes sessions, and optionally
  `hermes-skill-manager adapter remove --root $PROFILE`. Native learning behaves identically in every state.
* **Everything:** uninstall the package; native files are untouched. Remove `<profile>/skill-manager/` only when you want to discard history.
* **Experimental guidance:** it is disabled unless you separately enable that plugin; see below.

## Experimental foreground guidance (disabled by default)

An opt-in plugin can add one line of authoring guidance to explicit foreground skill-update turns
([experimental guidance](experimental-guidance.md)). It stays **disabled by default** and is not part of this release's
recommended configuration. In HSM-006 it reached 1 of 2 opted-in foreground requests and 0 of 7 automatic-review requests, and
no editorial benefit was established. It is independent of the adapter and of proposals.

## Upstream autonomous-learning limitations

HSM-017 found no trusted, host-authored execution-purpose signal for automatic review, background forks, curator consolidation
or delegated learning on Hermes v1.0.2. That means no honest way to steer autonomous learning from outside Hermes, so autonomous
guidance remains inactive. See [the research note](research/017-autonomous-learning-guidance.md). Native learning keeps writing
whatever it writes; the manager observes the result.

## Native intervention dependency #20

Programmatic application, approval staging and rollback depend on a supported native intervention contract (package-identity
preconditions checked at the native write boundary, replay that binds immutable reviewed state, ordered recoverable multi-file
writes, and rollback conditioned on the exact post-apply state). That is [#20](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/20).
Until it is qualified and accepted, this release remains qualified for monitoring only, not automated skill compaction.

## The deployed scheduler versus this release candidate

These are separate things and this release candidate changes neither the scheduler nor the runtime it uses:

| | Deployed preview (HSM-PREVIEW-02) | Release candidate (this guide) |
| --- | --- | --- |
| Executable | A preview wheel installed in a dedicated virtual environment | Built offline from this repository into a separate private environment |
| Schedule | User timer, daily 03:15 America/New_York, `Persistent=yes` | Example units in `docs/examples/`; not installed anywhere by this release |
| Commands available | `doctor`, `adapter`, `inventory` only (no `proposal` command, no guidance plugin; code differs from this release in `cli.py` and seven added files) | Adds `proposal generate`, `proposal validate` and the always-refusing `proposal apply` |
| Wrapper | A small runner that emits one sanitized journal summary line | The example unit discards output instead |
| Retention | 90 attempts plus required complete baselines | Same default |
| Action | Read-only reconciliation | Read-only reconciliation (identical) |

Moving the deployed timer to a release build is a separate operator action that the qualification deliberately did not
perform. Do it by installing the new wheel into a new environment, repeating the checks above, then pointing the unit's
`ExecStart` at it.
