# U16 Core registration for I0

Register `core/assisthub_core/ui26_schema_org_actual.sql` as the next allocated
Core migration; do not claim a version here. Import
`engineering.parallel_control.ui26_org_actual.OrgActual` and `FileObservations`.
Bind `OrgActual.from_store(existing_core_store, registry_path, observations,
readers=[trusted_principals], writers=[trusted_principals], source_id=source_id)`
in the owning Core process; `.call(operation,payload,trusted_identity)` exposes
only snapshot/decide. Never wrap it in Store.command's transaction or open a
second writer for lab. `publish(proposals)` is trusted-host-only.

Lab supplies actual mount-v1 feature registration and real file/log adapters.
I0 owns public service_host/tool registration and any privileged IPC connection
when Core and lab use separate processes. Reader/writer principal allowlists,
registry/log/coverage paths and source identity are host configuration only.
U15 must read the same registry. Participating file writers use .ui26.lock.

Bounded check: PYTHONPATH=.:core python3.11 -m unittest discover -s core/tests
-p test_ui26_org_actual.py -v (cwd isolated backend). Existing test entry uses
Core fragment in disposable SQLite and validates the real source module.
Lab tests also run a real existing Core Store with the pending fragment and the
U15 reader in a disposable application; see U16 tests/features/org_actual.
