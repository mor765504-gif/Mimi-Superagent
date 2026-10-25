# I0 attempt 4 — persisted group member rendering

**PASS for the affected local rendering boundary.** The actual shared-shell
source is repaired; the final isolated browser run exits 0 without the U02
bot-patch overlay. This is implementation verification. C0 owns upload and
Luna owns independent acceptance; neither is claimed here.

## Baseline, trigger and write scope

- Assigned accepted I0 head: `d812e2855e0330bcc8a98d06d7c653e9bc248764`.
  The local worktree ref was read as that value without invoking Git. This
  repair is an uncommitted delta; no remote/head/deployment claim is made.
- Trigger and exact requested patch:
  `/Users/run176504/Documents/Codex/ui26/U02/tests/features/groups/U02-a1.md`
  and `i0-bot-lookup.patch` in the same directory. The original U02 failure
  and earlier I0 attempt reports remain untouched.
- The direct callers examined were `crew`, `stackOf`, `faceOf`, `renderList`,
  `renderHead`, `whoLine`/`renderThread`, group `renderPanel`, and the
  `mention-menu`/`mention` actions. U02's own group panel and U15's SEATS
  projection were read to establish the producer/consumer boundary.
- Edited product: `web/shell/prototype.js` only, at `bot`.
- Added check: `tests/integration/i0/group-browser-check.mjs`.
- Added report: this file. Generated logs, source manifests, source snapshots,
  harnesses and screenshots are under `.local/i0-attempt4/`.

No U02/U15 product, U01 gate, migration, listener, runtimeKey, SSE, root entry,
stylesheet or mascot change was made. No delegation/native agents, Git command,
production operation, credential access, external network call, real send or
Superpowers use occurred. STOP_REQUESTED was absent at entry, before repair
and browser steps, and final verification.

## Actual change

`bot(id)` retains the existing BOTS object when present. Otherwise it reads
the current U15-owned SEATS projection by `seat_id` or `id`, producing only
display fields. Known seats use the registry name/purpose. Missing records
retain the stable ID as their label. The fallback uses the existing file icon,
idle face and neutral `rest` styling; it does not copy role, policy, entry or
permission fields, mutate the registry/auth/membership, or infer runtime
health from registry activation. In particular, the requested patch's
`status==='active' ? 'ok' : 'rest'` mapping was deliberately replaced by
unconditional neutral `rest`.

The before/after source diff is `.local/i0-attempt4/source.patch`. It contains
only this lookup replacement. The embedded `ATLAS_IMAGE` line is byte-identical;
the style file and index hashes also match before/after.

## Commands and observed results

Commands ran from `/Users/run176504/Documents/Codex/ui26/I0`:

| Command | Exit | Actual observation / evidence |
| --- | --- | --- |
| `NET=1 node tests/integration/i0/group-browser-check.mjs before` | 1 | Reproduced U02's exact assertion: `member selection saves authoritative seat id`, actual false vs expected true. The persisted members had already included `seat.a`; the member chip still lacked its selected state after shell redraw failed. `before/report.json`, `before/host.log`, `before/command.log`. |
| `NET=1 node tests/integration/i0/group-browser-check.mjs after` (final) | 0 | All retained U02 assertions and the affected rendering checks passed; `bot_patch_in_test_overlay:false`, uncaught browser errors `[]`. `after/report.json`, `after/command.log`. |

The check reads U02's **existing** `browser-check.mjs` and `isolated_host.py`
at runtime; it does not copy their business logic into a replacement test.
The generated runnable files are retained in each evidence directory.
It forces the overlay flag false and never invokes `--apply-i0-bot-patch`.
Harness-only adaptations are:

- U02's fixed host/CDP/Hermes-fixture ports 18320/18328/18329 are remapped
  together to I0-reserved 18260/18261/18262. Preflight binds all three and
  fails if occupied, avoiding an existing U02 host or shared browser.
- Outputs stay in I0. The original Python `__file__` remains U02's path so
  its imports consume actual I0/U02/Core sources. Python 3.11 is used with
  bytecode writes disabled. The host's existing temporary Core database
  remains disposable.
- The actual U15 frontend is copied into the disposable host and registered
  beside the actual U02 frontend. U15's actual server parser consumes the
  explicit fixture registry (`Research A`, `Research B`); U15 retains
  ownership of SEATS. No registry is added to production or the I0 product.
- Chrome uses a newly created isolated profile, headless mode and I0 CDP
  port. Background services/DNS are restricted; page requests are intercepted
  and only `http://127.0.0.1:18260` is continued. External requests are blocked.
  CDP/fetch startup waits and child-pipe cleanup are bounded.

The final assertions observed stable `seat.a` persistence, `Research A` in
the shared header/member panel/mention menu, stable mention identity and name
insertion, unchanged legacy bot object identity, neutral unknown/active/paused/
archived display projections, absence of copied permissions/entry/status,
unchanged producer/auth/membership during lookups, and restoration of the
U15 registry after temporary status fixtures. The original browser continuation
also observed history identity and reload, removed-member rejection at U02's
Core admission fixture endpoint, native side rename/fork basis/delete isolation,
group deletion isolation and iPad viewport bounds. No uncaught exception was
observed. These are affected-boundary observations, not a new global gate.

## Baseline hashes and preservation

Complete consumed-source hashes are in `before/source-before.json` and
`after/source-before.json`, with matching `source-after.json` in each run.
Both runs verified that inputs stayed unchanged while executing. Final current
inputs were also compared with the final test manifest and all matched.

| Input | SHA256 |
| --- | --- |
| I0 prototype before | `9bc625f37ff983153ec7c2756a07a2e075904c258c158297f99bc5bc8b87741d` |
| I0 prototype tested after | `f0e7cdf08e3155b377e5c9043ee702b0068a935ab19ba71c4009e3ddcf9cdcf7` |
| Final targeted check | `cef4756ab57a4d06a3382abf7b8ebff80ec9ab05a0acd28d637eb5b3e1b3bce0` |
| U02 actual browser script | `ab6ffaafe7545f7f3d5359ab1dfa4b86301cb4611977fcb68aaa72d6efd88115` |
| U02 actual isolated host | `eee56cd745c7d3495d35e6651f74d06df859ad23b21a232f698b580decee4adb` |
| U02 actual group frontend | `79db304af4115780936202f18128fb646efc2bd4917bc9679104734bea5743a5` |
| U15 actual registry frontend | `bbb040c5fea0b4530fac5dc89bf3d68e465cd0f2751a58827f0169e79b224552` |
| Unchanged I0 runtime | `ebafc1548138be5c7f2a86b623e59b5dce80edc80fdaaad606abe4bd94d20760` |
| Unchanged I0 host | `38d774c8fbdc80fff2ea25e6ca05faf19c87caeb740c4cfdfa4f0bf50aeb7573` |
| Unchanged I0 transport | `74e9e33f519ee45eba9c977222d5787b87a9227c2ac247e50979f4effde21da4` |

Prior listener/runtimeKey/SSE acceptance is preserved at its original baseline;
none of those checks was rerun or relabelled as attempt-4 acceptance.

## Preserved failed/intermediate runs and visual evidence

- `before-driver-error/`: exit 1, invalid CDP URLPattern in the first driver
  adaptation; no product assertions reached. Product verification NOT_RUN.
- `before-cdp-stall/`: host health ready but Chrome `/json/list` stalled;
  separate loopback curl timed out with exit 28. Only this test's known process
  IDs were terminated; wrapper exit 128. Product verification NOT_RUN.
- `after-cdp-startup-timeout/`: exit 1, fetch startup timeout with zero product
  assertions. Chrome logged network-service restart. A later attempted kill
  found that driver PID already absent; it did not terminate a live process.
  Product verification NOT_RUN. These startup runs coincided with observed
  host load averages around 37 and later 87; no product pass/fail is inferred
  from that correlation.
- `after-before-test-restore-correction/`: intermediate exit 0. Screenshot
  inspection found the I0 status-fixture test had saved mutable SEATS by
  reference; its restore preserved the wrong test rows. This contaminated
  later screenshot labels. The check now copies the array before replacement
  and asserts restoration. The product source did not change. This intermediate
  screenshot is not the final visual evidence.
- Final `after/group-desktop.png`: visually inspected; shared header and
  member panel both show **Research A**, with the existing shell layout and
  mascot retained. `after/side-ipad.png` retains the original side-chat layout;
  the browser assertion verified viewport bounds at 820×1180. This is scoped
  visual inspection, not independent visual approval or a pixel comparison.
- The standalone U02 seeded history message omits `t`; the screenshot displays
  `undefined` in its timestamp position. The sender is correctly `秘秘` and
  the member resolves correctly. This fixture/history timestamp issue is
  recorded, not silently fixed in U02 product or counted as a clean whole-page
  acceptance.

## Remaining boundaries and handoff

U01's omitted-`group_id` bypass is a **separate existing finding**, referred to
U01 by the user. It was not implemented or rerun here. This disposable host
mounts U02/U15, not U01, so that send path does not block independent rendering
assertions. The removed-member test calls U02's explicit Core admission fixture;
it does **not** prove U01's omitted-group binding gate or real seat dispatch.

Hermes endpoints, identity, seat records and the final admission callback are
fixtures; actual I0/U02/U15 application modules and a real temporary Core Store
are used. No live Hermes, authorized external send, production, complete U02
acceptance, upload or Luna independent acceptance is claimed. No unrelated
suite was run. Final listener inventory found no listeners on 18260–18262.

C0 can collect the three scoped files above and `.local/i0-attempt4/` evidence,
upload them, and ask Luna to verify the affected group boundary. Rollback is a
normal scoped revert of the `bot` replacement; this repair introduces no data
or schema changes. No second controller state or handoff ledger was created.
