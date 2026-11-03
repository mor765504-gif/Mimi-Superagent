# 秘秘全功能集成路线 / Mimi integration roadmap

2026-11-04 · Design and coordination baseline / 设计与编排基线。初稿之后已推进本地前端施工，当前实测范围见 [原生前端进展](NATIVE-FRONTEND-PROGRESS.md) / Local frontend implementation has since progressed; see the linked receipt. 生产尚未部署 / No production deployment.当前私有集成仓主线读回为 `7ed2a2ecfa87fd874e339b324308dfe3127ca04a`；此次文档提交不会改变旧测试基线。

This delivery plans integration and provides an illustrated overview and interface proposal. It does not claim implementation, live model tests or deployment. Existing test baselines remain fixed.

## 1. 顺序与范围 / Sequence and scope

**完整清点一次，先定交互与接口，再按真实用户闭环集成，每包同步测试，最后做整套回归。** 动效、美化、中英文和脱敏准备并行推进，不作为后端接线的串行前置条件。Mac bridge 提前设计，壳在 Web 契约稳定后实施。

**Inventory once, define interaction and interface contracts, integrate complete journeys, test every package, then regress the full candidate.** Motion, visual refinement, localization and sanitized-export preparation proceed in parallel. Design the Mac bridge early and implement the shell once web contracts stabilize.

目标是同一套 Web 产品覆盖个人、资料、执行、部门与运维流程；Mac 壳复用它。非目标：重做已部署搜索与调度插件、另建 Core 数据库、默认放开公网或多用户、自动公开私有历史、以零访问目标阻塞已授权私有施工。

The goal is one web product across personal work, research, execution, departments and operations, reused by Mac. Do not rebuild deployed plugins, add a second Core database, implicitly enable public/multi-user access, publish private history or make zero-access research a prerequisite for private integration.

## 2. 已有工作与仍缺的证据 / Existing work and missing evidence

| 工作 / Work | 本次核对 / Evidence | 下一步 / Next |
|---|---|---|
| 搜索策略 / Search | `assisthub` README 记录 default 已安装，桌面后台单题成功；生产 gateway 搜索请求未独立取证 / Installed; one desktop-backend case, no gateway search receipt | 网页请求的策略标记、实际 search/extract、引用 / Web marker + real tools + citations |
| 原生调度 / Orchestration | 部署记录保留 `production_api_intake=UNVERIFIED` / API intake unverified | 可信上下文、真实收单、依赖推进、结果回读 / Trusted context + intake + progression + readback |
| live-host 设计 / Design | 原工作树草案基线 7ed2a2ec；default/maint 优先；工坊/部门另计 / Draft, initial profiles only | 作为接线基础，不当作全功能验收 / Reuse without broadening acceptance |
| dualhost | b6687045 当前 Mac 短突发多项通过；异常重启 FAIL，后续四项 SKIP / Bounded Mac passes; abrupt recovery failed | 先判定测试宿主或产品启动链责任，修复后定向复验 / Determine ownership, fix, retest |
| 发布导出 / Release export | 私有仓草稿 [PR #3](https://github.com/mor765504-gif/Mimi-Superagent/pull/3)，已有独立脱敏候选，仍未批准 / Existing independent candidate, unapproved | 复用导出器，补功能保全、视觉、素材与安装检查 / Reuse; close preservation, visuals, media, install gaps |
| UI 视觉 / Visuals | live-host 工作树存在未提交共享文件修改及已有小尺寸角色图 / Uncommitted shared UI work and optimized role assets | 单 owner 合并，保留现有排布，避免整树提交 / One owner; incremental integration |

未逐个读取所有远程分支；仅核对相关草案、部署记录、dualhost 回执、当前开放 PR 和原会话末段。不据此宣称没有任何并行工作。仓库和部署状态分别记录。

This is a bounded review of the relevant draft, deployment records, dualhost receipts, open PR and recent chat. It is not an exhaustive audit of every branch. Repository state and deployment state remain separate.

## 3. 施工 DAG 与验收 DAG / Build and acceptance DAGs

```mermaid
flowchart TD
  A[S0 基线与完整清点 / Baseline and inventory] --> B[S1 交互与接口 / Contracts]
  A --> C[封面与双语内容 / Overview and bilingual content]
  A --> R[恢复缺陷定责修复 / Recovery repair]
  A --> X[复用 PR3 脱敏导出 / Reuse sanitized export]
  B --> D[S2 default/maint 真实闭环 / Live journeys]
  R --> D
  B --> M[Mac bridge 设计 / Bridge design]
  D --> E[S3 各功能包集成 / Feature packages]
  D --> N[S4 Mac 壳 / Mac shell]
  M --> N
  C --> E
  E --> P[最终导出安装包 / Final export and installer]
  N --> P
  X --> P
  P --> T[对最终导出物三路回归 / Regress final export]
  T --> F[S5 候选安装、升级、回滚 / Candidate verification]
  F --> O[具名发布与维护 / Named release and maintenance]
```

每条施工边同时带一条验收边：输入版本 → 实际操作 → 预期状态 → 权威回读 → 证据。每包验收失败只阻塞其消费者；共享身份、持久化或启动恢复缺陷阻塞依赖它的包。

Every build dependency has an acceptance dependency: input revision → action → expected state → authoritative readback → evidence. A failed leaf blocks its consumers; shared identity, persistence or recovery defects block their dependent packages.

| 包 / Package | 写集 owner / Owner | 出口条件 / Exit condition |
|---|---|---|
| S0 基线 / Baseline | C0 | 固定源 SHA、生产版本/模式、并行工作、容量与访问状态；完整映射表 / Fixed source and live versions, work inventory, capacity/access, coverage map |
| S1 契约 / Contracts | I0 共享宿主；UX 内容 owner / Host owner and UX owner | 事件、状态、路由、身份、取消/重试、双语 ID 冻结；叶子 fixture 可运行 / Contracts frozen; fixtures usable |
| S2 首个闭环 / First journeys | Host owner；U01 会话 owner | 登录→选席位→真实回复→刷新；搜索与派工各有证据；恢复通过 / Login, real replies, refresh, proven search/intake, recovery |
| S3 全功能 / Features | 现有 Uxx owner，每包独立写集 / Existing Uxx owners | 个人、研究、审批/连接、工坊、部门逐包通过 / Each functional group accepted |
| S4 Mac + 三路 / Mac + test runners | Mac owner；独立测试执行器 / Mac owner and independent runners | 同一候选的关键共同旅程通过；物理 Mac 行为单列 / Common journeys pass on one candidate; physical Mac evidence separate |
| S5 发布 / Release | Release owner；C0 集成 | 最终导出物验证，安装/升级/回滚、中英材料、已知问题齐备 / Actual export tested; install/upgrade/rollback, docs and known issues ready |

全局 VNEXT 文件与全局 dispatch 路径在当前 Mac 缺失；旧 dualhost 有局部 dispatcher。正式施工前由总控恢复/核实适用规则和执行入口，不能声称三路 worker 已运行。本轮只进行了文档/设计准备与只读复核。

Global VNEXT/dispatch paths are absent on this Mac; the prior dualhost workspace has a local dispatcher. Verify the applicable controller rules and execution entry before construction. No three-runner execution is claimed here.

## 4. 清点表与交互范式 / Inventory and interaction conventions

复用既有功能 ID、Uxx 工作线、ownership 和 P01–P17 宣传故事。不要把功能数、工作线数和运行时挂载数混为一个数量。

Reuse existing feature IDs, Uxx ownership and P01–P17 stories. Feature counts, workline counts and runtime mount counts are different measures.

每行字段 / Required columns：`feature_id, story_id, route, entry, layout, motion_trigger, states, actions, backend_contract, profile, authority, owner, locale_keys, evidence, current_gap, release_scope`。

清点覆盖首页/总览、侧栏、聊天、资料/引用、任务/审批、工坊/组织、部门、设置/连接、登录/恢复；每个入口还要覆盖键盘焦点、空态、加载、权限拒绝、长文本、窄屏、深色和减少动效。

Cover overview, navigation, chat, materials/citations, tasks/approvals, workshop/organization, departments, settings/connections and login/recovery. Include keyboard focus, empty/loading/denied states, long text, narrow screens, dark mode and reduced motion.

状态分三层：连接状态（未配置/连接中/在线/断线），任务状态（草稿/排队/执行/等用户/部分完成/完成/失败/取消/未知），角色表情（表现层）。层间不可互相冒充。取消区分“已请求”与“服务确认”；超时不代表失败；丢回执先查账再重试；刷新和换席位必须保留正确草稿及会话归属。

Separate connection, task and mascot states. Cancel requested is distinct from cancellation acknowledged. Timeout is not proof of failure; reconcile a lost receipt before retrying. Refresh and seat changes preserve the correct draft and session binding.

动效只由实际状态变化触发；按钮 120–160ms、抽屉 180–240ms 是初始设计建议，需实机调整。角色闲置不持续跳动；读长文和输入时静止；完成表情需真实完成事件；`prefers-reduced-motion` 下取消位移/缩放。英文换行、中文输入法组合态和读屏提示与中文同级验收。

Motion follows actual state changes. Initial design targets are 120–160ms for controls and 180–240ms for drawers, subject to device checks. Avoid continuous mascot motion; keep it still during reading/input. Respect reduced motion. Test English wrapping, Chinese IME composition and screen-reader announcements equally.

## 5. 全功能工作包 / Functional packages

| 包 / Group | 宣传故事 / Stories | 关键补齐 / Required work |
|---|---|---|
| 日常 / Daily | P01 简报 briefs；P17 例程 routines | 真来源、失败/部分状态、真实通知和准确完成表述 / Actual sources, partial/failure states, receipts |
| 研究 / Research | P02 视频 video；P03 刷站 feeds；P04 搜索 search | 原文/时间/引用、去重与冲突、反馈；网页搜索 hook 取证 / Sources, citations, conflicts, feedback, web hook evidence |
| 记忆与人设 / Memory | P06 持久记忆 memory；P07 人设 persona | 作用域、版本、撤销、过期；不能因换模型串资料 / Scope, revision, revocation, expiry, model continuity |
| 外部操作 / External actions | P05 购物 shopping；P09 浏览器接管 takeover；P10 邮件/日历 mail/calendar | 明确批准、同会话交还、去重、真实订单/送达读回 / Approval, same-session handback, dedup and actual receipts |
| 部门 / Departments | P11 财务 finance；P12 会议 meetings | 真 XLSX 或准确标 JSON；文件转录与直播能力分开 / Real XLSX or accurate JSON label; file vs live transcription |
| 工坊 / Workshop | P13 组织 organization；P15 模型/配额 model/quota；P16 并行验收 execution | 配置目标清单、权限、独立验收、修复版本、交付 / Configured targets, authority, verification, repair and delivery |
| 客户端 / Clients | P08 跨端 continuity | 浏览器/物理 Mac；手机和平板若列入发布范围须单独验收 / Browser and physical Mac; mobile/tablet require separate evidence |
| 研究目标 / Research goal | P14 零访问 zero access | DESIGN_ONLY，独立路线，不阻塞此次私有集成 / Separate research track, not a private-integration blocker |

刷站→ai-daily、文献→default、转链接新增侧栏仍是待决映射；保持清楚标注，先推进已明确的 default/maint，不偷偷决定其余席位权限。未来“所有功能完成”必须按发布范围逐项给证据，缺口不能仅靠移除入口关闭。

Feed→ai-daily, literature→default and a new link-intake sidebar item remain unresolved mappings. Continue default/maint first. Do not silently assign other seats or close functional gaps by hiding their entries.

## 6. Codex / AGY / DSH 测试编排 / Test orchestration

三者是拟用的工程测试执行器。AGY 指 Antigravity，DSH 指 DeepSeek Harness；产品里 AGY 推理网关的离线测试不等于 AGY 已经当测试 agent 跑过。现有 runner 绑定未证明三者统一接通。

These are intended engineering test runners. AGY is Antigravity and DSH is DeepSeek Harness. Offline AGY inference-gateway tests do not establish agent-based testing. The existing runner binding does not establish all three integrations.

1. 固定同一 candidate SHA、包 hash、用例 ID、预期结果、浏览器/OS/运行时版本；先核实三个 CLI 的可用模式和登录，不覆盖用户模型选择。 / Pin candidate, package hash, case IDs, expected outcomes and environments; verify runner availability without overriding explicit model choices.
2. 各自独立 worktree、合成账号/会话/状态根和报告目录，源码只读；修复回到唯一 owner。不同执行器不共写一个数据库。 / Separate worktrees, synthetic identities, state roots and results; send fixes to one owner.
3. 建议分工：Codex 主测契约/回归；AGY 主测交互/探索；DSH 主测长任务/恢复。分工依实际工具能力调整，不虚构浏览器能力。三者都跑共同关键旅程。 / Suggested emphasis: contracts, UX exploration and task recovery respectively, conditional on actual tools; all run critical common journeys.
4. 共同旅程：登录与撤权；跨席位隔离；真实搜索；真实派工；断线/刷新；取消/重试；附件/引用；审批效果；中英切换；Mac 重连。真实 provider、外部效果和物理设备分别列证据。 / Shared cases cover authentication, isolation, search, dispatch, reconnect, cancellation, artifacts, approvals, localization and Mac recovery.
5. 一份统一结果矩阵记录 PASS / FAIL / BLOCKED / NOT_RUN；分歧要复现和解释，不以多数投票或换执行器抹掉失败。 / Retain one results matrix; reproduce disagreements rather than majority-vote them away.

回执字段 / Receipt fields：`candidate_sha, artifact_hash, runner, model_observed_or_unknown, environment, case_id, mode, expected, observed, status, evidence_path, failure_owner`。测试代码可以在工程施工中准备；真实模型、外发、支付和生产行为应按具体已授权范围执行，当前设计稿不自动扩大它们。

验证层级 / Verification levels：静态与契约 → 隔离 Core/UI → 真实 provider → 物理设备 → 部署读回 → 生产用户旅程。各层分别验收，不能互相替代。

## 7. Mac、发布与维护 / Mac, release and maintenance

Mac bridge 约定连接建立/恢复、凭据存储、文件选择、麦克风权限、通知、快捷键、窗口恢复、深链和退出语义。UI 不持有基础设施密钥；壳不另起同一 Core 的第二个写者。框架沿用现有栈适配评估后决定，本稿不预先绑定 Electron/Tauri。

Define connection recovery, credential storage, files, microphone permissions, notifications, shortcuts, window restoration, deep links and quit behavior. Avoid infrastructure keys in the UI and a second Core writer. Choose a shell framework after a compatibility spike rather than assuming one now.

发布准备从 S0 并行启动：复用 PR #3 的独立导出器，检查前后端功能保全、配置模板、文档、素材元数据与许可、日志和诊断包、Git 历史隔离。测试最终导出物，不只测试私有工作树。中英 UI、总览、安装、升级、备份恢复、故障排查、已知限制和 release notes 同版维护。

Prepare release export from S0 using PR #3. Check functional preservation, templates, documentation, media metadata/rights, diagnostics and history isolation. Test the actual exported package. Keep UI, overview, install/upgrade, backup/recovery, troubleshooting, limitations and release notes synchronized in both languages.

安装验收包括全新机器、依赖检测、首次配置、升级保留数据、失败回滚、卸载保留/删除的明确选择，以及签名/公证和更新链在选定发行方式下的实测。发布后维护包括兼容矩阵、错误定位、脱敏诊断、备份恢复演练、回归清单和可回滚更新。公开发布前单独确认具体候选，不改变当前私有仓可见性。

Verify clean installation, dependency checks, first-run setup, data-preserving upgrades, failed-upgrade rollback, explicit uninstall data choices and the signing/notarization/update path for the chosen distribution. Maintain compatibility, diagnostics, recovery drills and reversible updates. Public release is a separate decision for a named candidate.

## 8. 证据索引 / Evidence index

- [搜索策略部署与边界 / Search strategy](https://github.com/mor765504-gif/assisthub/blob/main/deploy/hermes/plugins/mimi_search_strategy/README.md)
- [原生调度部署 / Native orchestration deployment](https://github.com/mor765504-gif/assisthub/blob/main/docs/reports/mimi-orchestration-v1-deployment.md)
- [独立脱敏导出草稿 / Sanitized export draft](https://github.com/mor765504-gif/Mimi-Superagent/pull/3)
- [隐私撤回与发布边界 / Publication boundary](https://github.com/mor765504-gif/Mimi-Superagent/blob/7ed2a2ecfa87fd874e339b324308dfe3127ca04a/docs/PRIVACY-WITHDRAWAL.md)
- 本地只读来源 / Local sources: `Mimi-Superagent-live-host/docs/superpowers/specs/2026-11-03-mimi-ui-live-host-design.md`; `dualhost/control/HANDOFF.md`; `dualhost/control/receipts/desktop-attempt2-smoke.json`; `dualhost/integration/docs/validation/dualhost-20261103/PROMO-GAPS.md`. 这些原稿/回执未从原工作树搬入本交付 / Original drafts and receipts remain with their owners.
