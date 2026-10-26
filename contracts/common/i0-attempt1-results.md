# I0 attempt 1 — implementation handoff

Shell and thin host implementation is ready for C0 producer integration. This is
local implementation verification, not independent acceptance or live acceptance.
No Git commands, commits, pushes, merges, delegation or native subagents were used.
No AssistHub checkout files, production services, credentials or remote sends were
used. `STOP_REQUESTED` was absent at the start and final significant checks.

## Delivered paths and behavior

- `contracts/common/mount-v1.md`: written first; native feature/action/context/auth,
  Python registration, fixture and test conventions. `integration-map.md` maps all
  86 original click actions, five non-click bridges, task aliases and owner reuse
  ports. `action-map.json` is the machine-readable mapping.
- `index.html`, `web/styles/base.css`, `web/shell/prototype.js`: original body DOM,
  CSS and embedded mascot imported from fixed research-agent-v2
  `6f53951dc4fe13293dab06bc362a692050f548e8`. Static body and original CSS prefix
  remain hash-identical. `import-manifest.json` records provenance and guards.
- `web/shell/{main,runtime,action-map}.js`, generated registry,
  `web/shared/http.js`, `web/shared/ui/events.js`: feature mounting, action routing,
  event/context ports, JSON errors and local shell navigation. Multiplexed task
  actions have separate registration keys for U18/U19/U20. Duplicate registrations
  fail visibly. Missing normal effects fail instead of mutating sample state;
  unavailable chat preserves the draft. The anonymous footer says guest.
- `server/app.py`, `server/auth/context.py`, `server/shared/transport.py`:
  loopback static/feature host, trusted auth provider seam for U07, explicit JSON
  upstream configuration, raw body/preview and unbuffered byte/SSE response seam.
  Missing routes report 503; mounted normal feature handlers require verified
  identity. Browser-provided identity headers do not authorize requests.
- `tools/build-feature-registry.mjs`, `package.json`, `package-lock.json`,
  `tests/integration/i0/*`: dependency-free build and targeted verification.
  No new CI/protection configuration. No U-owned modules or project guidance/state
  were changed. All runtime/test artifacts are under `.local/`.

The complete original fixture interactions remain in the imported compatibility
closure. Normal mode clears sample domain facts and projects unavailable regions
until the actual producers are integrated. Original renderer aliases are available
for owner reuse; this attempt does not implement 26 domain features. Default
system-font appearance is retained; optional remote webfonts use offline system
fallbacks. The visible mode marker is an intentional addition.

## Actual commands and observed results

| Command | Exit | Result / evidence |
|---|---:|---|
| `npm run build` | 0 | Generated registry; no producers present in this worktree |
| `npm test` | 0 | 7 Node checks + 10 Python integration checks; `.local/tests-i0-final.log` |
| `UI26_PROTOTYPE_SOURCE=/Users/run176504/Documents/Codex/ui26/sources/workshop-panel.html npm run test:browser` | 0 | 14 Chrome checks; `.local/browser-i0-final.log`, `.local/i0-browser/report.json` |
| `python3 server/app.py --port 18260` | running | Actual `/api/context` observed 200, fixture=false, anonymous, features=[] |
| `python3 server/app.py --port 18261 --fixture` | running | Actual `/api/context` observed 200, fixture=true, anonymous, features=[] |

Checks cover registration and duplicate rejection, original DOM/CSS/action
preservation, trusted identity versus browser spoofing, missing backends,
authenticated normal routing, explicit fixture mode, dynamic routes, binary/SSE
registration through the executable, JSON upstream success/error, and public
static-file boundaries. The fixture browser exercised theme, detail panel, todo,
goal creation, group creation and organization graph; the normal browser verified
no sample domain state, draft preservation and 503 errors. Desktop and mobile
screenshots were inspected. This is representative shell verification, not a claim
that every domain interaction has passed live integration.

Desktop comparison against the actual fixed source: 989/1,440,000 pixels differ,
all within the new mode label rectangle `(633,23)-(807,34)`. Optional remote fonts
were blocked and animations disabled in both pages. Evidence:
`.local/i0-browser/{source-desktop,fixture-desktop,fixture-organization,fixture-mobile,normal-desktop}.png`
and `visual-comparison.json`.

Earlier failures were corrected before the final run: initial dynamic brace-route
registration had a regex escaping defect, now covered by an integration check;
the initial organization browser assertion used `.onode` instead of actual `.gn2`
(`report-attempt1.json` preserves that failed harness result). Mode-label layout and
mobile overlap were corrected. A process-refresh `kill -TERM` returned exit 2
(permission denied); the original exec sessions then stopped with Ctrl-C (exit 0),
and both current hosts restarted successfully. Intermediate bind attempts returned
exit 1 while old listeners still held the ports. These are not product passes.

## Remaining connection work / C0

1. Merge real producers and regenerate the registry; mount failures remain visible.
   Connect U07 verified identity/profile and health facts; no guessed backend/client
   mapping is supplied here.
2. Integrate U01 real sessions/chat/SSE, U13 renderer, U14 actions, and the remaining
   owner adapters. Compose the shared Today/panel regions once from their real
   projections; do not have multiple producers replace a shared root renderer.
3. C0 performs Git publication and independent `gpt-6-luna high` acceptance, followed
   by real backend/browser combination checks. No production or live acceptance
   was performed here. `contracts/common/i0-attempt1-verification.json` contains the
   command results and exact delivered file hashes without invoking Git.

Reproduce on another machine with `npm run build`, `npm test`, then
`CHROME_BIN=/path/to/chromium npm run test:browser`. This starts isolated hosts on
18263/18264 and Chrome on 18269, then stops those test processes. Source-reference
capture is optional via `UI26_PROTOTYPE_SOURCE`. No external network is required.
Normal scoped revert is the rollback; preserve user/domain data and `.local/`
evidence. The host creates no lab domain database.
