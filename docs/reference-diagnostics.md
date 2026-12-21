# HSM-022: read-only reference observations

`hermes-skill-manager references --package /absolute/path/to/package [--json]`
observes exactly one explicitly selected physical package. It does not consult
inventory, proposal eligibility, protection markers or peer packages; a physical
selection does not establish a unique native name or grant permission to edit.
The output is local and may include package paths, target paths and a package
fingerprint, but never source excerpts. Treat output as private when run against
an actual profile.

The complete package observation uses no-follow directory-relative reads, includes
file bytes, directory membership and link objects in the digest, and checks an
independent second observation before returning results. Non-regular special
objects, nested skill packages or nested mounts, oversized inputs, unreadable or
changing source are refused. Symlinks are not followed. The containment check
requires Linux `/proc/self/mountinfo` and descriptor mount IDs; unavailable mount
information causes refusal. These are bounded drift observations,
not a transaction, lock, or atomic filesystem snapshot.

Each recognized occurrence identifies its document and line range, syntax,
context, normalized target when safely established, classification, reason,
and a local proposal-checker attribution where it is determinable. A null
attribution means unknown, not acceptance. `checker_document_errors` separately
records parser failures that prevent per-target comparison. Syntax, code fences,
file presence and filename patterns cannot establish author intent; apparent
examples are observations, not confirmed false positives. Bracket-pair patterns
in code are reported as apparent examples rather than automatically as prose
labels, but may still be meaningful instructions; their checker attribution
remains visible. Missing targets are
confirmed absent only from the observed package, not proven mandatory. Unknown
or unsupported syntax is never a waiver of existing proposal safeguards.

## Native semantics at the pin

At Hermes `750c82d8c6ea29fe0d431cd71d4baef86692eb64`, `skill_view` selects a
skill using native lookup, then serves a caller-supplied `file_path` from that
skill root (`tools/skills_tool.py:760-803`, `tools/skills_tool_plugin.py:71-105`).
It does not parse Markdown links or automatically traverse dependencies. File
lookup is relative to the package root, even when a supporting document is the
context from which the caller learned the path. The resolver checks literal
`..` components and resolved containment. It does not URL-decode file paths;
a symlink resolving inside the root can be served, but an escaping symlink is
refused. UTF-8 text is decoded with BOM handling and replacement for bad bytes.
`skill_view` file selection is not restricted to support subdirectories. Native
write/remove validation is a different surface, restricted to named support
directories with a special SKILL.md case; this diagnostic never invokes it.

The native advisory linter has a separate heuristic: its on-disk dangling check
scans `references/`, `templates/` and `assets/` mentions in the body, including
code, but excludes `scripts/` (`tools/skill_linter.py:139-173`). It is not a
Markdown parser or an author-intent determination. Content-only lint omits the
on-disk check. By contrast, the HSM proposal parser treats supported Markdown
links relative to the document, and support-directory mentions relative to the
package root. It can reject ambiguous labels, unsupported syntax and absent
inferred targets; none of those rules change in this diagnostic slice.

The safe native control in tests uses explicit file-path calls on disposable
fixtures with preprocessing disabled. A normal main-file `skill_view` call can
perform preprocessing and dependency initialization and should not be treated
as a no-side-effect oracle for an actual profile.
