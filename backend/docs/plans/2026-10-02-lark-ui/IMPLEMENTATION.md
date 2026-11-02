# 秘秘 Lark UI Implementation Plan

日期：2026-10-03。U0–U4 CODE_VERIFIED；主线修复 `73b2368c` / PR #161，VPS精确发布 `fc5476ae` 已部署，68项受影响/安装后E2E通过。桌面主要交互、动态进度更新与重启恢复已实测，禁用文字Light/Dark通过；来源导航及真实失败进度仍有缺口，手机延期。完整U5未通过，当前结果、固定基线和回滚见[唯一交付记录](../../evidence/2026-10-02-lark-ui-delivery.md)。

> For agentic workers: after the user approves this plan, execute it task by task; use `superpowers:executing-plans` when available. This document is not an execution receipt.

**Goal:** 将用户提供的视觉规范落实为结果卡、工具进度卡、普通回复和系统提示，不改变现行业务与权限。

**Architecture:** 在现有 Hermes Feishu 适配器内增加受约束的语义结果渲染与选择状态，复用现有发送、更新和入站路径；不建第二套消息服务。

**Tech stack:** 仓库现有 Python、unittest、Hermes patch、lark_oapi；目标卡片格式按原稿 JSON 2.0。上游扩展点、字段及版本兼容性由 U0 核实，不以本计划代替 API 文档或源码。

**Spec:** [VISUAL_SPEC.md](VISUAL_SPEC.md) 保留用户原稿，视觉与交互以它为准。本文件是新增工程提案，不是用户原话；启动及授权见 [CONTROL.md](CONTROL.md)。

## 全局边界

- 原稿颜色、字号、圆角、间距、文案及 §7 降级表不重新设计；适配器字段须有对应版本依据，不能把 CSS 属性直接塞进 Card JSON。
- 改动归 secretary；一个共享代码区同时只有一个主要写入者。新文件名是建议落点，不表示已经存在。
- 不改 Core 业务状态/审批、运行时模型分工、人物卡、学校边界、SRE 权限、VPN、数据库；不重启或升级 Hermes 来绕开 UI 问题。
- 既有专用批准卡保留原语义；定时健康卡、AI 日报等专用输出不自动纳入本次重做。其他 profile 的公共代码必须回归隔离性。
- 一轮最多一张进度卡加一条结果，只有第一条引用用户。内部结构、工具回执和过程零碎话不另发；不新增模型润色调用。
- 统计、颜色映射、目标会话、回执和交互状态由代码管理。模型不得决定可信 chat/user/turn、权限或任意 Card JSON。
- 默认保持旧行为；测试卡只能发独立测试群。代码、真机、用户接受、生产启用四种状态分开记录。

## 1. 已核实的仓库起点

设计读取基线：`371972892012bec7d1dcc0dc20faaa674bfef935`。本次补齐交接的基线：`c25fd1188199a6c4db250cc52df4b7979e4ad3a4`。施工仍用启动时最新 main，只比较相关后续变化，不 reset、不覆盖新工作。

已读取：
- `deploy/hermes/feishu_task_cards.py`：`build_card`、`Turn`、`send_progress`、`stop_progress`；已有步骤累计、品牌图标、同一 message 更新和锁，旧视觉使用彩色 header。
- `deploy/hermes/patch_hermes_feishu_task_cards.py`：当前补丁目标为 `gateway/run_turn.py` 与 `plugins/platforms/feishu/adapter.py`，安装模块名为 `assisthub_task_cards.py`；支持 `--check` 和源代码漂移拒绝。
- `deploy/hermes/test_feishu_task_cards.py`：已有行为测试和旧 header 断言。只替换失效视觉断言，不删除步骤累计、图标降级和 patch 保障。

上述是仓库源码事实，不是生产当前版本或真机效果证明。实际待补丁的 Hermes 源码在 U0 核实。

## 2. 最小实现结构

| 路径 | 职责 |
|---|---|
| 新 `deploy/hermes/feishu_card_style.py` | 原稿深浅色令牌、稳定小方块颜色、少量无状态公共构件 |
| 新 `deploy/hermes/feishu_result_cards.py` | 语义结果校验、统计、分组、折叠、纯 JSON 渲染 |
| 改现有 `deploy/hermes/feishu_task_cards.py` | 使用共享样式重做进度，保留现有传输与步骤历史；旧渲染保留供 legacy 路径使用 |
| 新 `deploy/hermes/feishu_ui_delivery.py` | 本轮结果暂存/消费、消息去重、选择状态与原生入站接线；不执行业务动作 |
| 新 `deploy/hermes/patch_hermes_feishu_ui.py` | 安装与窄范围 glue；check、幂等、漂移拒绝及失败恢复 |
| 对应 `deploy/hermes/test_feishu_*.py`、`test_patch_hermes_feishu_ui.py` | 离线定向测试，复用当前 unittest 方式 |

若 U0 找到等价现有模块，复用并在交付说明记录实际路径，不为凑齐上述文件新建抽象层。

内部语义契约，非上游 API 声明：

```text
ResultView: conclusion, groups[], question?, buttons[]?, detail_document_url?
Group: id, title?, rows[]
Row: id, title, subtitle?, tile?, status_class, status_text, source_url?
Button: id, label, kind(primary|secondary|danger)
TrustedTurn: app/profile/chat/user/session/turn/root_message_id，仅宿主提供
Choice: available | selected | text_replied，附 chosen_button_id? / selected_at?
```

纯函数约定：`validate_result(payload) -> ResultView`，`split_visible_rows(rows) -> (visible, hidden)`，`render_result(view, choice, capabilities) -> dict`。capabilities 只能来自实际验证的默认或原稿降级，不由模型选择。数字从全部 rows 计算；小方块以规范化文本稳定映射七种非 graphite 色，其他/未知固定 graphite，不使用进程随机 hash。

呈现入口建议命名 `present_result`：只接纳 ResultView 并绑定 TrustedTurn，暂存到当前回合，不立即发送、不宣称已发送、不产生可见进度步骤。最终发送入口消费一次：有合格结构则发卡，否则沿现有普通回复路径；已经发出卡片就不再发一份模型尾随文字。实际注册与暂存扩展点以 U0 源码为准。

## 3. 需明示的原稿缺口与建议处理

本节是工程建议，不修改 VISUAL_SPEC，也不冒充设计者已决定。

| 情况 | 原稿及建议 |
|---|---|
| 样例数量 | 原稿标题/分组为 11，统计 9+1+2 为 12。保留原稿；离线用标明“合成布局数据”的自洽记录，不把改成 8+1+2 当真实课程结论。真机真实样例需核对 |
| 关注项超过 5 行 | 优先满足原稿“maybe/bad/todo 永不折叠”：关注项全显，再补普通项至 5；只折叠剩余普通项。6 行以内全显；无剩余不生成空折叠入口 |
| info 统计 | 原稿有五类状态，但可选统计最多四项且未给 info 顺序。建议有 info 时暂不显示整条可选统计，行状态保留；需要其他策略则作为明确设计差异交用户，不虚构统计完整性 |
| 超过 30 行 | 原稿将文档方案留后续。本轮接收确已生成的可用文档链接，不新建文档系统；缺链接则保留可用旧结果路径，不说“整理成文档了”。该分支记未覆盖，不能报全范围验收通过 |
| 超时/中止 | 原稿“我还在做”只能用于任务确实仍执行且有后续交付路径的软超时。硬终止不说成功或继续执行；沿用已有真实失败反馈，不把它冒充原稿新文案 |

## 4. 验证重点

最容易发生实质回归的五类输入由对应包测试：重复回调/文字竞争与重启（U3）；未知发送结果/迟到进度（U2/U4）；7 条关注项、五状态、30/31 条（U1）；窄屏长标题与 URL（U1/U5）；新选择卡与原有批准卡、其他 namespace 共存（U3/U4）。

## 5. 施工顺序

U0 和 U4 是接线/验收环节；U1–U3 是三个有意义实现包，不按编号机械拆 PR。

### U0：核对实际版本和接线

- [ ] 在最新 main 上确认相关在途工作、板块 writer 和隔离工作区；保护近期机票展示及收敛工程变化。
- [ ] 读取待补丁 Hermes 的精确版本，定位 final-send、card-action、真实文字入站、turn 上下文、软超时和重启文案入口；记录实际路径/函数及版本。
- [ ] 核对原稿字段与图标是否有该版本依据；未知项进入真机清单，不宣称已支持。没有上游源码只阻塞接线包，纯渲染/fixture 工作继续。
- [ ] 跑现有 `python3 -m unittest discover -s deploy/hermes -p 'test_feishu_task_cards.py' -v`，区分既有失败和本轮新增失败。

产出：在本分支简短交付说明中记录接线表，不另建一套全仓架构或计划。

### U1：结果卡与公共样式

Files：新增 style/result 模块和对应 tests。

- [ ] 先写失败断言：逐项覆盖原稿令牌、稳定 tile、≥3 同属性条目阈值与按钮例外、1/2/3 按钮布局、状态/URL 校验、标题/副标题省略、来源可点与无来源不出箭头。
- [ ] 写边界断言：6 行全显，7 普通行前 5，7 关注行全显，展开无丢失/重复，30/31 行，统计由全部记录计算，info 策略与合成样例明确。
- [ ] 最小实现约定纯函数；原始事实不因显示省略被截断，URL 标签不泄露 query/fragment 中的敏感参数。§7 降级只能显式选择和记录，不静默换样式。
- [ ] 先观察 RED，再实现到 GREEN；保存少量合成 JSON 样例供 U5，不保存真实私人材料。

Run：`python3 -m unittest discover -s deploy/hermes -p 'test_feishu_card_style.py' -v`；`python3 -m unittest discover -s deploy/hermes -p 'test_feishu_result_cards.py' -v`。

### U2：原地重做工具进度

Files：现有 task_cards 模块/test，共享 U1 样式。

- [ ] 先写失败断言：新版无顶层 header，状态在默认折叠面板标题，summary 同步；展开行包含原稿图标/短细节/耗时或状态胶囊。
- [ ] 固定回归：4 步/1 错，状态行与 summary 都为 `完成 · 4 步 · 1 步出错`，使用 `warning_outlined` 和 `cus-maybe-fg`。
- [ ] 保留 gateway 滑动任务窗口之外的步骤；测试空步骤、并发更新、终态后的迟到更新、失败/取消不能把未完成步骤自动改为成功。
- [ ] 在新版分支实施视觉变更，旧 renderer 和旧调用兼容性继续用于 legacy；保留 logo 缓存及失败降级。重跑受影响测试后作可回退提交。

Run：`python3 -m unittest discover -s deploy/hermes -p 'test_feishu_task_cards.py' -v`。

### U3：按钮与可靠接纳

Files：delivery 模块/test 和 U0 确认的窄范围回调 glue。

- [ ] 先写假 gateway 测试：首次/重复点击、两个按钮竞争、文字与点击竞争、过期 revision、跨用户/会话、来源或折叠点击不当选择、其他 namespace 放行。
- [ ] 使用独立 namespace `assisthub.ui.v1`；回调只携带 card/revision/button 标识，由服务端查原始 label 并校验 TrustedTurn。按钮值不可作为内部命令、权限或批准执行。
- [ ] 互斥接纳 available→selected 或 available→text_replied；稳定事件 ID 经原生可信入站路径进入对话。文字回复只关闭同会话仍有效的选择，不波及其他会话。
- [ ] 复用实际已有持久接纳/去重机制，不只加内存布尔值。测试接纳前失败、接纳后 UI 更新失败、处理后回执丢失、进程重启重放，断言处理次数；缺持久机制须补最小边界或将按钮交付标为阻塞，不新建数据库/调度平台。
- [ ] 已接纳先返回接纳反馈，不等待模型做完。首次选择后按原稿更新；重复点击提示“已经选过了”；明确未接纳才提示“没送到，再点一次”。结果未知先查原事件，不把已消费按钮重新开放。
- [ ] 不同客户端选择同步、禁用提示是否真实显示，留 U5 实测。既有批准卡不走普通按钮 label 注入链。

Run：`python3 -m unittest discover -s deploy/hermes -p 'test_feishu_ui_delivery.py' -v`。

### U4：最终发送接线与定向回归

Files：patch 模块/test、delivery，及 U0 确认的当前请求级 Lark 呈现指引入口。

- [ ] 先写离线跨边界测试：输入→进度→最终卡，create≤2、其余原地 patch；无工具仅 1 条；仅首条引用；重复消费、迟到回调不增发。发送未知先对账，明确失败才走唯一 fallback。
- [ ] 绑定 present_result 和最终消费；普通回复遵循原稿段落/强调规则，通过请求级指引与有界验证落实，不改人格、不新增润色模型、不生硬截掉事实。系统重启文案逐字保留；恢复不另发消息；软超时不制造第三条消息。
- [ ] 新开关 `HERMES_FEISHU_UI_MODE=legacy|test|enabled`，默认 legacy；用同样旧输入断言 legacy 输出/行为仍一致。test 仅在已确认 `HERMES_FEISHU_UI_TEST_CHAT_IDS` 群启用新版，其他正常对话继续旧路径。专门测试发送器遇到空/错目标或私聊必须拒发，不能改投工作私聊。
- [ ] patcher 离线验证首次、重复、`--check` 不写、源漂移拒绝、预检失败不改文件；若写入中断，必须可恢复已写文件，不能将逐文件原子替换宣称为整包事务。验证旧 task-card patch 与新 UI patch 顺序兼容。
- [ ] 跑受影响两侧和一条 fake end-to-end；检查其他平台/profile/批准卡不变、敏感内容不入库、最新 main 差异。形成一个功能 PR，不部署。

Run：`python3 -m unittest discover -s deploy/hermes -p 'test_patch_hermes_feishu_ui.py' -v`，以及实际受影响的 U1–U3 测试。这里只列计划命令，未声称已经执行。

### U5：独立测试群真机验收

- [ ] 云端先交代码、离线样例和准确测试记录；需要设备/凭据的步骤交本地已有环境，未授权真实发送不发卡。
- [ ] 对 VISUAL_SPEC §7 全部八项逐一检查电脑/手机×浅色/深色，记录版本、commit、样例和脱敏截图/消息引用。
- [ ] 1–6 项只采用对应原稿降级并复测；7（两端选择同步）、8（会话预览）无降级，必须修。补测来源链接、长列表、窄屏按钮、四种按钮状态和进度更新不破坏展开行为。
- [ ] 向用户展示本计划 §3 的建议处理及未覆盖范围；用户确认视觉后才记 USER_ACCEPTED。获有效生产部署/重启授权后再启用，绝不把测试群允许等同于生产私聊允许。

## 6. 交付和回滚

CODE_VERIFIED、DEVICE_VERIFIED、USER_ACCEPTED、LIVE_VERIFIED 分别记录，不互相替代。最小回执只含：commit/PR、实际改动、真实命令与结果、未覆盖项、回滚。

回滚优先切 legacy；实现时必须保留并测试旧路径。代码回滚不清理已经接纳的选择/业务回执，不重新开放已消费按钮。批准后才将本计划排入 NEXT；未获批准的候选文件不构成开工指令。

执行依据为用户 2026-10-02 的施工指令及 2026-10-03 的继续指令。U0–U4 已执行并取得记录范围内的离线 CODE_VERIFIED；U5 已实测部分桌面链路但未完整验收，§3 明示的范围边界仍保留。用户随后明确授权既有 VPS 本轮部署、重启和独立测试群真实外发；工作私聊及扩大生产启用仍不在范围内。

2026-10-03 历史阶段：live诊断定位到UI入口缺失原生profile scope；`9fdef72e` 修复callback/text/recover，46项受影响及安装后E2E通过，已合入PR #156并部署VPS；21:07桌面点击已收到确认，但旧卡显示同步FAIL：GetMessage只回读elements/title；继续最小私有恢复快照修复，重复点击/文字关闭/动态进度仍待实测。手机U5按用户要求延期；完整设备/用户验收仍未取得。详见唯一交付记录。

2026-10-03 最新增量：原生禁用样式兼容已作为精确backport `fc5476ae` 部署；两条原消息从可信快照恢复更新，journal/状态/事件不变，新发送/接纳/dispatch均0。实际B wire与已通过Light/Dark的探针相等；来源导航及真实工具失败警告仍未通过/覆盖，旧卡缺原件，手机延期。

真机禁用兼容：Lark会再次衰减disabled容器文字；已禁用且未选中的按钮使用既有default文字枚举，由原生禁用态降为灰字，保留cus-group背景。footer仍用cus-text-3，已选按钮保持原底/字/icon，不修改视觉令牌色值。B原卡Dark/Light协议探针均通过；产品与部署固定基线以唯一交付记录为准。
