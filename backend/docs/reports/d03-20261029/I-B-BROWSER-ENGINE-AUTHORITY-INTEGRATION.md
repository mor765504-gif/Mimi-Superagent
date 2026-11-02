# I-B browser engine and authority source integration

This adds the previously unmerged BR01 engine and BR03 authority to actual repository paths. Producer bytes are unchanged: engine SHA-256 1948773feb1ffa89f209cb5568bce69f41bda6eeb8927e9da36b8a3f5b2db05a; takeover SHA-256 31a9d1f9c1ba63dc5e2bdd84abe409e7f1e4c4fc244f97b06d863613cc8b942f. These are the same frozen producers used by the separately accepted controlled Linux runs.

Canonical tests default to actual repository C-B and engine/authority modules, retain explicit overrides, and require no snapshot variables. C0 independently ran the two test files on actual main baseline 93623841b9c5988f80bdbe5ed46106603a906b48 plus this candidate: **13 passed, zero skipped, exit 0**, Python 3.11.16/macOS, PYTHONPATH=.:core. BR01_ENGINE_SNAPSHOT, CB_CORE_SNAPSHOT, BR03_AUTHORITY_SNAPSHOT, BR03_ENGINE_PATH and BR03_CB_PATH were all absent.

Review 191 found that the initial environment test adaptation copied the missing helper into an inline fixture, so it did not test the real helper. That review FAIL remains. Repair 193 ships the exact original helper under tests/browser_runtime/support/linux_smoke.py (SHA-256 1b574b5b0fc39de6210824dd7912655f3a33e1af5c19cb139e900377fb9fc128) and restores the original importlib execution and assertions. The helper's mock observer test is a local environment/cleanup test, not a newly executed browser smoke. All prior producer test names and assertions are retained.

PR436's ordinary async profile suite currently has 11 failed / 11 passed / zero skipped because these two modules are absent from main. After this dependency PR is normally integrated, BR02 must reconcile actual main and rerun its ordinary suite; a temporary stitched-source PASS does not satisfy that gate.

The controlled real Linux browser crash evidence is independently published in BR02-CONTROLLED-LINUX-REAL-CRASH-RECOVERY.md on the C0 report branch. No actual host/UI, customer identity, credential-store, human or production acceptance is implied by this source adoption. Host/UI composition is a separate package under the frozen BROWSER-HOST-UI-PORT-CONTRACT.md.
