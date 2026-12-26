# HSM-036 Stage B R4 — admission provenance

The campaign may admit either `authenticated_account_readback` (independently verified) or `owner_attestation` (not independently verified). The owner path is scoped to the existing account and this campaign: it binds the SHA-256 of the preserved R3 owner-decision record. `synthetic_control` is mock-only. Account checks are claims from the declared source, not independently observed merely because they appear in an admission. The account evidence timestamp on the attestation path is the time the recorded decision was bound into the fresh admission, not the time of an account inspection.

The broker binds the exact scope, checks and provenance of the account record to the admission digest. The host compares the actual private record bytes and binds isolation and successful CI to the corrected runner commit and file identities. Replay independently reconstructs the expected account record from the admission and retains its provenance in the report. Historical blocked records are not consumable admissions and are unchanged.

The scientific manifest, workload, model, endpoint, request restrictions, selection and stop rules, original one-use claim location, and local ceilings are unchanged. The owner's supplier-side financial-containment waiver remains in force. Local limits do not guarantee supplier liability. No new account verification or account changes are required on the owner-attested path.

Mock-only qualification reproduced rejection on the original runner and covered both valid classifications, missing or malformed evidence, contradictory provenance, policy and route rejection, unchanged financial controls, dispatch-once and restart refusal, and offline replay.
