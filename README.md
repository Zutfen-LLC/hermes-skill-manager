# Hermes Skill Manager

Keep [Hermes Agent](https://github.com/NousResearch/hermes-agent) skills concise as the agent learns from new tasks.

**Status — planning.** There is no installable plugin yet. The [first milestone](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/1) is a local, read-only report showing which skills are growing and why.

## Why skill size matters

Hermes loads the full `SKILL.md` when it uses a skill. A troubleshooting procedure that accumulates a new incident report after every run can eventually bury the instructions the agent needs. [Hermes already supports on-demand references and advisory linting](https://hermesagent.com/docs/user-guide/features/skills). This plugin will track changes over time and help maintainers decide where to consolidate.

For example, three reports about failed CI retries might all teach the same rule.

> Before accepting a retried CI run, identify the original failure and verify that the retry covered every required test.

Keep that rule beside the verification step. Put provider-specific commands in a linked reference and leave individual run histories in the issue tracker. If a particular failure requires a different recovery step, preserve that exception.

## Planned workflow

1. **Measure growth.** Compare local snapshots of each skill, including its supporting files. Surface rapid growth, repeated paragraphs and possible incident logs.
2. **Guide updates.** Encourage Hermes to revise the relevant step when it learns something new. Size thresholds are advisory. A long, necessary procedure can stay long.
3. **Review proposed changes.** Inspect a diff showing which rules moved, what stayed in the main instructions and how much the whole package changed.
4. **Apply and recover.** Recheck the source, permissions and locks before applying an approved change. Verify a backup first and support rollback.

## Design commitments

- Use [supported Hermes plugin hooks](https://hermesagent.com/docs/developer-guide/plugins) and periodic scans. Keep native learning enabled without patching Hermes.
- Keep inventory in profile-local SQLite. Ordinary skill use and scheduled scans require no additional model calls. Sending content to a model for maintenance requires explicit opt-in.
- Let Hermes continue if monitoring fails. Leave the original skill untouched when a change cannot be validated.
- Preserve required checks, permissions, approvals and recovery steps. Never truncate a file to meet a size target.
- Keep native skill files usable after uninstall. The standalone plugin will work without an Engram account or service.

## Development

Start with the [hook compatibility investigation](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/2). It will establish which foreground and background edits the plugin can observe on a tested Hermes release. The [roadmap](https://github.com/Zutfen-LLC/hermes-skill-manager/issues/1) tracks the preview, maintenance features and release criteria.

Use synthetic skills in public issues and tests. Keep private instructions, credentials, machine paths and session transcripts out of examples.

## License

[MIT](LICENSE) © 2026 Zutfen-LLC
