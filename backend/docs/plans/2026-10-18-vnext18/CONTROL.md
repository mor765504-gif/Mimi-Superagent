# vNext18：D0.2 未完成能力的重启与修复计划

日期：2026-10-18；范围口径与 PR 映射截至 2026-10-19；模型路由更正于 2026-10-27。

当前唯一入口为 [docs/program/NEXT.md](../../program/NEXT.md)。本页固定范围、工作包、依赖和验收口径，不创建第二个任务队列，也不存放运行时快照。

## 范围与证据基线

用户 2026-10-19 决定：原 D0.2 R1–R7/I0 队列于 2026-10-12 退役；2026-10-18 起，vNext18 实质重启并修复 D0.2 尚未完成的能力。它是新的 run，不从旧初始索引机械重启；保留已合入成果、仍适用的原始证据和独有未合入资产。

验收仍以[固定 SHA 的 34 项原始矩阵](https://github.com/mor765504-gif/assisthub/blob/bd776c4cfe7812e1a8e31aafdf3a6f052ba0d7df/docs/plans/2026-10-06-release-convergence/closeout-20261009/CONTROL.md)为准；历史结果只归属其原始源码和环境，不重标为当前候选实测。LINK12 保留[固定计划](https://github.com/mor765504-gif/assisthub/blob/c7b67c2b05002d69adfd69c1f6f651a1008ed709/docs/plans/2026-10-13-link12.md)与既有实现。

范围为下列 3 个支撑包、15 个产品包及其真实消费者和组合恢复验收。保留已有能力，不新增无关产品线；本计划不额外授权生产部署、重启、凭据修改或真实外发。缺少外部动作授权时，完成可审查候选和待执行验收包，保留未验收状态。

## 编排与运行时账本

依用户 2026-10-27 决定，总控、施工、审查、验收、杂务和接续的模型、推理强度、服务档位均不预设，由总控按任务明确指定并记入原任务/attempt。C0、T1-Core / T1-MM / T1-Ingest、I0 保留原职责；施工使用无头 `codex exec`，`features.multi_agent=false`，不用 Codex 原生 `spawn_agent` 编排。每个就绪包一个 worker，按 DAG、写集 ownership 与实际容量并行；共享 Core 接线仍由 I0 单一 owner 处理。审查和验收保持产品源码只读，权限不从模型名推导。

配额、可用性或上下文边界触发接续时，显式选择后继的模型、推理强度和服务档位，或沿用该 run 已显式登记的后继选择，不使用固定替代型号。总控约 300k 当前上下文交接，模型容量要求更早时提前；保持单一任务状态、原 owner、deadline、累计预算和唯一集成权威。例行命令与状态采集交确定性程序。完整规则见 [PRO_FIRST_ENGINEERING](../../architecture/PRO_FIRST_ENGINEERING.md#4-current-orchestration)；仓库发布不证明外部控制平面已执行这些设置。

运行时唯一可变账本：分支 `codex/vnext18-c0-20261018` 的 `work/vnext18/STATE.json`，由 C0 维护；同目录 `README.md` 是其只读投影。当前 owner、attempt、head、CI、阻塞和证据位置以该账本为准，本页不复制这些易变字段。计划编制只读该目录 README、STATE 的 `packages / build_dag / acceptance_dag / requirements / gates`，以及用户提供素材的第五至七节；本页 PR 表只保留带日期映射。

## 18 个 PR 级工作包

工作包数不等于新 PR 数：B08 复用 #298，B03+B04 是同一入主线单元；不创建空 PR 或重复 PR。下表冻结目标，不表示已完成。

| 包 | 标题 | 一句话目标 |
|---|---|---|
| S01 | 状态入口 | 对齐 D0.2 状态入口与保留证据，避免旧阶段标签覆盖当前决定。 |
| S02 | 人物卡 CI 基线 | 修复 frugal 隔离测试对历史整张人物卡的错误冻结，保留泄漏负控。 |
| S03 | LINK12 测试注册 | 在 #298 分支接入七个 LINK12 测试文件注册，保留原必跑套件、顺序和禁止重复断言。 |
| B01 | Mail checkpoint fence 与 stop/drain | 冻结宿主 fork/signal 合同并实现 checkpoint writer、停止与排空保护。 |
| B02 | Python/Node spool 恢复保护 | 同步 Python、Node 与 Moodle 副本的恢复保护和互操作，不改变 hash、序号、回执或 pending usage 语义。 |
| B03 | Memory recovery guard | 实现当前授权与 epoch 恢复保护，并与 B04 组成同一可合入单元。 |
| B04 | Memory 真实宿主与恢复接线 | 注入真实 guard 和生命周期，让合法 Memory 读写与恢复安全负例同时成立。 |
| B05 | MM 调用绑定与结果释放 | 冻结可信宿主外发授权合同，接入真实 MCP/ASR start、resume 和最终结果释放。 |
| B06 | Calendar 身份与恢复闭环 | 保留 #283，补足当前 account/host 绑定、GET 对账、unknown、412 与人工编辑保护。 |
| B07 | ICS 安装消费者与原生入口 | 闭合 native → signed broker → Core 的五维身份、更新、取消和重放路径。 |
| B08 | LINK12 集成 | 复用 #298 与十二来源实现，按来源证据解决 Douyin/Instagram completeness，禁止将 partial/unknown 直接改成 ok。 |
| B09 | LINK12 包含 DNS 的绝对 deadline | 在 fetch 写权交接后让 DNS、header/body drip 和取消遵守同一剩余 deadline，不放宽性能断言。 |
| B10 | 派生证据与当前授权 | 与 #298 对账后接入 typed EvidenceItem、fresh consent 和 manual selection，共享 Core 由 I0 接线。 |
| B11 | Manual School 消费者 | 验证真实 Share typed evidence → School → Core receipt，覆盖 scope、official=false、重放、重启、撤权与 EOF。 |
| B12 | Document/PDF/image → School | 接入实际文档消费者，保留原件、派生定位和材料引用，输入缺失保持 unknown。 |
| B13 | export/publish/delivery 当前权限与恢复 | 复用 #292/#293/#298 有效部分，闭合撤权、GC、旧快照、late result、unknown 对账和真实交付回执。 |
| B14 | 完整跨域恢复 | 消费各域真实保护接口逐域接线，不用 Core-only 或一律拒绝代替完整恢复。 |
| B15 | 安装工件、Hermes 与完整 update 生命周期 | 在源码 checkout 外验证最终安装物及 Hermes/update 生命周期，与 B14 的共享 E 文件按单 owner 顺序修改。 |

## Build DAG

表中“前置”表示实际接线与集成依赖；冻结接口后可用 ports/fakes/fixtures 提前施工独立叶子，不能用 fake 关闭真实集成验收。共享文件、接口和进程级行为仍须单一 owner；B08 的 fetch 写权先交给 B09。

| 包 | Build 前置 |
|---|---|
| S01 / S02 | 无 |
| S03 | B08（子 PR 接入 #298） |
| B01 | 无 |
| B02 | B01（协议冻结） |
| B03 | 无（入主线必须与 B04 同单元） |
| B04 | B03 |
| B05 / B06 / B07 / B08 | 无跨包前置；各自宿主/授权合同须先冻结 |
| B09 / B10 | B08 |
| B11 | B07、B10 |
| B12 | B05、B07、B10 |
| B13 | B08、B10 |
| B14 | B01、B02、B04、B05、B06、B10、B13 |
| B15 | B07、B11、B12、B14 |

## Acceptance DAG

包级验收沿用上表前置，但 Memory 的 B03/B04 必须收缩为一个联合节点：账本分别列出的 B03 依赖 B04、B04 依赖 B03 表示联合接受，不能当成可循环执行的 DAG。下表固定验收顺序，不新增原矩阵之外的产品要求；未改动的既有能力仍须绑定适用原证据或补核。

| 层次 / 节点 | 前置与判定 |
|---|---|
| 独立包验收 | S01/S02、B01、B05/B06/B07/B08 各自合同与固定候选；S03 依赖 B08，B02 依赖 B01。 |
| Memory 联合验收 | B03+B04 的合成候选同时验证合法当前读写、真实 socket、并发 writer、恢复隔离、撤权、旧 epoch 拒绝与合法后继成功。 |
| 后继包验收 | B09/B10 依赖 B08；B11 依赖 B07+B10；B12 依赖 B05+B07+B10；B13 依赖 B08+B10。 |
| 恢复与安装验收 | B14 依赖 B01+B02+(B03+B04)+B05+B06+B10+B13；B15 依赖 B07+B11+B12+B14。 |
| 八组 G 验收 | 固定同一最终候选及源码、分发工件、配置/依赖/环境；各组依赖其真实生产者、消费者和持久层，独立组可并行。 |
| XG01 | G-S、G-U、G-P 的相关节点成立后，组合验证 Mail/School/Planner/Calendar。 |
| XG02 | G-M、G-L、G-E 及 B05 的相关节点成立后，组合验证 Memory/Intake/GC/Restore。 |
| XG03 | G-Q 相关节点成立后，组合验证 Search/ROS/Usage。 |
| XG04 | G-E、相关 G-L 外发/恢复节点与 B15 最终工件就绪后，验证真实安装/Hermes/失败恢复组合。 |
| RC 裁决 | 固定矩阵 34 项、八组 G、四组 XG、七 CLI、LINK12 24 个通路及当前候选所需 CI/原规定 canary 全部有可接受证据；受阻不冒充通过。 |

修复只重验受影响节点及下游闭包；保留未受影响证据的原 SHA、环境和复用理由。

## 三个阻塞规则

1. **Memory B03 不单独合入。** 当前 host 未注入 guard 时原合法路径会失败；B03/B04 可分支开发，但由 I0 冻结并接入真实生命周期，作为同一单元合入。不得恢复“无 guard 默认允许”来凑绿。
2. **MM 不得把 read 票据提升为外发许可。** 先冻结签发者、处理动作、主体/材料/operation/attempt/store epoch 绑定、派发前检查及 resume/结果释放撤权复查；unknown 只对账不重派，禁止默认允许回调。fake 授权不证明真实 Core 链完成。
3. **Mail 进程级行为不扩散。** os.fork 替换、at-fork hooks、失败退出和嵌入式宿主 signal 前置条件先经宿主/调用者合同审查；文件无冲突不代表可整包移植到未审查宿主。

遇到上述阻塞只停止相关依赖，继续其他独立节点；接口缺口由明确 owner 解决，不绕过安全边界。

## 三个独立里程碑

| 里程碑 | 所证明的结果 |
|---|---|
| CODE_INTEGRATED | 本轮所需代码按 Build DAG 合入同一集成候选；单个组件或 PR 合入不代表全轮达到。 |
| RC_ACCEPTED | 同一固定最终候选完成原矩阵及全部必需验收，局部测试、fake 或离线安装不能替代。 |
| PRODUCTION_ACCEPTED | 授权后的真实部署及规定生产/消费者观察获得接受，GitHub 合入和 RC 通过均不能替代。 |

三者互不替代；当前是否取得里程碑只由 C0 账本和对应证据裁决，本页不发布运行时完成状态。

## 八组验收与原始 34 项映射

下表摘要不替换固定原矩阵的原文断言；34 个唯一 ID 完整保留。

| 组 | 原始要求 ID | 必须证明 |
|---|---|---|
| G-S | T04 T07 T08 T09 T10 T12 | Mail/School → Core typed 原子提交；重放零新增效果；stale 整体拒绝；否定、引文、缺附件不误闭合；account/thread/Case 隔离。 |
| G-M | T05 T19 T20 T21 T22 | Memory 冲突、版本与 CAS；withdraw 标记；旧文本不在下一轮/跨会话复活；合法当前读写可用。 |
| G-P | T15 T16 T17 T18 | Planner/Calendar/Brief 的最新依据、容量/期限、用户锁定、最小移动或 NOOP、If-Match/412、Brief 回执/去重/unknown。 |
| G-Q | T25 T26 T27 T29 T30 | Search/ROS/Usage 的查询/覆盖、证据定位、查询绑定分页、取消、无隐藏付费回退及 usage 一次恢复且不重复搜索。 |
| G-L | T28 T31 T32 T33 T34 T35 | resolve/fetch/adopt/read/derive/publish 状态真实；十二来源、大文件、安全边界、当前授权、持久引用、GC/恢复、unknown 不重发与真实交付回执。 |
| G-U | T38 T40 T42 | site/account/course/term/cohort 五维隔离；Moodle、ICS、manual、document 四类实际安装消费者；确认收到不等于最终决定。 |
| G-E | T24 T43 T46 T48 | 配置所有权、真实 doctor、完整 update/跨域 restore；保留新业务数据、撤权、attempt、unknown；卸载保留业务数据。 |
| G-I | T03 | 原有能力经真实消费者仍然可用，不能只有接口名称存在。 |

## XG01–XG04、七 CLI 与 LINK12

| 场景 | 组合断言 |
|---|---|
| XG01 | Mail + School + Planner + Calendar：人工编辑、etag 变化/412、迟到回调、Brief 交错与幂等。 |
| XG02 | Memory + Intake + GC + Restore：旧快照、withdraw/revoke、迟到 ASR、TTL/GC、合法后继可读、unknown 不重发。 |
| XG03 | Search + ROS + Usage：两个查询、分页 429、取消、usage 写入失败后恢复一次且不重新搜索。 |
| XG04 | 真实安装工件 + Hermes 长任务 + 配置并写 + 未知外发结果 + 失败 update/restore：保留 attempt，先对账。 |

必须使用同一最终工件完成 `install/status/doctor/update/backup/restore/uninstall` 七 CLI；在源码 checkout 外验证真实消费者和完整生命周期。

LINK12 按固定计划保留十二来源 × `main` / `link` 两类宿主，共 24 个通路；逐格验证所需真实发布、消息读回、完整性与解码。fixture、Core-only 或有限离线安装不替代这些通路，历史通过不改标为本轮当前候选实测。保留当前候选所需 CI 和原规定 canary；外发或生产未获授权时明确待执行，不冒充线上通过。

## PR 映射（截至 2026-10-19）

本表只记录 C0 给定及 2026-10-19 经 GitHub 元数据补核的映射。MERGED 仅表示对应 PR 的代码合入，不代表包级、RC 或生产验收；未标注条目不宣称当前 CI、审查或实时合并状态。

| 包 | PR 映射 |
|---|---|
| S01 | [#316](https://github.com/mor765504-gif/assisthub/pull/316) — MERGED |
| S02 | [#318](https://github.com/mor765504-gif/assisthub/pull/318) — MERGED |
| S03 | [#317](https://github.com/mor765504-gif/assisthub/pull/317) — #298 子 PR |
| B01 | [#319](https://github.com/mor765504-gif/assisthub/pull/319) — MERGED |
| B02 | [#327](https://github.com/mor765504-gif/assisthub/pull/327) |
| B03 + B04 | [#328](https://github.com/mor765504-gif/assisthub/pull/328) — 同一集成单元 |
| B05 | [#322](https://github.com/mor765504-gif/assisthub/pull/322) |
| B06 | [#320](https://github.com/mor765504-gif/assisthub/pull/320)，另含 [#323](https://github.com/mor765504-gif/assisthub/pull/323) |
| B07 | [#326](https://github.com/mor765504-gif/assisthub/pull/326) |
| B08 | [#298](https://github.com/mor765504-gif/assisthub/pull/298)；[#321](https://github.com/mor765504-gif/assisthub/pull/321) 已并入 #298 |
| B09 | [#325](https://github.com/mor765504-gif/assisthub/pull/325) |
| B10 | [#324](https://github.com/mor765504-gif/assisthub/pull/324) |
| B11 | [#338](https://github.com/mor765504-gif/assisthub/pull/338)，与 B12 共用 Student 输入接线 PR；验收状态以 C0 账本为准 |
| B12 | [#338](https://github.com/mor765504-gif/assisthub/pull/338)，与 B11 共用 Student 输入接线 PR；验收状态以 C0 账本为准 |
| B13 | [#330](https://github.com/mor765504-gif/assisthub/pull/330)；消费者接线 [#339](https://github.com/mor765504-gif/assisthub/pull/339) 以 #330 分支为 base，保留依赖顺序 |
| B14 | [#332](https://github.com/mor765504-gif/assisthub/pull/332)，2026-10-19 已 MERGED；完整跨域恢复验收仍独立判定 |
| B15 | [#329](https://github.com/mor765504-gif/assisthub/pull/329) |

## 验证边界与回滚

各包交付须绑定实际文件、固定 head、命令/结果、真实与合成边界、独立审查及下一项未证明动作；本页不复刻这些回执。代码回滚按域 stop/drain 后回退 scoped 变更，保留业务数据、回执、withdraw/tombstone、attempt、epoch、UNKNOWN、checkpoint 和 usage；外部效果不明先对账，不盲目重发。禁止覆盖他人工作树、reset 共享历史或 force-push。
