# C0 subsequent independent review — U07 attempt6

C0 schedules one read-only `gpt-6-luna`, reasoning `high`,
`features.multi_agent=false` review after freezing the candidate hashes in
`U07-a6-result.json`. This implementation worker must not recursively dispatch.
No independent review result is asserted in this artifact.

Fixed supplied lab `94a5bc0820f7755f24b69a5869df8371726086c0`, backend
`9696186e806775b7ca03746ff00e36e13dcccbb6`, existing PR6. No Git commands.
Read own task/IMPLEMENTATION, `product-a6.patch`, `harness-a6.diff`, the changed
backend bridge, `test_peer_error_a6.py`, `test_linux_evidence_a6.py`,
`verify_preservation_a6.py`, the a6 stage/proof, `commands-a6.json`,
`U07-a6-result.json`, `U07-a6.md`, and `I0-peer-error-a6.md`. Read only relevant
direct producer/caller context (BridgeClient and RemoteWecomSource) as needed.

Check STOP_REQUESTED at major steps. No edits, Git, native/recursive agents,
Superpowers, SSH, external network, real sends, production, credentials,
account/service/group/ACL mutation, STATE edits or self-final acceptance.
Preserve all previous failures/reports; private C0 runtime logs stay private.

Check authorization precedes opaque bounded receive; denied requests never
decode JSON or dispatch; timeout/overflow keeps named denial; authenticated
framing/error behavior and existing frame/time limits remain. Assess whether
consuming a legitimate bounded request before replying/closing resolves the
Linux send/reset race without widening authorization or relabeling transport
errors. Note that Linux confirmation remains dependent on C0's actual rerun.

Check source patch is confined to the owned bridge; BridgeClient remains
unchanged, including independent server peer authentication and no auto-retry.
Inspect new a6 proof effects: legitimate connect/disconnect exactly once, denied
and forged payloads add no effects, no resettable per-client counters, receipt
cannot claim PASS on extra/missing effects. Verify a5 scripts and identity
functions remain unchanged and runtime groups still come from actual services.

Review the full bounded diff once; report concrete trigger/consequence,
severity/location and focused recheck. Local macOS kernel and isolated native
method tests are not genuine Linux cross-UID, provider evidence or final real
candidate acceptance. Keep all NOT_RUN gates explicit. C0 owns subsequent Linux
execution and final independent/composed acceptance.
