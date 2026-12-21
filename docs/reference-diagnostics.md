# HSM-022: read-only reference observations

`hermes-skill-manager references --package /absolute/path/to/package [--json]`
observes exactly one explicitly selected physical package. It does not consult
inventory, proposal eligibility, protection markers or peer packages; a physical
selection does not establish a unique native name or grant permission to edit.
The output is local and may include package paths, target paths and a package
fingerprint, but never source excerpts. Treat output as private when run against
an actual profile.

The command requires Linux x86-64 or AArch64 with `openat2` and `/proc`. Each
descendant is opened beneath the original package directory descriptor with
symlink traversal and mount crossings prohibited; it is not opened relative
to a possibly moved child directory. Regular files are pinned before reading.
The digest covers every observed path and its type, all regular-file bytes,
empty directories, and symlink objects (not their referents). The physical
identity reports device, inode and the observation namespace's mount ID. Two
content passes and a final metadata sweep check the selected path, membership
and file signatures. Special entries, hard-linked regular files, nested
packages/mounts, oversized inputs and detected source drift fail closed. This
is not a writer lock or an atomic snapshot; a writer can still change bytes
after a check. Use a quiescent or immutable source when that matters.

Each recognized occurrence identifies its document, inclusive 1-based line
range and distinct half-open `character_range` (zero-based Unicode code points
after removing one UTF-8 BOM, before changing any line endings). It also records
syntax, context, a safe normalized target when available, reason and the type
of textual cue. No source excerpts, labels, URLs or arbitrary command text are
printed. This is a conservative Markdown subset, not a renderer; it cannot
decide the author's intent or certify snippet or link preservation.

| Classification | Meaning |
| --- | --- |
| `resolved_dependency` | A supported reference shape names an observed regular file. |
| `confirmed_missing_target` | A supported, safely normalized target is absent; necessity remains an inference. |
| `apparent_literal_example` | Code context or local example wording suggests a literal, but code can contain real dependencies. A direct inline read cue is a positive control. |
| `unsupported_syntax` | A recognized shape cannot be safely interpreted (for example, a truncated inline path or an unsupported markup context). |
| `ambiguous_unbound_label` | The supported document-local label has no eligible definition or has multiple definitions. Code definitions do not bind prose. |
| `unsafe_path` | Traversal, a symlink component, or another unsafe path form prevents resolution. |
| `external_or_fragment` | Not a package dependency; the URL or anchor is not checked. |

`checker_would_reject` compares against the shared proposal reference parser
on that document and the observed regular files, not against proposal
eligibility or the ordering of failure across a package. `null` means the
checker aborted without establishing an outcome for this occurrence. Document
errors and any unattributed checker failures are reported separately. Missing
dependencies and apparent literals are never admitted or waived by this
command.

The shared parser recognizes one narrow non-link construct inside a closed,
unindented, non-Markdown fenced code block: an adjacent code receiver followed
by two bounded, whitespace-free simple indexing bracket pairs (for example a
receiver attached to identifier, numeric, symbol or quoted-string atoms).
Fence membership or a declared language alone is not sufficient. Such an
occurrence is still reported as `apparent_literal_example` with reason
`fenced_code_non_link_bracket_pair` and `checker_would_reject: false`; intent
is still not proven. Genuine Markdown labels, reference definitions, inline
links, inline code spans, supporting-file mentions, escaped delimiters,
unclosed or mismatched fences, indented/quoted/list-contained Markdown,
Markdown-labelled fences, duplicates, unsafe paths and unsupported syntax keep
their existing checks and rejection outcomes.

Exit `0` means the supported diagnostic completed, even if it found problems;
`3` means the package digest was verified but one or more unreadable UTF-8
documents could not be parsed. `1` means scope, bounds or stable observation
could not be established, and returns no digest or occurrence findings. `2` is
CLI usage error. Stdout should remain local; redirect it only to an owner-private
destination outside all native stores.

## Native semantics at the pin

At Hermes `750c82d8c6ea29fe0d431cd71d4baef86692eb64`, `skill_view` selects a
skill using native lookup, then serves a caller-supplied `file_path` from that
skill root (`tools/skills_tool.py:760-803`, `tools/skills_tool_plugin.py:71-105`).
It does not parse Markdown links or automatically traverse dependencies. File
lookup is relative to the package root, even when a supporting document is the
context from which the caller learned the path. The resolver checks literal
`..` components and resolved containment. It does not URL-decode file paths;
a symlink resolving inside the root can be served, but an escaping symlink is
refused. UTF-8 reads strip a BOM, normalize line endings and replace invalid
bytes. The documented argument is relative; a contained absolute file also
passed the pinned resolver in a synthetic control. Do not rely on that as a
portable API. File reads are not restricted to the `references`, `templates`,
`assets` and `scripts` groups; listing rules differ by group and are not a
read allowlist. Native supporting-file write/remove validation does restrict
paths to those groups with a special SKILL.md case. This diagnostic never invokes
native write validation. Native name lookup has store-tier precedence and can
reject same-tier ambiguity; categorized selectors and this CLI's physical path
selection are distinct.

The native advisory linter has a separate heuristic: its on-disk dangling check
scans `references/`, `templates/` and `assets/` mentions in the body, including
code, but excludes `scripts/` (`tools/skill_linter.py:139-173`). It is not a
Markdown parser or an author-intent determination. Content-only lint omits the
on-disk check. By contrast, the HSM proposal parser treats supported Markdown
links relative to the document, and support-directory mentions relative to the
package root. It can reject ambiguous labels, unsupported syntax and absent
inferred targets; none of those rules change in this diagnostic slice.

The native tests use explicit file-path calls only on disposable fixtures with
preprocessing disabled. The diagnostic itself never calls `skill_view`. The
normal tool wrapper can record usage, and main-file views can preprocess text
and initialize declared dependencies; do not use them as read-only oracles on
the actual profile.
