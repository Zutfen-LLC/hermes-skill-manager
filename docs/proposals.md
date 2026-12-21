# Reviewable compaction proposals

`hermes-skill-manager proposal generate` selects **one** explicit skill, revalidates it directly from the physical profile store, and builds a private, local compaction candidate. Native skill files are never modified by this command. See [review validation and native intervention limits](native-intervention.md) for HSM-008.

The default is a dry run: the command computes and reports the candidate but writes nothing. Pass `--artifact-dir` to publish the proposal artifacts to a new (or existing empty, private) directory outside and not containing the local, configured external or configured create skill stores.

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

`--skill` accepts a directory name, a `category/name` relative path, or a declared frontmatter name that is claimed by exactly one physical package. Unlike native lookup, proposal selection never grants precedence between competing claims. Observed direct in-store alias spellings bind protection but are not selectable and never establish ownership. Ambiguous aliases, path escapes (`..`, absolute paths) and archive paths are rejected.

## Eligibility and native protection

The selected package is revalidated independently of the manager's SQLite inventory, adapter notifications and historical records. The scanner walks the local `<profile>/skills` store with no-follow descriptors and reads native metadata directly.

Protection and ownership conservatively reconcile the accepted HSM-004 identity model with pinned Hermes v1.0.2 guards (`750c82d8c6ea29fe0d431cd71d4baef86692eb64`):

| Condition | Observation | Proposal disposition |
| --- | --- | --- |
| `locked: true` in `.usage.json` (any uniquely bound declared name, basename, relative path or observed direct alias spelling) | blocks every native `skill_manage` action; corrupt sidecar is uncertain | skip (`locked` / `lock_state_unknown`) |
| `pinned: true` in `.usage.json` | blocks deletion only natively; edits allowed | skip (`pinned`) |
| `ESSENTIAL_SKILLS` (`hermes-agent`) | permanently pinned natively | skip (`essential_skill`) |
| `.bundled_manifest` / `.curator_suppressed` name | bundled marker | skip (`ownership_not_agent_managed`) |
| `.hub/lock.json` name or install path | hub-installed | skip (`ownership_not_agent_managed`) |
| `created_by` / `agent_created` | `agent` or `agent_created: true` is the curator-management opt-in; `installed`, `learn`, `null` or missing are not | only `agent-managed` is eligible |
| conflicting markers | agent marker plus bundled/hub/installed | skip (`ownership_not_agent_managed`, `ownership: conflicting`) |
| `skills.write_approval: true` / unreadable | native approval gate stages every skill mutation | skip (`native_write_approval_active` / `_unknown`) |
| `skills.inline_shell: true` | skill text can contain executable snippets | warning only; text is never executed by this tool |
| cross-namespace collisions and unsupported peers | uniqueness cannot be proved across the local store | skip; an unambiguous name/directory mismatch alone warns |

Additional supported-source limits: active local `<profile>/skills` only (external/create directories are out of scope for selection), regular files only (any symlink, hidden entry or nested `SKILL.md` outside support directories rejects the package), UTF-8 `SKILL.md` with a closed frontmatter and a supported simple `name`, at most 2,000 files / 32 MiB logical package bytes / 8 MiB per supporting file. Anything unreadable, changed mid-observation or unsupported is skipped rather than guessed.

Missing protection fields mean no stored positive marker; non-boolean values and malformed records are not treated as false. An alternate negative never cancels a uniquely bound positive. Ownership must be unambiguous and established by the declared-name record, not inferred from a path or alias. A proposal never writes native files or bypasses approval gates.

## What the candidate changes

Only two mechanical operations are proposed:

1. **Byte-identical adjacent plain descriptive paragraphs** (one line, at least 40 characters, in the same heading scope and matching the conservative prose subset) may be deduplicated. If another occurrence has different bytes or cannot be bound to the same safe run, keep the group and flag it for manual review. Indentation, protected paragraphs, triggers and independent instructions are not deduplication candidates.
2. **Positively identified descriptive, optional or historical prose** can move **verbatim** into `references/<topic>.md`, replaced by one short resolver-visible pointer. A heading such as Details, Notes or Troubleshooting only supplies context and a destination; it is not permission to move the paragraph. The conservative matcher accepts a small set of plain descriptive statements, explicit optional inspection, and dated incident narrative. Mixed or uncertain operational prose stays in its original main-body section, including when a provider requests relocation. Existing reference files are appended to byte-preservingly; a collision with an existing same-topic file reuses it.

Never relocated or deduplicated: headings, fenced code, triggers (`## When to Use`), paragraphs with inline code (even a single token), and paragraphs carrying mandatory/approval/security/recovery/rollback/exceptions language. Overlapping procedures expressed differently are **not merged**: both are preserved and flagged with a `possible_overlap` review warning. Case/whitespace-normalized near-duplicates are flagged (`normalized_duplicate`) but not removed. No fixed reduction quota is targeted; a legitimate long procedure can produce `no_changes`.

Every original body block gets one mapping row with its original line range, SHA-256, rule flags, classification (`keep` / `relocate` / `deduplicate`), destination file and line range, and a verification flag. Generation fails closed if any block cannot be accounted for or vocabulary is not conserved. Protected occurrences additionally require distinct, ordered, byte-exact ranges in the main file; their verification does not depend on shared words or a common destination. Structural containment is **not** semantic equivalence: the report records `semantic_equivalence: "not_proven"` and requires human review.

## Metrics reported separately

- `metrics`: `body_chars`, `main_bytes`, `supporting_count`, `supporting_bytes`, `package_bytes` — each with `before`, `after`, `delta`, `percent`.
- `native_capacity` reuses the accepted HSM-006 `assess_capacity`: `before` is the original targeted-patch read (one BOM removed, CRLF/lone CR normalized to LF); `after` counts the exact UTF-8 candidate submission decoded without removing a retained BOM or normalizing newlines. Both include frontmatter and count Unicode code points, not bytes or graphemes. Each reports `content_chars`, nonnegative `remaining_chars`, `over_limit_chars` and `persisted_bytes` (logical file bytes). `candidate_within_size_limit` is a size check only, not write eligibility.
- `load_change.common_path`: full `SKILL.md` bytes/chars and body chars before/after (what `skill_view` loads on ordinary use).
- `load_change.conditional_references`: count/bytes/files of supporting files that load only on an explicit second `skill_view(file_path=...)` call; added/modified references are listed.
- `references`: proposed reference changes and resolved file targets by document, including moved blocks. Path mentions in `references/`, `templates/`, `assets/`, and `scripts/` are package-relative; supported Markdown destinations are document-relative. Unresolved, unsafe, or recognized-but-unsupported links refuse generation; source gaps are never certified as verified. A narrow fenced-code non-link bracket pair is recognized only for a closed, unindented, non-Markdown fence with an adjacent code receiver and two bounded simple indexing atoms; fence membership or declared language alone never exempts, and genuine labels, definitions, inline code, supporting-file mentions and uncertain contexts keep their existing checks. This is not a full Markdown renderer or an external-link/anchor validator.
- `warnings`: `possible_overlap`, `normalized_duplicate`, `existing_broken_reference`, `name_directory_mismatch`, `native_inline_shell_enabled`, `candidate_still_over_native_limit`, `no_changes_proposed`.

Body reduction, package growth, reference load and capacity recovery are reported independently; a small body can grow the package (added pointers/reference headers) and vice versa.

## Provider and cost controls

- `deterministic` (default): offline rule-based placement, zero calls, zero cost. Supplying `--max-cost-usd` or `--fake-mode` here is an error.
- `fake`: deterministic stand-in for tests; requires explicit `--provider fake` **and** a positive `--max-cost-usd`. Modes: `ok`, `error`, `malformed`, `incomplete`, `bad-reference`, `drop-safeguard`.
- `openai-compatible`: **no network dispatch**. Compatibility, an API key, and a caller-supplied tariff do not establish tokenization, hidden framing, output billing or pricing limits. No shipped endpoint/model has an independently bounded billing contract. The CLI fails closed before reading credentials or contacting any endpoint (including loopback).
- The only admitted contract requires a programmatically injected synthetic transport at the reserved `example.invalid` endpoint with its exact synthetic model and fixed tariff. Tests charge the complete JSON request byte count plus 64 framing tokens and all allowed output tokens, using exact decimal budget comparison. Missing, malformed or contradictory usage is rejected without a cost estimate; valid usage represents synthetic cost, never an invoice or a real provider guarantee.

A provider returns only a placement plan for existing block ids (`keep`, `relocate` to a safe `references/<name>.md`, or exact `deduplicate`). It never rewrites rule text. The engine validates every plan: missing/unknown ids, protected-block relocation, unsafe paths, missing safe references or non-exact deduplication reject generation with a stable reason code and write nothing.

## Generation safety and failure behaviour

- All skill and reference text is data; no embedded command, shell snippet or instruction is executed or interpreted. Embedded `!` snippets are preserved verbatim and never run.
- Artifacts are written under a 0700 staging directory with 0600 files and atomically renamed to the destination after a fresh observation of the source digest, per-file hashes, peer identities, aliases, protection and resolved destination roots. Eligibility is also rechecked before provider dispatch. Unprovable root configuration, linked destinations into stores, and destinations that overlap store ancestors fail closed. These are point-in-time observations, not a filesystem transaction or a lock on other writers.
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
- No supported application, backup or rollback at the pinned Hermes revision. Read-only validation is not behavioral equivalence or write authority.
- No live profile access or production installation in repository tests/fixtures.
- External/create directories are not proposal sources. Destination checks recognize a conservative subset of on-disk literal root config; they cannot attest to a running Hermes session’s cached last-good config or active project/scope roots. Archive packages, symlinked packages and non-regular package entries are unsupported.
- Native lint reuse is content-only (`skill_dir=None`). It requires a caller-trusted Git checkout at the pin, matches the exact linter and direct `skill_utils` source digests, and executes the checked linter bytes. The imported dependencies, configuration and Python environment are trusted, not sandboxed or wholly attested. An install stamp alone is insufficient.
- Reference appends are limited by the native 1 MiB supporting-file write bound.
