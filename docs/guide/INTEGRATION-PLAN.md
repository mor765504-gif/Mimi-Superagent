# 秘秘当前候选与验收 / Mimi candidate and acceptance

## 2026-11-10 successor implementation / 后续接线改造

The user authorized implementation of the context/governance proposals against
`1dd86db66894ecabcd518be1e5cb1aac8d9fc462`, the current `release/mimi-rc-20261105`
source candidate. The focused [implementation record](../plans/2026-11-10-context-governance-wiring.md)
links its scope and verification boundaries. This adds source changes and affected
regressions; it does not replace the retained acceptance table below or mark RC5,
physical Mac, final sanitized release or production deployment complete.

Implemented: current-turn memory selection with source/budget reporting, existing
P6 publication authority mounted in the same product Core and native Skill reads
for the existing `default` and `ai-daily` profiles,
source-bound upstream results required in downstream request evidence, and actual
persona bundle/session observation with in-flight compression continuity. The
finite installed payload contains the new modules. Memory storage authority,
sharing policy, persona content, model and compression parameters are retained.

技能发布仍要求真实私有宿主配置、既有确认和场景验证；缺失配置明确 disabled。
外部 process 对必需依赖输入的消费尚不支持，现于资源预留前明确等待能力，独立任务仍可运行。
RC5 之后的工具全面按需检索、Skill 全面三级披露和人格内容“三步减法”未提前实施。
源码测试、固定内核接口测试和未来现场验收继续分别记账；本次没有改写下表中的原始失败、
未运行或设备受阻记录。

Updated 2026-11-05 (Asia/Shanghai). This is the single current acceptance table. Existing inventory and dated evidence remain linked, not replaced or relabelled as fresh testing.

用户最新目标：在现有成果上完成可实际使用、前后端匹配、完整界面与既有功能、中英文、Mac 候选及脱敏开源发布包。2026-11-05 05:35 +08 开始按 24 小时目标推进，目标截止 2026-11-06 05:35 +08。时间要求不改变通过标准；未运行、失败和受阻保留原状态。

Latest objective: complete the existing usable bilingual product, matching frontend/backend, complete existing features, a Mac candidate and an actually validated sanitized open-source package. The 24-hour target ends 2026-11-06 05:35 +08. A deadline is not evidence of acceptance.

## Candidate and inherited work / 候选与继承成果

- Primary repository: private `mor765504-gif/Mimi-Superagent`; integration branch `release/mimi-rc-20261105`.
- Starting candidate: `a4ca6d4b22061a855dc4303f5ad31dcfb7a96ca4`, the unmerged meeting PR #10, including MCP PR #9 at `72f846aaf468fa57d1a68dafe88dcd722fa690d3`. Existing merged UI/material/motion/recovery work is retained.
- Current runnable paired code baseline: `06f3bf4cec61f090cf7039920bf349ea8336f9cc` (RC3). Earlier `15dea3d6` evidence below stays historical. This monorepo SHA identifies both frontend and Core/host implementation. It includes the owned runtime/native task and approval fixes, mounted finance import/renewal, scoped context/memory/profiles and native cron, preferences/registry/target dispatch, workspace localization/presentation work, owned-socket recovery, Mac lifecycle/login/maintenance and exporter preparation. The running RC was upgraded from `6b3306c7` to this exact source with the same private data. This note does not change the tested source.
- Not yet on that running baseline: the latest ASR/meeting-audio, typed link import, source inbox, native browser tool bridge/current-chat producer, Workshop delivery/flags, calendar/connection composition, meeting API-session compatibility, semantic finance composition and Mac tool-path completion packages. They remain isolated owner work until C0 combines them. UI regressions observed on RC2 are assigned to the existing workspace owner. Earlier valid evidence is preserved at its actual source, not attributed automatically to the later candidate.
- `sources.lock.json` records the original import, not the complete current product version. Final delivery must identify the actual paired source, Hermes runtime/plugin version, configuration mode and included/excluded changes.
- No production deployment or automatic PR merge. Keep original private history private; release uses the existing sanitized exporter into an independent history-free package. Publication review addresses the concrete final artifact.

## Fixed decisions / 已定决定

刷站 / feed browsing → `ai-daily`; 文献 / literature → `default`; 转链接 / link conversion → sidebar. Reuse Core, Hermes, adapters, registry, assets and feature inventory. Page visibility never grants tool execution authority. Reducing model-visible tools does not substitute for invocation authorization.

## Current acceptance / 当前唯一验收表

| ID / Stage | Required observable result / 可观察出口 | Current status / 当前状态 | Owner and next action / 归属及下一步 |
|---|---|---|---|
| A1 / Stage 1 | Actual main workspace has consistent navigation, sessions, progress, approvals, results/errors/recovery and visible improvements using existing assets | RC3 actual new UI running: tool activity, responsive header, current Today and empty-workspace actions improved; original document cell viewer remains a separate open operation | C0 real UI receipt; cell-source owner repairs exact remaining flow |
| A2 / Stage 1 | Browser-originated real conversation, search and dispatch enter intended backend/session; accepted progress, confirmations, citations/artifacts and terminal state return to same workspace | SCOPED REAL PASS at 6b3306c7: dialogue/search/extract, verified file-read job, parent/child manual approve/deny. RC2 15dea3d6 real DeepSeek read_file reply and original verified job/approval readback passed; approval-child exact-summary mismatch remains unverified/WAIT_INPUT | Recheck affected complete journeys on the final combined workspace; retain the failed exact-summary result |
| A3 / Stage 1 | Reload, session switch and return preserve drafts/ownership/accepted jobs; late responses cannot overwrite selection; no accidental cancellation or duplicate business submission; approvals/results recover | SCOPED PASS: real late A reply, B draft/language and return/reload at 6b3306c7. Upgrade to 15dea3d6 and normal restart retained the same 13 native sessions, 2 tasks, 2 document revisions/import receipts and 3 approval IDs/statuses. Isolated registered-socket SIGKILL recovery passed | Final changed UI/source paths still need their affected recovery checks; old unregistered legacy sockets are not silently deleted |
| A4 / Stage 1 | Home → finance → home; lazy UI release preserves accepted work and current authorization | RC3 actual new-document bilingual answers and two cited PDF reads passed. Old-document material-cell source buttons remain disabled after reauthorization; draft/language/reentry observed | Dedicated cell-source owner, preserving answer-digest viewer and current C1 authorization |
| A5 / Stage 1 | Chinese/English operations/errors/states, preserved drafts, desktop/narrow/theme/reduced motion | RC3 actual desktop/narrow UI improved; source-owned public language switch preserves chat draft and a schedule edit in controlled actual App. Final combined state coverage remains scoped | C0 actual RC3 evidence; no arbitrary document.lang screenshot counted as language acceptance |
| B1 / Stage 2 | Entire retained feature inventory maps to entry, backend, bilingual behavior, authorization and actual result | Implementation combined on RC3; 41-row actual engineering results recorded separately for C0 incorporation. Full acceptance remains OPEN for failed and uncovered operations | Resolve precise remaining runtime/UI/test setup failures, then record final per-feature results |
| B2 / Stage 2 | Actual Codex, AGY and DSH execute same candidate; common operations cross-checked; other features divided | All three actual CLIs executed frozen 06f3bf4c; 36 planned steps recorded with zero required skips. Eight unresolved failures retained, with exact setup/browser/meeting causes under diagnosis | C0 fixture owners and actual CLI follow-up; no product model substitution or majority override |
| C1 / Stage 3 | Same UI/backend in installable Mac app; launch/connect/reconnect/recovery, file operations, notifications and required system permissions verified on this Mac | PARTIAL: earlier shell physically opened/reconnected; preparation install/update/rollback, owned local login, strict ad hoc signature and same-home backup/restore passed. Current preparation validates GUI tool paths and real operations. Current physical Mac locked; no final app physical acceptance | Mac owner completes final exported-source package; C0 performs physical UI/file/notification/permission checks after manual unlock |
| C2 / Stage 3 | Actual sanitized exported package fresh install/config/update/data retention/backup/restore/failure recovery | Actual 06f3 Git inventory/date export scanned successfully with 2,647 files and 7 matched guides; exact exported Mac package validation running. Earlier real 925 read-only restore failure fixed and retested in scoped patched package | Finish current exported package checks; cross-home migration unsupported; no source-history publication |
| C3 / Stage 3 | Chinese/English illustrated overview, install/first setup/update/backup/recovery/troubleshooting/limits match delivered package; explicit maintenance operations | IN PROGRESS: existing bilingual guides and actual UI imagery retained; final version, install commands and limitations must match final artifact | Update existing guides only; no duplicate overall checklist or indefinite auto-maintenance |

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

## Running checkpoint 15dea3d6 / 当前可体验候选

Current local entry: http://127.0.0.1:18280/login. The detached `15dea3d6` source serves the same private Mimi RC home; the original `6b3306c7` checkout and dated evidence remain preserved. [RC2 observations and exact limits](workspace-20261105/rc2-entry.md). The paired code and official Hermes pin are recorded there. Current preferences/registry/target selection and real native dialogue work; empty tool bubbles, the finance source-viewer binding and narrow-screen header remain actual failures. Stage 1 is not yet closed.

Local full required checks passed on `15dea3d6`: root checks, paired build/base/finance contract and all MCP stages. The last remote run on `5ce75dd7` failed the meetings browser pointer check with `target obscured`; the local pass does not erase that remote failure. Work continues in parallel; the CI owner is making the exact hit/target/viewport diagnostic available in bounded logs before another changed-source run.

## RC3 runnable checkpoint / 可体验的 RC3

Current running product source is frozen `06f3bf4cec61f090cf7039920bf349ea8336f9cc`, same UI/Core/kernel host, at http://127.0.0.1:18280/login. [Entry and exact limits](workspace-20261105/rc3-entry.md), [actual desktop](workspace-20261105/rc3-welcome-desktop.png), [actual narrow screen](workspace-20261105/rc3-welcome-narrow.png). Real provider delegation reached SATISFIED with valid/verified result, and new synthetic financial documents returned real bilingual answers/citations with PDF readback. The old document cell-source button is a separate observed failure and remains open. Actual Codex/AGY/DSH ran this same source; failed fixture, meeting and browser steps remain tracked individually, not majority-overridden. Stage1 and overall acceptance remain open until the named remaining checks close. Actual source export scanned successfully; current final Mac candidate validation is running, physical UI remains blocked by the locked Mac.
