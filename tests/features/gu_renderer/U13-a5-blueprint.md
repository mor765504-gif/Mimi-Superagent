# U13-a5 bounded cold-bootstrap role repair

Goal: initial bootstrap must apply the same native assistant-role restriction as
restoreNativeHistory; user/who:mimi stays U01-owned with native content intact.
Non-goals: renderer/protocol redesign, U01/U09/backend/shared changes, Git/STATE,
external/provider calls, production or global RC acceptance.

Product write owner: U13, web/features/gu_renderer/feature.js only. Replace the
bootstrap display-name OR with role==='assistant', and remove the synthesized
role:'assistant'. Preserve identity fields, native content fallback, session/Core
block restore, stream subscriptions, U14 state/actions and native DOM morph.

DAG: focused mount regression RED -> two-line product repair -> focused GREEN;
frozen C0 input + only declared U13 leaf -> unchanged read-only U01 a5 runner /
browser and U09 a6 host -> audit actual user ownership, exact prefix, two usable
original controls, unchanged native content, real assistant restoration.

Frozen input: .local/rc-a14-attachment-leaves plus adjacent manifest (I0 UI
18351e92c0be9fa5a3f0070718f1f1e9f405eb02/backend
9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146 + U09
5da9f8193beb5ef4adc8dd4457633509912e9f52 attachment leaf + U01
e1aa77386ef42cd6102ce8d5646721c4d3ea5a9c two presentation leaves).
Fresh symlink-preserving copy will live under owned tests/features/gu_renderer/
evidence/attempt5/working-copy, never relabeled as a Git commit or unmodified I0.
Do not inventory all files: retain prior proofs, hash changed/relevant leaves and
served files. Native original and dependency paths are the supplied read-only
inputs. Only synthetic files and loopback fakeModelLeaf use the normal native /
Core/browser journey; 18265/18266/18391 must be free before startup.

Acceptance: user/who:mimi and absent/non-assistant native roles create no U13
record or invented identity; native role/content remain exact. A real assistant
cold bootstrap parses valid GenUI and reconciles canonical Core block state.
Existing U01 send/reload assertions and original-control clicks remain unchanged.
Native/model storage content is read back without presentation mutation; exact
model HTTP body observation remains NOT_RUN unless the necessary existing run
already records it. Preserve U01 final-v2 FAIL and all retained native/Core data.

Rollback: normal scoped revert of this one product leaf by C0/I0; no data deletion.
Cross-machine execution and subsequent joint LunaHigh review belong to C0.
