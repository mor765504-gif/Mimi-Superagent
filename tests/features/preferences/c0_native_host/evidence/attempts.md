# Local cases and retained failures

No automatic retry, live provider, SSH, Git mutation or shared-source edit.

| Case | Driver/probe exit | Result | Recorded correction / scope |
|---|---:|---|---|
| synthetic-01 | 1 / 1 | FAIL, TEST_HARNESS | Native title settings were at the wrong config level; probe refused before model calls (0). Root, source manifest and result retained. |
| synthetic-02 | 0 / 0 | PASS | Corrected `auxiliary.title_generation` and loopback request field `video_identity.bvid`. Full unchanged c0_probe: 3 sourcebound strict scores, 1 known / 2 unknown author inputs, 3 actual model HTTP requests, 6 native message rows, 3 Core cached score rows, replay adds no call. |
| synthetic-guards-01 | 1 / n/a | FAIL, TEST_HARNESS | Supplemental provider fixture returned JSON for streaming requests. Native receipt was incomplete; first negative assertion failed. Existing private state and original FAIL result retained. Driver hash was not recorded for this failed case; no parser-rejection PASS is claimed. |
| synthetic-guards-02 | 0 / n/a | PASS | Added genuine SSE response framing in the supplemental fixture. Extra-action completion was native-completed and rejected by real strict parser; native HTTP 503 completion was incomplete/unknown. Each source made one model request; replay remained unknown without a second request. Native cap and lease timeout refused entry and released reservations. |

The accepted factory bytes are unchanged between synthetic-02 and guards-02.
The post-run guard readback is in `synthetic-guards-02-manifest.json`; it exports
only completion/call/status flags, never raw receipts. Full-probe hashes cover
6 harness files, 11 directly relevant backend files and 15 critical native
files, not a claim that every repository file was independently hashed.
Native critical files matched the already-existing c07501 archive, whose
SHA256 is recorded. The native extraction has no `.git`; a parent UI git HEAD
is not native provenance.

The user-supplied prior integrated UI/backend refs remain prior context. U08
HEAD observed read-only was `04eaac6beccf7407fe3e37c3c11b6bec205fced1`.
The active I0 backend HEAD observed **after** execution was
`2f9d0c22bd38e89c814f261ad524ff16aad46d72`; the precise tested bytes are the
source manifest, including I0's uncommitted harness. Those input hashes were
unchanged across the full probe. No fetch, commit, push, branch change or
working-tree cleanup was performed.

Private roots remain under `../.private/<case>/`. They contain native/Core
state and stopped producer copies and must not be collected into Git. Local
loopback servers, subprocesses and factory resources were closed. Original
36+U26/live-provider/production acceptance was not exercised by this leaf.
