# U08 a5 minimum delta (before implementation)

Goal: current U07 read-only/typed 403 write denial returns explicit allowed:false
no-action receipts and current preference version after completed scoring, so the
existing job can report. Never infer write authority from read/receive.

Build DAG: actual current U07 denial reproduction -> own adapter translates only
ConnectionError(status=403, code=source_permission_denied) for collect/follow to
a typed U08 denial -> own rated consumer handles it at initial and both reserved
write checks -> original job/cache/direct closure checks. Nonmatching errors
propagate; reserved unexpected failures stay unknown, never resend. Expected
pre-write denial finalizes a reserved effect failed, without external write.

Acceptance DAG: RED actual U07/Core read-only job with thresholds None/configured
-> GREEN same tests -> authorized positive, revocation at both rechecks, current
version, real Core/identity error and UNKNOWN replay checks -> C0 independent
Luna High and shared integration (not self RC). Existing a4 native tool/session
proof retained; synthetic analysis port here is not native/model evidence.

Write ownership: .local/backend/deploy/mimi-bili/ui26_preferences.py and existing
.local/backend/tests/ui26/preferences/ test subtree; own lab
 tests/features/preferences/ only. No I0/shared/Core/schema/native API/STATE edits.
No new scoring store/platform, scheduler or retry owner; frozen source/results
unchanged. No Git mutations, real model/provider/Bili/notification calls or
credentials. Cross-machine/live execution belongs to C0.

Rollback: restore only the owned consumer preimage; retain all original and a5
failures, completed ratings/native receipts, pending/unknown effects and artifacts.
