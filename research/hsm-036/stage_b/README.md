# Stage B offline preparation

Start with the [REC01 diagnosis](REC01.md), [provider record](PROVIDER.md), [preregistration](PREREGISTRATION.md), and [owner request](AUTHORIZATION-REQUEST.md). The latter is a request, not a receipt. This is not a live broker and is not evidence that DeepSeek passes the panel.

From the repository root:

```sh
python -B research/hsm-036/stage_b/verify.py
```

Run inside a fresh network namespace with an empty environment and only the public checkout mounted for stricter local isolation. CI's research job runs the preserved Stage A verifier and the separate network-denied Stage B entry point. The Stage B verifier reconstructs the public REC01 diagnostic, checks the pinned freeze digest, rebuilds the fixture bytes and exercises mock-only positive/negative controls. The resulting mock reserve/settle ledger, witness and statistics replay byte-identically. The mock schedule refuses holdout/repeat IDs before screening and refuses any nonselected arm after screening, under the same lock as admission and reservation.

The witness is a second append-only local file advanced and synced before each journal append. Removing whole or partial journal records, or losing one evidence file, fails closed. A witnessed in-flight reservation refuses any subsequent submission, and terminal settlements refuse even if the explicit halt was not written. This simulation cannot establish custody against deletion or coordinated rollback of both files; a future live design must independently anchor the single-use campaign/root and its no-retry evidence outside the caller's mutable state. The study runner is one-shot, not an automatic resume or recovery tool.

Injected public route observations exercise loss of strict ZDR, endpoint availability/identity and rate ceilings. The mock clock exercises per-call and cumulative elapsed limits; it is not a real socket timeout, clock or invoice guarantee. Identity/usage faults leave HTTP/finish observations separate from unassessed content and unknown cost. There is no controller ingress, credential loader, network library or live transport to activate in any state. Future live isolation and verified financial containment remain distinct gates even with an owner approval.
