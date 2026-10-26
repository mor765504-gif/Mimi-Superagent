U17 original-owner source review, not independent acceptance.

Reviewed the complete workshop_control.diff and the new test/gate/contract files.
The product diff consists only of protocols, exact operation sets, optional
HostBinding fields and forwarding after the existing auth/repo/host-field fence.
The existing lifecycle logic below the new branches is byte-for-byte retained.
U19's distinct named signatures and U21's repo-free exact IPC shape match the
read-only producer patches/signatures. No state-machine copy, broad prefix
forwarding, default success, root/backend write or host capability from browser
payload was introduced.

Actual scoped tests cover mounted owner routes, native same-store IPC, harmless
processes, cancel/exit/claims/hold semantics, missing ports, unknown names and
identity/repo fencing. U19 positive candidate and U20 positive finalization are
NOT_RUN; their rejection checks do not close those gates. The provided C0 gate
has only help/syntax evidence and requires a root-supplied trusted factory.

Independent gpt-6-luna high review and real collected candidate acceptance remain
C0 responsibilities. No self-final acceptance or STATE change.
