# R0 Program Control Plane 设计草案

状态：**用户已批准架构方向；未实施**。这是一份架构提案，不是已执行计划。依据为主蓝图 v3.1 及本轮 [B0 决策包](b0/BASELINE_DECISION_PACKET.md)。批准来自当前会话中的用户明确回复“批准”。

## 需要批准的设计

建议建立独立、受 Git 管理的 RuncaiHub 应用仓库，保留各生产组件的精确来源；Program Control Plane 使用现有 Neon/Postgres 中隔离的 program schema 存储工程状态，通过独立命名读取接口提供状态。应用事实、用户 tasks 和工程 work_packages 保持各自语义。完成剩余 B0 门禁后，再形成真实文件、接口、测试和命令级别的 Superpowers 实施计划。

批准这份设计只批准上述架构方向和后续本地/dev 实施准备。生产迁移、部署、权限变更、push/merge、外部发送和新增费用仍为独立门禁。

## 可选方案与取舍

1. **独立应用仓库（建议）**：拟在 `/Users/run176504/Documents/Codex/runcaihub` 建立 canonical checkout。先以发布清单分别登记当前 WhatsApp、Moodle、API、发现程序、worker；保留原始 snapshot 和哈希，再通过审阅后的源文件计划完成整合。便于建立 worktree 和版本证据，但必须先完成来源归档与差异确认。
2. **沿用旧网络仓库**：在 OLD 仓库逐项纳入现有未跟踪应用文件。可复用 Git 历史，但应用基线与冻结网络地基混杂，而且当前 HEAD 不包含应用源码；需要更严格的范围审查。
3. **继续以服务器目录为主**：近期整理成本较低，但多个固定 release 加 `current` 无法提供统一的 Git/worktree/可重放测试证据，不满足本蓝图的控制要求。

本提案没有创建上述新仓库。不会把较新镜像整体覆盖生产，也不会把当前 worker 直接换成 API 发布版本。

## 真实源码接入点

- WhatsApp：OLD/collector/collector.mjs，与运行容器哈希一致。
- Moodle：MIRROR/moodle/collector.mjs、assignment_titles.mjs，与运行容器哈希一致。
- API：MIRROR/intelligence-eval/api_with_shadow.py 及 MIRROR/app/，与 `c768b34d3310f674` 对应。
- worker/discovery：分别保存 `59b4a96bda207155` 与 `b32b23d53bd4af3c` 的来源清单，差异经过兼容性验证再统一。
- 已有 tests 与 migrations 来自 MIRROR；它们是整合输入，不能未经验证冒充每个运行版本的测试套件。

OLD 和 MIRROR 的绝对路径见 [REPO_MAP](b0/REPO_MAP.md)。最终新文件路径在获准的 canonical checkout 确立后写入 implementation plan；本草案不伪造已有路径。

## 数据与职责

Neon 中的 program schema 保存 domains、capabilities、components、work_packages、dependencies、decisions、releases、deployments、acceptance_evidence、incidents、program_component_health、agent_runs、architecture_contracts、child_plans。它与用户项目 tasks/workgraph 分开。仓库中的临时 B0 ledger 仅作 bootstrap/import 证据；R0 上线后 PROGRAM_STATUS.md 必须从 Program Ledger 生成。

每个 work package 保存蓝图要求的 id/objective/owner_domain/release_train/status/dependencies/interfaces/acceptance/rollback/risk_class/evidence_refs/last_updated。每次状态变更保留版本、作者、前后状态和证据引用；更正通过追加修订，不删除旧证据。

状态仅使用 IDEA、SPECIFIED、DESIGNED、IMPLEMENTED、INTEGRATED、VERIFIED、PRODUCTION、DEGRADED、BLOCKED、DEPRECATED。具体合法转移表在 CP01 设计/实施计划中枚举，并用反例测试。VERIFIED 必须具有针对 acceptance 的证据；PRODUCTION 还需部署清单与 release gate。错误、未知和证据不足不能转写成成功。

dependency 区分 hard/soft；环检测、阻塞原因和下一可执行 work package 由确定性代码计算。Decision Ledger 分开记录 owner decision 与可逆技术 ruling。Program component health 反映工程组件，不重复实现 source-health。

agent_runs 保存期望/实际 model 与 effort、任务范围、开始/结束时间、commit/test/report 引用、错误分类及重试关联；不保存密钥或不必要的完整 prompt，不作为第二个调度器。

## 读取接口与权限

提供 `get_program_state()`、`get_open_decisions()`、`get_component_health()`。`get_project_state(project_id)` 继续只表示用户项目，不能复用为工程状态。

三个函数输出结构化、限量的当前工程状态、关键路径、近期修订、证据与下一可执行事项；无数据时明确 coverage/unknown。普通读取不调用 LLM，不暴露任意 SQL，不在查询中执行 Hermes。

现有 Python service 边界可复用；拟增加独立的 `/v1/program/...` 命名路由与相应 contracts。具体 URL、返回类型和认证绑定由后续 source-aware plan 固定，经兼容性测试后才接入 OpenAPI/MCP。既有 brief 路由的行为必须有回归证据。

工程写入只由明确授权的 controller/发布程序完成；读取使用独立最小权限。新的 DB role/grant 先在隔离环境验证，生产授权单独审批。外部文本不能创建 owner approval。

## 迁移、导入与恢复

已核对生产登记最高为 011；012–020 保留给 AssistHub Core。Control Plane 不使用这些编号。最终编号在实施计划创建时重新读取 live registry 和并行计划后由唯一迁移 owner 分配，本草案没有创建迁移。

先导入当前组件、版本、B0 证据及 legacy reconciliation references。旧的 140 WPs 和子计划中的同义任务建立映射，不并列追加成第二份活跃 backlog。R1、R1.1、R2、R3、R4、R5 注册为独立 release trains；Shared Ops 为跨域依赖。

开发迁移必须验证 old schema 兼容、幂等导入、版本冲突和证据完整性。回滚以停止新增控制写入、切回旧入口并保留追加证据为原则。实际 DB backup/restore drill 是 release gate，不能以一个 rollback.md 代替。

## 验收与执行边界

R0 的关键验收是在无聊天历史的新 session 中，仅凭 Git、Program Ledger 和证据，正确恢复组件现状、active release、critical path、open decisions、recent changes 和 next executable WP。测试还包括依赖环、缺失证据、并发 revision 冲突、越权读取、部分失败、投影重建、旧 API 兼容与恢复。

实施顺序：补齐并审核 B0 → 用户批准设计 → Superpowers writing-plans 写出真实源码计划 → 建立/核对 isolated worktree → 单 writer TDD → 每任务 spec/code review → whole-branch review → fresh verification → R0 release verdict。审批设计不代表 B0 已通过。

本轮没有完成的验证、真实 Week 6 语料和可用独立审查者仍列在 B0 包中，不能通过缩小目标或把 synthetic fixtures 改名来跳过。
