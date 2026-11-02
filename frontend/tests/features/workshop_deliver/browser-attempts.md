# Browser attempt evidence (NOT_RUN acceptance)

- Actual local harness started on loopback 18500 with I0 original shell and U20 entry.
- First Chrome create-tab call: "Tabs cannot be edited right now (user may be dragging a tab)."
- Subsequent supported new-tab navigation timed out and reset the browser kernel. A page did request /, I0 shell JS/CSS, /api/context, U20 feature.js and artifacts.js (observed server output). No DOM result, button action, state transition or screenshot was verified.
- Attempt to recover the local URL returned "Tab not found in browser 1."
- Alternate IAB tool returned "Browser is not available: iab". No repeated same-root attempt after those observations.
- Neither DOM nor visual acceptance is claimed; JS action tests remain fixture-module evidence.
- Both local server sessions exited 0 after interrupt/cleanup. Browser/P1 temp roots were disposable, no production service was started.
