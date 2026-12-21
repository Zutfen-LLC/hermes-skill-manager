# HSM-009 qualification harness

Reproducible, synthetic-only harnesses behind the [release recommendation](../docs/release-recommendation.md). Nothing here
touches a production profile unless you explicitly point `live_profile.py` at one, and even then every manager call runs in a
read-only, network-less namespace.

| Module | Purpose | Needs Hermes |
| --- | --- | --- |
| `hsm009/synth.py` | Deterministic synthetic skills and scripted learning rounds (small growers, corrections, incident narratives, duplicates and overlaps, existing references, legitimate large procedure, safeguards, near-ceiling, locked, pinned, ineligible). | no |
| `hsm009/native_worker.py` | Runs inside pinned Hermes v1.0.2: drives one native `skill_manage` learning round per scripted loopback conversation, measures packages, runs the accepted background-review fixture, and evaluates task fixtures through native `skill_view`. | **yes** (pinned) |
| `hsm009/pilot.py` | Orchestrates arms A (native only), B (native + recurring read-only reconcile) and C (adapter absent / enabled / faulting), then proposal generation, validation, apply-refusal and original-vs-proposed fixture comparison. | **yes** (pinned) |
| `hsm009/recurring.py` | Standalone recurring-maintenance cases: complete/partial observations, growth, appearance/disappearance, retention, SIGKILL interruption, database errors, bounded batches, stale proposals, writer isolation. | no |
| `hsm009/live_profile.py` | Read-only qualification of an actual profile; private full evidence plus a sanitized aggregate with a leak gate. | no (reads the profile's own checkout) |
| `hsm009/verify_guide.py` | Installs a wheel offline in a fresh venv and runs every command documented in the release guide. | no |
| `hsm009/report.py` | Renders the sanitized JSON into the published Markdown evidence. | no |

## Reproduce

```sh
# standalone (no Hermes), against this checkout or an installed executable
python qualification/hsm009/recurring.py --out recurring.json [--manager /path/to/hermes-skill-manager]

# pinned native pilot (needs a pinned Hermes v1.0.2 checkout and its dependency environment)
python qualification/hsm009/pilot.py --hermes-python /path/to/pinned/.venv/bin/python \
    --hermes-checkout /path/to/hermes-agent-750c82d8 --workdir /path/to/new/dir --out synthetic-pilot.json

# release-guide verification in a fresh venv from a wheel
python qualification/hsm009/verify_guide.py --wheel dist/hermes_skill_manager-0.1.0-py3-none-any.whl --out guide.json

# regenerate the published Markdown from sanitized JSON
python qualification/hsm009/report.py --synthetic synthetic-pilot.json --recurring recurring.json \
    --guide guide.json --live live-profile-aggregate.json --out summary.md
```

Actual-profile qualification is owner-authorized and intentionally not reproducible from the repository alone:

```sh
python qualification/hsm009/live_profile.py --root $PROFILE --manager /path/to/venv/bin/hermes-skill-manager \
    --private-dir /private/evidence/dir --sanitized-out /private/aggregate.json --hermes-checkout $PROFILE/hermes-agent
```

Use absolute, new destinations with existing owner-controlled parents, outside the profile and configured stores.
The complete evidence stays in `--private-dir`; the aggregate excludes private receipts and passes a leak gate.
The pinned parser independently checks approval, inline shell, and configured stores before qualification. Proposal
results come from the actual read-only profile. The skills-only copy is a counterfactual for inventory growth, not a
semantically equivalent profile; it contributes no proposal results. No actual-profile apply command is invoked.

## What the numbers do and do not mean

* "Task-fixture preservation" is **lexical**: required rule and incident markers are looked up in what native `skill_view`
  loads. It shows the proposal kept the text reachable; it says nothing about whether a model would behave better or worse.
* Loopback "tokens" are `ceil(bytes/4)` observations of scripted traffic. Actual spend is zero by construction.
* Candidate fixtures are built by overlaying a validated candidate onto a **copy** in a separate disposable profile. That is
  fixture construction, not a way to apply a proposal, and nothing writes to a profile Hermes uses.
* Model-driven behavioral effectiveness is **unqualified**.
