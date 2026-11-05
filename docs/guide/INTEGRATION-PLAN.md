# 秘秘当前候选与验收 / Mimi candidate and acceptance

Updated 2026-11-05 (Asia/Shanghai). This is the single current acceptance table. Existing inventory and dated evidence remain linked, not replaced or relabelled as fresh testing.

用户最新目标：在现有成果上完成可实际使用、前后端匹配、完整界面与既有功能、中英文、Mac 候选及脱敏开源发布包。2026-11-05 05:35 +08 开始按 24 小时目标推进，目标截止 2026-11-06 05:35 +08。时间要求不改变通过标准；未运行、失败和受阻保留原状态。

Latest objective: complete the existing usable bilingual product, matching frontend/backend, complete existing features, a Mac candidate and an actually validated sanitized open-source package. The 24-hour target ends 2026-11-06 05:35 +08. A deadline is not evidence of acceptance.

## Candidate and inherited work / 候选与继承成果

- Primary repository: private `mor765504-gif/Mimi-Superagent`; integration branch `release/mimi-rc-20261105`.
- Starting candidate: `a4ca6d4b22061a855dc4303f5ad31dcfb7a96ca4`, the unmerged meeting PR #10, including MCP PR #9 at `72f846aaf468fa57d1a68dafe88dcd722fa690d3`. Existing merged UI/material/motion/recovery work is retained.
- Included on the current candidate: the existing C2 web-profile frontend/server, C1/schema42 and C3 native transport, UI workspace/locale recovery checkpoint, owned kernel setup/lifecycle, product setup HTTP entry and ProductRuntime composition. Original source worktrees remain preserved. Current paired source before this evidence note: 4226b3c7d3404e64de4aa696c6d5e0503bf3e18a. It includes original-tool-loop positive task verification, installed payload, mounted managed progress and real result summaries, private runtime dependency installation, the Mac/export preparation, connection/preferences localization, and the actual recovery-button CI journey. It also includes finance source/import/renewal helpers (not yet mounted in ProductRuntime), daily/material/memory/finance and shell localization, and desktop owned login with recoverable configuration changes. Actual finance workspace mounting, live native approval/child fixes and remaining feature bindings are active closure packages.
- `sources.lock.json` records the original import, not the complete current product version. Final delivery must identify the actual paired source, Hermes runtime/plugin version, configuration mode and included/excluded changes.
- No production deployment or automatic PR merge. Keep original private history private; release uses the existing sanitized exporter into an independent history-free package. Publication review addresses the concrete final artifact.

## Fixed decisions / 已定决定

刷站 / feed browsing → `ai-daily`; 文献 / literature → `default`; 转链接 / link conversion → sidebar. Reuse Core, Hermes, adapters, registry, assets and feature inventory. Page visibility never grants tool execution authority. Reducing model-visible tools does not substitute for invocation authorization.

## Current acceptance / 当前唯一验收表

| ID / Stage | Required observable result / 可观察出口 | Current status / 当前状态 | Owner and next action / 归属及下一步 |
|---|---|---|---|
| A1 / Stage 1 | Actual main workspace has consistent navigation, sessions, task progress, approvals, results/errors/recovery and visible visual improvement using existing Mimi assets; actual before/after screenshots | SCOPED UI PASS at 0201b54; combined C2 UI/Core check passed at 587a7e4f; final owned-runtime UI pending | UI lane; improve actual frontend and capture actual app, not standalone preview |
| A2 / Stage 1 | Browser-originated real conversation, search and dispatch enter intended backend/session; accepted progress, confirmations, citations/artifacts and terminal state return to same workspace | PARTIAL: real UI-originated DeepSeek chat, web_search and web_extract passed at 289ec558; managed child returned unverified result after NATIVE_EFFECT_REPLAY; terminal approval was blocked as unattended | Native owner repairs real child effect context and bridges api_server approvals, then repeats the affected real journeys |
| A3 / Stage 1 | Reload, session switch and return preserve drafts/ownership/accepted jobs; late responses cannot overwrite selection; no accidental cancellation or duplicate business submission; approvals/results recover | SCOPED controlled browser PASS at 587a7e4f; real 289ec558 UI kept draft/language/session and recovered the same accepted task/result without resubmission; in-flight late reply and final restart still pending | UI + runtime disjoint implementation; combined persistence and failure-path acceptance |
| A4 / Stage 1 | Home → finance → home: lazy load and release UI resources; accepted work/approvals/notifications continue; current authorization checked at execution; existing features remain reachable | 4226b3c7 actual App/Core controlled home-finance-home, authority and resource-release join passed; real ProductRuntime finance mounting and restart proof remain pending | Runtime and UI preserve contracts; C0 combined browser/readback |
| A5 / Stage 1 | Chinese/English critical paths, errors and states; language switch keeps draft/action; desktop/narrow/theme/reduced-motion; success feedback follows real success | IN_PROGRESS | UI integrates existing localization and verifies actual workspace |
| B1 / Stage 2 | Entire existing feature/domain inventory maps to actual entry, backend action, bilingual behavior, authorization and acceptance; no hidden/removed features | OPEN: source review confirmed missing personal, link/ASR, organization/workshop and meeting/browser host bindings | Existing inventory retained; disjoint helper owners close actual bindings while Stage 1 native/finance journeys complete |
| B2 / Stage 2 | Codex, AGY and DSH actually execute engineering checks against same candidate; critical journeys cross-checked; other features divided; differences diagnosed | SCOPED executions at 587a7e4f: Codex combined browser, actual AGY command/UI tests and actual DSH setup/Core tests passed; final candidate common journeys pending | C0 starts bounded real runner sessions on fixed candidate; keep blocked/not-run reasons |
| C1 / Stage 3 | Same UI/backend in installable Mac app; launch/connect/reconnect/recovery, file operations, notifications and required system permissions verified on this Mac | Earlier shell physically launched/reconnected; build7 installer/rollback tests passed; fresh private venv and actual installed CLI setup/native loop passed at 3270c8cb; final combined app pending | Release lane builds actual app; C0 operates installed candidate |
| C2 / Stage 3 | Actual sanitized exported package retains functionality and branding; fresh install/configuration, upgrade retaining data, backup/restore and failed-upgrade recovery pass | Scanned local 2,541-file transformation candidate built/tested with synthetic inventory; final authenticated source export and full package still pending | Release lane reuses exporter; C0 validates final integrated export, not private worktree only |
| C3 / Stage 3 | Chinese/English illustrated overview, install/first setup/update/backup/recovery/troubleshooting/limits match delivered package; explicit maintenance operations | IN_PROGRESS | Release owner updates existing guides and package notes |

Pass Stage 1 and immediately deliver its real entry and evidence. Overall completion requires all retained scope and final artifacts, not PR/module/test counts.

## Ownership and dependencies / 归属与依赖

Existing vNext headless dispatch is reused. Three ready worktrees start at the same base; requested implementation model `gpt-6.1-terra`, effort `xhigh`, tier `default`. Host-reported settings are recorded separately from requested settings. No recursive workers or native subagent orchestration.

- UI owner: frontend web/shell/styles/index and related UI checks. Reuse daily localization. No server/backend writes.
- Runtime owner: backend, frontend server and assigned native/MCP fixtures. Reuse C2/C3/C4; preserve current authority and schema. No UI web/root packaging writes.
- Release owner: root tooling/tests/docs (excluding this table), Mac shell and actual exporter/package preparation. No independent backend or frontend implementation.
- C0: Git, source combination, this table, actual combined verification, final deliverables. Luna provides read-only floating acceptance at concrete checkpoints; findings return to the implementation owner.

Build dependencies: UI and runtime proceed together against existing contracts; release prepares shell/config/export concurrently. Combined workspace acceptance needs UI + runtime. Final Mac/export acceptance uses the same integrated candidate. Codex/AGY/DSH use fixed final inputs and separate state directories. Shared files have one writer.

User correction: Mimi is a self-owned harness reusing Hermes kernel and Core, not a frontend requiring an independently configured Hermes service. The primary product command owns kernel startup, configuration, state, session/tool/scheduler composition and recovery. Existing live factory / external-host adapters remain compatibility inputs only. Runtime owner publishes the main entry contract in its handoff for Mac/root packaging. Model/provider configuration belongs to Mimi first-run setup; missing configuration is shown accurately and never replaced by fixture success.

## Verification and delivery discipline / 验证与交付

During implementation run targeted local checks. At an integrated stage candidate run necessary full CI asynchronously alongside independent real UX/runtime acceptance. First classify a failure as product, environment, test harness, transient service or stale state. Repeat only with a new diagnosis/change; preserve prior failures. Do not weaken gates or make an unrelated CI failure stop every lane.

Each repair names acceptance ID, concrete blocker and close criterion. Keep original evidence at its exact version/scope; reuse only where applicable. Real provider calls, synthetic collaborators, physical-device checks and production claims are separate. An agent reviewing code is not evidence it executed tests.

Every delivery contains: (1) runnable entry and usable changes, (2) paired versions and included/excluded work, (3) actual screenshots/operation results/necessary records, (4) remaining blocker, impact and next action. Scoped deliverable source and receipts go to corresponding private GitHub PRs. Do not commit credentials, real sessions/databases or private raw logs. Maintenance means explicit update/diagnosis/recovery paths, not indefinite automatic execution.

## Existing inventory and evidence / 既有清单与证据

- [Feature inventory](FRONTEND-INVENTORY.md), [motion inventory](FRONTEND-MOTION-INVENTORY.md), [frontend acceptance](../../frontend/docs/ACCEPTANCE.md).
- [MCP scoped validation](../plans/2026-11-04-mcp-lifecycle/VALIDATION.md), [meeting scoped validation](../plans/2026-11-05-meetings-authority/VALIDATION.md).
- [Illustrated Chinese overview](OVERVIEW.zh-CN.md), [English overview](OVERVIEW.en.md), [operations](../OPERATIONS.md), [中文运维](../OPERATIONS.zh-CN.md), [publication](../PUBLICATION.md).
- [Private-history withdrawal boundary](../PRIVACY-WITHDRAWAL.md), [source backend current entry](../../backend/docs/program/NEXT.md).

Historical scope includes existing daily, research, memory/persona, external-action, finance/meeting, workshop/organization and client features. Existing zero-access research remains DESIGN_ONLY and does not expand this release. External actions retain their actual approval contract; testability never grants external sending.


## Current concrete evidence / 当前具体证据

- Hermes kernel: official commit c07501ec411b5364e5b12b7258c25a6a4c758545; archive SHA256 400f709e740521c52f78c5af8e1360016319b0d74d633ff7c70fddc473831ba2. Mimi supplies its own state, Core, native API, orchestration, invocation gate and frontend. There is no separate Hermes-service prerequisite.
- Real provider source cb994e00: local login and C1-owned session creation returned HTTP 200; actual DeepSeek deepseek-flash streamed MIMI_READY to the original session, followed by assistant.completed/run.completed and verified native message IDs. A second actual web_search run returned Python official documentation and a citation. Its attempted web_extract was rejected as a private/internal URL; that extraction is not marked passed. Private raw state, credentials and complete provider transcripts are not published.
- Source 3270c8cb: fresh private virtual environment, pip dependency check, installed CLI setup/start and original native tool-loop test passed. Progress endpoint returned the actual verified result summary; controlled model responses are explicitly distinct from real provider evidence.
- CI subject-reentry repair ae25684 / paired 918523b1: local reproduction showed authenticated B context while the old document correctly waited on its recovery button. Test now verifies A retirement/clearance, clicks that button, waits for the new document and retains B readiness, queued-write isolation and false-context checks. Two isolated actual App/Core browser runs and 19 focused checks passed. The remote rerun is a separate pending result.


- Real-browser baseline 289ec558: actual UI chat persisted; web_search and web_extract returned the official Python asyncio page. Declaring this host's verified fake-IP range via the existing kernel setting resolved extraction; this setting is host-specific, not a global allow-private switch. [Actual chat](workspace-20261105/real-chat.png), [actual unverified task recovery](workspace-20261105/real-managed-progress.png), [narrow dark layout](workspace-20261105/real-narrow-dark.png). The child tool failure and blocked unattended approval are retained as failures. The final consolidated real-browser runner was not rerun after consolidation; individual observed journeys remain the evidence.
- Combined source 18cbacff: 65 root checks, build/base frontend checks, finance contract, and MCP node/projection/support/groups/authority passed. The browser join failed on an obsolete English revision label after localization. Source 4226b3c7 fixes that exact expectation, retains the selected revision/identity/resource assertions, and passed the actual App/Core controlled browser join plus 17 focused combined UI checks. Remote CI is tracked separately.
- Mac source f439510 + 9147a5bc, paired 4226b3c7: owned service lifetime/reconnect, native local login and explicit recoverable configuration update implemented. Nine onboarding checks, four release checks and actual native login into a controlled ProductRuntime passed; assembled private preparation app passes strict ad hoc resource-signature verification. It is not notarized and is not the final sanitized app. C0's UI tool confirmed the Mac is locked; manual unlock was requested for physical file/notification/window acceptance. Independent work continues.
- Actual export attempt from local Git commit 18cbacff (complete 5,364-entry Git tree inventory) is BLOCKED by one credential-signature and four unknown-literal scan hits. No exported candidate was accepted. The exporter owner is locating exact files and reviewing/sanitizing those concrete hits; final integrated source will be exported again with its authenticated inventory.

## Running checkpoint 6b3306c7 / 可体验的冻结候选

The local service is running at http://127.0.0.1:18280/login from a detached, unchanged 6b3306c7 worktree. [Entry and exact limits](workspace-20261105/stage1-entry.md), [observed checkpoint](workspace-20261105/stage1-entry-checkpoint.json), [desktop](workspace-20261105/stage1-entry-desktop.png), [verified task](workspace-20261105/stage1-managed-progress.png). Actual chat/search/extraction, verified managed file read, real approve/deny, late-reply/draft/language preservation and two synthetic-document finance journeys were observed on this same source. Overall Stage1 remains open because its preferences read returns500 and current presentation still reports unconfigured U15; the preferences/runtime recovery repair is present in a later combined source but is not attributed to this frozen RC. An approval-child task correctly remains unverified/WAIT_INPUT. Data and credentials stay in the private local runtime home.
