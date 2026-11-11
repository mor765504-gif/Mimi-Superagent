# GenUI normal-entry selection and scroll observations

2026-11-11. Candidate is the preserved normal ProductRuntime fixture assembled from `13dc575e77c45ce3f01065de4351fefa3ed0554e`, with the exact committed U01 change from `4521168ab59eea6c900d68d92c8d6398ab0637e3`. This uses actual shell, U01, renderer, Core and normal local HTTP entry; model output is a declared fixture. Root executed these checks in the authorized replacement Ego task space on the current Mac. This is functional browser evidence, not a provider or performance result.

| Executed assertion | Observed result |
|---|---|
| Append while at bottom | PASS: bottom gap 0.5 px before, -0.5 px after |
| Append while reading history | PASS: scrollTop 495.5 and anchor top 297.28125 unchanged; anchor remains connected |
| Select historical text then call normal renderThread | PASS: same nonempty text, same connected Text node, offsets 0–31, scrollTop unchanged |
| Switch actual session | PASS: old App instances removed; fresh session starts with its own instance |
| Late card layout growth | PASS: trusted test-only geometry producer adds 250 px to card height; actual ResizeObserver follows to bottom gap 0 |
| Composer grows to eight lines | PASS: viewport client height 828→707; bottom gap remains 0 |
| User scrolls during incoming stream | PASS for position: scrollTop remains 0 while content grows from 1031→1474. Exact pending-patch race remains UNVERIFIED: sampled pending IDs were not in final committed cursors |

The historical selection failure on the unpatched candidate remains FAIL. Reassigning identical textContent replaced the browser Text node; the fix preserves it when content is equal. Local dedicated regression checks passed 5/5, with broader owner checks retained under their original candidate identities.

The first geometry harness waited for scrollHeight to increase by 200 px, which was invalid when unused viewport space absorbed some growth. Its timeout is preserved. A second observation sampled before native animation callbacks had settled and observed nonzero gaps; it is preserved as an early-sampling failure. The final harness waits for actual card geometry and two real requestAnimationFrame callbacks before the unchanged bottom-gap assertion. It substitutes no frame scheduler or product scroll function. This establishes eventual native layout behavior, with no timing claim.

A follow-up cursor readback corrected the original race-harness PASS scope: no sampled pending ID was subsequently committed, so it does not prove a particular queued patch committed across the user wheel action. That exact race remains open.

Private receipts remain under the existing GenUI D evidence directory: `root-selection-452-replacement.json`, `root-selection-452-edges-fixed-edges.json` and `root-selection-452-edges-raf-edges.json`. Raw browser state and local paths remain outside Git.

The final actual-shell performance harness is committed at `fa80b49d4a5ca202ac3d1a4bc41ed4563fed2fb4`. Its 876-file freeze has manifest SHA256 `04828749c1daaa93d20f1627aa1846ccd79433371f84d7931b8dba490c1d7375`. Twenty Node checks, two Python fixture checks and native adapter preparation passed. Final native six-case execution is NOT_RUN pending a new coordinated foreground slot. The earlier M6 acfb foreground results remain limited to their earlier harness/source. M6/12-core/16GiB is the user-selected delivery baseline; M2 Air remains an unverified compatibility target. Physical IME/touch and current real-provider GenUI acceptance remain unverified.
