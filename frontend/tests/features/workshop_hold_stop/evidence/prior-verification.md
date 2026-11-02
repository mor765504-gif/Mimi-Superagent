Earlier actual verification in this execution, before final scoped UI corrections:

- `python3.11 tests/features/workshop_hold_stop/test_control.py`: exit 0,
  four tests, `Ran 4 tests in 12.476s`, `OK`. Actual isolated P1 SQLite,
  WorkshopControlService Unix socket, real ControlClient/Supervisor, harmless
  process, app routes. Verified hold/replay/restart/resume, live-process hold
  without signal, CANCEL_REQUESTED, missing registrar refusal, terminal
  publication, explicit claims release, old-attempt refusal, fault-injected
  boot mismatch UNKNOWN without signals, permissions and stale revision.
- `node tests/features/workshop_hold_stop/browser-check.mjs`: exit 0,
  thirteen checks PASS, stage `isolated_real_application_browser`, zero uncaught
  browser exceptions. Normal I0 shell + U17 + real isolated backend and owned
  harmless process, 18470/18479. Passed actual hold/resume routes, native worker
  list/search/detail/input/history, pending display, CANCEL_REQUESTED without
  stopped claim, confirmed exit retaining claims, release + resume, iPad/phone
  overflow checks. Artifacts: worker-running-desktop.png, cancel-requested.png,
  confirmed-exit.png, workers-ipad.png, workers-mobile.png.

These are observed historical results, NOT a claim that the latest full rerun
passed. The backend product modules have not changed since those checks. Later
UI changes corrected sidebar source labels, split narrow-screen uncertainty
filters, and kept UNKNOWN visible alongside query errors. Current UI checks are
in browser-unknown.json; current failed full process run is python.txt.

Failed earlier browser rounds are preserved:
- browser-r1.json / browser-host-r1.txt: next action raced resume readback;
  product controls now remain disabled through readback. Harness now waits for
  actual READY + enabled control rather than absence of a transient string.
- browser-r2.json / browser-host-r2.txt: the old 20-second harmless test worker
  naturally exited before stop. Full browser test worker lifetime changed to
  300 seconds; this produced the actual full browser PASS listed above.
- python-host-capacity.txt: native STARTING ack unresolved under load.
- browser-host-capacity.json: actual application startup failed on the same
  native STARTING condition. The native start timeout is not weakened. The
  final harness reconciles the retained token without ever respawning it.
- Latest python.txt: one cleanup assertion exceeded its 20-second wait for
  verified terminal receipt; the other three cases passed. This remains FAIL.
  Host load observation is host-load.txt (load over 100). Final harness preserves
  uncertain test journals instead of deleting them. Full process rerun of that
  final cleanup-preservation adjustment is NOT_RUN to stop the same capacity
  retry; run only when the host has capacity, or by C0 on an isolated target.

No fixture or partial check replaces the real-process failure, independent Luna
acceptance, producer composition or live target acceptance.
