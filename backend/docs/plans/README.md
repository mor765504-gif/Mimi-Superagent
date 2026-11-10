# 未落地规划

这里只放**还没有落地**的东西：已经提出或批准、但代码还没写完、还没部署或还在等决定的规划。已经生效的内容写在 `docs/architecture/`、`docs/program/NEXT.md` 和各组件 README；被取代或已执行完的方案移到 `docs/history/`。施工中的快照和草稿留在对应板块的 worktree，不放这里。

## GenUI 流式渲染改造（2026-11-07）

[定案 v1.1 与实施契约](2026-11-07-genui-streaming-rendering.md)：`DESIGN_READY`。在实验源仓 `assisthub` 推进低阻塞 SSE、增量解析与局部 patch、本地草稿及 Core 确认、App 生命周期和动效；实施与发布遵守根目录 [源晋级规则](../../AGENTS.md#repository-and-source-promotion)。本次仅收敛方案并发布文档，不表示代码改造、产品测试或部署完成，不建立新运行账本。文内保留与用户 v1 的实质改动对照及固定源码来源。

## D0.2 disposition correction (2026-10-18; corrected 2026-10-19)

唯一当前入口为 [NEXT](../program/NEXT.md)。用户 2026-10-19 决定：原 D0.2 R1–R7/I0 队列于 2026-10-12 退役；2026-10-18 起，以 vNext18 实质重启并修复尚未完成的 D0.2 能力，仍以 NEXT 链接的固定 34 项原始矩阵验收。vNext18 是新 run，不从旧初始索引机械重启，保留已合入成果。下方旧 audit/not-started、paused/resumed 标签仅保留原日期历史；稳定计划见 [vNext18 CONTROL](2026-10-18-vnext18/CONTROL.md)，运行态只由 C0 的原账本维护。

## 新增验证准备（2026-10-06）

| 规划 | 状态 | 板块 | 详情 |
|---|---|---|---|
| 首发收敛：完整耦合设计D0.1与Flash并行反证 | 历史（原 2026-10-06 AUDIT_PREPARED）；当前能力修复由 vNext18 承接 | program / core / adapters / secretary / release | [历史计划](2026-10-06-release-convergence/CONTROL.md) |

上述条目保留 2026-10-06 的设计/反证来源，不作为现行施工前置或第二个队列；当前任务与验收依据见 NEXT 和 vNext18 计划。不另起 public 产品施工仓。

## 状态

| 状态 | 含义 |
|---|---|
| 待决 | 需要润做选择，做完选择才能动手 |
| 已批准未施工 | 方向已定，还没开始写代码 |
| 已实现未部署 | 代码在 main 上，生产未启用（已部署但未完成验收记为部分落地） |
| 部分落地 | 主体已上线，列出的剩余部分未做 |

## 索引（2026-10-03；已有运行状态仍以各自日期记录为准）

| 规划 | 状态 | 板块 | 详情 |
|---|---|---|---|
| 代理/VPN 修复与容量调度（2026-11-02） | 部分落地；模板/u1订阅与观测已部署，账户及容量边界见报告 | infra / secretary | [修复方案](2026-11-02-vpn-repair.md)、[现场记录](../reports/2026-11-02-vpn-recovery.md) |
| vNext18：D0.2 未完成能力的实质重启与修复（2026-10-18 起） | 施工中；截至 2026-10-19，S01 #316 / S02 #318 / B01 #319 已合入；整体里程碑独立验收 | program / core / MM / ingest / release | [稳定计划](2026-10-18-vnext18/CONTROL.md) |
| 并行工程工作流 vNext（2026-10-03 工程工具）：可换班主控、资源协调、连续调度与证据验收 | 2026-10-19 更正：P0–P9 已合入仓库范围；P9 为合成/dry-run，真实宿主/生产启用仍未证明 | program / engineering | [工具计划](2026-10-03-parallel-workflow-vnext/CONTROL.md)、[组件现状](../../engineering/parallel_control/README.md) |
| 秘秘能力扩张：Moodle融合、可信搜索、百炼多模态、原生上下文、资料包、交付与可选WorkBuddy | DESIGN_READY（文档前置；七交付面、25节点；未实施本轮扩张） | program / attendance / core / secretary / adapters | [总控入口](2026-10-03-mimi-expansion/CONTROL.md) |
| Moodle Gateway：完整课程原始资料、作业包/rubric、共享教学日历及考勤消费者 | DESIGN_READY（2026-10-03；指导已发布，未施工，Monash live gate 待核） | attendance / core / ingest | [总控入口](2026-10-03-moodle-gateway/CONTROL.md) |
| 秘秘 Lark UI：结果卡、工具进度卡、普通回复和系统提示 | CODE_VERIFIED（2026-10-03；PR #161，VPSfc5476ae/68项通过；交互/动态更新/恢复/禁用文字通过；来源导航与错误进度有缺口，手机延期） | secretary | [总控入口](2026-10-02-lark-ui/CONTROL.md) |
| AssistHub / 秘秘 2026-10-01 收敛工程：成本、闭环、指引和按证据瘦身 | 施工中（C0 文档对账已完成；C1 起按 CONTROL 状态表） | program / core / secretary / ingest | [总控入口](2026-10-01-convergence/CONTROL.md) |
| 秘秘酒馆式角色运行架构（mimi_tavern ContextEngine + CCv3 卡）与三窗口迁移 | 部分落地（架构与迁移已上线；Lark 手机端实测、精调、planner 实验未做） | secretary | [2026-09-25-persona-runtime.md](2026-09-25-persona-runtime.md) |
| VPN 防封加固：REALITY 偷自己、HY2 混淆+端口跳跃、订阅地址与备用入口（8444 已关闭） | 已批准未施工（随换机迁移落地） | infra | [2026-09-26-anti-block-hardening.md](2026-09-26-anti-block-hardening.md) |
| 仓库遗留清理与待决事项 | 待决 | program | [pending-decisions.md](pending-decisions.md) |
| Lark 状态卡正式发送与手机回执 | 部分落地（2026-09-23 已记录发送、原地更新及定时器；手机回执仍待验收） | secretary | NEXT §2；`adapters/lark_status/` |
| 秘书状态对象补全（Deadline 独立对象、事件证据关系、等待与任务/证据关联及后续闭环） | 部分落地（任务、等待、事件及用户确认关闭已存在） | core | NEXT §3、§6 |
| SEMI_FIXED 移动提案作为显式流程 | 部分落地 | core | NEXT §4 |
| 已发邮件未回复 → 等待事项；followup_draft 的 Gmail 草稿路径（仍不发送） | 已批准未施工 | google | NEXT §5 |
| 跟进消息草稿（P2，需批准） | 已批准未施工 | core | NEXT §6 |
| 旧 PostgreSQL / API / bridge 退役 | 待决（等消费方清零） | legacy | NEXT §7 |
| usage_bridge 改为各生产方直接上报；DeepSeek 价格确认 | 部分落地（intelligence 已经由 UsageSink 直报 Core；其余生产方及价格确认未做，见收敛 C3） | ingest | NEXT §2b |
| WhatsApp 接收/重连修复后重新启用 | 待决 | legacy | `docs/SERVER_STATE.md` |
| 领域能力：科研证据、校务截止、医疗报告索引、账单导入、订阅续费、证件/出行提醒、工程履历 | 已批准未施工 | 视领域 | NEXT “Ready queue”；原始条款见 [`CAPABILITY_COVERAGE.md`](../architecture/CAPABILITY_COVERAGE.md) |
| infra：VPS 部署源从独立仓库切到 `assisthub/infra/`；u2 / Hysteria2 设备验收 | 已批准未施工 | infra | `infra/docs/production-state.md` |

2026-09-29 秘秘升级计划（P0–P9）已于 2026-10-01 冻结并归档到 [`../history/2026-09-29-mimi-upgrade/`](../history/2026-09-29-mimi-upgrade/)，不再有施工权；仍有效的决定和未验收项见 NEXT §9。

## 维护方式

- 新规划：一个主题一个文件放在本目录，或者篇幅小就只在上表加一行、指向 NEXT 的章节。
- 落地后：结论写入现行文档，文件移到 `docs/history/`，删掉上表这一行。
- 本表只记状态，不复制细节；细节以 NEXT 和代码为准。
