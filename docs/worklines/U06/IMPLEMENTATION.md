# U06 · Feed 来源与内容详情施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`mimi_feed_source`；分支：`feat/ui26-u06-mimi_feed_source`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U06/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

统一 AI 日报与 B站来源到 content_id、标题、原链接、作者/时间、摘要和要点；保留详情及“发到对话”，不把内容评价当 B站动作。

- 保留 Feed 列表、详情、返回、原来源打开和“发到对话”，统一 AI 日报与 B站内容的展示字段。
- 同一来源条目反复同步、标题修订或排序变化仍使用稳定 content_id；不同来源不会因相同标题误合并。
- 详情显示标题、原链接、作者/发布时间、摘要和要点；来源未提供的字段明示缺失，不捏造作者或时间。
- “发到对话”通过 U01 的真实发送入口带内容 ID 与来源引用，历史回读可追溯原内容。
- 抓取失败可展示带时间的旧缓存，但不宣称新鲜；本站已读/评价由 U24 负责，不自动当第三方点赞。
- 直接复用归属：本线没有额外分配的 11 项直接复用包；消费别线能力不改变其 owner。

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `todayHTML / mimiPanel / renderPanel / feed / share`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [deploy/mimi-bili/bili_job.py](https://github.com/mor765504-gif/assisthub/blob/e49f38bce1d83c54bb26716f95f362b343be631a/deploy/mimi-bili/bili_job.py) | `load_keywords / next_slice / sections / quote_from / main`；digest Markdown、reports.md、comments.jsonl；无统一 Feed HTTP | 独立 bili 分支；不在 main |
| [deploy/mimi-bili/bili_api.py](https://github.com/mor765504-gif/assisthub/blob/e49f38bce1d83c54bb26716f95f362b343be631a/deploy/mimi-bili/bili_api.py) | `client / aid_of / top_comments / post`；实际为 B站登录客户端、视频 aid 与评论读写；不是完整 Feed 或收藏/关注接口 | 独立 bili 分支；不在 main |
| [adapters/ai_daily/feed.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/ai_daily/feed.py) | `parse_issue / parse_feed`；main RSS issue → date/link/sections/items | main |
| [adapters/ai_daily/mcp_server.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/ai_daily/mcp_server.py) | `Source.issues / get_ai_daily / search_ai_daily / handle_message`；已有 AI 日报读取与搜索工具；Source 使用缓存 | main |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/mimi_feed_source/` | 本线专属适配/动作/行为验证 |
| `server/features/mimi_feed_source/` | 本线专属适配/动作/行为验证 |
| `tests/features/mimi_feed_source/` | 本线专属适配/动作/行为验证 |
| `web/shared/feed/content.js` | U06 唯一维护 content.js 的稳定内容身份、详情展示和来源投影。 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U24 拥有 Feed read/rating 状态，U08 拥有自动行为偏好消费者，U01 拥有会话发送，U09 拥有通用素材引用；本线不接管这些权威。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`adapters/ai_daily/`；`deploy/mimi-bili/（稳定内容投影）`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费 | RSS issue/date/link/sections/items 与 B站 digest 中原 URL、标题、作者及实际采集时间。 | ai_daily / 既有 bili 候选 |
| 产出 | FeedItem：稳定 content_id、来源 namespace/native key、原 URL、标题、可选作者/发布时间、摘要/要点。 | U03/U12/U24/U08 |
| 产出 | content_id 规则优先使用来源原生 ID 或核验后的稳定来源键；排序/抓取时刻/标题不充当身份。 | content.js + 同线后端投影 |
| 产出 | 来源 provenance、fetched_at/as_of、缓存新鲜度与 unavailable/unknown；缺字段保留未知。 | 列表、详情、U03 摘要 |
| 产出 | 发到对话输入含 content_id 与来源引用；发送回执保留原生 session/message/run 身份。 | U01 |
| 消费 | U24 的已读/评价回执只按同一 content_id 装饰；U08 的实际第三方动作另有政策与回执。 | U24/U08，禁止隐式混写 |

## 6. 必须消除的设计歧义

- B站实现来自 e49f38bce1d83c54bb26716f95f362b343be631a 独立分支，依赖外置 video-analysis 应用和宿主配置；不能把它宣称为当前 main 已有统一 Feed HTTP。
- bili_job.main 包含评论写操作。读取 Feed 应复用既有 digest/reports 或真正只读的来源路径，不能把启动整个 job 当只读内容查询。
- bili_api 现有符号 client/aid_of/top_comments/post 不证明收藏/关注或本站评价已实现；后两者分别由 U08/U24 负责。
- 稳定 ID 不按标题、数组下标或同步时间生成；缺原生 ID 的来源在本线后端固定最小来源键规则并验证碰撞，lab 不存另一套内容状态权威。

## 7. 可执行施工步骤

### 步骤 1：冻结内容身份和来源字段

从已缓存 RSS/B站产物提取真实字段，确定 content_id、来源键和未知字段规则；给 U24/U03/U08 提供重复同步、标题变化与缺源 fixture。
产出检查：同一条目稳定，不同来源可区分；下游可在本线真实接入前开工。

### 步骤 2：复用来源读取与必要投影

接 AI daily get/search，接 B站现有内容产物或只读来源；仅在 assisthub 同线 PR 补稳定内容投影和浏览器所需最小读口。
产出检查：读列表不触发评论等外部动作，来源分支与宿主条件明确。

### 步骤 3：接列表和详情 UI

保留 todayHTML/mimiPanel 的 Feed 布局、要点、来源与返回；以稳定 content_id 查详情，过期缓存明确来源时间，不拼造缺失信息。
产出检查：点击与返回显示同一内容，真实模式没有用 FEED 样例补成功。

### 步骤 4：接真实发送与跨线状态

“发到对话”调用 U01，携带内容与来源引用；U24 按同一 ID 接已读/评价，U08 消费实际来源动作条件，彼此不复制数据。
产出检查：历史中能定位原内容；本站评价不会隐式调用 B站点赞/评论。

### 步骤 5：验证重复同步与交付

跑真实列表/详情/发送路径、重复同步、标题变化、断源旧缓存和身份隔离；交付来源 head、ID 规则及与 U24 的组合样例。
产出检查：原链接/引用可追溯，真实抓取未执行部分单列，无假新鲜状态。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | 同一来源重复同步、改标题、换排序；另一来源同名条目。 | 原条目 ID 不变，不同来源不碰撞，详情仍可定位。 |
| fixture | 源失败、缓存过期、缺作者或发布时间。 | 显示真实时间/缺失/不可用，旧内容不冒充新抓取。 |
| fixture | 详情的原链接、返回与“发到对话”。 | 真实 action 含 content_id/provenance，取消/错误不生成成功消息。 |
| 真实应用测试环境 | 通过适配读取实际 AI daily/B站受控产物，重载列表。 | 数据来自真实解析器/adapter，稳定 ID 与来源元数据一致。 |
| 真实应用测试环境 | 从详情发送到选定 Hermes 会话，再读取消息历史。 | 原生消息引用保留来源；不会发送到其他会话。 |
| 真实应用测试环境 | 与 U24 组合已读/评价，再同步同一条目。 | 状态仍绑定同一 content_id；内容源刷新不重置或复制用户状态。 |
| 外部 live | 读取授权来源的最新内容；B站使用可运行候选与有效宿主绑定。 | 记录来源、抓取时间与真实失败原因；Feed 查询不触发完整 job 的评论外发。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/mimi_feed_source -p 'test_*.py'
npx playwright test tests/features/mimi_feed_source
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | content_id、FeedItem、provenance 契约固定后即可用缓存 fixture 开工，不等外部来源登录。 |
| `integration_requires` | 启用的 ai_daily/B站实际读取提供者、同线稳定投影、U01 发送与 U07 来源绑定可用；U24 只需共同 ID 契约。 |
| `acceptance_requires` | 受控真实来源产物与 Hermes 测试会话；外部最新抓取需实际来源配置/授权，B站必须显式选定运行版本。 |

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
