# HSM-009 release recommendation

**Verdict: `GO_MONITORING_ONLY`**

This is a recommendation for maintainer review, not a release. Nothing has been tagged, published, merged or deployed.

The qualified release scope is **read-only monitoring** for Hermes skill packages. Proposal generation is an experimental preview, not a qualified release capability. It is **not an automated
skill compactor**, and it must not be marketed as one while
[#20](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/20) remains unqualified. It cannot apply, stage, recover or
roll back a proposal, and validation is neither semantic equivalence nor authorization. Read the [release guide](release-guide.md)
for operation and the [generated evidence](qualification/hsm-009/summary.md) for every measured number cited here.

The pinned synthetic fixtures show that proposal generation can work under controlled conditions. The corrected actual-profile
probe did not return an eligible proposal. Do not extrapolate synthetic savings to operational use or impose a yield target.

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

### Corrected actual-profile qualification

* The pinned native parser and the literal configuration reader agreed on the relevant settings. No configuration rejection
  masked the actual proposal results. Unsupported configuration remains fail-closed.
* The actual configuration and source were used in the read-only, network-isolated coverage probe: **40 attempted,
  zero proposed, 10 no-change, 30 rejected** (15 ownership, 13 unresolved references, one locked, one essential).
  The bounded representative sample yielded **seven attempts, two no-change, five rejected**, and zero validated proposals.
  Sample and coverage overlap; do not add their counts. Recoverable capacity from validated actual proposals was not demonstrated.
* No isolated-equivalent proposal arm was claimed or run. The historical skills-only copy omitted configuration; it was
  counterfactual, as is the corrected copy used only to measure database growth. The corrected copy grew approximately
  1.7 MB per additional scan; this is not an actual production growth rate.
* Profile source, configuration, native protection metadata and production inventory were unchanged during the corrected
  live observation. No actual-profile apply command was invoked. Full receipts remain owner-private.
* A natural timer trigger was not yet available at observation. The existing scheduler was neither started nor changed.

## Limitations and next slice

The smallest next product slice is a read-only, source-bound reference diagnostic: distinguish proven missing targets,
unsupported syntax and literal examples from real dependencies, backed by pinned native resolution tests. Require positive
reference preservation before changing proposal eligibility. Keep ownership, lock, pin, approval and unresolved-reference
protections intact. Do not change thresholds to force proposal yield. The current rules may legitimately return no changes.

Monitor snapshot growth separately. Model-driven behavioural equivalence, autonomous guidance effectiveness, apply,
approval staging, recovery and rollback remain unqualified and outside this release. Keep #20 separate.

## Reproduction and retained dependencies

The synthetic and recurring results regenerate from [`qualification/`](../qualification/README.md); the guide's commands are verified by `verify_guide.py`. Owner-private material (full
actual-profile evidence, candidate artifacts and the isolated copy) lives outside the repository and outside every native skill store, and is retained until the maintainer
decides otherwise.
