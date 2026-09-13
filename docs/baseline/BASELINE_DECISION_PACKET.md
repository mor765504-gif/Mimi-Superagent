# RuncaiHub B0 决策包

日期：2026-09-06。状态：**B0 未通过；R0 尚未实现**。

本轮完成的是只读调查、本地既有测试和证据文件整理。没有修改应用源码、生产 schema、服务配置、权限、模型设置或网络配置。临时测试环境位于本任务 `work/b0/venv`。本包是工程证据，不能作为应用事实数据库。

## 已核实的基线

| 项目 | 当前证据 | 能证明的范围 |
|---|---|---|
| API | systemd active/running；公开 health 200，database/query_database 均 ok | 当前进程及连接健康 |
| 命名读取 | 带现有认证的 brief 返回 200；未认证返回 401；OpenAPI 仅暴露 brief 路径 | 既有 HTTP 读取链；未完成新鲜 ChatGPT 客户端 Action 测试 |
| WhatsApp / Moodle | 两个容器均 healthy，读取实际容器源码哈希 | 当前容器及源码身份；不代表完整历史覆盖 |
| 基础数据 | courses 9，assignments 23，wa_chats 12，wa_messages 22，tasks 0 | 只读事务中的生产计数 |
| 新增域 | ra_opportunities 72，ra_sources 116，ra_documents 4，feedback_events 0 | RA 和反馈表已存在，不能从旧交接认定尚未建设 |
| 迁移 | 实际登记表为 002–011，最高 011_personal_feedback；API 发布目录也有 011 文件 | 当前登记序列；012–020 保留给 AssistHub Core，创建任何迁移前仍需即时复核 |
| 影子处理 | queue 49：48 review、1 failed；results 48，全部 shadow_only | 影子结果不等于 canonical 任务 |
| Python 测试 | 333 项发现，275 通过，58 跳过，0 失败/错误 | 较新本地源码镜像；跳过项需要隔离 DB，不能计为通过 |
| Node 测试 | 11 通过、0 失败 | 本地测试对象；其中 WhatsApp 健康 helper 未出现在当前生产容器 |
| 源码静态检查 | 93 个 Python 文件语法可解析；本地镜像 123 文件哈希测试前后相同 | 未修改这些源码；不证明全量生产验收 |
| 有限秘密扫描 | 165 个本地文件中未命中指定 key/private-key/credentialed-URL 模式 | 有限模式扫描；不是完整历史、日志和主机安全审计 |

证据：[数据库目录](database-catalog.json)、[内部计数与迁移](shadow-metrics.json)、[运行服务](runtime-metadata.json)、[容器源码](collector-runtime.json)、[命名读取](named-read-smoke.json)、[Python 测试](offline-test-summary.json)、[Node 测试](node-tests.log)。

数据库探针使用现有 `assisthub_query`、`assisthub_intelligence` 角色，连接后先建立 REPEATABLE READ / READ ONLY 事务并核对 `transaction_read_only=on`，最终 rollback。连接池拒绝启动参数后，只修改了本地探针的事务设置方式。[PostgreSQL 事务模式说明](https://www.postgresql.org/docs/current/sql-set-transaction.html)。两种角色均拒绝读取 `task_intelligence`、`intelligence_events` 的计数；本包将其记作未知，没有把旧的零值补成当前结果。

## 最重要的矛盾与处理

1. **没有已确认的 canonical 应用 Git checkout。** 9 月 2 日候选 Git 仓库 HEAD 为 `28b1a3a376a382f0319b306c185455f4d843ac50`，但 app/collector/moodle/schema 全未跟踪，且有既有改动。不能从这个 HEAD 创建 worktree 后声称包含当前应用。
2. **生产版本分离。** API 使用 `c768b34d3310f674`；课程发现使用 `b32b23d53bd4af3c`；worker 1/2 和策略发现使用 `59b4a96bda207155`。`current` 只指向最后一个版本，不能代表全部运行组件。
3. **本地较新镜像是可审阅输入，不是统一部署事实。** 与 API 发布目录的 68 个文件可建立哈希对应（其中两个 app 文件映射到镜像的 app/）；与老的发现/worker 发布版本存在差异。
4. **WhatsApp 的本地改进未部署。** 当前容器只有 collector.mjs，其哈希精确匹配 9 月 2 日源码；7 个健康 helper 测试证明的是较新本地实现。不得将测试通过转述为生产已经具备该改进。
5. **“智能层未上线”的旧交接已过时。** 现在有两个生产影子 worker 和定时发现任务，但 canonical tasks 仍为 0，结果仍是候选。
6. **oneshot inactive 不等于故障。** 发现 service 显示 inactive/dead，同时对应 timer active/waiting；不能据此重启或重装。

证据：[文件差异](runtime-local-comparison.json)、[实际源码映射](runtime-source-mapping.json)、[仓库状态与本地检查](local-baseline-evidence.json)。

## 重复上下文基线

所有保留任务：382 份引用 / 52 个唯一 fact_id = 7.3462 倍。按 `(role, scope_key)` 只保留最高 revision：25 个含事实任务，150 份引用 / 52 个唯一 fact_id = 2.8846 倍。课程角色为 106/43；Astra 为 44/44。最常复用的事实在最新范围任务中各出现 5 次。

这是持久队列 payload 的引用统计，包含跨范围复用；它没有测量实际 token 消费、语义冗余、增量窗口或端到端延迟，不能直接当作未来标准语料的 SLO 验收。源码中的课程关联上下文和跨项目输入是待进一步分解的放大来源。原始消息、prompt、结果文本未导出。

## B0 门禁仍缺什么

- B01：建立可复现、受版本控制的应用基线，并记录各运行组件的固定来源。
- B02：58 项隔离 DB 检查及实际运行版本的针对性验证；不在生产运行写入式集成测试。
- B03：`task_intelligence`、`intelligence_events` 当前计数尚无可读证据；不扩大权限。
- B04/B05：源码路径和样本内部 ID 已取得，尚缺逐样本 queue/result 关联闭环及最新 HTML/资产路径证据。
- B07：完整 secrets/history/log scan 和主机权限边界审查。
- B08：原始 Week 6 inline image、正确 DOCX table、身份错绑和依赖消息的经脱敏回归语料。定向文件名搜索找到 Week 1/2 attendance DOCX 和课程材料，但未确认它们是所需 Week 6 原件。
- B09：可复现的全链路延迟、模型调用、token 与事实放大基准；一次 brief HTTP 读取约 1.63 秒不是 DB p95。
- B10：现有 rollback manifest 的内容核对、可用备份与恢复演练；文件存在不能当作恢复成功。
- B11：四次 Astra 子代理因容量失败，两次 ChatGPT Medium 因缺少 `Codex Native2` 连接器失败；均已关闭，当前无后台子代理在运行。
- B12：新鲜 ChatGPT 客户端 Action 验证。
- B13：Hermes 已本机安装且 help 可执行，但 AssistHub job adapter、实际模型与工具授权范围尚未验收。
- B14/B15：历史索引和临时 ledger 已整理，仍需补齐缺失旧计划并由独立审查者核验。

## 本轮 rulings 与下一步

- RL-B0-01：旧资料用于定位，实时运行状态决定基线；不重建工作中的资产。
- RL-B0-02：维护每个 service/container 的独立源码身份，禁止用 `current` 代替全系统版本。
- RL-B0-03：根据新鲜迁移登记，保留 012–020；本轮不分配或创建任何新迁移。
- RL-B0-04：权限拒绝记录为未知；不提权、不授权、不把旧计数当作当前结果。
- RL-B0-05：容量/连接器故障记录为委派不可用；本地只读工作继续，不重建连接器或改 root 配置。
- RL-B0-06：未取得设计批准前，只做调查、验证、报告和设计草案；不创建应用仓库、不构建 R0、不修改公共接口。

当前关键路径：canonical 源码基线 → 原始回归语料/隔离测试/恢复证据 → B0 审核 → R0 设计审批及真实文件实施计划 → 隔离 worktree 实施 → 逐任务/整分支审查 → R0 验收。

待审设计见 [R0 设计草案](../R0_CONTROL_PLANE_DESIGN_FOR_REVIEW.md)。审批设计不会豁免 B0 或授权生产变更。
