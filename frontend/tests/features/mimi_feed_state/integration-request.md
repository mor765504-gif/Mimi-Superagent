# I0/C0 integration request (U24 owns only leaves)

1. Core: integrate `.local/backend/core/assisthub_core/feed_state.py`, pending `ui26_schema_mimi_feed_state.sql`, and `core/tests/test_ui26_mimi_feed_state.py` in the companion PR. I0 allocates the migration version, renames the pending fragment to schema_vN.sql, adds `(N, CORE_DIR / 'schema_vN.sql')` to Store.MIGRATIONS and advances contracts.SCHEMA_VERSION. No version is reserved by U24. Existing schema/data must remain intact.
2. Host: use the existing single Core Store; do not open another writer from a request. With Core package installed, inject `services={'core_store': existing_store, 'mimi_feed_source': u06_feed_service}` before feature register; U24 constructs the concrete FeedStateService. Alternatively inject the actual `FeedStateService(existing_store,u06_feed_service)` under `mimi_feed_state`. This is a real adapter to Core SQL logic, not an unbound invented HTTP port. `tests/features/mimi_feed_state/support.py::make_host` exercises this exact wiring with the real I0 App and U06 source adapter. A separately deployed lab needs a trusted Core-host binding for the same operations; generic HTTP cannot convey browser-provided owner as authority. No external endpoint is asserted to exist.
3. UI: feature registry discovery picks up default feature.js. U06 owns feed/share and emits feed:items/feed:opened; U24 owns mark-read/rate and decorates only FEED.unread/rate. U03 must consume feed:state.unread_count only when known=true and use its content_ids as count scope. U06 and U24 tested together via read-only producer overlays; this does not merge those trees.
4. U07 supplies actual trusted principal to I0 host. Fake headers never authorize a user. U06 currently enforces its own content availability; any richer per-owner content ACL must remain in that producer (U24 calls detail(identity,id) on every read/write/replay).
5. U08 can consume feed:state with content_id/rating/version but no automatic external action is claimed or sent by U24.

Reproduce isolated checks from U24:

```
PYTHONPATH=.local/backend/core python3 -m unittest discover -s .local/backend/core/tests -p test_ui26_mimi_feed_state.py -v
python3 -m unittest discover -s tests/features/mimi_feed_state -p 'test_*.py' -v
node --test tests/features/mimi_feed_state/actions.test.mjs
python3 tests/features/mimi_feed_state/browser_server.py
```

Then open http://127.0.0.1:18549/ . Self-running browser tests record first-session checks and navigate to ?second=1 for a new page hydration. Evidence explicitly uses synthetic saved RSS with real I0/U06/U24/Core modules and a disposable Core DB, no private stores. In this execution first-session UI checks completed; second navigation was disrupted by the shared browser control channel and is NOT_RUN pending C0/Luna re-execution.

Node on this host is v26.10.0; it rejects the requested legacy `--experimental-default-type=module` option. Native `.mjs` tests and `node --input-type=module -e "await import('./web/features/mimi_feed_state/feature.js')"` work through native module syntax detection without changing root package/lock files.

Independent acceptance must be gpt-6-luna high, read-only, dispatched by C0. This implementation worker does not recursively delegate or self-accept. Git/PR upload belongs to C0.
