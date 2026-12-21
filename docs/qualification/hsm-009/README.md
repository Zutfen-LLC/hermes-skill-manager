# HSM-009 qualification evidence

Sanitized, publishable results behind the [release recommendation](../../release-recommendation.md).

| File | Content | Source |
| --- | --- | --- |
| `summary.md` | Generated tables for everything below | `qualification/hsm009/report.py` |
| `synthetic-pilot.json` | Repeated-learning pilot (arms A, B, C), proposals, fixtures, resources. Synthetic skill names only. | `qualification/hsm009/pilot.py` |
| `recurring.json` | 13 standalone recurring-maintenance cases | `qualification/hsm009/recurring.py` |
| `guide-verify.json` | Release-guide commands run in a fresh offline-installed venv | `qualification/hsm009/verify_guide.py` |
| `live-profile-aggregate.json` | Aggregate-only results from the owner's actual profile (no skill names, paths, digests, excerpts or diffs) | `qualification/hsm009/live_profile.py` |
| `provenance.json` | Build, pin and environment provenance | recorded by hand from the runs |

Complete actual-profile evidence (names, candidate files, diffs) is deliberately not in the repository. It is owner-private and lives outside every
native skill store.
