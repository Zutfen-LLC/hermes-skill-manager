# Read-only maintenance preview

Monitoring reads native skill packages and writes only manager-owned SQLite. Reports read saved observations; they do not scan or start Hermes. Install the standalone wheel in an isolated environment for this preview; no adapter, credential, model, or runtime network connection is required.

## Try it on a fresh synthetic profile

Use a new private directory, not an existing Hermes profile. The authoring commands below intentionally seed and change synthetic data, separate from monitoring.

```sh
profile=$(mktemp -d)
mkdir -p "$profile/skills/demo"
python3 -c 'print("x" * 1000, end="")' > "$profile/skills/demo/SKILL.md"
hermes-skill-manager inventory reconcile --root "$profile"
# Optional: wait a day to simulate the normal schedule.
python3 -c 'print("x" * 4500, end="")' > "$profile/skills/demo/SKILL.md"
( cd "$profile"; sha256sum skills/demo/SKILL.md )
hermes-skill-manager inventory reconcile --root "$profile"
hermes-skill-manager inventory maintenance --root "$profile"
hermes-skill-manager inventory maintenance --root "$profile" --json
( cd "$profile"; sha256sum skills/demo/SKILL.md )
```

The second pair of hashes should match; the new body is still in the normal band but its observed growth can rank it. Back-to-back scans can show very large extrapolated daily rates; these are interval-normalized measurements, not forecasts. A nonpositive interval produces no rate. Copy the inventory ID from the report for `inventory maintenance --root "$profile" --location ID --json`. Unfiltered `history` lists retained scan headers; the filtered view includes stored per-location measurements and marker observations, and explicitly labels absent/unknown entries. The last complete snapshot is historical when a later observation is partial; the plain `inventory report` can display that baseline's full inventory. Snapshot timestamps and signed age in seconds describe freshness, not service health. Uncommitted failures cannot be read back as observations: watch scan exit codes separately. Exit 0 means complete, 3 means partial, 1 unavailable/storage error and 2 invalid arguments. A successful report makes no claim that the filesystem still matches it.

## Growth and ranking

The comparison baseline is the previous retained complete scan. Both endpoints must be complete and have the same inventory scope and root set, or growth and absence are unknown. Partial observations may be displayed but never establish deletion. If a location was absent from the comparable previous scan and is present now it is newly observed; if absent now it is no longer observed within that scope, not necessarily deleted. Changed versus unchanged uses the package digest and describes net file contents, not markers, timestamps, or intermediate edits. No name/digest similarity infers continuity across moves, renames, archive transitions, or reuse of a path. Unobserved replacement at a path cannot be detected as a semantic break; deltas always describe the location only.

For each of the five metrics in [inventory](inventory.md), subtract previous from current, calculate percentage as `100 × delta / previous`, and divide each by elapsed UTC days to calculate daily rates. A zero baseline has no percentage but still allows absolute delta/rate; missing measurement, insufficient history, incomplete observation, scope mismatch, newly observed location, and nonpositive intervals are distinct unavailable cases. Values are Unicode code points, logical bytes or counts, never estimated billed inference usage.

The four inclusive lower boundaries are 12,000 (elevated), 16,000 (maintenance candidate), 24,000 (high priority), and 40,000 (critical review). Below 12,000 is normal. Override with `--body-thresholds 12000 16000 24000 40000` (positive strictly increasing integers). An independent flag applies at 1,000 main body chars/day or 20% of old body/day, respectively (`--rapid-chars-per-day`, `--rapid-percent-per-day`; finite, positive, at most 1e9). The main-dominates flag requires positive body growth and at least 1,000 additional main file bytes and four times the positive supporting-byte delta (zero if support did not grow).

Text analysis samples at most the first 131,072 Unicode characters of each body, after frontmatter. It counts extra copies of blank-line-separated paragraphs of at least 40 characters after NFKC, case folding and whitespace normalization. It also counts lines matching incident/session/outage/postmortem headings, date prefixes, or incident/session identifier prefixes. These cheap signals miss paraphrases and content beyond the limit and can flag legitimate examples or repeated templates. A clipped ending may affect sampling. Only counts and sample size/limit state are saved, never excerpts or normalized text. Existing whole-file/package digests remain the only content hashes; names and paths are private metadata.

Candidate inclusion is size band 16,000+ or any non-size flag. Sort by descending band, descending number of flags, descending body characters, lexical path then ID. A normal-sized entry can rank, and an elevated entry without another signal does not rank. Each flag has a code, explanation and measured values. Protection and ownership observations neither change ranking nor authorize mutation. Reports do not compact, edit, archive or delete skills.

## Retention and recovery

`inventory scan` and `inventory reconcile` default to retaining the 90 newest attempts plus the two newest complete snapshots if outside that window. Set `--retain-scans N` (2–365) consistently in manual and scheduled scans. At most N+2 snapshots remain; prior comparable history may become unavailable after rotation or scope changes. Count-based retention tolerates irregular intervals and preserves a complete baseline through arbitrarily many partial attempts. Publication, expiration, and removal of now-unreferenced package rows (and, in schema 2, unreferenced manifest rows) share one transaction. The scan result reports how many snapshots expired. SQLite reuses freed pages; retention is not a hard database byte cap and does not shrink the file in place. Failed or busy scans roll back; recovery guidance and profile binding are unchanged from [inventory](inventory.md).

New observations add optional aggregate JSON under `analysis`; legacy rows read unchanged with text analysis unavailable. New databases use compact manifest storage schema 2; existing schema-1 databases continue to work unchanged until an operator explicitly runs `inventory migrate` (see [inventory](inventory.md#explicit-migration-backup-and-recovery)). No DDL migration or rewrite happens implicitly during scan/report. The normal, documented retention window starts on the next successful publish; back up the manager state before scanning if older observations must be kept outside that window.

## Reconciliation and adapter failures

`inventory reconcile` requires an explicit `--root` or `--profile` and is the same filesystem observation as `inventory scan`. Daily reconciliation does not wait for or consume adapter notifications. The optional native plugin still buffers 64 bounded process-local hints by default (supported capacity 1–1024), drops the oldest at capacity, and loses all hints on restart. Duplicates, reordered hints, missed events and hook failures do not change the inventory. A successful tool call, staged proposal or approval replay is not persistence evidence. Only a later scan can see a persisted approval, silent background write, or invisible disappearance. No production hook consumer performs filesystem scans, writes SQLite, uses blocking IPC, or calls the network or a model; test-only injected failures are contained. The scheduler runs outside Hermes, so its I/O errors and busy database cannot block native tools.

Example user crontab entry for 03:15 local time (replace both absolute paths after reviewing the selected profile; example only, do not enable as part of preview):

```cron
15 3 * * * /home/operator/.local/bin/hermes-skill-manager inventory reconcile --root /home/operator/.hermes/profiles/pilot --retain-scans 90
```

Inspect scheduler output/exit status independently; partial scans return 3 and preserve the last complete baseline. Read the report separately using `inventory maintenance --root /home/operator/.hermes/profiles/pilot`. Scheduled runs do not require a running gateway or plugin. Review supported configured external roots before pointing any automatic scan at a real profile.
