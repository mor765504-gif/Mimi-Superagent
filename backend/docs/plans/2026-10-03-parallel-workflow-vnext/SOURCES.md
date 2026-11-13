# 资料依据与访问范围

核查日期：2026-10-03。仅使用用户仓库与公开英文一手资料；没有借厂商或作者的自报结果证明秘秘已经具有同样性能。下列URL用于追溯，版本与观察范围同样需要保留。

## 仓库

固定快照：`4799e426fef9134b3e320151b43b55cb3a353808`，仓库 `mor765504-gif/assisthub`。读取的是代码/文件，不是生产现场复测。

| 代号 | 文件 | 本次用途 |
|---|---|---|
| R1 | AGENTS.md | 并行写集、主控合并权、验收隔离、边界与禁止项 |
| R2 | [原仓库控制（收敛前来源）](../../history/guidance-20261111/original/docs/architecture/REPOSITORY.md) | 原文保留控制模型、Build/Acceptance DAG、RC证据复用和任务失败分类的历史口径 |
| R3 | docs/architecture/LEAN_CORE.md | 工程系统不得成为第二个产品Core，产品单写者与人格边界 |
| R4 | docs/plans/2026-10-03-mimi-expansion/DELIVERY.md，§8/§9 | 有限验收状态、接线缺口与后续部署记录；§9为后写的运行记录，不能把§8的未部署状态当当前结论 |
| R5 | .github/workflows/vps-run.yml | 已有workflow级concurrency，不假称完全没有部署互斥 |

仓库URL格式：`https://github.com/mor765504-gif/assisthub/blob/4799e426fef9134b3e320151b43b55cb3a353808/<文件路径>`。

没有将私人课程原件、凭据、服务器IP或用户轨迹复制入本包。

## 开源、工程资料与论文

### S1. Gas Town

来源：项目README和其中公开的设计索引。
URL：`https://github.com/gastownhall/gastown`

核对到持久工作跟踪、容量调度、Refinery合并队列、会话发现等能力。只把它作为实现候选和行为对照；未安装、未跑吞吐实验，也未审计全仓代码。不得把README能力列表当秘秘当前已具备功能。

### S2. Cursor，Scaling long-running autonomous coding

作者：Wilson Lin；页面日期：2026-01-14。
URL：`https://cursor.com/blog/scaling-agents`

查阅工程报告正文。作者描述共享锁、过度集成角色曾产生瓶颈，以及planner/worker分工和周期性fresh context的探索。属作者团队工程经验，不是对秘秘的随机对照结果，也不能用其规模证明用户排名。

### S3. Anthropic，Building a C compiler with a team of parallel Claudes

URL：`https://www.anthropic.com/engineering/building-c-compiler`

查阅其并行任务、验证与瓶颈处理讨论。借鉴“测试和任务分解决定可并行程度”，不据此宣称同样的自主程度或成本结果。

### S4. Mao & Mirhoseini，Decentralized Multi-Agent Systems with Shared Context

arXiv：2606.10662v1，2026-06-09。
URL：`https://arxiv.org/html/2606.10662v1`

查阅摘要、引言、设计原则和共享上下文方法。借鉴经过核验的精简共享条目与按需展开，保留秘秘中央授权；没有直接采用论文的去中心化最终答复机制，也没有复现其性能。

### S5. Kim et al.，Towards a Science of Scaling Agent Systems

arXiv：2512.08296v2。
URL：`https://arxiv.org/html/2512.08296v2`

查阅摘要、研究设置说明和局限性目录。其比较包含不同架构、模型和任务；支持“多Agent收益依赖任务与开销”的选型方向。没有把论文阈值或速度数字外推给Opus/Sol/Luna工程。

### S6. DORA，Work in process limits

URL：`https://dora.dev/capabilities/wip-limits/`

查阅工作流控制建议。用于支持减少在制品和下游积压的原则，不证明本设计“待集成2个”是最优阈值。

### S7. GitHub，Managing a merge queue

URL：`https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue`

核查最新目标分支加队列中候选的组合验证、merge_group事件及组织/套餐可用性限制。未更改仓库保护，也未假定当前账号具备该付费功能。

### S8. Claude Code，Orchestrate teams of Claude Code sessions

URL：`https://code.claude.com/docs/en/agent-teams`

查阅架构与Limitations：原生team leader固定，不能转移；in-process teammates不由resume/rewind恢复。文档行为随CLI版本变化，实际部署必须固定本机版本核对；没有运行用户CLI实验。

### S9. Claude Code，Best practices / Status line；Chroma，Context Rot

URLs：
`https://code.claude.com/docs/en/best-practices`
`https://code.claude.com/docs/en/statusline`
`https://www.trychroma.com/research/context-rot`

核查上下文管理建议、上下文显示与累积token字段的区别，及长输入性能变化的研究页面。本次未找到可证明用户C0在400K最优的直接证据；所有阈值均保留为试行策略。

### S10. Martin Kleppmann，How to do distributed locking

页面日期：2016-02-08。
URL：`https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html`

查阅租约暂停、迟到请求及fencing章节。用于解释为什么仅有lease文件不足，副作用执行端也必须拒绝旧token。本设计采用单机最小控制层，不据此要求建设新的分布式锁集群。

### S11. OpenAI，Harness engineering: leveraging Codex in an agent-first world

作者：Ryan Lopopolo；页面日期：2026-02-11。
URL：`https://openai.com/index/harness-engineering/`

查阅仓库知识、边界执行、隔离环境和反馈固化的工程经验。只采用相关机制；不照搬其最小阻塞门策略，也不把其团队估计的提速当秘秘证据。

### S12. GitHub，Control the concurrency of workflows and jobs

URL：`https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency`

查阅workflow/job并发组语义；与R5相对照，区分GitHub内的并发控制与外部本地SSH通道。

### S13. Cemri et al.，Why Do Multi-Agent LLM Systems Fail?

arXiv：2503.13657v3；版本日期：2025-10-26。
URL：`https://arxiv.org/abs/2503.13657`

本次查阅摘要、版本与公开数据说明，不声称阅读全文。其系统设计、跨Agent不一致和任务验证的失败分类用于校准集分组，不把作者的评审一致性数字当本设计验收器的准确率。

## 不能据此下的结论

这些来源不能证明秘秘已经T0、400K是最优换班点、3/4/6个worker是普适甜点区、一次controller替换绝对无损，或这一版一定提高某个百分比。相关主张必须由VALIDATION.md描述的测试与同口径实验建立。

## 批准后的发布对账

本轮用户已批准此设计。当前重新读取GitHub main `fe8b90d98acf74004cdf4c1926c981809491065a` 的AGENTS、README、REPOSITORY、NEXT、计划索引、根目录、deploy源码目录及required测试入口。原 `4799e426` 仍是已批准设计的历史观察基线，不要求reset。

- `engineering/`不在此次根目录列表中，新目录和其中API是计划，不是声称已存在。
- `.github/scripts/run_required_tests.py` 的REQUIRED当前不包括本次工程测试；P8负责新增，不能借原CI通过宣称新控制器已验收。
- 现有 `deploy/gha/`含mimi-expansion三个脚本与专用tests；计划只做受控入口接线，保留当前源文件与授权，不以旧故障记录覆盖新修复。
- 查到活动草稿PR #167为Jeon Version1文档，路径为`docs/plans/2026-10-03-jeon-version1/`，不是本工程。此次不更改它、不创建Jeon仓库，不把其模型/GPU决定纳入并行控制器。

S1–S13的访问范围是上一轮批准设计的记录，本轮不把它们写成新做的源码审计或性能复测。对会变化的CLI原生能力，P0必须锁实际版本再验证。没有新增市场排名或模型性能主张。
