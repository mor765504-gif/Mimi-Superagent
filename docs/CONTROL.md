# UI26 编排

## 唯一入口与角色

产品集成基线是 `main`，26 条功能分支直接向 `main` 开 PR。`control/ui26` 只存 C0 的 `work/ui26/STATE.json` 和它的只读 README 投影。功能代码不先合到 control 分支，功能 worker 不写 STATE。

C0 决定真实接口冲突、依赖和集成次序；I0 是公共入口、共享接线与合并的唯一 owner；U01–U26 各自交付任务卡；reviewer 只读审查。C0、I0、reviewer 是角色，不新增第 27 条功能线。

2026-10-27 路由更正：总控、施工、审查、验收、杂务和接续的模型、推理强度、服务档位均不预设，由 C0 按任务动态指定，记录在既有任务/attempt 中。T1-Core / T1-MM / T1-Ingest 保留域控制职责；施工继续使用 headless `codex exec` 和 `features.multi_agent=false`。派工与接续原样传递显式选择，不静默覆盖或回退到固定型号/档位；缺失或不一致时阻塞该次启动。审查与验收保持产品源码只读，sandbox 和写权按任务单独指定，不从型号推导。请求值与可信宿主实际观测分别记录，缺失观测保持 UNKNOWN；指导发布不代表 worker 已启动或 Mac 控制脚本已更新。

## 当前发布与正式施工

本批工作是预置共用规范、26 份施工指导与对应 Draft PR。每条指导是有实际差异的文档提交；后续功能代码直接追加在同一工作线分支与 PR 上，完成前保留 Draft。不要为文档准备标产品 ACCEPTED，也不把文档 PR 数量当功能进度。

本轮任务授权包含上述 GitHub 工件发布；不隐含生产部署、真实外发或 24 小时持续 run。没有新造自动调度器；宿主派工继续使用已有通道。

## 任务字段

静态任务卡 `docs/worklines/Uxx/task.json` 维护目标、写集、源证据、接口、依赖与最低行为。运行账本只维护本轮 owner、attempt、head、PR、状态、CI、阻塞、证据和下一项动作，引用静态卡片，避免两本可变台账。

`start_requires`、`integration_requires`、`acceptance_requires` 分开。冻结接口可用 fixture 开工，不强迫等待下游页面完成；合入和验收仍要真实生产者与宿主回执。U01/U02 或 U13/U14/U26 的交叉引用收缩成组合验收，不成为启动环。

实现状态沿用 PLANNED、READY、RUNNING、REVIEW_READY、INTEGRATION_READY、ACCEPTED；BLOCKED、CANCEL_REQUESTED、CANCELLED 表达局部调度事实。文档发布状态另放 `guidance_publication`，不能将实现状态误升为完成。

## 确定性执行

- 程序负责已决定的命令、状态、CI 与回执采集；普通轮询不反复唤醒模型。
- 独立 ready 包并行，按写集与宿主实际容量调度。不要加固定 2→4→6 阶段，也不将现有 P5 上限改名绕过。
- 仓库固定 SHA 的读取是输入引用，不是 `read_set="."` 全局锁。
- 每个工作树有独立端口、临时数据库和测试数据，不共用可变 fixture 状态。
- 两轮同根因无新证据仅停止相应重试；其他线继续。
- 共享 Core 迁移版本由 I0 在集成时唯一分配；各线提交领域 schema 变更内容而不争抢固定序号。
- 总控约 300k 当前上下文交接，保留原 owner、唯一集成权威、固定工件、有效证据与下一项未证明动作。此规则不证明现场交接已部署。

## 复用尚未合入变更

设计基线核对过 `assisthub` #361/#368 的记忆修复、#369 的投递 terminal ACK、#374 的早报来源修复。开工需核对相关 PR 当前 head 和实际 diff；其 open 状态不等于可用或已部署。只复核涉及本线的差量，不复制重写整包。

## 回滚

文档/代码通过正常 revert 处理。不得 force-push、覆盖其他 worker 分支或 reset 共享历史。代码回滚不删除业务数据、attempt、回执和未知外部效果。发生未知效果先按原接口对账，不盲目重发。

## 规范来源

本工程复用 `source-lock.json` 固定的 AssistHub AGENTS、REPOSITORY、PRO_FIRST_ENGINEERING 和 vNext18 CONTROL 的工作方式。旧 D0.2 初始队列不重启；旧 vNext18 产品验收矩阵不复制到新 UI 工程。固定 source-lock 是来源证据，不能覆盖本页 2026-10-27 的动态模型决定；不重写历史源 SHA。当前用户关于动态路由、26 线并行和不过度验收的明确要求优先。
