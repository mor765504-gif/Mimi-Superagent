# U08 · 习惯偏好与界面设置施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`preferences`；分支：`feat/ui26-u08-preferences`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U08/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

保留主题、字体与布局；将现有三个习惯开关做成持久字段并接各自明确消费者：谷时刷站、评分后收藏/关注、每日主动提议上限。

- 保留浅/深主题、字体选择、宽屏布局、侧栏/抽屉/遮罩交互；刷新后恢复已选展示设置。
- 三个习惯开关持久化：谷时自动刷站、评分过线时收藏/关注自动允许、主动提议一天最多两条。
- 谷时窗口沿原 UI 的 12–14 点、18–次日 9 点，用可信用户/profile 时区判定，关闭后下一次自动刷站不触发。
- 收藏/关注习惯必须由实际来源消费者读取并执行对应动作；本站有用/没用与第三方动作分别记回执。
- 主动提议开启后遵守每日最多两条，关闭后不主动提议；刷新、重启与关再开不能清空当天已用计数。
- 每次设置变更有权威版本；消费者下一次行为报告实际读取版本，重复提交与冲突不覆盖较新配置。
- 直接复用归属：本线没有额外分配的 11 项直接复用包；消费别线能力不改变其 owner。

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `settingsPanel / applyCalm / setLayout / pref / font / theme / roster-toggle / drawer / scrim`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [deploy/hermes/plugins/mimi_memory/provider.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/plugins/mimi_memory/provider.py) | `MimiMemoryProvider.handle_tool_call`；mimi_memory_remember 可保存已授权 shared:preferences 事实；事实存储不证明三个运行开关已有消费者 | main |
| [deploy/mimi-bili/bili_job.py](https://github.com/mor765504-gif/assisthub/blob/e49f38bce1d83c54bb26716f95f362b343be631a/deploy/mimi-bili/bili_job.py) | `load_keywords / main`；读取 interests.yaml.core 和 job-runs 节奏；当前不读取 PREFS 三个布尔 | 独立 bili 分支；不在 main |
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html#L1272) | `settingsPanel / setLayout / theme / font`；浏览器主题、字体与布局本地交互 | main；workshop-panel.html 与已核验源相同 |
| [deploy/mimi-bili/bili_api.py](https://github.com/mor765504-gif/assisthub/blob/e49f38bce1d83c54bb26716f95f362b343be631a/deploy/mimi-bili/bili_api.py) | `client / aid_of / top_comments / post`；已见评论读写；没有可据此认定的收藏/关注实现，相关真实动作由本线补缺 | 独立 bili 分支 |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/preferences/` | 本线专属适配/动作/行为验证 |
| `server/features/preferences/` | 本线专属适配/动作/行为验证 |
| `tests/features/preferences/` | 本线专属适配/动作/行为验证 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U22 拥有 job/例程调度接线，U06 提供内容身份，U24 提供本站评价，U07 提供来源权限。U08 补三习惯真实消费者，不另造调度器或推荐/评分平台。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`core/assisthub_core/preferences.py（拟新增最小配置）`；`实际B站/主动提议消费者`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费/产出 | 主题、FONT、no-roster/no-panel 等展示状态沿现有 UI 钩子持久；不改变原 DOM/主题变量。 | U08 特性；I0 shell 挂载 |
| 产出 | 拟定三个持久布尔：off_peak_browsing_enabled、auto_collect_follow_enabled、proactive_suggestions_enabled；命名随本线契约固定。 | Core 最小配置；U08 |
| 消费/产出 | trusted profile timezone、原 UI 两段谷时窗口；边界 12:00/14:00/18:00/09:00 明确并可固定时钟测试。 | 实际刷站消费者 |
| 消费/产出 | 评分来源/实际阈值与收藏/关注动作对应关系、source/content ID 和动作回执；沿用已有评分规则，缺口最小补齐。 | 实际来源消费者；U06/U24 仅提供各自事实 |
| 消费/产出 | 主动提议启停、每日最多两条、真实提议身份与当日已产出计数；已有消费者持久状态承担计数。 | 实际主动提议消费者；与 U22 调度协作 |
| 产出 | 配置版本、request_key/expected_version、保存回执与消费者生效版本；页面保存不冒充运行时生效。 | 设置页、三类消费者 |

## 6. 必须消除的设计歧义

- UI 初始样例 p1=true、p2=true、p3=false 可作为约定默认值，但有效配置以 Core 回读为准；开关不替代既有来源授权或凭据。
- 浏览器主题/字体/布局可沿现有 localStorage 保存；三个改变自动行为的习惯要持久到实际消费者可读的后端，不能只写 localStorage 或一条记忆。
- bili_job 不读取 PREFS，bili_api 只证明评论相关能力；收藏/关注及其必要消费者是同线缺口，不能用 post 评论冒充收藏。
- “评分过线”先固定实际来源评分字段/阈值；U24 的 up/down/null 不自动等同数值评分。补最小映射与动作，不扩成新推荐系统。

## 7. 可执行施工步骤

### 步骤 1：冻结三个习惯与消费者

逐个写明持久字段、默认值、profile 时区、窗口边界、评分输入/阈值、每日两条口径和读取位置；与 U22/U06/U24 对齐事实来源。
产出检查：每个开关都有明确运行消费点，没有只保存配置的完成定义。

### 步骤 2：保留展示设置并实现持久配置

在本线前端沿原 theme/font/setLayout 钩子保存和恢复展示状态；assisthub companion PR 补最小三开关配置、版本与去重，公共注册交 I0。
产出检查：刷新恢复全部设置；lab 不拥有自动行为权威状态。

### 步骤 3：接谷时刷站与收藏关注

让实际 B站/来源消费者在每次动作前读有效配置；按 profile 时区限谷时刷站，按真实评分和授权决定收藏/关注，记录对应动作回执。
产出检查：关闭后的下一次动作确实变化；收藏/关注不是评论或本站评价的别名。

### 步骤 4：接每日主动提议上限

在既有主动提议消费者接启停与每日两条限制，按可信时区和真实提议身份计数；重试、刷新、重启及关再开保留当天计数。
产出检查：最多两条由实际消费者限制，不靠 UI 灰掉开关或内存计数。

### 步骤 5：验证消费效果并交付

使用固定时钟验证跨午夜/窗口边界，再让三类真实消费者读取保存版本并执行或拒绝下一次对应行为；给 I0 提交共享钩子与组合场景。
产出检查：三开关的保存、重载和下一次实际行为均有证据，缺外部账号明确单列。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | 主题、字体、布局切换后刷新；手机抽屉/遮罩开合。 | 原视觉/交互保留，保存值恢复，功能未重画或被隐藏。 |
| fixture | 谷时窗口四个边界与跨午夜，切换用户时区。 | 使用冻结时区规则；关闭时不产生下一次自动刷站。 |
| fixture | 重复配置请求、并发旧版本写入、消费者仍持旧版本。 | 冲突不覆盖；UI 区分已保存与尚未生效。 |
| 真实应用测试环境 | 保存三开关并重启配置消费者。 | Core 回读保持，实际消费者读取相同有效版本。 |
| 真实应用测试环境 | 谷时开/关，评分上下阈值与收藏关注开/关。 | 实际消费入口按配置决定动作；不以本站评价/评论替代收藏关注。 |
| 真实应用测试环境 | 同日连续请求三条主动提议，再关/开并刷新。 | 最多产出两条，关再开不清计数，关闭时不产生提议；次日按时区恢复额度。 |
| 外部 live | 在授权测试来源执行代表性收藏/关注与主动提议。 | 第三方动作/提议回执与配置一致；无凭据只阻塞该 live 节点，不算三习惯已完成。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/preferences -p 'test_*.py'
npx playwright test tests/features/preferences
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | 三个字段、时区、默认值、评分输入和实际消费者契约明确即可；用固定时钟/来源 fixture 并行。 |
| `integration_requires` | 同线 Core 配置、实际 B站/主动提议消费者及缺失动作可用；U07 来源绑定，U22 调度钩子和 U06 内容身份可接。 |
| `acceptance_requires` | 隔离持久配置与可调用的三类真实消费者；B站独立候选/实际账号决定相关外部 live，未绑定消费者不得报本线完成。 |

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
