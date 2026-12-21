# HSM-008: reviewed proposals; native intervention not qualified

Hermes v1.0.2, source revision `750c82d8c6ea29fe0d431cd71d4baef86692eb64`.
The table distinguishes native functionality from a supported contract on
which an external manager could safely rely. HSM does not import any of
these mutation internals, register a replacement tool, or write native files.

| Path at the pin | Source evidence | HSM decision |
| --- | --- | --- |
| `skill_manage` create, full rewrite, targeted patch | `tools/skill_manager_tool.py`: `SKILL_MANAGE_SCHEMA`, `_create_skill`, `_edit_skill`, `_patch_skill`, `_guarded_write`. Native lookup resolves at call time. Targeted patch uses text matching; a match is not a compare-and-swap over the original package manifest. Full rewrite has no expected-state argument. | Native actions exist; none is qualified for reviewed package application. |
| Supporting `write_file`, targeted patch, `remove_file` | Same module: `_write_file`, `_remove_file`, `_locate_for_write`; support path checking, 1 MiB write cap, per-path write/remove. Schema takes no expected digest for overwrite or removal. | No conditional create/write/remove bound to reviewed membership or post-apply contents. |
| Native ownership and protections | `tools/skill_manager_guards.py`: `_pinned_guard`, `_curator_consolidation_delete_guard`; `tools/skill_manager_tool.py`: `_guard_agent_created_enabled`, `_find_skill`, `skill_manage`; `tools/skill_usage.py` stores protection/ownership. Essential and pin deletion protection is not equivalent to locking every edit. Native guard behavior also depends on the write origin. | Reuse the stricter HSM generation policy for validation; additionally refuse observed target aliases and unknown configuration. Never use native permission as HSM authority. |
| Capacity and lint | `tools/skill_manager_tool.py`: `MAX_SKILL_CONTENT_CHARS`, `MAX_SKILL_FILE_BYTES`, `_attach_lint_findings`; `tools/skill_linter.py`: `lint_content`. Full-file cap 100,000 characters and supporting-write cap 1,048,576 UTF-8 bytes; authoring lint is advisory, distinct from security scanning in `_guarded_write`. | Recompute HSM-006 capacity and enforce HSM-007 support bounds. Artifact lint observations are not acceptance authority; no runtime behavior or security-scan certification. |
| Ordered native operations and concurrency | `tools/skill_manager_batch.py`: `_skill_manage_batch`, `_snapshot_skills`, `_rollback`; `tools/skill_manager_tool.py`: `_skill_mutation_locks`. Ordered payload could write support before main. Native cooperative name/target locks span internal snapshot, operations and handled rollback, not the external manager's review and backup. Internal snapshots use a temp directory. No reviewed package, configuration or metadata precondition in the schema. | Ordering alone cannot fence source/identity drift, out-of-band writers or later edits. No demonstrated crash-resumable transaction or supported external lock contract. No application, including main-only edits. |
| Approval staging, rejection, replay | `approval/write_approval.py`: `stage_write`, `evaluate_gate`, `discard_pending`; `hermes_cli/write_approval_commands.py`: `_approve`, `_reject`, `_apply_one`; `tools/skill_manager_tool.py`: `apply_skill_pending`. Ordinary approval replays saved arguments, not a reviewed manifest at the lock boundary. | Do not stage. Synthetic native-only negative control shows rejection was nonmutating, but a later approval in a fresh process persisted a staged rewrite over a newer user edit. |
| Ledger and entry rollback | `tools/skill_manager_tool.py`: `_record_success` (best-effort ledger); `tools/skill_ledger.py`: `rollback_entry` checks blobs and captures current state before restoring/unlinking, but does not require that current bytes equal the entry's after state. | No durable manager transaction implied; entry rollback cannot protect later edits. |
| Curator consolidation, backup and rollback | `tools/skill_manager_guards.py`: `_curator_consolidation_delete_guard`; `tools/skill_manager_tool.py`: `_delete_skill` routes eligible curator consolidation to recoverable archive; `agent/curator_backup.py`: `snapshot_skills`, `rollback` take/restore broad store snapshots with a safety snapshot and staging. | Scoped archive recovery and store-wide recovery serve native curator operations. Neither is a manager-owned conditional package restore; do not call them for proposals. |

## Operator surface

```text
hermes-skill-manager proposal validate --root /absolute/profile --skill demo --artifact-dir /absolute/review --json
hermes-skill-manager proposal validate --root /absolute/profile --skill demo --artifact-dir /absolute/review --reviewed-digest <digest> --json
hermes-skill-manager proposal apply --root /absolute/profile --skill demo --artifact-dir /absolute/review --reviewed-digest <digest> --json
```

`validate` recomputes the deterministic transform from the physical source, including
unchanged support members, candidate hashes, protected-occurrence mapping, and
reference resolution. It checks actual private, regular candidate files and exact
delta membership, and reconstructs the diff. The skill selector and absolute profile
root must match generation. Use fresh deterministic artifacts carrying
`review_context`; legacy and other provider artifacts are not admitted. The pinned
revision is a format compatibility check, not runtime attestation.

`status: validated` returns `review_digest`. Review the validated diff and candidate
in context; do not treat `summary.txt`, advisory provenance, or the digest alone as
human approval. Re-supply the digest from a trusted out-of-band review record to
check the same binding. It binds root/selector, source identity and full manifest,
configuration fingerprint and configured roots, observed protections, full candidate
manifest/digest, and the exact report and summary bytes. This is not a signature,
semantic certification or proof that a human reviewed anything. It does not attest
to live cached/session/project config or fence writers. `semantic_equivalence` is
always `not_proven`.

`apply` requires an explicit digest and runs the same checks before returning
`status: unsupported`, exit 1, with `persisted: false` and
`native_approval_staged: false`. `rejected` (exit 1) denotes failed validation or
binding; `validated` (exit 0) is read-only. CLI usage errors exit 2. There is no
supported operation ID, backup format, ledger, inspect, rollback or recovery command:
no manager invocation can enter backed-up, awaiting-approval, applying, applied,
recovery-required or rolled-back states. Adding those surfaces without a
qualified writer would imply guarantees that do not exist. If a native tool has
independently staged an edit, use native review/rejection; do not rely on HSM to
make native replay safe.

Qualification uses synthetic disposable profiles. The five near-ceiling inputs
are checked as three validated candidates and two `no_changes`; no candidate is
applied. The native approval test is an isolated counterexample, not a supported
manager write. No file restoration, disk-full write or interrupted manager
rollback is claimed. Structural before/after observations do not establish
editorial effectiveness or general behavioral equivalence.
