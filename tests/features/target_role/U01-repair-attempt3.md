# U01 transport owner repair attempt 3

Scoped local repair: PASS. C0 commit/upload, I0 runtime hook application, Luna independent review, RC/live and production acceptance: not performed.

C0/user-supplied published baseline: lab `5169792a9435faa2b3e6cf82358899075399f28e`, backend `f81e664b01316fe0de7e574e77d4900167c0afe6`. These refs were not reverified through Git: this attempt ran no Git command or delegation/native agents. No production, installed/official Hermes, credential content or real external send was touched. HTTPS retrieval was limited to the fixed Hermes ref's missing direct/import persistence/caller dependencies; all retrieved Python sources are under `.local/hermes-identity/`, with exact URLs and SHA-256 in `evidence/repair-attempt3/hermes-source-provenance.json`. Runtime tests use NET=0 and an empty temporary HERMES_HOME.

## Outcome and paths

- First artifact: [identity-contract.md](identity-contract.md), frozen `chat_identity.v1`, followed by exact native field/callback signatures and I0 integration paths.
- `web/shared/chat/session.js`: distinct wire and canonical identity; unproven ID remains null/pending; exact native links resolve it. Canonical scalar IDs serialize as strings for U14/DOM/Core consumers. Explicit history/run links merge the original presentation key; identical text/order never identifies a row. Successful history removes absent verified records, while unavailable history retains them.
- `web/shared/chat/send.js`: emit `chat:identity` before completed-message consumers; retain original wire fields with additive normalized metadata; successful streams also read run/history, never reposting the turn.
- `web/features/target_role/feature.js`: stable presentation keys are UI IDs/signatures; canonical identity is separate DOM metadata. The chat toolbar is outside the morphed transcript, and U13 owns its rendered block/text subtree, preserving the tested App node/context. U09 commit receives the explicitly linked native user ID, replacing the former content scan. Its quote button receives the existing canonical selector while the visible row keeps its stable UI key.
- New backend `deploy/hermes/ui26_message_identity.py` (here `.local/backend/deploy/hermes/`): validates isolated patch copies for `api_server.py`, `turn_finalizer.py`, `turn_context.py`. Native finalization/staging pass exact assistant/user objects. Native `append_messages_batch -> _insert_message_rows -> sync_flushed_message_markers` supplies their actual committed `_row_id`. The hook verifies exact native row/session/role/activity, merges metadata on those existing rows through SessionDB's transaction API, and adds links to native SSE/history/run metadata. No table, parallel message store, ID replacement, POST idempotency promise, runtime override or rotation rewrite is added.
- Own tests and evidence only under `tests/features/target_role/` and backend `tests/ui26/target_role/`. U25 verifier and U13/U14/U09/U05/U11/U26/I0 source files were not edited.

`server/features/target_role/feature.py` remains byte-identical to the attempt2 preservation manifest: SHA-256 `b6e53b3ea12486dd4ea51059b3fb30533f4383bb854568f35d2625ce668c8223`. Thus the a2 group gate and U26 producer callsite are preserved verbatim, and affected behavioral checks pass again. See `evidence/repair-attempt3/preservation.json`.

## Executed verification

Wrapper: `PYTHONDONTWRITEBYTECODE=1 python3.11 tests/features/target_role/verify_identity.py`. Exact subcommands, cwd, environment and final exits are in [verification.json](evidence/repair-attempt3/verification.json); raw outputs are alongside it. The native test uses the existing browser-use Python environment for aiohttp, with the existing Python 3.11 site-packages for PyYAML; nothing was installed.

| Check | Final result | Evidence |
|---|---|---|
| Native API stream/history + exact `_run_agent` caller + native user staging/finalization/SQLite + U01 HTTP forwarding + normalized JS projection + actual U25/Core verifier/reopen + U13 saved control + U09 native user reader | PASS, 5 tests, exit 0 | `native-message-identity.log`, `native-{success,rotation,app}.json*`, `native-app.u13.json` |
| Session/SSE/terminal/recovery consumer checks | PASS, 7 tests, exit 0 | `chat-session.log` |
| Existing actual U01 adapter/socket/P1 dispatch checks | PASS, 6 tests, exit 0 | `adapter.log` |
| a2 group admission and U26/U14 injection checks | PASS, 6 tests, exit 0 | `group-injection-a2.log` |
| Existing seat/dispatch contract checks | PASS, 3 tests, exit 0 | `dispatch.log` |
| Chrome: actual I0 shell + U01 mount/projection + actual U13 renderer; replay of the captured native App turn | PASS, 8 assertions, exit 0 | `identity-browser.log`, `browser/browser-result.json`, `browser/browser-sources.json`, `browser/browser.png` |

Additional unchanged consumer command executed: `UI26_U01_ROOT=/Users/run176504/Documents/Codex/ui26/U01 node --experimental-loader ./tests/features/target_role/consumer-loader.mjs --test ../U13/tests/features/gu_renderer/u01-identity.test.mjs`: exit 0, 6 tests. Both numeric and string native IDs reached the actual U14 mount with a string canonical selector, one accepted write each. The loader composes the actual U14 modules without writing the U13 checkout.

The original failed history-membership assertion is actually executed against unpatched native SSE and real saved rows, with the expected AssertionError retained in `original-repro.json`. The still-original U25 verifier also rejects the wire `msg_<uuid>` with `assistant_message_not_found`, then accepts the displayed canonical ID and reads back the saved rating after Core reopen. See `native-*.json.u25.json`.

Native checks include identical-content assistant/tool/history rows, native compression child publication and effective-session rotation followed by a second real native turn through its rotated alias, metadata/session/run/origin mismatches, real SQLite trigger-induced persistence failure, callback patch idempotence, and U05 memory-prompt/identity composition in both orders plus disjoint U11 native Runs patch composition. No row identity is supplied by a guessed fixture. User rows come from native `_stage_turn_user_message`; IDs come from the real native SQLite insert. U09's original HermesMessageReader reads that exact saved user row (`native-*.json.u09.json`).

Browser assertions observe: pending bubble has no canonical ID; identity resolution preserves the actual U01 row/key; U13 App starts once; history recovery and repaint retain the row, iframe node and contentWindow; U13 consumes the canonical binding; U09’s quote selector carries the canonical ID; recovery makes no second POST. The screenshot was inspected. This is DOM continuity evidence for the recorded normal App turn, not general visual acceptance or production evidence.

Earlier harness failures are retained in `*-first.log`, `*-previous.log`, `*-pre-user-stage.log`, `*-before-package-fix.log` and `verification-first.json`. The a2 next-turn test now replays captured native canonical evidence and configures the unchanged real native-history verifier; its original state revision, next-turn text, injection and single-POST assertions remain. The native test independently exercises that verifier against its still-open real SessionDB.

## Source evidence and remaining boundary

- `source-hashes.json`: delivered/consumed source SHA-256; `native-patch-hashes.json`: validated patched-copy hashes; `hermes-source-provenance.json`: exact pinned dependency URLs/hashes. Canonical literature, real sessions/databases and credentials are absent from the deliverable.
- Tests select original native AST method bodies and remove route decorators for the isolated host. Native `_run_agent`, Session SSE/history, native row persistence, Core services and validators are executed; the model conversation supplies fixed output and invokes the native staging/finalization/persistence path. Authorized host/runtime preparation is supplied by the test host. Full Hermes authentication/provider startup and the entire model loop are outside this local verification.
- I0 still must apply the shared runtime source-copy hooks, install the runtime helper on the isolated candidate, and wire the trusted U13 observer/Core host composition. This worker did not mutate the installed runtime or apply migrations to any existing database.
- The separate live-bot delivery-receipt handoff has no saved-row proof hook here. It and old/unpatched streams stay explicitly pending; this report claims the selected direct Session agent path only. No alternate-ID/text/order guess fills that gap.
- Full U09 upload/original-content workflow, other model providers, live external sends, RC and production are not claimed. U09 native canonical user-history reading and U01 commit-selection contract are covered; the native attachment domain remains U09-owned.
- Final STOP_REQUESTED observation: absent, recorded with UTC observation time in `preservation.json`. No control-plane STATE/ledger was edited. C0 owns scoped commits/publication and Luna's independent review.
