# I0 / U15 registration request

No shared files or other worktrees were edited.

1. I0 registers `core/assisthub_core/ui26_schema_org_actual.sql` at the next
   integration-assigned migration version. It contains no preclaimed version.
   Register the exact module `engineering.parallel_control.ui26_org_actual` in
   the backend runtime import path. Do not apply its SQL to a lab-owned database.
2. A trusted host binds an existing Core writer, real registry and observation
   sources. The actual construction is:

   ```python
   from engineering.parallel_control.ui26_org_actual import OrgActual, FileObservations
   app.services['org_actual'] = OrgActual.from_store(
       core_store, registry_path,
       FileObservations(observations_path, source_id=observation_source_id,
                        coverage_path=coverage_manifest_path),
       source_id=registry_source_id, readers=reader_principals,
       writers=writer_principals)
   ```

   These names are host configuration inputs, not browser JSON. `core_store` is
   the already owning `assisthub_core.store.Store`, never a second database opener.
   If Core and lab are separate processes, I0 must expose this same `.call` through
   its privileged service host and bind the trusted IPC client in `app.services`;
   no public service_host registry, tool registry or authentication was edited
   here. The direct `from_store` path is executable in the isolated application.
   Do not run the service inside `Store.command`'s outer transaction: its durable
   pending intent and file readback deliberately span two Core commits.
3. Use the same `registry_path` as U15 `app.services['org_formal']`. Keep U15 as
   sole frontend writer of `SEATS`. File writers cooperate on `.ui26.lock`.
4. U15 applies `U15-request.patch` (exact narrow source request): emit
   `org:controls` after shared organization control redraw, including actual mode;
   listen to U16 `org:registry-changed` to reread the real registry. U16 listens
   for `org:controls` and preserves formal/actual mode buttons. This patch was
   applied only to the disposable test composition, not U15's worktree.
5. `prop` / `prop-undo` / `org-prop` belong to U16. U15 keeps the shared controls;
   U16 default export intentionally does not duplicate them. I0 discovery uses
   the existing feature.js and feature.py entries; no root registry edit needed.
6. Group membership remains U02 authority. U16 implements the task's formal
   organization minimal writeback (`add_caller`, `create_seat`) and does not
   promise a group mutation for those suggestions. A host proposal requiring
   `group_members` is rejected as `OPERATION_UNSUPPORTED` rather than partially
   succeeding. Such composite proposals need the actual U02 transaction contract
   before publication; no copied group store or invented endpoint is present.

Reproduce (cwd U16, no Git or external services):

```
PYTHONPATH=.local/backend python3.11 -m unittest discover -s .local/backend/core/tests -p test_ui26_org_actual.py -v
python3.11 -m unittest discover -s tests/features/org_actual -p 'test_*.py' -v
node --test tests/features/org_actual/feature.test.mjs
python3.11 tests/features/org_actual/isolated_app.py --apply-u15-request
node tests/features/org_actual/isolated_smoke.mjs
```

The last two commands are separate terminals; the application uses 18460 by
default (18469 allowed), an existing real Core Store with its writer lock, a
pending-schema fragment in a disposable database, U15's actual registry reader,
and seeded observations explicitly identified as test data. Temporary composition
copies preserve I0 source; U15-request.patch touches only that copy. The action
smoke verifies HTTP and configuration readback, not a visual browser click.

The provided Node 26.10.0 and alternate Node 24.16.0 both reject
`--experimental-default-type=module` (exit 9); `.mjs` tests plus native ES module
imports run without root package/lock edits. System Python 3.9 cannot import the
existing control package's UnionType; Python 3.11.16 is used unchanged.

Remaining acceptance: apply shared/migration bindings; execute Luna high read-only
acceptance via C0; run real browser current/list/graph interactions with an
exclusive browser control channel; verify actual host/cloud timestamps and claimed
coverage from the real observation source. Existing seeded fixtures prove no live
cloud coverage. Rollback is a scoped ordinary source revert; retain Core journal
and domain data, using version-checked undo for reversible configuration changes.
