# 秘秘当前候选与验收 / Mimi candidate and acceptance

Updated 2026-11-05 (Asia/Shanghai). This is the single current acceptance table. Existing inventory and dated evidence remain linked, not replaced or relabelled as fresh testing.

用户最新目标：在现有成果上完成可实际使用、前后端匹配、完整界面与既有功能、中英文、Mac 候选及脱敏开源发布包。2026-11-05 05:35 +08 开始按 24 小时目标推进，目标截止 2026-11-06 05:35 +08。时间要求不改变通过标准；未运行、失败和受阻保留原状态。

Latest objective: complete the existing usable bilingual product, matching frontend/backend, complete existing features, a Mac candidate and an actually validated sanitized open-source package. The 24-hour target ends 2026-11-06 05:35 +08. A deadline is not evidence of acceptance.

## Candidate and inherited work / 候选与继承成果

- Primary repository: private `mor765504-gif/Mimi-Superagent`; integration branch `release/mimi-rc-20261105`.
- Starting candidate: `a4ca6d4b22061a855dc4303f5ad31dcfb7a96ca4`, the unmerged meeting PR #10, including MCP PR #9 at `72f846aaf468fa57d1a68dafe88dcd722fa690d3`. Existing merged UI/material/motion/recovery work is retained.
- Included on the current candidate: the existing C2 web-profile frontend/server, C1/schema42 and C3 native transport, UI workspace/locale recovery checkpoint, owned kernel setup/lifecycle, product setup HTTP entry and ProductRuntime composition. Original source worktrees remain preserved. Current source before this evidence note: 88b989a92474b65093b63f49b35e6c57e653e8b3. Positive task verification, managed progress UI, finance host binding and broader localization are active closure packages, not yet included.
- `sources.lock.json` records the original import, not the complete current product version. Final delivery must identify the actual paired source, Hermes runtime/plugin version, configuration mode and included/excluded changes.
- No production deployment or automatic PR merge. Keep original private history private; release uses the existing sanitized exporter into an independent history-free package. Publication review addresses the concrete final artifact.

## Fixed decisions / 已定决定

刷站 / feed browsing → `ai-daily`; 文献 / literature → `default`; 转链接 / link conversion → sidebar. Reuse Core, Hermes, adapters, registry, assets and feature inventory. Page visibility never grants tool execution authority. Reducing model-visible tools does not substitute for invocation authorization.

## Current acceptance / 当前唯一验收表

| ID / Stage | Required observable result / 可观察出口 | Current status / 当前状态 | Owner and next action / 归属及下一步 |
|---|---|---|---|
| A1 / Stage 1 | Actual main workspace has consistent navigation, sessions, task progress, approvals, results/errors/recovery and visible visual improvement using existing Mimi assets; actual before/after screenshots | SCOPED UI PASS at 0201b54; combined C2 UI/Core check passed at 587a7e4f; final owned-runtime UI pending | UI lane; improve actual frontend and capture actual app, not standalone preview |
| A2 / Stage 1 | Browser-originated real conversation, search and dispatch enter intended backend/session; accepted progress, confirmations, citations/artifacts and terminal state return to same workspace | PARTIAL: actual native API/scheduler/Core executes and retains a result with controlled model; result basis was null, so success not accepted | Native owner adds existing input observation patch and original tool-loop positive verification; progress owner adds scoped readback |
| A3 / Stage 1 | Reload, session switch and return preserve drafts/ownership/accepted jobs; late responses cannot overwrite selection; no accidental cancellation or duplicate business submission; approvals/results recover | SCOPED controlled browser PASS at 587a7e4f; owned-runtime fresh-process session/task readback observed; final UI/accepted-job recovery pending | UI + runtime disjoint implementation; combined persistence and failure-path acceptance |
| A4 / Stage 1 | Home → finance → home: lazy load and release UI resources; accepted work/approvals/notifications continue; current authorization checked at execution; existing features remain reachable | Existing PR9 scoped evidence retained; ProductRuntime finance/access binding still missing | Runtime and UI preserve contracts; C0 combined browser/readback |
| A5 / Stage 1 | Chinese/English critical paths, errors and states; language switch keeps draft/action; desktop/narrow/theme/reduced-motion; success feedback follows real success | IN_PROGRESS | UI integrates existing localization and verifies actual workspace |
| B1 / Stage 2 | Entire existing feature/domain inventory maps to actual entry, backend action, bilingual behavior, authorization and acceptance; no hidden/removed features | NOT_RUN on current candidate | Continue existing inventory below; assign only remaining gaps after first usable candidate |
| B2 / Stage 2 | Codex, AGY and DSH actually execute engineering checks against same candidate; critical journeys cross-checked; other features divided; differences diagnosed | SCOPED executions at 587a7e4f: Codex combined browser, actual AGY command/UI tests and actual DSH setup/Core tests passed; final candidate common journeys pending | C0 starts bounded real runner sessions on fixed candidate; keep blocked/not-run reasons |
| C1 / Stage 3 | Same UI/backend in installable Mac app; launch/connect/reconnect/recovery, file operations, notifications and required system permissions verified on this Mac | Earlier shell physically launched/reconnected; current build7 installer/rollback tests passed, final combined app pending | Release lane builds actual app; C0 operates installed candidate |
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
