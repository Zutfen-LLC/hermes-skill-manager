# HSM-009 release recommendation

**Verdict: `GO_PROPOSAL_ONLY_WITH_LIMITATIONS`**

This is a recommendation for maintainer review, not a release. Nothing has been tagged, published, merged or deployed.

The qualified product is a **read-only monitor and proposal previewer** for Hermes skill packages. It is **not an automated
skill compactor**, and it must not be marketed as one while
[#20](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/20) remains unqualified. It cannot apply, stage, recover or
roll back a proposal, and validation is neither semantic equivalence nor authorization. Read the [release guide](release-guide.md)
for operation and the [generated evidence](qualification/hsm-009/summary.md) for every measured number cited here.

## Why a GO, and why only with limitations

| Criterion | Result | Evidence |
| --- | --- | --- |
| Demonstrated functionality | **Demonstrated on synthetic content; not demonstrated on the owner's profile.** | 12 synthetic skills, 5 validated proposals, 4 legitimate `no_changes`, 3 correct rejections; 0 validated proposals on the owner's profile (see limitation 1). |
| Reproducibility | **Met.** | Deterministic proposals (repeat digests identical in every run, synthetic and actual); a committed harness regenerates the synthetic evidence; the guide's commands run unmodified in a fresh offline-installed venv. |
| Privacy | **Met.** | No network, model, credential or transmission; actual-profile evidence stays private; the published aggregate passed a gate that rejects any skill name, package digest or profile path. |
| Native behaviour preservation | **Met.** | Packages, ownership/lock/pin metadata and per-round native outcomes identical across five arms; the accepted background-review learning persisted in every arm; zero native bytes changed on the owner's profile during qualification. |
| Operational isolation | **Met.** | The deployed timer, service and executable were not touched; every actual-profile manager call ran with the profile read-only in an empty network namespace; the production inventory database hash and mtime were unchanged. |

Proposal-only is the intended boundary and the absence of native intervention does not by itself block it. The limitations
below are why the verdict is not an unqualified `GO_PROPOSAL_ONLY`.

## What was qualified

### Synthetic repeated-learning pilot (pinned Hermes v1.0.2)

Twelve scripted learning rounds over twelve disposable skills (small growers, corrections-heavy, incident accumulation,
duplicated/overlapping procedures, existing references, a legitimate 45,000-character procedure, approval/security/exception/recovery
safeguards, two near-ceiling packages, and locked, pinned and user-owned packages) in five profiles with identical scripted
loopback inference:

* **A** native only; **B** native plus a recurring read-only reconcile after every round; **C** the optional adapter absent,
  enabled, and faulting (a consumer that raised 296 times, a malformed manager config and an unwritable state directory).
* **Native learning was identical in all five arms**: package digests, `created_by`/`locked`/`pinned` metadata and every
  per-round accept/refuse outcome. Native itself refused every write to the locked skill and, once the exact 100,000-character
  full-file limit was reached, to the near-ceiling skills (1 of 12 and 3 of 12 rounds accepted). The faulting arm's manager failed
  all 13 reconciliations (exit 1) and `doctor` exited 1, and native learning was unaffected.
* Manager cost per reconcile: about 0.12 s wall and CPU, about 23 MiB; database 106 KB to 537 KB over 13 scans of 12 skills. The
  manager adds **zero inference requests and zero spend**. Loopback traffic was 24 scripted requests per arm (plus the 9 of the
  accepted background-review fixture); token figures are `ceil(bytes/4)` observations, not billing.
* Proposals against the arm-A end state: 5 `proposed` and independently `validated` (body 99,253 to 1,057 characters at best;
  25,060 to 3,821 common-path characters for the incident accumulator; full-file headroom recovered 6,461 to 98,196 characters),
  4 `no_changes` (corrections-heavy, duplicated/overlapping, legitimate large, near-ceiling legitimate procedure) and 3 `rejected`
  (`locked`, `pinned`, `ownership_unknown`). `proposal apply` refused every attempt: nothing persisted and nothing staged.
* Scripted task fixtures (common-path rules and conditional incident lookups through native `skill_view`) passed 100% for original
  and proposed packages; every moved incident was reachable through the one added reference, and every reference was accessible.

### Recurring maintenance (standalone, no Hermes): 13 of 13 cases

Complete and partial observations (exit 0/3, baseline preserved, absence never inferred from a partial scan), unchanged and
growing packages, newly observed and no-longer-observed packages, bounded retention (95 attempts retained 91 snapshots and the
baseline), five SIGKILL interruptions of a 900-package scan (database integrity `ok` each time, clean recovery, no leftover
files), corrupt/locked/read-only/sidecar database failures (fail closed, database untouched), profile-binding refusal, a
bounded sequential **qualification-only** proposal batch (stops on item count and time budget, skips ineligible packages without
forcing them, no native file changed), stale/changed-source/changed-protection/tampered-candidate/tampered-diff proposals all
rejected, `apply` refused in every case before native mutation or staging, and a concurrent native writer that completed 483 writes
without error while reconciliation ran. Batch application and unattended proposal generation were **not** added to any scheduler.

### The owner's actual profile (read-only; complete evidence private)

* Identity: the installed Hermes is the pinned v1.0.2 revision with clean tracked files; compatibility `supported`.
* Population: 407 packages (191 active, 216 archive), 100% measured. Active ownership: 125 agent-managed, 6 bundled, 60 unknown; 10 locked, 2 pinned.
* **Native headroom:** none over the limit, but **five active skills sit 15, 23, 199, 225 and 263 characters under 100,000** (full file, frontmatter
  included) and a sixth is 6,343 under. Any native write that adds more than that many characters to one of the first five will be refused. All five were created in the last 6.6 to 16.6 days
  (native ledger) at a mean of 6,000 to 15,000 characters per day; the three older ones grew by 62, 0 and 0 characters in the last seven days.
* Natural growth: only hours of retained history exist (the scheduler has not yet fired); between the two preview scans body size grew
  3,386 characters in 46 minutes and a fresh isolated observation 6.4 hours later found 5 changed packages (+5,269 body characters) and one
  new package. The native ledger gives the longer view: across the active population full-file characters changed by +3.6% over 14 days
  and +3.9% over 30 days net, with +689 k/+561 k gross growth and −559 k/−450 k gross shrinkage.
* **Proposals:** see limitation 1. With the profile exactly as configured, every sampled package was rejected. On an isolated copy with the configuration's
  semantic values re-expressed literally, a bounded 40-package dry-run probe of the top-ranked active candidates produced 0 `proposed`,
  10 `no_changes` and 30 `rejected` (15 ownership, 13 unresolved package references, 1 locked, 1 essential), and the review sample of 7
  (near-ceiling packages first; fewer than ten because rejected packages are never used to fill the sample) produced 2 `no_changes` and 5 `rejected`.
  Protected occurrences and references verified on both `no_changes` results. No proposal was generated, so no body/capacity/package change is claimed for this profile.
* Non-mutation: 3,183 native files hashed before and after (about 55 s apart, native learning not suspended): 0 changed, 0 added, 0 removed, `config.yaml`
  unchanged; the production inventory database (4,165,632 bytes, `0600`, directory `0700`, integrity `ok` on a copy) was byte-identical.
* Deployed scheduler (read-only observation): timer enabled and waiting for its first 03:15 America/New_York fire; the one manual run is recorded with
  `status=complete` and 407/407 packages, 925 ms and about 30 MiB. **There are no timer-triggered results yet**, so scheduled reliability on this profile
  is unverified.

## Limitations (these are why the verdict carries conditions)

1. **The proposal generator was inert on the owner's profile.** (a) The literal-only native config reader treats a quoted scalar containing a token that begins
   with `*`, `&` or `!` as YAML indirection; the owner's config has one such value, so approval state is `unknown` and *every* package is rejected as
   `native_write_approval_unknown`. The real values are `write_approval: false`, `inline_shell: false`, no external directories (read with a real YAML parser). This fails
   safe, but a false positive on ordinary config text makes the feature unusable for this owner until the reader is corrected. (b) Even setting that aside, the 40 top-ranked
   active candidates yielded no proposal: the largest packages carry existing broken or ambiguous references or conflicting ownership markers, and the rest had nothing the
   conservative rules may safely move. The deterministic rules are narrow by design, and the synthetic best case (generic incident filler) should not be extrapolated to real skills.
2. **Disk growth.** Each retained snapshot stores the full file manifest: about 1.6 MB per daily scan on a 3,183-file profile, roughly 150 MB at the default 92-snapshot retention
   (measured on an isolated copy; the deployed history has 3 scans). Retention bounds count, not bytes.
3. **Effectiveness is unqualified.** Fixture preservation is lexical. No model-driven behavioural comparison was run, so no claim is made that a shorter skill is as effective,
   cheaper in practice or better for learning. Guidance effectiveness (HSM-006: 1 of 2 opted-in foreground requests, 0 of 7 automatic-review requests) is a separate question from
   hook transport (preserved in every arm) and remains unproven; autonomous guidance stays inactive per HSM-017.
4. **No intervention path.** Apply, staging, recovery and rollback are unsupported (#20). The five near-ceiling skills above will have native writes refused with no supported
   manager remedy.
5. **Short history.** Longitudinal growth on the actual profile rests on the native ledger, which records tool mutations only; skills with no ledger events are treated as unchanged.
6. **Scope.** One Hermes revision, Linux, one profile, one operator. The `review_digest` is a binding, not an approval, signature or lock.
7. Interrupted-mutation, disk-full and rollback behaviour of an *apply* path is untested because no apply path exists.

## Conditions and recommended follow-ups (maintainer decisions)

* **Before relying on proposals for this owner:** correct the config reader's indirection check (it should not treat tokens inside quoted scalars as anchors, aliases or tags)
  with its own change, regressions and review. This qualification deliberately did not alter accepted HSM-007/008 behaviour. Also consider a specific reason code for
  "configuration could not be read literally" rather than the generic `native_write_approval_unknown`.
* **Release as monitoring first.** The inventory, ranking and headroom reporting are the demonstrated value on this profile (it surfaced the five at-ceiling skills). Describe
  proposals as an experimental preview that may legitimately return nothing.
* Document and monitor database growth (or lower `--retain-scans`) before adding more scheduled history; consider a follow-up on storing manifests more compactly.
* Keep the deployed preview scheduler as is; moving it to a release build is a separate operator action (see the guide). Re-inspect it after its first scheduled fire.
* Track [#20](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/20) independently; its acceptance criteria are untouched here.
* The version string is unchanged (`0.1.0`, as in the deployed preview); decide on versioning at release time.

## Reproduction and retained dependencies

The synthetic and recurring results regenerate from [`qualification/`](../qualification/README.md); the guide's commands are verified by `verify_guide.py`. Owner-private material (full
actual-profile evidence, candidate artifacts and the isolated copy) lives outside the repository and outside every native skill store, and is retained until the maintainer
decides otherwise.
