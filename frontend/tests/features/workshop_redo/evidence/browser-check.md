# Browser check — NOT_RUN / ENVIRONMENT

Local composed host was started with:
`python3.11 -B tests/features/workshop_redo/application_smoke.py --serve`
on 127.0.0.1:18480. Native shell/CSS/mascot copied from the fixed I0 producer
into a temporary isolated document root; no producer source edited. Its context
used a synthetic trusted host identity and a real isolated control backend.

Computer-use observations:

1. `cua.createBrowserTab('chrome','http://127.0.0.1:18480',...)` timed out after
   30 seconds and reset the kernel. No page observation obtained.
2. `cua.createBrowserTab('iab',...)` reported Browser is not available: iab.
3. `cua.listBrowsers()` showed Chrome extension browser id 1.
4. `cua.createBrowserTab('1','http://127.0.0.1:18480',...)` again timed out after
   30 seconds and reset the kernel. Stopped repeating that transport failure.

No screenshot, native DOM mount, layout or browser click acceptance is claimed.
The explicit source-module mount/action tests passed separately (ui-final.log).

Cleanup: direct shell `kill -INT` was denied by the sandbox. The managed exec
session was interrupted with write_stdin Ctrl-C and returned exit 1; a subsequent
loopback /api/health probe returned Connection refused and lsof showed no listener
on 18480. No production service was involved.
