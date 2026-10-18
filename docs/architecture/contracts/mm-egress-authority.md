# B05: bound multimodal external-processing authority

Scope: ASR/OCR external model/provider processing, recovery, and result release. This is a candidate **leaf interface**, not a production issuer or a new material-read permission.

The existing Core MaterialAuthority issues `actions=['read']` only and checks native read operations. Its tickets cannot be promoted to provider dispatch. The existing multimodal caller clears its provider client on the read-only path. Neither interface establishes external-processing permission.

## Trusted interfaces and effect boundary

* I0 owns the host-side issuer. Only verified native request identity and a separate authorized **processing** operation may mint a ticket. Model arguments, current read grants, and an untrusted stored flag cannot be the signer. Initial host-only implementation needs authenticated principal, task, original source reference, SHA256 material, exact ASR/OCR operation, durable attempt ID and current store epoch. An invocation token expires, is process-bound, and is not persisted as a resumed credential.
* B05's `EgressAuthority` uses four injected trusted host functions: issue verification, fresh authority verification, durable reserve, and durable status. Missing issuer/store/authority refuses, including an old epoch and mismatched material.
* **Before** any network/provider I/O, the durable store must atomically reserve an exact PREPARED attempt as a non-replayable UNKNOWN/pending-effect record. The host must not send when the reservation result is uncertain. After restart, old UNKNOWN/PENDING/COMPLETED effects are **reconciled only** against the original attempt. They are not re-dispatched.
* Resume and final result release must recheck the current principal, material, operation, attempt and store epoch, including revocation and tombstones. A COMPLETED state alone does not bypass authorization. The exact returned artifact must be bound to the same attempt and receipt by its real consumer, which remains unimplemented here.
* There is no new default-allow callback and no production provider/budget/credential path in the leaf. The issuer, signed private broker entry, ASR/OCR MCP caller, durable attempt store, result release, startup and installed/Hermes consumer remain independently owned integration tasks.

## Acceptance and rollback

Leaf check: `PYTHONPATH=. python -m unittest adapters.tests.test_mm_egress_authority -v`. Locally, in an isolated copy of these two Python files (not a complete repository checkout), 7 cases passed. They exercise bound scope, process change, one dispatch reservation, reentrant dispatch refusal, read-ticket refusal, revocation, expiry, result state and UNKNOWN reconciliation. Fake trusted callbacks do **not** prove live Core issuance or provider delivery.

Final acceptance requires a real Core signer and private socket, durable attempt store and real MCP/ASR caller; dispatch once, provider-unknown recovery with zero resend, revocation before resume/release, stale epoch rejection, legitimate later attempt success, and actual installed consumer plus readback. Until then B05 is `CONTRACT_PORT_ONLY`, not CODE_INTEGRATED, RC_ACCEPTED, or PRODUCTION_ACCEPTED.

Rollback only this additive port/tests; never discard newer attempts, UNKNOWN, receipts, source withdrawal, user data, checkpoints or usage.
