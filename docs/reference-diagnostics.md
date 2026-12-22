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

## Fenced Python indexing

HSM-025 FIX1 recognizes `value = table[row][column]` as indexing only in a
bounded subset. The opener must be unindented at the document root, with
exactly `python` as its info string (apart from horizontal whitespace). It
needs a same-marker closer at least as long. Recognized outer fences consume
their body and closer even if indented or differently labelled. Inner delimiters
cannot make them eligible. Unsupported outer structure (such as raw HTML,
template markup, ambiguous indentation after a list or quote, nested containers
or nontrivial frontmatter) stops recognition without stopping the reference
check. Markdown under a `templates/` path component does not qualify.

The entire fence body must be at most 4,096 characters and contain only plain
ASCII, blank lines, line comments and complete, unindented assignments of the
form `name = receiver[atom][atom]`. It must parse as Python; no code is run.
Names and atoms are bounded to 64 characters each. Atoms use ASCII identifier
spellings, decimal digits or nonempty quoted keys containing only ASCII
letters, digits, underscores, periods or hyphens. Whitespace in keys,
escapes, alternate encodings, slices, calls, bare expressions and other
statements are outside the rule. Strings and comments are never evidence for
an indexing occurrence. This deliberately leaves many real indexing examples
under the conservative checker.

Only the exact parser span is exempt and never a pair with a matching Markdown
definition. Exemptions are withheld for the whole document when definition-like
syntax is not fully covered by the legacy definition parser (for example
multiline destinations, lone-CR or mixed-ending boundaries that leave a
definition marker outside legacy recognition, malformed angle destinations,
or nested, escaped, indented or otherwise malformed definition-like lines).
Recognized duplicate labels keep the existing duplicate-label rejection.
Diagnostics report the same exemption as `apparent_literal_example` with
reason `fenced_code_non_link_bracket_pair` and `checker_would_reject: false`;
author intent is not proven. Genuine Markdown labels, definitions, inline
links, inline code, supporting-file mentions, ambiguous or unsupported syntax
and unsafe paths retain their checks. The [original qualification](qualification/hsm-025.md)
is historical evidence for the superseded recognizer, not FIX1 or FIX2 evidence.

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
