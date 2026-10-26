# U07 · 连接健康与连接操作施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`connections`；分支：`feat/ui26-u07-connections`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U07/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

将五类连接按钮映射至各来源真实可用的认证/绑定/启停操作；分开展示 configured、healthy、enabled、full_ready。维护统一浏览器到可信宿主入口、认证与错误回执。

- 保留企业微信、Zotero、B站小号、Gmail、日历五类连接按钮；每类走实际认证、绑定或启停路径并回读。
- 分别展示 configured、healthy、enabled 和 full_ready；有效配置不自动表示授权可用，健康探针也不自动授予写权限。
- 失败、过期观察、授权缺失和暂不可用保留明确原因及来源时间；按钮可引导真实修复，不能仅翻转本地 on。
- 输出可信 owner/profile/session 与来源绑定给其他线；浏览器名称、payload 中的 owner/凭据字段都不能自行授权。
- 来源停用/解绑按实际宿主语义执行；新动作按最新权限判定，不伪称已撤销其他渠道或第三方账号授权。
- 直接复用归属：本线没有额外分配的 11 项直接复用包；消费别线能力不改变其 owner。

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `settingsPanel / renderPanel / settings / connect`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [core/assisthub_core/tools/source_health.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/tools/source_health.py) | `COMPONENT_TO_SOURCE / resolve_source / build_source_health`；按观察 source/旧组件映射聚合 color/freshness/reason；默认已知源为 whatsapp/moodle/attendance，五类 UI 源须逐项绑定 | main |
| [deploy/mimi_cli/capabilities.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/mimi_cli/capabilities.py) | `capability_state_list`；配置/声明/绑定/consumer/activation/full_ready 投影；不加载凭据或消费者，不是 connect/disconnect 接口 | main |
| [tools/dash-gateway/dash_gateway.py](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/tools/dash-gateway/dash_gateway.py) | `Gateway / GatewayHandler / load_routes`；现有路由/身份部分可复用；POST 许可和响应缓冲不满足通用聊天流式透传 | UI 固定源 |
| [deploy/hermes/patch_hermes_session_profile.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/patch_hermes_session_profile.py) | `patched_source`；可信 runtime_profile / SessionIdentity 接点；不是浏览器登录 API | Core 固定 main 来源 |
| [deploy/mimi-bili/bili_api.py](https://github.com/mor765504-gif/assisthub/blob/e49f38bce1d83c54bb26716f95f362b343be631a/deploy/mimi-bili/bili_api.py) | `client`；读取既有 CookieStore；外置 video-analysis/state 需真实宿主配置 | 独立 bili 分支；不在固定 main |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/connections/` | 本线专属适配/动作/行为验证 |
| `server/features/connections/` | 本线专属适配/动作/行为验证 |
| `tests/features/connections/` | 本线专属适配/动作/行为验证 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U07 在 server/features/connections 内提供身份/来源适配；I0 独占 server/auth 和公共挂载。U01 唯一拥有 Hermes SSE/发送；U07 不实现第二套聊天传输。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`deploy/mimi_cli/`；`adapters/各来源现有认证绑定入口`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费/产出 | 可信身份上下文：owner/profile、允许 session/seat/source、现有权限结论；敏感凭据仅服务端持有。 | U07 提供，I0 挂载，全部真实读写线消费 |
| 产出 | SourceStatus 分别携带 configured、healthy/观察色、enabled、full_ready、last_verified/freshness/reason。 | 五类来源 UI 及各消费者 |
| 消费/产出 | 企业微信：复用实际入口/profile/渠道绑定；连接或停用之后回读该入口状态。 | 既有 WeCom 宿主；缺浏览器适配由本线补 |
| 消费/产出 | Zotero：绑定实际文献库读取入口，保持只读承诺；连接成功须证明绑定库可读。 | 既有 Zotero 来源；不新增文献写权限 |
| 消费/产出 | B站：现有 CookieStore/外置应用的有效账号绑定与 job 启停事实，区分无凭据/过期/未启用。 | 既有 bili 宿主；U06/U08 消费 |
| 消费/产出 | Gmail：按实际账户认证/绑定与读取权限回读；不可用时保留真实拒绝原因。 | 现有 Google 来源入口 |
| 消费/产出 | 日历：绑定目标账户/日历及相应操作权限；与 Gmail 状态分开，即使共用授权材料。 | 现有 gcal 来源；U03 消费 |
| 产出 | 逐源动作描述、request_key/版本前置条件（已有者沿用）、实际回执/回读；不存在统一接口时不伪造。 | 本线 companion PR；I0 共享注册 |

## 6. 必须消除的设计歧义

- source_health 的默认旧映射只列 whatsapp/moodle/attendance，显式 row.source 可扩展；它不证明五类 UI 来源已有探针。必须逐源接观察或显示 coverage gap。
- capability_state_list 主要描述声明/安装与激活边界，不加载凭据或消费者；其中 full_ready 不可直接当某个账号“已连接”。
- 旧 dashboard gateway 会缓冲响应且限制 POST；本线只复用可用身份/路由部分，流式语义交 U01、公共挂载交 I0，保留现有专用 ingress 隔离。
- 没有现成 connect/disconnect 时，按来源补最小认证/绑定适配；缺凭据是相关 live 验收受阻，不删除按钮、不把功能缩成只读健康页。

## 7. 可执行施工步骤

### 步骤 1：逐源列出真实操作

为五类来源列出实际认证入口/绑定对象、启停或解绑命令、权限要求、回读和观察来源；只查对应代码，未有操作入口的项目列入同线 companion 差量。
产出检查：五个按钮各有真实目标与回执定义；没有虚构统一 /connect 路由。

### 步骤 2：实现可信绑定适配

在本线服务目录复用现有 host/profile 机制，产出 I0 可挂载的身份/来源适配；凭据留宿主，阻止用户字段覆盖 owner/profile/session 权限。
产出检查：所有下游得到同一个可信身份来源；U01 流式接入不经错误缓冲路径。

### 步骤 3：接状态和真实按钮

保留 CONNECT 五类 UI，映射配置、授权、健康、启用与可执行状态；操作后重新查询来源，失败展示具体原因和下一动作。
产出检查：本地 on 不能决定成功，过期绿色被真实状态取代。

### 步骤 4：补齐逐源缺口

在 assisthub 对应现有来源目录补完成这五种操作必需的最小绑定/回读；新增注册交 I0。Zotero 保持只读，Gmail/日历分别绑定。
产出检查：五类承诺均有实现路径；外部授权缺失单独记环境阻塞。

### 步骤 5：验证五类操作并交付

用同契约 fixture 覆盖状态，再在隔离真实应用中逐源连接/停用和回读；给其他线提供身份/错误样例和 I0 挂载说明。
产出检查：每类动作有实际结果或具体未验收条件，未以健康页替代连接功能。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | configured=true 但授权失效；healthy 观察过期；enabled=false。 | 三个事实不合并；full_ready 有依据，coverage gap 明示。 |
| fixture | 浏览器伪造 owner/profile/source 权限或重复提交。 | 宿主绑定不被覆盖；动作不重复生效，不显示假成功。 |
| 真实应用测试环境 | 企业微信绑定/停用后回读测试入口。 | profile/渠道与实际可用性一致；不影响其他已绑定入口。 |
| 真实应用测试环境 | Zotero 连接后读取选定测试库。 | 库身份正确、只读权限保留；不可读即失败而非已连接。 |
| 真实应用测试环境 | B站绑定/启停后读取来源与消费者状态。 | 账号绑定、配置、启用和健康分别可回读。 |
| 真实应用测试环境 | Gmail 与日历分别完成连接动作。 | 账户/目标日历正确，二者不会因共用凭据互相假报已连接。 |
| 真实应用测试环境 | 将可信上下文接 U01 和一个 Core 写动作。 | 真实权限拒绝/成功可追溯；stream 数据不被 gateway 全量缓冲。 |
| 外部 live | 五类来源各在具备相应授权时确认真实绑定/回读。 | 逐源记录证据；缺凭据明确该源未验收，继续完成其他就绪来源。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/connections -p 'test_*.py'
npx playwright test tests/features/connections
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | 身份、SourceStatus、逐源动作/回执契约可冻结即可；来源未登录不阻塞 UI/adapter fixture。 |
| `integration_requires` | 五类来源实际操作提供者或同线最小补齐可用；I0 挂载公共认证，U01 负责流式语义。 |
| `acceptance_requires` | 逐来源真实测试账号/配置、有效观察和授权；五类承诺逐项回读，缺凭据仅约束该来源 live 节点。 |

- 其他前端页面未 `ACCEPTED` 不等于后端不可调用；冻结契约和 fixture 足够即可开始本线施工。
- 只阻塞缺少真实提供者的接线/验收节点。相同根因两轮没有新证据时报告最小解除条件，其余就绪工作继续。

## 10. 交付条件与结束标准

- 本节是后续功能交付标准；当前指导 PR 不勾选、不宣称功能完成。
- 上述承诺交互和分配的直接复用接线可在真实应用入口操作，刷新与回读符合权威状态。
- 必要 companion PR 与实际使用 head 已关联；保留原修复 owner 和已有可复用证据。
- 每份回执记录候选 SHA、环境层级、实际命令、expected / actual / evidence 和未验证边界；未执行验收不写 PASS。
- 完成本线及直接受影响检查，保留既有必需 CI；一次有范围审查集中返回问题，修复后仅检查差量和受影响路径。
- 不以禁用/隐藏承诺按钮、只读替代写动作、吞异常、skip 或弱化断言换取完成。
- 回退有意义提交；持久数据走兼容回退，已产生外部效果依据真实取消/补偿回执处理。
- 向 C0/I0 交付代码、接线需求、必要组合场景、证据位置和具体未验证部分；原完成定义满足后停止扩展。
