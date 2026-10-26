# I0 targeted repair attempt 3

The runtime identity correction is implemented. I0 targeted checks and the real
U09 consumer mount check pass. C0 owns commits, upload and independent reacceptance.

## Baselines and scope

- Supplied committed I0 baseline: `4284af1b0fdf498e2e94f48d31526a36c3db3515`
  (PR27); this attempt is an uncommitted working-tree delta.
- Supplied U09 source candidate: `a010ad8f0aaee213b50c1c676212c277ff470213`.
  U09 worker-a2 changes are owned by U09 and will be identified by consumed file
  hashes below. Commit IDs are assignment inputs; no Git commands were run.
- New downstream failure: C0's existing U09 mount integration assertion raised
  `附件尚未挂载` when `getAttachments(runtime.ctx)` looked up a controller stored
  under the scoped feature context. Original evidence is preserved at
  `/Users/run176504/Documents/Codex/ui26/U09/.local/c0-acceptance/i0-context-regression.log`.
- Only `web/shell/runtime.js`, `contracts/common/mount-v1.md`,
  `tests/integration/i0/runtime.test.mjs` and this new report were edited.
  No Git, delegation, U09 source writes, prototype/browser retests, production
  operations or external sends were performed.

## Change and verification

`createRuntime` now creates one empty frozen `runtimeKey` object and exposes it
on its frozen base context. Each feature's existing context spread preserves the
same object identity. Mount-scoped `on`, unique subscription wrappers, failed
mount cleanup and stable per-feature action contexts remain intact.
`mount-v1.md` documents identity-only use and owner normalization of WeakMap
lookup/store/delete through `ctx.runtimeKey ?? ctx`. No auth or business data is
stored in the key. Independent runtimes receive distinct keys.

Commands run from `/Users/run176504/Documents/Codex/ui26/I0`:

| Command | Exit | Observed result |
| --- | --- | --- |
| `node --test --test-name-pattern='runtimeKey' tests/integration/i0/runtime.test.mjs` before runtime change | 1 | New test failed: `typeof app.ctx.runtimeKey` was `undefined`, expected `object`; 0 passed, 1 failed. |
| `node --test tests/integration/i0/runtime.test.mjs` after runtime change | 0 | 8 passed, 0 failed, 0 skipped. |

The passing runtime suite covers distinct keys across two independent apps,
identical frozen key across base/sibling/action contexts, empty key with no data,
immutable context key references, distinct sibling context objects, and exact
mount/action context identity. Existing tests also passed for failed async mount
subscription leaks (including identical callbacks across owners), sibling/shell
subscription preservation, handler rollback, and disposal despite throwing
resource cleanup. Expected `FEATURE_UNAVAILABLE` error lines came from the
existing unavailable-action checks.

I0 tested SHA256 inputs:

```text
ebafc1548138be5c7f2a86b623e59b5dce80edc80fdaaad606abe4bd94d20760  web/shell/runtime.js
47480f624b478b432987d0af4547143708bf3bd4c3e8488500c4fa19d6beefd9  contracts/common/mount-v1.md
37433503193bb67c1482a513979faefbeb6596254321e06f0a0c6e1e238974e4  tests/integration/i0/runtime.test.mjs
63aa19623197161f0c36657b4a9f399dca9b971f81ead680350abaaa1e7a6be3  web/shell/action-map.js
977d7d3304447aefd678e3b5a173b5ebcfd99fc206a25f946b5439da900984a2  web/shared/ui/events.js
```

## Real U09 consumer check

U09 owner normalization was observed in the actual U09 feature: WeakMap get,
set and delete all use `ctx.runtimeKey ?? ctx`. The test imported the actual I0
runtime from `../../../../I0/web/shell/runtime.js` and the actual U09 feature from
its own worktree. No substitute business fixture or copied controller was used.

Run from `/Users/run176504/Documents/Codex/ui26/U09`:

```sh
node --test --test-name-pattern='mount integrates' tests/features/attachments/controller.test.mjs
```

Exit **0**; 1 passed, 0 failed, 0 skipped:

```text
✔ mount integrates with actual frozen I0 context and shared actions (137.953959ms)
ℹ tests 1
ℹ suites 0
ℹ pass 1
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 1350.105792
TEST_EXIT=0
INPUTS_UNCHANGED=True
STOP_REQUESTED=False
```

The Python invocation wrapper ran the exact command with `subprocess.run` in
the U09 worktree and hashed these consumed inputs before and after the run;
all seven inputs were unchanged during the test. I0 runtime/action-map/events
hashes match the I0 input table above. U09 local worker-a2 input SHA256 values:

```text
777491848c5578712c0e383785e6d4207ce6a9502a91692fe8acda6523487a93  web/features/attachments/feature.js
54ec78b1a1a30ece2b495217125a3815674a5f9cab119576f6f00837a8213bfd  tests/features/attachments/controller.test.mjs
76b050fb50ff5aae347bdf5350283e7e228de3884cc5b9b0ad53f6eb250314b7  web/shared/materials/client.js
9ac67bd04a3f912c26066b461f5ee0d70ca5949b7f75cd4968d5118a145ae33c  web/shared/materials/links.js
```

This consumer check retains the original base-context lookup, session event,
action dispatch and lookup-after-disposal assertions. It proves this context
boundary with actual producer/consumer code, under the existing in-memory test
ports. It does not establish U09 browser, backend, Hermes/live or RC acceptance.
No unrelated suite or browser evidence was rerun. Targeted verification is done;
C0 can commit this scoped delta and run independent reacceptance.

STOP_REQUESTED was absent at the start, before the implementation/test steps,
and after the real consumer test.
Rollback is a scoped revert of the four paths above; C0 handles Git and review.
