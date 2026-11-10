# Meeting text-domain invocation boundary

Base: Mimi PR9 head 5f11f355d29b3eb97b61e07e4b1dd401171ec5b8. This branch is stacked on the unmerged implementation; no merge/deployment/publication is authorized. PR5's function map is design evidence, not a runtime registry. PR9's finance, seven-module home, overview/materials, global chat/approval/notification behavior remain the baseline.

## Goal and remaining scope
Deliver the existing transcript → durable minutes → explicit human task confirmation → receipt recovery path with current operation authorization, native/direct/ASR coverage and view cleanup. Keep accepted jobs/approvals/receipts independent of view lifetime. The production meeting_audio host is not present in this source; retain configured/unconfigured reachability honestly and track audio-host construction separately. This package does not close the entire meeting/audio or all-domain goal.

## Frozen contract
Use existing Grant/CurrentPolicyProjection/NativeEnterpriseIdentityBindings and the same Store. Grant tuple: (customer, principal, current role, enterprise_meetings, exact operation, execute). Six existing operations: load_transcript, save_transcript, get_minutes, confirm_action, receipt, receipt_by_key. Background archive operation: asr_archive_commit. No browser/native body or visible page creates permission. These operation grants intersect existing transcript/action/material/processing/typed-approval restrictions.

Add optional permissions.meetings of strict boolean values alongside unchanged permissions.finance. Configuration capabilities/operations remain independent. Missing permission proof disables protected UI actions and cannot authorize direct calls. Core watch and frontend projections accept/validate both domains. Receipt permission remains separate from generation/confirmation permission.

Check current authority before protected work and at the original write/effect fence. Do not wrap confirm_action with a generic post-commit failure that misrepresents an already committed task/intent/receipt as not accepted. ASR call and call_delegated share the new gate; deny before new protected archive reads where possible and recheck within apply_completed's existing commit check. Preserve archived provider results/job state if meeting archive commit is refused.

## Ownership and DAG
Backend worker: invocation_authority.py, enterprise_service.py, asr_completion.py, core_protocol.py and directly affected backend tests/fixtures only.
Frontend worker: frontend enterprise_access projection, enterprise.js, enterprise_meetings controllers/intent_store and narrow frontend tests only.
Root: Git, this plan, final combined fixture/acceptance/PR and integration authority. No shared file has two writers.

Backend gates and frontend fake-port leaves run in parallel against this contract → same-candidate actual Core/App browser join → independent focused review → affected checks → independent stacked PR, no merge.

## UI invariants
get_minutes generates/persists data; it is not an abortable read. Leaving the page retires display and releases reads/watch/player/listeners/timers but does not cancel accepted generation/save/confirmation. Settling confirmation may keep its own IndexedDB connection until receipt persistence completes; then close it. Keep durable intents/tombstones.

Recovery must query saved keys without first generating minutes or regaining confirmation permission. Never auto-resend a pending/unknown operation. Include profile in new intent namespaces with customer/principal/session/transcript. Retain old records without automatically attributing them to another profile; expose uncertainty rather than fabricate recovery. New strings follow current Chinese/English language selection.

## Acceptance and rollback
Actual Core writer/policy/transcripts/minutes/task/receipt implementations; synthetic generator/native/provider only where stated. Verify object-allowed/operation-denied, missing proof, direct/native/ASR two completion paths, revoke at commit, tenant/profile collisions, explicit confirmation, lost response, exit/reentry and same-key task count. Verify independently readable receipts after generation/confirmation revocation, no automatic re-submit, old replies not displayed, no resource accumulation, home still seven modules and no meeting reads until demand. ASR/job/approval ownership survives page closure.

No schema migration or new authority database. Reverting this source package before activation restores PR9 behavior; never delete accepted task/receipt/history or silently regrant permissions. Production activation remains a separate concrete plan requiring user approval.
