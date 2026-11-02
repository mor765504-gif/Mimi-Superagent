# 网关 / Harness 原生调度 v1：候选实现与验收记录

2026-11-02（Asia/Shanghai）。状态：**真实 DS 调度原型已按下述范围实跑；B 的声明结果条件未通过。网关现已部署，部署后范围见[部署记录](mimi-orchestration-v1-deployment.md)**。本报告不更新原 D0.3 的接受范围，也不把候选代码或模拟 provider 当作上线证明。

## 基线与结果

设计与接口保持 [research-agent-v2 d3d45aa6 的冻结 v1](https://github.com/mor765504-gif/research-agent-v2/blob/d3d45aa6f92926e1bfbc91d5e4a1eb1de9e9d015/docs/plans/2026-11-02-vnext-next-round/GATEWAY_HARNESS_DESIGN.md)及[实现合同](https://github.com/mor765504-gif/research-agent-v2/blob/d3d45aa6f92926e1bfbc91d5e4a1eb1de9e9d015/docs/plans/2026-11-02-vnext-next-round/CONTRACT_IDENTITY_CAPABILITIES.md)。AssistHub 起点为 `52cc5cdc331c1d64bf7a500d9e6f1d2bba93ecd2`，真实上游源码固定 Hermes `c07501ec411b5364e5b12b7258c25a6a4c758545`。这是源码基线，不是 VPS 部署版本。

代码测试基线：[89fd38af785e9c748dcfedfe04d848c250be13e8](https://github.com/mor765504-gif/assisthub/commit/89fd38af785e9c748dcfedfe04d848c250be13e8)。最终集成检查由协调者在冻结文件上执行：**69 PASS、零 skipped，34.01 秒**；随后只增加本报告和 NEXT 文档，不改变该产品测试基线。

实现位于 `deploy/hermes/plugins/mimi_orchestration/`，通过四个专属 patch 接到原有 schema、原生委派、请求/工具边界和网关生命周期。六个 C0 控制方法和五个 Harness 方法保持冻结合同。唯一语义 C0、单调度 writer、Core 权限/事实/业务接口均保留；没有用工程 CLI 代替产品原生会话，也没有新开服务或第二业务数据库。

## 实现行为

- 接单、幂等映射和待执行动作先持久提交；容量满保持排队。就绪任务按依赖和实际资源继续推进，不等待主对话或通知交付。
- 原生启动按同 attempt 绑定，响应未知先查询。writer 接续仍接收当前有效旧 attempt 的结果；旧 writer 在执行动作边界被拒。
- 逻辑输入与投递分开；必要修改在首个或后续实际请求前持久补齐，最终请求与后续响应提供独立证据。修改后的旧依据工具不再开始；已发生动作仍保留事实。
- 原始结果先保留，当前投影依据 attempt、要求/依赖版本和具名结果条件判定；结果可用、验证满足、原生安静、通知交付分别记账。
- 停止请求丢失时保留相同 stop_id 重投；未得到 quiet 证据不释放资源。未消费输入的明确跟进只在原执行安静后进行，具名验证失败不会自动重跑整个任务。
- 网关配置默认不启用新入口；安装和接单/排空回滚方式见[插件 README](../../deploy/hermes/plugins/mimi_orchestration/README.md)。

## 独立技术复盘

工程实现、独立发现与修复分阶段记录。A 原实现由无头 Astra 完成，另一 Astra 先只读复核再接手 A 修复；C 的作者随后独立复验 A/B，I 负责实际原生组合。没有把作者自测称作独立验收。

| 复现问题 | 修复与检查 |
|---|---|
| stop 请求发送前超时后被标为 DONE，物理执行可能无限继续 | 相同 stop_id 持久重投至 quiet；覆盖丢请求、丢响应、INFLIGHT 恢复与资源保留 |
| INFLIGHT 提交后、真正原生调用前 writer 被接替 | 在实际动作调用轮重查 writer；A→B 持久准入间无事件循环让出，旧 writer 启动数为零 |
| 真实 SessionDB 使用非重入 Lock，Store 嵌套读写自锁 | Store 保留底层宿主 mutex，封装本线程嵌套；B 共享宿主锁，原生事件投影在释放 native lock 后执行 |
| 首次启动前已保存的必要修改未投递就开始请求 | C 在首请求前按稳定 ID 持久补齐必要输入；缺失/写失败阻止请求，A 保留早到证据并补投影 |
| 未消费结果结束后 OPEN 无原因、永不推进 | 明确 WAIT_INPUT/修复原因；quiet 后受限输入移交；原反例现 generation=1 即 SATISFIED，无需重跑 |
| 冷恢复历史 started 回放覆写 UNKNOWN 的当前对账状态 | 保留历史事实与当前对账结论的区别；不得因旧 started 报当前存活，资源保留直至 quiet |

冷恢复的原生工厂、profile 身份和结果库路由由独立 reviewer 定位并复核；原身份重新计算并经当前 ACL 检查，按 profile 读取会话和原生回执，恢复构造使用局部 runner 防止 service tier 串用。回执查询不重建模型、不读取凭据；缺回执仍 UNKNOWN，不创建新 attempt。最终实测范围见下一节。全部原始故障保留在本轮私有工程日志，本报告仅发布必要脱敏结论。

## 验证边界

实际 GatewayRunner、SessionDB、AIAgent、child 构建、原生 async registry、请求/响应 hooks 用于隔离组合测试；provider 网络方法使用明确的确定性 fixture。测试通过控制入口提交计划，因此**不证明真实秘秘模型自主规划，也不证明真实模型理解修改或六条真实任务全链完成**。

已观察的隔离轨迹：A/B 原生并行；运行中新任务 D 持久排队；修改进入 A 后续请求；A 有效完成后 C 自动开始而 B 仍在执行；单项注入 provider 错误不阻止独立任务；同宿主 writer 接续不重复启动；旧回执重放不覆盖当前结果。独立进程崩溃/重启后，已接单待执行 G 无需新用户轮即启动并 SATISFIED；未知旧 H 保持 generation=1、quiet=false、RECONCILING，不重派。原生事实重放不会把该 UNKNOWN 当前状态伪装成 RUNNING。

最终组合复跑（解释器包含固定 Hermes 依赖；两个源码路径分别指向原始固定源码和应用八个补丁的隔离副本）：

```sh
HERMES_SOURCE=/path/to/hermes-c07501ec \
HERMES_PATCHED_ROOT=/path/to/hermes-patched \
python -m pytest -q deploy/hermes/plugins/mimi_orchestration/tests \
  deploy/hermes/test_patch_hermes_orchestration_{schema,native,input,gateway}.py
```

工具注册测试同时核对完整节点/依赖/结果条件 schema；省略 result_gate 仍遵守默认 result_verified。新测试全部在本轮正式 Python 3.11 隔离环境通过，不代表未运行的外部业务或生产检查。

兼容性检查：既有 delegation、Core readonly ACL、session profile、memory prompt 四个脚本和四个新脚本，对真实固定源码按序连续应用两遍通过。Core ACL/session profile 回归为 12 PASS、1 Linux 实内核检查在 macOS 跳过。旧 delegation 套件为 17 PASS、1 FAIL：历史断言固定原生 suite 有 3 项，当前固定源码实际有 4 项；原始 main 在相同源码上同样失败。此基线差异未改写为通过，也未修改无关已验收业务。

## 运行模型纠正与真实 DS 原型

用户明确：**Astra 用于工程施工、协调与复核；调度原型沿用秘秘现有 DS 模型跑通。** 原先将 Astra/Codex 调用当作产品验收前置，是本轮总控对“全用 Astra”范围的错误扩展，现已取消该前置。六个控制方法、五个 Harness 方法与默认行为不变。

此前 Mac 隔离探测的连接错误/403 只描述该环境；旧探测还绕过部分原生 client headers/stream 组装，不能证明真实秘秘通道不可用。随后服务器核实了 Codex 凭据池登录存在、access token 过期；原生续期的底层结果是 ConnectError、未收到 HTTP 响应、relogin_required=false，不是已证明授权失效。这条诊断支线已停止，不要求用户新建 API Key、重登或更换网络才能推进 DS 原型。

当前真实原型使用服务器现有 DS 主模型及 DS 原生委派配置，建立独立 home、锁目录、状态库和临时工作目录；只在隔离实例设置容量 2 以验证并行和满载排队，不改生产服务或模型。初始计划、运行中修改和新增任务须由真实用户测试消息进入原生网关，让 DS 秘秘自行调用控制方法；测试驱动可以读取状态和控制临时任务等待标记，不能直接提交任务或预制模型回复。

**真实 DS 最小闭环已实际通过。** [服务器运行 41448215659](https://github.com/mor765504-gif/assisthub/actions/runs/41448215659)运行源码为 [ops 提交 7afe96d5](https://github.com/mor765504-gif/assisthub/commit/7afe96d5c983e07c70983954e9e18480cef296a2)。一条具名测试 MessageEvent 经真实 GatewayRunner/TurnRunner 进入 DS 秘秘；DS C0 自行调用控制工具创建 A→C，A 结果验证后网关自动启动 C，两项均 generation=1、SATISFIED。驱动未直接调用调度命令、未 mock provider、未预制模型回复；实际子模型记录为 `deepseek/deepseek-v4.1-flash`，主模型配置为既有 `deepseek-official/deepseek-flash`。

测试驱动计时 31.971 秒到成功、32.012 秒到正常退出；该时间不包含此前工程排查、准备、上传、源代码复制等时间，不能用它改写用户经历的总耗时。此前错误转向 Astra/Codex 支线导致的延误属于执行安排问题。

[脱敏真实事件轨迹](2026-11-02-mimi-ds-minimal-trace.json)保留：18.408 秒主会话返回时 A 已 RUNNING、C 为 WAIT_DEPENDENCY；随后 A/C 均 SATISFIED，`C_automatic_after_A=true`。实际服务器源码 Git HEAD 未能读出，记录为 UNKNOWN；四个版本化补丁锚点实际检查通过，不能冒称部署源码正好是研究 pin。

此结果仅接受**真实 DS 接单→原生 A 执行→有效结果入账→C 自动续派→结果收取**这一最小范围；没有把它扩大为运行中修改、并行满载、故障恢复和六场景全部通过，亦未部署生产。原 69 项结果继续只代表 provider-fixture 隔离检查，其测试基线不变。

## 真实 DS 差量：调度机制与结果质量分开记录

[差量运行 41454551116](https://github.com/mor765504-gif/assisthub/actions/runs/41454551116)执行 [dfc14485](https://github.com/mor765504-gif/assisthub/commit/dfc144852375bd9f26e8c4b304f3466b5f12fb4a)，主模型和原生子模型仍是现有 DS，没有模型替身。驱动仅发送两条测试消息和释放临时工作目录中的等待标记，没有直接调用调度命令。

初始真实 DS C0 创建 A/B；第二条消息由 DS C0 新增 D、修改 A 到 revision 2、首次创建明确依赖 A2 的 C。没有偷偷重绑旧 C(A1)，不宣称已经实现无 C0 决策的固定依赖版本升级。

[脱敏差量轨迹](2026-11-02-mimi-ds-delta-trace.json)证明：A/B 原生并发；D 满载时 WAIT_RESOURCE；A 的修改有 request_included 与 step_observed 关联且新结果被验证；A/D/C 均 SATISFIED；C 在 B 仍在执行时自动启动。writer 接续时原 B 的 attempt/native_ref 保持。

**该次四任务全部通过的断言失败，原 run 保持 FAIL。** B 结束后为 TERMINAL / OPEN / WAIT_INPUT，因此驱动在 four_real_results 条件到期时失败。总计 197.932 秒包含等待该未通过条件的时间；不会删去该等待或把它改写为成功。

随后仅执行[只读回执检查 41459142607](https://github.com/mor765504-gif/assisthub/actions/runs/41459142607)，没有再次调用模型或重新派工。[B 回读摘要](2026-11-02-mimi-ds-B-readback.json)给出：

- B 总 attempt 数为 1，generation=1，launch_epoch=1、reconciled_epoch=2；原回执在新 writer 被有效接收，result.valid=true，quiet=true，资源得到原生安静证据。
- 2 次请求均有对应 step；native result.status=completed、exit_reason=completed，verification_error=null。
- B 回复长 551 字，包含要求的字符串，但 exact 与 trim-equal 均不相等；固定 native_summary_equals 条件未满足，所以 verified=false、repair_kind=result_verification_failed。
- 实际持久事件顺序确认 C.execution_started 早于 B.execution_finished。

**接受范围：真实 DS 规划接单、原生并行、动态排队、修改实际消费、结果驱动续派、同次在途执行的 writer 接续与原回执收取。B 的输出质量不通过，不能把“调度机制按设计工作”扩张成“四个结果全部通过”。** 保留严格验证器，不修改原结果，不重跑已通过最小链或整套检查。真实 DS 整宿主冷崩溃恢复、外部通知交付和生产部署仍未在本次记录中验收；原 fixture 冷恢复证据保持其原范围。

## 工程编排与交付

三条独立施工线 A/B/C，加一个 I 集成 owner，职责协调与产品唯一 C0 分开。全部新 worker/reviewer 明确选用 Astra。原机器 `~/.control-plane/VNEXT_RULES.md` 与正式 dispatcher 未迁移；本轮在隔离目录适配历史 dispatcher，四个 CLI 的日志均观察到 gpt-6-astra。C 启动两次路由失败，B/I 后续连接中断；确认原执行停止后转交平台 Astra，保留同一工作树、写集与事实。该偏差不宣称正式 vNext 控制平面已恢复。

未改原 D0.3 运行账本、预算、既有接受报告或研究 PR #31。工程原始日志、会话、数据库和凭据不进入 Git。GitHub 候选发布不等于合并或部署；远端提交与 PR 状态由协调者另行核实。

回滚关闭新接单，保留已接任务原生对账/收取至安静，再退出 runtime；保留所有追加表、输入与原始回执。不能仅回退代码就重放 UNKNOWN 工作。
