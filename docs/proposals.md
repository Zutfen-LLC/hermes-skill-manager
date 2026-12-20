# Reviewable compaction proposals

`hermes-skill-manager proposal generate` selects **one** explicit skill, revalidates it directly from the physical profile store, and builds a private, local compaction candidate. Native skill files are never modified by this command. There is no apply, backup, rollback or ledger write here; those remain separate work.

The default is a dry run: the command computes and reports the candidate but writes nothing. Pass `--artifact-dir` to publish the proposal artifacts to a new (or existing empty, private) directory outside the profile's native `skills/` store.

## Commands

```sh
# dry run (no files written); JSON adds the full report without block excerpts
hermes-skill-manager proposal generate --root /srv/synthetic/profile --skill demo
hermes-skill-manager proposal generate --root /srv/synthetic/profile --skill demo --json

# write proposal artifacts outside the native skill store
hermes-skill-manager proposal generate --root /srv/synthetic/profile --skill demo \
  --artifact-dir /srv/review/proposal-demo-1

# deterministic fake provider (CI/qualification); explicit selection + cost bound
hermes-skill-manager proposal generate --root /srv/synthetic/profile --skill demo \
  --provider fake --max-cost-usd 0.01 --fake-mode ok

# reuse advisory findings from the pinned Hermes linter (explicit opt-in)
hermes-skill-manager proposal generate --root /srv/synthetic/profile --skill demo \
  --native-hermes /path/to/hermes-agent-at-750c82d8
```

Exit codes: `0` for `proposed` or `no_changes`; `1` for a rejected/failed generation (the JSON report carries a stable `reason` code); `2` for command-line usage errors.

`--skill` accepts a directory name, a `category/name` relative path, or a declared frontmatter name that is claimed by exactly one physical package. Directory/path matches take priority like native lookup. Aliases (symlinks), path escapes (`..`, absolute paths) and archive paths are rejected.

## Eligibility and native protection

The selected package is revalidated independently of the manager's SQLite inventory, alias routes, adapter notifications and historical records. The scanner walks the local `<profile>/skills` store with no-follow descriptors and reads native metadata directly.

Protection and ownership mirror the pinned Hermes v1.0.2 guards (`750c82d8c6ea29fe0d431cd71d4baef86692eb64`):

| Condition | Observation | Proposal disposition |
| --- | --- | --- |
| `locked: true` in `.usage.json` (any key bound to the package: declared name, directory basename, relative path) | blocks every native `skill_manage` action; corrupt sidecar is uncertain | skip (`locked` / `lock_state_unknown`) |
| `pinned: true` in `.usage.json` | blocks deletion only natively; edits allowed | skip (`pinned`) |
| `ESSENTIAL_SKILLS` (`hermes-agent`) | permanently pinned natively | skip (`essential_skill`) |
| `.bundled_manifest` / `.curator_suppressed` name | bundled marker | skip (`ownership_not_agent_managed`) |
| `.hub/lock.json` name or install path | hub-installed | skip (`ownership_not_agent_managed`) |
| `created_by` / `agent_created` | `agent` or `agent_created: true` is the curator-management opt-in; `installed`, `learn`, `null` or missing are not | only `agent-managed` is eligible |
| conflicting markers | agent marker plus bundled/hub/installed | skip (`ownership_not_agent_managed`, `ownership: conflicting`) |
| `skills.write_approval: true` / unreadable | native approval gate stages every skill mutation | skip (`native_write_approval_active` / `_unknown`) |
| `skills.inline_shell: true` | skill text can contain executable snippets | warning only; text is never executed by this tool |
| name/directory mismatch, duplicate declared names, duplicate basenames | native name binding ambiguity | skip (`duplicate_declared_name`, `duplicate_directory_basename`) or warn (`name_directory_mismatch`) |

Additional supported-source limits: active local `<profile>/skills` only (external/create directories are out of scope for selection), regular files only (any symlink, hidden entry or nested `SKILL.md` outside support directories rejects the package), UTF-8 `SKILL.md` with a closed frontmatter and a supported simple `name`, at most 2,000 files / 32 MiB logical package bytes / 8 MiB per supporting file. Anything unreadable, changed mid-observation or unsupported is skipped rather than guessed.

A proposal never writes native files, so native approval gates are observed as boundaries, not bypassed. The existing body is checked for broken links (warned, not fixed) and path-escaping reference mentions (rejected).

## What the candidate changes

Only two mechanical operations are proposed:

1. **Exact duplicate paragraphs** (blank-line-separated, at least 40 normalized characters, byte-identical) are removed after the first occurrence. The retained block's destination is recorded for every removed copy.
2. **Conditional/incident/historical prose** is moved **verbatim** into `references/<topic>.md` (incident/date/session-shaped blocks and explicitly conditional sections such as Notes/Appendix/Background), replaced by one short resolver-visible pointer. Existing reference files are appended to byte-preservingly; a collision with an existing same-topic file reuses it.

Never relocated or deduplicated: headings, fenced code, triggers (`## When to Use`), command-bearing paragraphs (inline code with whitespace, `!` snippets), and paragraphs carrying mandatory/approval/security/recovery/rollback/exceptions language. Overlapping procedures expressed differently are **not merged**: both are preserved and flagged with a `possible_overlap` review warning. Case/whitespace-normalized near-duplicates are flagged (`normalized_duplicate`) but not removed. No fixed reduction quota is targeted; a legitimate long procedure can produce `no_changes`.

Every original body block gets one mapping row with its original line range, SHA-256, rule flags, classification (`keep` / `relocate` / `deduplicate`), destination file and line range, and a verification flag. Generation fails closed (`mapping_incomplete`) if any block cannot be placed verbatim at its recorded destination or if vocabulary is not conserved. Structural containment is **not** semantic equivalence: the report records `semantic_equivalence: "not_proven"` and requires human review.

## Metrics reported separately

- `metrics`: `body_chars`, `main_bytes`, `supporting_count`, `supporting_bytes`, `package_bytes` — each with `before`, `after`, `delta`, `percent`.
- `native_capacity`: `limit` (100,000), `before`/`after` `content_chars`, `remaining_chars`, `over_limit_chars`, `headroom_recovered_chars`, `recovered_from_over_limit_chars`, `writable_after`. Counting follows pinned Hermes `skill_manager_tool._validate_content_size`: `len(full SKILL.md text)` in Unicode code points after `utf-8-sig` decoding (BOM stripped, frontmatter included). It is verified against the pinned implementation in the native integration suite.
- `load_change.common_path`: full `SKILL.md` bytes/chars and body chars before/after (what `skill_view` loads on ordinary use).
- `load_change.conditional_references`: count/bytes/files of supporting files that load only on an explicit second `skill_view(file_path=...)` call; added/modified references are listed.
- `references`: proposed reference changes, all mentions, resolution status, existing broken links.
- `warnings`: `possible_overlap`, `normalized_duplicate`, `existing_broken_reference`, `name_directory_mismatch`, `native_inline_shell_enabled`, `candidate_still_over_native_limit`, `no_changes_proposed`.

Body reduction, package growth, reference load and capacity recovery are reported independently; a small body can grow the package (added pointers/reference headers) and vice versa.

## Provider and cost controls

- `deterministic` (default): offline rule-based placement, zero calls, zero cost. Supplying `--max-cost-usd` or `--fake-mode` here is an error.
- `fake`: deterministic stand-in for tests; requires explicit `--provider fake` **and** a positive `--max-cost-usd`. Modes: `ok`, `error`, `malformed`, `incomplete`, `bad-reference`, `drop-safeguard`.
- `openai-compatible`: real model generation is opt-in only and refuses unless all of `--provider openai-compatible`, `--model`, `--endpoint` (https, or loopback http), `--max-cost-usd` (0 < limit <= 1000), `--usd-per-1k-tokens`, `--allow-skill-transmission`, and a non-empty API key environment variable (`--api-key-env`, default `HSM_MODEL_API_KEY`) are supplied. Worst-case request cost is checked before any request; reported usage is checked after. The key is never printed or recorded. Skill text is framed explicitly as untrusted data.

A provider returns only a placement plan for existing block ids (`keep`, `relocate` to a safe `references/<name>.md`, or exact `deduplicate`). It never rewrites rule text. The engine validates every plan: missing/unknown ids, protected-block relocation, unsafe paths, missing safe references or non-exact deduplication reject generation with a stable reason code and write nothing.

## Generation safety and failure behaviour

- All skill and reference text is data; no embedded command, shell snippet or instruction is executed or interpreted. Embedded `!` snippets are preserved verbatim and never run.
- Artifacts are written under a 0700 staging directory with 0600 files and atomically renamed to the destination after the source is re-read and verified unchanged (package digest, per-file SHA-256, and protection state). Any mismatch yields `source_changed` or `protection_changed` and no published directory.
- Malformed responses, failed generation, broken proposed references, incomplete mappings and interrupted writes leave the original package untouched and clean up only the invocation's staging directory.
- The final report includes `native_source_preserved` with before/after hashes for every path in the package.

## Artifact format

Written only with `--artifact-dir` and only for a proposed candidate (a `no_changes` result creates nothing):

```text
proposal.json     full report: source identity, eligibility/protection, metrics, capacity,
                  load change, mapping (with excerpts), warnings, references, verification,
                  candidate manifest, candidate_digest, provider/provenance
proposal.diff     unified diff of SKILL.md and each added/modified supporting file
summary.txt       human-readable summary
candidate/SKILL.md
candidate/<changed references>
```

`candidate_digest` binds the complete proposed package (sorted `[path, bytes, sha256]` of every candidate file including unchanged support files). The terminal/JSON report omits block excerpts; they exist only in the private artifacts and diff.

## Representative synthetic qualification

`tests/standalone/proposal_fixtures.py` generates five deterministic near-ceiling bodies (>99,000 body characters, no production content): sparse exact duplication, excessive incident/history material, existing supporting references, a legitimate long procedure, and mandatory safeguards/approval boundaries with an embedded malicious instruction. Tests compare body reduction, package growth, conditional reference load, rule preservation (mapping + verbatim containment) and capacity recovery separately, and verify byte-for-byte source preservation. Additional tests cover locked/pinned/unowned/ambiguous sources, unsafe links and traversal, concurrent edits, interrupted writes, provider failures and cost controls.

## Limitations

- No semantic equivalence proof; lint and structural mapping are advisory.
- No apply, backup, rollback, validation of behavior before/after, or #8 work.
- No live profile access or production installation in repository tests/fixtures.
- External/create directories, archive packages, symlinked packages and non-regular package entries are intentionally unsupported.
- Native lint reuse is content-only (`skill_dir=None`) and requires an explicitly supplied checkout pinned to the tested Hermes revision.
- Reference appends are limited by the native 1 MiB supporting-file write bound.
