# I0 integration map

Fixed source: research-agent-v2 `6f53951dc4fe13293dab06bc362a692050f548e8`, `docs/ui/workshop-panel.html`. The imported static body and CSS are hash-checked. The embedded mascot atlas is retained. Only optional remote font links are removed for offline startup; system font remains the original default.

## Wiring rules

- Producers export `feature.js` under their existing directory; run `npm run build` after merging producers. No hand-edited import table.
- Owner `actions` override both fixture and normal clicks before the original switch. Do not rebind delegated click handlers. Missing normal actions display an error and make no domain mutation.
- `ctx.prototype.get/set/call` exposes closure bindings; set an array to replace its contents without changing closure identity. Use authoritative upstream data, not prototype samples. Prefer calling the narrow render function; never install competing `renderPanel` or `renderThread` replacements.
- Normal mode clears sample domain arrays/objects, masks prototype status facts, and uses unavailable thread/panel projections until producer wiring is integrated. The complete original renderers are accessible as `original:renderList`, `original:renderHead`, `original:renderThread`, `original:renderPanel`. Other original domain render functions retain their own names. Real producer composition remains an integration task, not shell acceptance.
- `shell:view {id}`, `shell:render-thread {view,element}`, and `shell:render-panel {view,panelSub,element}` notify view changes; only render when the active view belongs to your feature. Return event unsubscriptions from `mount`. The shared Today aggregate must compose U03/U04/U06/U23/U24 projections at I0 integration rather than multiple owners replacing its root.
- `ctx.dispatch("view",{id:"mimi"})` performs local navigation. Directly calling legacy simulated `reply`, `guStream`, recording stubs or workshop mutation helpers is for fixture inspection only. Owners wire real effects in their action handlers.
- UI IDs such as `m1`, `g1`, `t1`, `wk1` are prototype fixture IDs, never backend identities. U01/U02/U06/U09/U15 supply the authoritative mapping before live use.

## Owner reuse ports

| Owner | Feature | State projection / read port | Original render port |
|---|---|---|---|
| U01 | `target_role` | THREADS, BOTS, mood, busy, view, mid | renderThread, renderHead, send (fixture only), go |
| U02 | `groups` | GROUPS, SIDES, manageMembers, THREADS | renderList, renderHead, renderPanel, go |
| U03 | `mimi_today_brief` | TRACK (schedule projection), FEED/GOALS read only | todayHTML, mimiPanel |
| U04 | `mimi_tasks` | TRACK (todo/waiting projection) | todayHTML, renderPanel |
| U05 | `mimi_memory` | MEMORY | settingsPanel |
| U06 | `mimi_feed_source` | FEED (content projection) | mimiPanel, todayHTML |
| U07 | `connections` | CONNECT | settingsPanel |
| U08 | `preferences` | PREFS, FONT | settingsPanel |
| U09 | `attachments` | attached | renderAttach |
| U10 | `asr` | recT, recS (not exported), mood | startRec/stopRec (fixture only), setMood |
| U11 | `approval` | THREADS message.ask / binding owned by real approval | renderThread |
| U12 | `notifications` | No original standalone dataset | Feature-owned UI, backend notification adapter |
| U13 | `gu_renderer` | GU_CAT, GU_R, GU_H, message.ui | guParse, guEval, guHTML, guPaint, guMorph, guStream (fixture only), renderThread |
| U14 | `gu_actions` | message.ui.S, message.ui.acts | guPaint, guPlainText, guDoc |
| U15 | `org_formal` | SEATS (formal registry projection), LAYERS | orgHTML, orgList, graphHTML, graphMount, seatDetail |
| U16 | `org_actual` | CALLS, PROPOSALS | orgOverview, propsHTML, orgHTML |
| U17 | `workshop_hold_stop` | WORKERS, BOTS workshop status | renderPanel, renderList, tasksHTML read only |
| U18 | `workshop_redo` | TASKS (run/task projection), openPkg | tasksHTML, taskDetail, chainHTML |
| U19 | `workshop_accept` | TASKS acceptance evidence projection | taskDetail, chainHTML |
| U20 | `workshop_deliver` | ARTS, RUNS artifact projection | runsHTML, taskDetail |
| U21 | `workshop_flags` | FLAGS, openFlag | renderPanel, needYou |
| U22 | `routines_guard` | ROUTINES, RUNS, POOLS, SPARK | routinesHTML, runsHTML, poolsHTML |
| U23 | `mimi_goals` | GOALS | mimiPanel, ring, todayHTML |
| U24 | `mimi_feed_state` | FEED.unread/rate projection; content owned U06 | mimiPanel, todayHTML |
| U25 | `chat_feedback` | rated keyed by authoritative session/message identity | renderThread |
| U26 | `gu_injection` | No browser entry required | Server register + U13 catalogue exporter |

## Every original button action

`id`, `value` (`data-v`), original `element`, `event`, and a copy of `dataset` are passed to handlers. I0 rows are local shell behavior by default; feature owners may claim a related navigation action to render their own view. Source lines below refer to the fixed original file.

| Original data-act | Default owner | Handler / behavior | Source line |
|---|---|---|---|
| `view` | I0 | original local behavior; optional feature override | 1940 |
| `orgmode` | I0 | original local behavior; optional feature override | 1941 |
| `orgview` | I0 | original local behavior; optional feature override | 1942 |
| `og-collab` | I0 | original local behavior; optional feature override | 1943 |
| `og-zoom` | I0 | original local behavior; optional feature override | 1944 |
| `oseat` | I0 | original local behavior; optional feature override | 1945 |
| `org-bg` | I0 | original local behavior; optional feature override | 1946 |
| `org-prop` | I0 | original local behavior; optional feature override | 1947 |
| `oseat-go` | I0 | original local behavior; optional feature override | 1948 |
| `prop` | U16 | `actions["prop"]` | 1949 |
| `prop-undo` | U16 | `actions["prop-undo"]` | 1950 |
| `workers` | I0 | original local behavior; optional feature override | 1951 |
| `wfilter` | I0 | original local behavior; optional feature override | 1952 |
| `flag-ev` | I0 | original local behavior; optional feature override | 1953 |
| `flag` | U21 | `actions["flag"]` | 1954 |
| `flag-undo` | U21 | `actions["flag-undo"]` | 1955 |
| `pkg` | I0 | original local behavior; optional feature override | 1956 |
| `worker` | I0 | original local behavior; optional feature override | 1957 |
| `wcollect` | U18 | `task:collect` | 1958 |
| `wredo` | U18 | `task:redo` | 1958 |
| `wstop` | U17 | `actions["wstop"]` | 1958 |
| `find` | I0 | original local behavior; optional feature override | 1959 |
| `new-group` | I0 | original local behavior; optional feature override | 1960 |
| `menu-cancel` | I0 | original local behavior; optional feature override | 1961 |
| `create-group` | U02 | `actions["create-group"]` | 1962 |
| `drop-group` | U02 | `actions["drop-group"]` | 1963 |
| `theme` | I0 | original local behavior; optional feature override | 1964 |
| `drawer` | I0 | original local behavior; optional feature override | 1965 |
| `scrim` | I0 | original local behavior; optional feature override | 1966 |
| `roster-toggle` | I0 | original local behavior; optional feature override | 1967 |
| `panel` | I0 | original local behavior; optional feature override | 1968 |
| `panel-close` | I0 | original local behavior; optional feature override | 1969 |
| `settings` | I0 | original local behavior; optional feature override | 1970 |
| `memory` | I0 | original local behavior; optional feature override | 1971 |
| `connect` | U07 | `actions["connect"]` | 1972 |
| `pref` | U08 | `actions["pref"]` | 1973 |
| `font` | I0 | original local behavior; optional feature override | 1974 |
| `del-mem` | U05 | `actions["del-mem"]` | 1975 |
| `add-mem` | I0 | original local behavior; optional feature override | 1976 |
| `feed` | I0 | original local behavior; optional feature override | 1977 |
| `goal` | I0 | original local behavior; optional feature override | 1978 |
| `new-goal` | I0 | original local behavior; optional feature override | 1979 |
| `mark-read` | U24 | `actions["mark-read"]` | 1980 |
| `track` | U04 | `actions["track"]` | 1981 |
| `more-track` | I0 | original local behavior; optional feature override | 1982 |
| `more-goals` | I0 | original local behavior; optional feature override | 1983 |
| `rate` | U24 | `actions["rate"]` | 1984 |
| `share` | U06 | `actions["share"]` | 1985 |
| `step` | U23 | `actions["step"]` | 1986 |
| `push-goal` | U23 | `actions["push-goal"]` | 1987 |
| `del-goal` | U23 | `actions["del-goal"]` | 1988 |
| `restore-goal` | U23 | `actions["restore-goal"]` | 1989 |
| `save-goal` | U23 | `actions["save-goal"]` | 1990 |
| `mic` | U10 | `actions["mic"]` | 1991 |
| `stop-rec` | U10 | `actions["stop-rec"]` | 1992 |
| `pick-file` | I0 | original local behavior; optional feature override | 1993 |
| `pick-img` | I0 | original local behavior; optional feature override | 1994 |
| `quote` | I0 | original local behavior; optional feature override | 1995 |
| `quote-one` | I0 | original local behavior; optional feature override | 1996 |
| `unattach` | I0 | original local behavior; optional feature override | 1997 |
| `m-quote` | I0 | original local behavior; optional feature override | 1998 |
| `m-copy` | I0 | original local behavior; optional feature override | 1999 |
| `m-src` | I0 | original local behavior; optional feature override | 2000 |
| `gu-tab` | I0 | original local behavior; optional feature override | 2001 |
| `gu-pick` | U14 | `actions["gu-pick"]` | 2002 |
| `gu-tick` | U14 | `actions["gu-tick"]` | 2003 |
| `gu-btn` | U14 | `actions["gu-btn"]` | 2004 |
| `m-rate` | U25 | `actions["m-rate"]` | 2005 |
| `nk` | I0 | original local behavior; optional feature override | 2006 |
| `create-side` | U02 | `actions["create-side"]` | 2007 |
| `drop-side` | U02 | `actions["drop-side"]` | 2008 |
| `sub-back` | I0 | original local behavior; optional feature override | 2009 |
| `pools` | I0 | original local behavior; optional feature override | 2010 |
| `tdetail` | I0 | original local behavior; optional feature override | 2011 |
| `hold` | U17 | `actions["hold"]` | 2012 |
| `manage-members` | I0 | original local behavior; optional feature override | 2013 |
| `art` | I0 | original local behavior; optional feature override | 2014 |
| `routine` | U22 | `actions["routine"]` | 2015 |
| `member` | U02 | `actions["member"]` | 2016 |
| `task` | U18/U19/U20 | `task:redo/collect/nudge` U18; `task:accept` U19; `task:deliver` U20 | 2017 |
| `decide` | U11 | `actions["decide"]`; U11 resolves real approval binding and delegates redo to U18 | 2024 |
| `undo` | U11 | `actions["undo"]`; U11 resolves real approval binding and delegates redo to U18 | 2026 |
| `guard` | U22 | `actions["guard"]` | 2027 |
| `guard-undo` | U22 | `actions["guard-undo"]` | 2028 |
| `mention-menu` | I0 | original local behavior; optional feature override | 2029 |
| `mention` | I0 | original local behavior; optional feature override | 2030 |

## Other event bridges

| Input | Handler | Additional payload / behavior |
|---|---|---|
| Composer submit / Enter / programmatic send | U01 `chat:send` | `value, view, attachments, quote?`; draft retained until owner accepts; owner uses captured view/session |
| File chooser change | U09 `attachments:file` | `files` File array, element, event |
| Image chooser change | U09 `attachments:image` | same; no upload success fabricated |
| Goal add-step form | U23 `goal:add-step` | goal `id`, step `value`, original form |
| GenUI range input | U14 `gu:slider` | numeric `value`, `dataset.mid/name`, element |
| iframe height message | Existing imported bridge; U14 | Validates source window; clamps 48–640px; no business action |
| roster search / resize / escape / touch gestures | I0 | Original handlers retained |
| organization graph pointer/key/zoom | U15/U16 view, I0 local gesture | Imported graph behavior; domain suggestions handled by U16 |

## Backend / context ports

Per-feature `server/features/<id>/feature.py:register(app)` receives the host; use `/api/features/<id>/...`. Default host has no credentials or domain store. `/api/context` reports anonymous until U07 installs verified host facts. Missing features return 503, unauthenticated mounted effects return 401. `Transport.request` is JSON-only; `Response` provides unbuffered bytes/SSE without interpreting U01 envelopes. U09 parses its own raw upload body and exposes its own preview response. No backend checkout, network or dirty AssistHub implementation is imported.

## Local verification / C0 commands

```sh
npm run build
npm test
npm run test:browser
python3 server/app.py --port 18260
python3 server/app.py --fixture --port 18261
# C0 may explicitly bind a configured backend, without implicit credentials:
python3 server/app.py --port 18260 --upstream core=http://127.0.0.1:CORE_PORT
```

`test:browser` starts/stops its own actual normal/fixture hosts on 18263/18264 and isolated Chrome on 18269; files remain under `.local/i0-browser/`. `CHROME_BIN` supports a Linux Chromium path. Optional `UI26_PROTOTYPE_SOURCE=/path/to/workshop-panel.html npm run test:browser` also captures the fixed original on port 18265. Cross-machine execution, real producers, independent gpt-6-luna high acceptance, Git and final composition belong to C0. Normal scoped rollback reverts I0-owned code, preserving user/domain data.
