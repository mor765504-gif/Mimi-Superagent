# 全前端动效与布局源级清点 / Frontend motion and layout source census

2026-11-04. 原始清点快照对应 PR4；后续修复与实测见 [MOTION-ACCEPTANCE.md](MOTION-ACCEPTANCE.md)。Original census retained; subsequent fixes and evidence are linked.

Supplemental to [FRONTEND-INVENTORY.md](FRONTEND-INVENTORY.md); this is not a new feature ledger. **All rows: SOURCE_INSPECTED / RUNTIME_NOT_RUN by this reviewer.** Parent/browser receipts may validate a subset separately; this document does not prove all user interactions accepted.

范围 / Boundary: first-party `frontend/web/**/*.css` and source motion sites in `frontend/web/**/*.js`, including current overview/mascot additions. Tests, third-party stylesheet contents and arbitrary future GenUI App payloads are outside a finite source census. Dynamic App payloads can contain their own CSS/JS and need a runtime content policy/verification, not a claim that their animations have been exhaustively enumerated here. Source hashes below identify the inspected snapshot; ongoing edits require a delta check.

## 1. 布局与断点 / Layout and breakpoints

| Surface / 界面 | Source / 来源 | Source-observed behavior / 源码行为 |
|---|---|---|
| Application shell / 三栏壳 | `base.css:45`, `526–539`, `991`, `1126` | Fixed viewport grid: roster / flexible conversation / right panel. Desktop roster overridden to 320px, right panel variable 348px, gap 14px. no-roster/no-panel/calm change columns; grid transition 300ms. |
| Roster / 名单和导航 | `base.css:61–76`, `1134–1180` | Scrollable list; current navigation uses 2-column 84px tiles plus recent chats. Small marks, role pictures, selection background and truncation are distinct layers. |
| Conversation / 对话 | `base.css:80–119`, `992–1001` | Flex column with independent scroll, centered thread max-width 760px; assistant/user bubbles, empty hero, message actions overlay and latest-message button. |
| Composer / 输入和录音 | `base.css:121–148`, `981–988` | Composer max-width 760px, textarea growth, attachment chips, recording row/wave/ripple; send button has late visual overrides. Mobile textarea is 16px. |
| Right detail / 运行与证据 | `base.css:151–171`, `1016`, `1091–1094` | Independently scrollable .t-body; enterprise surface shares detail panel but has separate hidden/overflow state. Desktop inner width stays var(--today). |
| Tablet / 中等宽度 | `base.css:253–259`, `539` | <=1180px: roster 276px + conversation; right panel becomes fixed overlay width min(390px, viewport-28px), slide 320ms, scrim z35/right panel z40. 761–1180 no-roster collapses to 2 columns. |
| Phone / 窄屏 | `base.css:261–281`, `440`, `945`, `988`, `1085`, `1089`, `1203` | <=760px: one content column; roster fixed drawer width min(330px,88vw), translated closed, z45 with scrim z42; mobile header/composer/safe-area rules. Overview entry reserves 40px bottom space. |
| Organization / 组织 | `base.css:595–945`; `prototype.js:251–306` | Graph/list, multi-column summaries, tooltip and pan/zoom world. Viewport <=760 initially chooses list; container width <520 switches graph to vertical tree, independently of viewport breakpoint. Vertical graph uses pan-y and hides zoom controls; wide graph uses drag/wheel. |
| Organization summary / 组织分栏 | `base.css:632`, `677–686`, `723`, `888–890` | <=1180: summary 2 columns; <=760: 1 column/list adjustments, graph 62vh, tooltip/hints/recommendation details reduced. Inspect final cascade, not only first layout definition. |
| Workshop / 工坊 | `base.css:321–440`, `542–590`; `shared/workshop/lanes.css:3–42` | Task groups, progress segments, dependency timeline, worker rows, artifacts and quota meters. Lanes are grid (26px + content; text/text/20px track); CSS alone does not establish factual progress. |
| Settings & forms / 设置表单 | `base.css:174–243`, `506–520`, `574–575` | Flexible rows, toggles, font options, text fields and fixed positioned menu. `prototype.js:797` clamps menu position to viewport; actual focus/keyboard acceptance not run here. |
| GenUI / 生成式块 | `base.css:1021–1085`; `shared/genui/renderer.js:117–118` | Card column; auto-fit row cells min120px; slider 3 columns then 2 at <=760; wrapping choices/actions; table horizontal scroll; bars grid; App iframe width100% and ResizeObserver height bridge. Arbitrary App interior is not covered by outer CSS. |
| ASR status / 转写状态 | `features/asr/style.css:1–5` | Vertical stack max-height35vh with scrolling; wrapping chips; audio width bounded. No CSS transitions/keyframes in this file. |
| Finance / 财务 | `features/enterprise_finance/{materials,answers}.css`; `shell/enterprise.js:31` | Grid layouts, source-cell textarea width100%, source PDF iframe width100%/height512. Component CSS contains fixed #ccc/#666 fallback colors, so full dark readability needs rendered validation. |
| Meetings / 会议 | `features/enterprise_meetings/{transcripts,actions}.css` | Grid sections, flex transcript segment row with growing textarea, wrapped status. No keyframes/transitions in these files. |
| Browser takeover / 浏览器接管 | `shared/browser_runtime/preview.js:1–15` | DOM controls plus bounded PNG image; pointer coordinates map image rectangle to bound remote viewport. Refresh is on-demand, not animation or continuous frame streaming. |
| Overview / 总览 | `base.css:1189–1205` | Native dialog max-width1000px, viewport margins, max-height100dvh-32px, sticky header; 3 capability columns become 2 at <=600, flow 2→1. No dedicated entrance animation. |
| Environment queries / 环境条件 | `base.css:1138`, `1182–1187` | `(hover:hover)` reveals brand collapse button; `@supports(corner-shape:squircle)` vs mask fallback changes geometry. These are capability conditions, not screen-width breakpoints. |

Effective dimension thresholds: **600, 760/761, 1180/1181 CSS px; graph container 520px**. Reduced motion and hover queries are separate. None of these source rules proves 320px fit, 200% zoom, device keyboard, touch target or dark-mode acceptance.

## 2. 所有命名 keyframes / All named keyframes

Found **26 definitions**: **19 in base.css + 7 in lanes.css**. Delay modifiers also exist: nth-child dot delays, inline wave delays, mascot `--beat`, lane `--ld`/`--bd`, and beam `--bdelay`. The mascot listening/writing/sleeping duration overrides are separate from the default keyframe declaration.

| Name | Definition / 定义 | All usage selectors and timings / 所有引用 | Trigger / 触发 |
|---|---|---|---|
| `lflow` | `frontend/web/shared/workshop/lanes.css:43` | `.lane .sg.flow::after` — `lflow 1.7s cubic-bezier(.45,.05,.55,.95) infinite` (lanes.css:30) | 工坊当前运行连接段 / current run segment |
| `lpulse` | `frontend/web/shared/workshop/lanes.css:44` | `.lane .nd.now::after` — `lpulse 1.8s ease-out infinite` (lanes.css:22) | 工坊当前节点 / current node pseudo-element |
| `lborn` | `frontend/web/shared/workshop/lanes.css:45` | `.lane[data-born]` — `lborn .5s var(--ease) var(--bd,0s) both` (lanes.css:36) | 首次出现的工坊任务 / newly appearing lane via data-born |
| `ldraw` | `frontend/web/shared/workshop/lanes.css:46` | `.lane[data-born] .fork path` — `ldraw .45s var(--ease) calc(.1s + var(--bd,0s)) both` (lanes.css:37) | 新任务分叉 / newly appearing fork path |
| `lgrow` | `frontend/web/shared/workshop/lanes.css:47` | `.lane .sg.fresh::before` — `lgrow .6s var(--ease) var(--ld,0s) both` (lanes.css:34) | 新推进的连接段 / newly reached segment |
| `lpop` | `frontend/web/shared/workshop/lanes.css:48` | `.lane .nd.fresh` — `lpop .55s var(--ease) calc(.35s + var(--ld,0s)) both` (lanes.css:35) | 新推进的节点 / newly reached node |
| `beam` | `frontend/web/shared/workshop/lanes.css:51` | `.beam` — `beam .9s cubic-bezier(.45,.05,.4,1) var(--bdelay,0s) both` (lanes.css:50) | 已接收消息到工坊 / chat:accepted light path; display-only |
| `bl` | `frontend/web/styles/base.css:116` | `.working i` — `bl 1.2s infinite` (base.css:114) | 会话运行指示 / active conversation indicator; .working presence, not independent progress evidence |
| `rise` | `frontend/web/styles/base.css:117` | `.grp` — `rise .3s var(--ease)` (base.css:93); `.mine` — `rise .3s var(--ease)` (base.css:111); `.latest` — `rise .2s var(--ease)` (base.css:119); `.menu.open` — `rise .18s var(--ease)` (base.css:236); `.handoff` — `rise .3s var(--ease)` (base.css:317); `.guard` — `rise .3s var(--ease)` (base.css:321); `.ogtip` — `rise .16s var(--ease)` (base.css:823) | 消息、菜单、交还提示、guard、tooltip、新消息按钮入场 / insertion or opening of these surfaces |
| `ripple` | `frontend/web/styles/base.css:140` | `.round.recb::before,.round.recb::after` — `ripple 1.8s var(--ease) infinite` (base.css:138) | 录音按钮 / recording button pseudo-elements |
| `wv` | `frontend/web/styles/base.css:148` | `.wave i` — `wv 1.1s ease-in-out infinite` (base.css:147) | 录音波形 / decorative recording bars; CSS height wave, not sampled amplitude |
| `slidein` | `frontend/web/styles/base.css:171` | `.t-body.enter` — `slidein .28s var(--ease)` (base.css:170) | 右栏内容 enter 类 / panel .enter activation |
| `bob` | `frontend/web/styles/base.css:249` | `.live .body` — `bob 4.8s ease-in-out infinite` (base.css:248) | 旧角色 .live 身体 / legacy live-body decorative bob |
| `spin` | `frontend/web/styles/base.css:297` | `.conductor .orbit` — `spin 14s linear infinite` (base.css:295) | 总控卫星轨道 / conductor orbit; CSS loop independent of completion |
| `pulse` | `frontend/web/styles/base.css:336` | `.segs i.now` — `pulse 1.6s ease-in-out infinite` (base.css:334) | 任务当前阶段 / current task segment .now |
| `newpulse` | `frontend/web/styles/base.css:821` | `.gn2.isnew .pl` — `newpulse 1.6s var(--ease) 2` (base.css:820) | 组织新岗位 / .gn2.isnew highlight, twice |
| `ping` | `frontend/web/styles/base.css:908` | `.flag.prop.ping` — `ping 1.2s ease` (base.css:907) | 定位组织建议 / proposal .ping applied when navigating to suggestion |
| `guShim` | `frontend/web/styles/base.css:1076` | `.gu-pend` — `guShim 1.1s linear infinite` (base.css:1075) | GenUI 未完成块 / pending generated block |
| `mimiBreathe` | `frontend/web/styles/base.css:1116` | `.m-squish` — `mimiBreathe 3.6s ease-in-out infinite` (base.css:1099) | 分层角色呼吸 / layered mascot breathe; listening/writing duration 2.4s, sleeping 5.6s |
| `mimiBlink` | `frontend/web/styles/base.css:1117` | `.m-eye` — `mimiBlink 5.4s linear infinite` (base.css:1101) | 角色眨眼 / mascot eye blink |
| `mimiScan` | `frontend/web/styles/base.css:1118` | `[data-mood="searching"] .m-look` — `mimiScan 2.2s ease-in-out infinite` (base.css:1113) | 检索角色眼神 / searching mood scan |
| `mimiFloat` | `frontend/web/styles/base.css:1119` | `.m-q,.m-z` — `mimiFloat 2.4s ease-in-out infinite` (base.css:1104) | 疑问、睡眠符号 / thinking question and sleeping Z symbols |
| `mimiTwinkle` | `frontend/web/styles/base.css:1120` | `.m-spark` — `mimiTwinkle 1.5s ease-in-out infinite` (base.css:1105) | 完成/发现星光 / done/found decorative spark |
| `mimiRole` | `frontend/web/styles/base.css:1123` | `.role.busy` — `mimiRole 1.9s ease-in-out infinite` (base.css:1122) | 忙碌职业图 / busy role illustration |
| `markPulse` | `frontend/web/styles/base.css:1132` | `.av.mark:not([data-mood="idle"]):not([data-mood="done"]):not([data-mood="sleeping"]) .mark-dot` — `markPulse 1.6s ease-in-out infinite` (base.css:1130) | 小标记非 idle/done/sleeping / compact active-state mark |
| `markHop` | `frontend/web/styles/base.css:1133` | `.av.mark[data-mood="done"] .mark-dot` — `markHop .6s ease-out 2` (base.css:1131) | 小标记完成 / compact done mark, twice |

## 3. JS motion and layout sites / JS 动效与布局更新点

| Site / 位置 | Trigger and behavior / 触发和行为 | Existing control / 已有控制 |
|---|---|---|
| `shell/mascot-motion.js:3–14` | Pointer movement batches one RAF and sets --lx/--ly for visible hero; click uses WAAPI hop (45px,620ms). MutationObserver follows replacement hero. | Current addition checks reduced motion, document.hidden, root.inert, viewport intersection; listens to media change/visibility, cancels RAF/WAAPI, and disposes listeners. CSS pauses layered mascot by default, enables only motion-active hero (`base.css:1198–1200`). Credit this new source; runtime result belongs to parent receipt. |
| `shell/prototype.js:251–279` | graphMount positions SVG/HTML graph; ResizeObserver remounts across 520px, otherwise refits; pointer drag/hover batches RAF; wheel changes scale. | Drag pause for flow; pointercancel/leave handlers; vertical layout preserves page pan-y. This is user-directed navigation, not an autonomous animation. |
| `shell/prototype.js:284–294` | flowStart animates call particles along sampled edges, 3400ms travel, cadence from source call count. | Initial reduced-motion check; each frame skips coordinate updates if document.hidden or dragging/recent wheel; stops when ogflow removed; dispose cancels tracked RAF. Missing dynamic media listener is below. |
| `shell/prototype.js:302–306` | graphFit/zoomAt/graphPaint writes translate3d/scale and band label transforms. | Explicit fit, wheel, viewport resize. No smooth tween for these transform writes. |
| `shell/prototype.js:645,656,907` | bottom() queues scrollTop=scrollHeight; renderThread queues graphMount; resize debounces graph refit160ms and rerenders panel on breakpoint class change. | bottom avoids org view. Full preserve-reading-position behavior is runtime-unverified. |
| `shell/prototype.js:815`; `features/org_actual/feature.js:165` | org-prop scrollIntoView({behavior:'smooth',block:'center'}); prototype also removes/re-adds ping class. | No reduced-motion conditional at these calls; source gap below. |
| `shared/workshop/tasks.js:64–87` | laneSeen/performance.now tracks stage advances and newly appearing tasks; generates fresh/data-born plus negative delay so reread does not restart animation. | 1200ms fresh window and authoritative projected task phase; no explicit lifecycle reset of module-level laneSeen in this code. |
| `shared/workshop/beam.js:4–18`; `features/workshop_redo/feature.js:76–83` | chat:accepted creates a Bezier offsetPath from last user message to workshop trunk; removes element on animationend. | Checks reduced motion and nonzero element widths before creation. No animationcancel/dispose timeout cleanup observed; see gap. |
| `shared/genui/renderer.js:117–118`; `shell/prototype.js:535,932` | Generated iframe sends ResizeObserver height via postMessage; shell writes clamped iframe height48–640. | Parent matches iframe contentWindow; App sandbox rendering is a separate document. Outer reduced-motion CSS does not automatically style App interiors. |
| `features/asr/feature.js:47,98`; `shell/prototype.js:132` | ASR poll and recording elapsed-time updates; original startRec is fixture helper. | Timers update status/time, not keyframed motion. Keep them in lifecycle checks but do not count as extra animations. |
| `features/workshop_redo/feature.js:89–103`; connections/notifications/routines timers | Periodic state reread can redraw rows/lanes. | workshop_redo skips hidden document, detail editor, unchanged revision; feature dispose clears timer. Other pollers are data lifecycles, not independent motion definitions. |
| `shared/browser_runtime/preview.js:11` | 10s lease renewal; PNG changes after user frame/input actions. | Not a streaming animation; stop/dispose clears timer and URL. |
| `shell/prototype.js:636–638` | Embedded fixture App timer example has its own setInterval and text updates. | Example content only; not evidence of a product timer capability or App-wide motion policy. |

## 4. Remaining source gaps / 剩余源级缺口

These are bounded source findings for the next motion package, not claims that the current intro/assets/mascot acceptance failed.

1. **Pseudo-elements excluded from reduced-motion selector.** `base.css:250` uses `*`; it does not select `::before`/`::after`. Visible affected declarations are recording ripple `base.css:138`, toggle knob transition `:211`, lane node pulse `shared/workshop/lanes.css:22`, flowing segment `:30`, fresh segment grow `:34`. The lanes reduced-motion rule at `:52` similarly selects `.lanes *,.lane,.beam`, not those pseudo-elements. Source fix should explicitly include pseudo-elements, then render each state under reduced motion.
2. **Programmatic smooth scroll.** `prototype.js:815` and `features/org_actual/feature.js:165` request smooth scrolling regardless of reduced-motion. CSS animation cancellation does not change an explicitly requested JS scroll behavior. Preserve destination/focus, use instant/auto when reduced motion is active, and verify both paths.
3. **Organization flow only checks reduced motion on start.** `prototype.js:284–294` does not re-check media inside step or listen to its changes. `base.css:799` hides #ogflow when reduced motion turns on but the JS loop can still schedule/update while the document is visible. With reduced motion initially on, turning it off does not start the loop until graph reconstruction. Hidden document skips coordinate updates but still schedules the next RAF; browser throttling is not a source-level cancellation guarantee.
4. **Beam removal depends on animationend.** `shared/workshop/beam.js:16` has no animationcancel cleanup. If reduced motion is enabled after beam creation, `lanes.css:52` removes its animation and hides it; the completion event cannot be assumed. Candidate cleanup: animationcancel + bounded lifetime/disposal, while preserving the accepted-message trigger.
5. **Background/offscreen pause is currently mascot-specific.** `base.css:1198–1200` and `mascot-motion.js` cover the hero's layered `.mimi`. They do not explicitly pause `.role.busy`, compact markPulse/markHop, conductor orbit, streaming dots, lane pseudo-element loops or pending GenUI shimmer. Record those lifecycle policies individually; no claim is made that the browser necessarily renders all of them in a background tab.
6. **Generated App document has independent motion.** `shared/genui/renderer.js:118` injects typography/theme variables, but no reduced-motion override or parent lifecycle signal into arbitrary raw App content. Parent `*` styling cannot cross iframe document boundary. Define its supported behavior separately rather than claiming global CSS covers it.
7. **Full layout acceptance remains pending.** Source has multiple overrides and capability fallbacks. Each surface needs target width, zoom, Chinese/English long content, focus, screen reader, touch/keyboard and error/loading state evidence. This census is not such evidence.

## 5. Complete transition declaration census / 全部 transition 声明

Each declaration is listed, including overrides and `none`; declarations are not a count of independent interactions. Surrounding media/supports rules can constrain applicability. Surface grouping follows selectors: global/shell, roster, conversation, forms/panels, workshop/organization, GenUI, mascot, overview.

| Surface / 界面 | Source | Selector / 选择器 | Declaration / 声明 |
|---|---|---|---|
| Workshop / 工坊 | `frontend/web/shared/workshop/lanes.css:7` | `.lane` | `transition:background .15s` |
| Shell / 壳 | `frontend/web/styles/base.css:34` | `body` | `transition:background .25s,color .25s` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:51` | `.ghost` | `transition:background .15s,color .15s,transform .2s var(--ease)` |
| Navigation / 导航 | `frontend/web/styles/base.css:62` | `.agent` | `transition:background .15s,box-shadow .2s` |
| Navigation / 导航 | `frontend/web/styles/base.css:76` | `.roster-foot button.set` | `transition:background .15s,box-shadow .2s` |
| Shell / 壳 | `frontend/web/styles/base.css:80` | `.sheet` | `transition:background .25s` |
| Conversation / 对话 | `frontend/web/styles/base.css:87` | `.dot` | `transition:background .3s` |
| Conversation / 对话 | `frontend/web/styles/base.css:100` | `.lk` | `transition:background .2s` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:103` | `.decide button` | `transition:transform .18s var(--ease),box-shadow .2s` |
| Composer / 输入 | `frontend/web/styles/base.css:126` | `.comp` | `transition:box-shadow .2s var(--ease)` |
| Composer / 输入 | `frontend/web/styles/base.css:132` | `.round` | `transition:transform .2s var(--ease),box-shadow .2s var(--ease)` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:174` | `.item` | `transition:background .15s,box-shadow .2s` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:183` | `.chk` | `transition:background .2s,box-shadow .2s` |
| Goals / 目标 | `frontend/web/styles/base.css:190` | `.ring .val` | `transition:stroke-dasharray .6s var(--ease)` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:210` | `.switch` | `transition:background .25s` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:211` | `.switch::after` | `transition:transform .3s var(--ease)` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:215` | `.font-opt` | `transition:box-shadow .2s` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:223` | `.t-foot button` | `transition:transform .18s var(--ease),box-shadow .2s` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:230` | `.field input` | `transition:box-shadow .2s` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:250` | `*` | `transition:none!important` |
| Panel/feedback / 面板反馈 | `frontend/web/styles/base.css:256` | `.today` | `transition:transform .32s var(--ease)` |
| Navigation / 导航 | `frontend/web/styles/base.css:263` | `.roster` | `transition:transform .32s var(--ease)` |
| Controls/forms / 控件表单 | `frontend/web/styles/base.css:310` | `.pchip` | `transition:background .15s` |
| Workshop / 工坊 | `frontend/web/styles/base.css:381` | `.meter i` | `transition:width .6s var(--ease)` |
| Organization / 组织 | `frontend/web/styles/base.css:391` | `.pin .face` | `transition:background .15s,box-shadow .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:394` | `.pin span.n` | `transition:color .15s` |
| Workshop / 工坊 | `frontend/web/styles/base.css:409` | `.wsum` | `transition:background .15s,box-shadow .2s` |
| Workshop / 工坊 | `frontend/web/styles/base.css:419` | `.cnt` | `transition:box-shadow .2s,background .15s` |
| Workshop / 工坊 | `frontend/web/styles/base.css:433` | `.pkg > button .ico` | `transition:transform .2s` |
| Composer / 输入 | `frontend/web/styles/base.css:456` | `.decide .yes,.mini,.t-foot button.primary,.three button.primary,.task .act.primary,.round,.round.send,
:root[data-theme="dark"] .decide .yes,:root[data-theme="dark"] .mini,:root[data-theme="dark"] .t-foot button.primary,:root[data-theme="dark"] .three button.primary,:root[data-theme="dark"] .task .act.primary,:root[data-theme="dark"] .round,:root[data-theme="dark"] .round.send` | `transition:background .15s,transform .2s var(--ease)` |
| Workshop / 工坊 | `frontend/web/styles/base.css:506` | `.seg button` | `transition:background .15s,color .15s` |
| Navigation / 导航 | `frontend/web/styles/base.css:520` | `.roster-foot button.iconbtn` | `transition:background .15s,color .15s` |
| Shell / 壳 | `frontend/web/styles/base.css:526` | `.app` | `transition:grid-template-columns .3s var(--ease)` |
| Workshop / 工坊 | `frontend/web/styles/base.css:544` | `.trow` | `transition:background .15s` |
| Workshop / 工坊 | `frontend/web/styles/base.css:578` | `.artchip` | `transition:background .15s,color .15s` |
| Organization / 组织 | `frontend/web/styles/base.css:606` | `.onode .plate` | `transition:box-shadow .2s,transform .2s var(--ease)` |
| Organization / 组织 | `frontend/web/styles/base.css:634` | `.oe` | `transition:stroke-opacity .2s,stroke .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:639` | `.onode` | `transition:opacity .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:652` | `.orow` | `transition:background .15s` |
| Organization / 组织 | `frontend/web/styles/base.css:695` | `.gl` | `transition:stroke-opacity .18s,stroke .18s` |
| Organization / 组织 | `frontend/web/styles/base.css:702` | `.gn` | `transition:opacity .18s` |
| Organization / 组织 | `frontend/web/styles/base.css:703` | `.gn .gc` | `transition:fill .18s,r .18s` |
| Organization / 组织 | `frontend/web/styles/base.css:707` | `.gn text` | `transition:opacity .18s` |
| Organization / 组织 | `frontend/web/styles/base.css:732` | `.gl.v,.gl.g` | `transition:opacity .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:750` | `.gl` | `transition:opacity .2s,stroke .2s,stroke-opacity .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:759` | `.gn2` | `transition:opacity .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:760` | `.gn2 .pl` | `transition:box-shadow .2s,transform .2s var(--ease)` |
| Organization / 组织 | `frontend/web/styles/base.css:775` | `.gtrunk` | `transition:stroke-opacity .2s,stroke .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:776` | `.gjoint` | `transition:stroke .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:796` | `.gp` | `transition:opacity .2s` |
| Organization / 组织 | `frontend/web/styles/base.css:801` | `.gp` | `transition:none` |
| Organization / 组织 | `frontend/web/styles/base.css:814` | `.gl,.gn2` | `transition-duration:.12s` |
| Composer / 输入 | `frontend/web/styles/base.css:981` | `.comp .round.send` | `transition:background .15s,color .15s` |
| Conversation / 对话 | `frontend/web/styles/base.css:998` | `.bub.mb .macts` | `transition:opacity .15s,transform .15s` |
| Panel/feedback / 面板反馈 | `frontend/web/styles/base.css:1014` | `.toast` | `transition:opacity .2s,transform .2s` |
| GenUI / 生成式块 | `frontend/web/styles/base.css:1041` | `.gu-seg button` | `transition:background .15s,color .15s` |
| GenUI / 生成式块 | `frontend/web/styles/base.css:1047` | `.gu-meter i` | `transition:width .3s var(--ease)` |
| GenUI / 生成式块 | `frontend/web/styles/base.css:1048` | `.gu-item` | `transition:background .15s` |
| GenUI / 生成式块 | `frontend/web/styles/base.css:1050` | `.gu-item .box` | `transition:background .15s,box-shadow .15s` |
| GenUI / 生成式块 | `frontend/web/styles/base.css:1067` | `.gu-bar i` | `transition:width .4s var(--ease)` |
| GenUI / 生成式块 | `frontend/web/styles/base.css:1070` | `.gu-btn` | `transition:transform .18s var(--ease),background .15s` |
| GenUI / 生成式块 | `frontend/web/styles/base.css:1084` | `.gu-meter i,.gu-bar i` | `transition:none` |
| Mascot / 角色 | `frontend/web/styles/base.css:1100` | `.m-look` | `transition:transform .28s cubic-bezier(.3,1.4,.5,1)` |
| Navigation / 导航 | `frontend/web/styles/base.css:1139` | `.brand [data-act="roster-toggle"]` | `transition:opacity .15s` |
| Navigation / 导航 | `frontend/web/styles/base.css:1147` | `.rs-tile` | `transition:background .15s` |

Transition declarations inspected: **65**. No transition/keyframe declarations were found in the ASR/finance/meeting CSS files beyond the source listed above; their layouts are included in section 1.

## Snapshot fingerprints / 源快照指纹

- `frontend/web/features/asr/style.css` — SHA-256 `025e28873e1ddaa51d3b6cfa12ad3d31ed90d7ed735167911ace0d2cf95824aa`
- `frontend/web/features/enterprise_finance/answers.css` — SHA-256 `331abf6283460aec0d9df357926ca92b5bab7f369f426681386cf9861b5b1522`
- `frontend/web/features/enterprise_finance/materials.css` — SHA-256 `68ae051bc19c9fda3256c15500f31f0889163827bf8649458ac4494da331e10c`
- `frontend/web/features/enterprise_meetings/actions.css` — SHA-256 `d94393982c621bcaec0288a0f2ad5d571bcd0ccaba2ef3b4c7241263729f1984`
- `frontend/web/features/enterprise_meetings/transcripts.css` — SHA-256 `e61caa81b0f4dada1bf2c101c9651f5f01a57c4ee06738140872df32a300f576`
- `frontend/web/shared/workshop/lanes.css` — SHA-256 `69e9e3fae14865b791685ff58856956541974b654a9aafe2f66e9a117dd27ba6`
- `frontend/web/styles/base.css` — SHA-256 `672da4f3c73734575af1cfbdd0f0892ffe688cb1c01c2db390cbfb833415c0f3`
- `frontend/web/shell/prototype.js` — SHA-256 `0f075e155fe39aae6b99c4135fdad95730627268a1120eaba30dc8ba952cb6fb`
- `frontend/web/shell/mascot-motion.js` — SHA-256 `6d349c44c25c0af2babaced66c36b4acff083adf1acbd7bc5df062d41eb40bd6`
- `frontend/web/shared/workshop/beam.js` — SHA-256 `3633d62d9b05e11313c20ed5d06676db07a64d3f7276cfb3bc9e69882b287990`
- `frontend/web/shared/workshop/tasks.js` — SHA-256 `7244453c7feef27f24ac49c047a7389f4b058af0319d54fab68efe4053a1ed0b`
- `frontend/web/features/org_actual/feature.js` — SHA-256 `1db45de931d01dc72fca10d37a16249465b77856f737f26c0a53ce353f992588`
- `frontend/web/shared/genui/renderer.js` — SHA-256 `037324b1f4a7283046bafb2e28e859cd27bfe9ed986d9c0d14b18a2b8b3d0731`