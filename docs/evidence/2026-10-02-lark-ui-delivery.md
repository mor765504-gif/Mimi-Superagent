# Lark UI 交付与验收记录 — 2026-10-02 / 03

2026-10-03 用户追加范围：当前手边无手机，明确本轮先不验收手机。手机 U5 延期，不阻塞 VPS 与电脑端收尾；电脑通过也不标记全设备 DEVICE_VERIFIED。

## 2026-10-04 续验与前端修复（Claude Code，UTC+8）

两项 U5 缺口已在电脑端真实 Lark「秘秘 UI 验收」群关闭，手机仍按用户要求延期：

- **来源跳转：PASS，不需要改产品。** 真鼠标点击结果卡来源行，标题、磁贴、状态胶囊、箭头四个位置都会打开精确 URL；PR #161 留下的 11 行原卡第 1 行打开 `example.org/synthetic/source-1`。Lark 把链接交给 macOS 默认 Chrome 实例，开在一个独立窗口；上一轮核查的是另一个 Chrome 实例的标签清单，误判为没有导航。临时验证用的「内层容器下发 open_url」候选因此未提交。
- **真实失败步骤的动态警告：PASS。** 第一次用 `skill_view` 查一个不存在的技能：工具确实以 `success:false` 失败，但 `skill_view` 是进度卡按设计隐藏的发现步骤，卡片显示「完成 · 3 步」，属于选错测试工具，不是缺陷。改用可见的 `vision_analyze` 读取一张不存在的图片后，同一张进度卡从「正在读取网页 · 第 1 步」动态推进到「完成 · 4 步 · 1 步出错」：橙色警告图标，第 2 步标红色「出错」，其余三步显示耗时。

真机复核时发现两处前端缺陷，按对照卡结果修复：

1. **嵌套交互容器的灰底。** 背景为 `default` 的 `interactive_container` 嵌在另一个交互容器里时，Lark 会给它涂灰，导致结果卡和进度卡每个文字块下都有一块和文字等宽的深灰矩形，行与行长短参差。同一张对照卡上，现状 V1 能复现；V2 用透明自定义令牌 `cus-clear` 后干净；V3 用 column_set 也干净但改动面大。最终采用 V2：`container()` 的默认底色改为 `cus-clear`，显式底色（分组、胶囊、按钮、磁贴）不变，组件数不变。
2. **内置工具缺中文名。** `vision_analyze`、`todo_list` 原先显示英文工具名和通用图标，现改为「看图」`image_outlined`、「查看待办」`todo_outlined`。两个令牌都在官方图标枚举表里，也做过真卡渲染检查（服务端不会拒收错误令牌，错误令牌渲染成坏图占位，所以以渲染结果为准）。

测试：RED 两项（`cus-clear` 默认值、工具标签）失败后修复；本机 Hermes venv 跑 style/result/task/evidence/delivery/patch **149 tests / OK / 12 skip**，12 项 skip 都要 VPS 审计源码或隔离 SDK，由发布分支在 VPS 上补跑。不带仓库根目录的 `PYTHONPATH` 时，`EvidenceRuntimeTests` 会因 `No module named 'adapters'` 报 4 个错，干净的 origin/main 同样如此，属于环境问题。

### 2026-10-04 发布回执：`faee35e9`

主线合入 [PR #174](https://github.com/mor765504-gif/assisthub/pull/174)（merge `b04ff6986fb310bf9400e91e37bdb5ba2f7c39dd`，required CI 4/4 通过）。main 上还有尚未部署的并行改动，所以发布用的是从线上 `fc5476ae` 精确 cherry-pick 出来的 release 分支 `claude/lark-ui-polish-release` = `faee35e95b010d4282025ea182f0d4fa467d21be`，代码补丁与 main 逐行一致。

- 测试：release 在本机 Hermes venv（含精确 Hermes Git 对象）上 **113 tests / OK / 12 skip**；在 VPS Python 3.12.14 上用审计源码副本加隔离空 HOME 跑 **113 tests / OK / 8 skip**。两边 skip 互补：本机 skip 的是审计源码和 SDK 类测试，VPS skip 的是需要 `c07501ec` Git 对象的测试。
- 部署：沿用上一轮的严格流程。用上一版补丁包对线上源码做计划，结果为空，确认线上就是 `fc5476ae` 安装态；新计划只有 `assisthub_feishu_ui/feishu_card_style.py`、`assisthub_feishu_ui/feishu_task_cards.py`、`plugins/platforms/feishu/assisthub_task_cards.py` 三个文件。第一次 prepare 被变更集断言拦下，原因是 macOS tar 带进了 `._*.png` 元数据文件，当时还没有任何副作用；删掉这些文件后计划恢复为三个文件，再继续执行。之后依次通过：备份三个运行文件和五份配置，临时关闭重启通知，排空到零活动，干净停止，安装，编译，幂等检查（重复安装为 NOOP），启动；启动门（无 boot-send 超时或失败），5 个 profile 全部 connected，session store OK，没有待处理标记；五份配置恢复原字节，清除 drain。systemd 读回 `active/running`、`Result=success`，网关 `running`，active_agents 为 0。UI 仍只在测试模式下对独立测试群生效，没有扩大范围。
- 线上复验：用**已安装**的渲染函数生成进度卡（4 步，含 `vision_analyze` 失败）和 3 行结果卡，发到测试群。桌面 Light 模式下两张卡都没有灰块；「看图」用 `image_outlined` 并标红色「出错」，「查看待办」用 `todo_outlined`；结果卡的磁贴、胶囊、按钮显式颜色保持不变。随后把 Lark 外观临时切到 Dark 复看同两张卡：没有灰块，分组底、状态胶囊、红色「出错」、主按钮反色和次要文字都清晰可读；看完已切回 Light。

## 本轮发布结论（2026-10-03，UTC+8）

U0–U4为记录范围内的CODE_VERIFIED。主线产品 `73b2368c4fcf763ebc4a8abd8e4bc36acf378ae6`，功能修复 [PR #161](https://github.com/mor765504-gif/assisthub/pull/161)；VPS精确发布 `fc5476aea246572f6f205ff324938ca679e1c6a8`，不含并行PR154能力扩展。发布基线受影响result/delivery和安装后E2E **68 tests / 11.026s / OK / 0 skip**；主线受影响回归81项通过，安装E2E的网络与模型边界仍为fake。

真实独立测试群已通过：桌面浅/深色结果布局、关注项可见、长列表协议探针展开/收起、静态4步1错警告及预览；新卡选择/重复点击/普通确认、文字关闭；实际web工具驱动同一进度卡更新及每轮最多进度+结果；真实重启后的可信快照原消息恢复更新。禁用文字按原生disabled兼容后，B实卡Light/Dark均可读，最终已安装函数生成wire与该探针逐字段相等；状态/事件/journal保持不变，无额外发送或重派。

**完整U5尚未通过**：来源链接实际点击未观察到导航，局部FAIL/待定位；预设失败网页返回代理内容而没有结构化工具失败，真实动态「4步1错」未覆盖；手机按用户要求延期，跨设备选择同步未验。旧快照机制之前的合成卡缺可信原件，不能追溯无损恢复。未知发送/故障回退继续依靠离线负向验证，本次没有在线制造unknown或执行线上回滚；逐目标启动通知外发审计未完成。未标记完整DEVICE_VERIFIED、USER_ACCEPTED或LIVE_VERIFIED。

部署仍仅test模式/唯一独立群allowlist，不扩大UI到工作私聊。当前备份可恢复09293344，继续保留e1及更早备份和legacy路径；回滚不清空快照、accepted/unknown journal或重新开放已消费按钮。电脑已恢复Light/Horizon/100%。下文保留各次真实失败与修复过程，不以新通过记录抹去旧失败。

## 执行模型核验纠正（2026-10-03）

用户质疑后，总控只读核对实际 turn_context：施工 Curie 最初为 Sol 6.1 High，但于本地时间16:45的恢复后实际变为 Astra High；此前仍按 Sol 回报不准确。桌面 Poincare、已关闭的评审 Gauss 均为 Sol 6.1 High。总控已关闭 Curie，替换唯一施工 writer Helmholtz，并实际核对新 turn_context 为 `gpt-6.1-sol / high`；代码、未提交诊断 diff、测试失败与私有运行证据均保留，没有 reset。该纠正仅涉及工程 worker，不改 Hermes 运行时模型路由。

诊断初次验收（历史失败，保留）：两条脱敏日志测试及 delivery44项通过，但 writer 与总控的 audited 安装后 E2E 均60秒超时；总控整组45tests/143.899s为FAIL（1 error）。当时禁止部署该未提交候选，替换 worker 随后定位并按原门槛复验，结果见下。

### 诊断产品 `bd0bf619`：有界复验通过，PR #155 已合并

替换 Sol worker 获取15/30/45秒实际栈：旧 `c591302f` 的有效对照同样在 `_load_lark_oapi` 的 SDK 导入链超时，模块持续变化，诊断 diff 不是超时的必要条件。修复私有诊断脚本的两次准备错误不计为验收；没有修改产品、缩减验收或延长60秒子进程门。

原仓库 `AuditedInstalledNativeTests` 最终 **1 test / 62.155s / OK / exit0 / 0 skip**；62.155s包含复制与安装，子进程在原60秒限制内结束并包含 `INSTALLED_NATIVE_FAKE_E2E_PASS`。delivery44项复用总控已通过的独立结果。诊断只记录本UI namespace到达、ID字段存在性、loop关系、拒绝阶段、异常类及状态，不记录身份值、payload、标签、异常正文；accept/duplicate/reject和其他namespace行为不变。主控已审diff。

诊断 [PR #155](https://github.com/mor765504-gif/assisthub/pull/155) required CI [通过](https://github.com/mor765504-gif/assisthub/actions/runs/37119306530/job/111192158388)，2m22s；合入 `fd924705c8f82374718b690fa17dd5da2a1dacef`。诊断不改变按钮业务，不代表真实 callback 已修好。

后续两个原生测试请求（第二卡18:49、安全printf进度19:03）在桌面均有真实@、绿色勾用户气泡、空输入框，但当前未收到回合结果。已停止更多发送；静态进度不替代此失败。5个已服务profile的app_id已只读核对全部唯一，其他WS复用default计数0。诊断部署后需一次真实边界证据，当前按钮/文字关闭/动态进度仍未验收。

## 完整卡片恢复产品：`e1bebead`，CODE_VERIFIED，已于21:44部署独立测试群

产品基线 `e1bebeaded50b6b4aba1ea75c38ff1d027f1d873`。Lark GetMessage的有损投影不能作为原始schema-2卡片；新可选卡在发送前保存完整原始payload到独立私有快照，绑定TrustedTurn/card/revision/到期/原delivery digest，更新时还须匹配原message及delivered状态。目录0700、文件0600；单卡原payload最多64KiB。保留原24h有效期，过期快照在后续保存时惰性清理，不承诺定时删除；接纳journal始终保留，完整卡片内容不混入该journal或Git。

缓存缺失、损坏、身份/摘要不符、过期时不拼造原卡；旧卡只有仍可信的内存原view可用时才沿原渲染，否则报告恢复不可用，不新发消息、不重开按钮。坏旧快照清理逐条隔离；发送前快照存储失败走既有semantic_plain保留完整事实。已投递/unknown回执仍禁止新发或重派。没有新增数据库、调度或通用消息平台，视觉未改。

验证：真实有损回读的RED为1 test/0.044s、选中与文字关闭两个KeyError；存储失败及坏文件隔离定向GREEN为2 tests/0.060s。中间53项组合因新增中文JSON断言使用默认转义而失败，保留失败；修为结构字段断言，未删恢复检查。最终 delivery + AuditedInstalledNativeTests **54 tests / 11.830s / OK / exit0 / 0 skip**，原timeout不变。实际安装副本清空内存、重新打开store、SDK回读仅elements/title，验证原卡config/事实保持、选中图标/footer、文字关闭、重复选择只接纳一次、patch失败不新发/重处理、快照写失败保全事实。

总控审过三个文件diff及反馈修复，writer已停止产品写入。旧合成甲乙卡没有可通过原投递digest校验的原件，仍无法无损修复，明确保留历史缺口；新候选不能追溯恢复已丢失数据。PR #158 已合并，21:44更新VPS；新卡真实状态同步、文字关闭结果见下。回滚可恢复9fdef72e或走legacy，保留快照和accepted/unknown journal，不以回滚清空去重状态。

## 恢复产品部署与桌面回执（2026-10-03 21:44–21:56，UTC+8）

产品 [PR #158](https://github.com/mor765504-gif/assisthub/pull/158) 已合并为 `3f4df16bd5a7ced9aa4c5d5fc3a9925b1b2a4fce`，required CI [通过](https://github.com/mor765504-gif/assisthub/actions/runs/37126807887/job/111213661053)，1m38s。固定离线测试和部署产品仍为 `e1bebeaded50b6b4aba1ea75c38ff1d027f1d873`，文档回执不改变该基线。

21:44部署仅更新 delivery 一个运行文件。严格来源计划、旧字节校验、新鲜当前PID零活动drain、compile/check及重复安装NOOP均通过；另存delivery与五份配置共6项私有备份。启动完成标志存在且先于配置恢复，无boot-send超时/失败；5个profile connected、session store OK、活动0。五配置恢复原字节/模式/属主，pending markers0、drain/quiet false。21:44:46完成恢复，总控独立systemd核对active/running、Result=success。通知抑制日志计数0，不宣称逐目标外发审计。UI仍仅test模式/独立群allowlist，没有扩大到工作私聊。

桌面国际Lark 8.0.3 (7727.149)，Light，真实原生@；仅独立合成测试群：

| 时间 | 实际操作 | 桌面观察 |
|---|---|---|
| 21:46:39 | 发送恢复验收A | 1张结果卡、两个按钮；未出现普通复述 |
| 21:52:35 | 恢复甲首点击一次 | 勾选图标、footer「已选择 · 21:52」，另一按钮灰；1条普通确认 |
| 21:53:25 | 再尝试已选按钮一次 | 提示「已经选过了」，观察期间0条新增回复 |
| 21:54:39 | 发送文字关闭验收B | 1张结果卡，文本甲/乙齐全；无普通复述 |
| 21:55:51 | 不点B，真实@发送文字回复 | 两按钮灰、footer「已在对话中回复」，1条「已按文字回复」普通确认 |

新A快照真实存在，目录0700/文件0600，metadata与原delivery digest绑定通过，初始available/active、result一个delivered slot。此前四条terminal提示没有产生terminal调用（默认profile未开放该工具），因此progress0不能证明动态进度失败或通过。后端只读关联：A为selected、1 event/processed，UI patch updated、native确认1条；B为text_replied、0 event，UI patch updated、native确认1条。两卡均result一个delivered slot。重复点击窗口无新callback诊断，A journal仍仅1 event，未见重复处理；原生同owner仍有2条持久input行，不能据此断言两次业务执行。重复callback后台去重另由离线测试覆盖。现成web工具动态验收见下。

### 22:00 动态进度与后续桌面补验

22:00:18独立群真实@只发送一次C请求。实际执行 `web_extract → web_search → web_extract → web_extract`；桌面同一进度气泡从「正在读取网页 · 第4步」更新为「完成 · 4步 · 31秒」，展开有四个工具行。前3步实时转换未捕获；最终1张进度卡+1条普通回复，后端progress/result各1个delivered slot，native最终assistant行1条。`present_result`返回`ordinary_reply_required`，因为两项无按钮，符合原稿少于3项用普通回复的门槛，不是结果卡丢失。

预设失败的example.invalid读取返回代理错误页，没有观察到工具结构化失败标志；这次不能算「完成 · 4 步 · 1 步出错」的真实动态验收通过。已有静态警告卡与离线错误路径证据仍保留，不冒充该缺口。没有再次追发或改变权限来制造工具失败。

旧协议探针「其余2项」可展开显示条目5、6并收起；标准11行横排卡的八成/待查仍可见（不同样例，不合并成同卡证据）。最初来源箭头未暴露目标URL；主控随后核对合成fixture的公开example.org地址，桌面仅点击第1条来源一次，出现hover提示但未观察到导航，补查后台也无精确目标tab，来源导航未通过。Dark下C四行/divider布局正常，A勾选/已选择和B文字关闭状态保留；但B禁用主按钮文字几乎不可见，AX标签仍存在，记录视觉FAIL待最小配色修复。桌面已恢复Light/Horizon/100%，无新增发送。

本回执先快进main `0d1ee76a`（并行PR #154），随后显式合并main `476d6e99`（并行PR #159/#160），收尾前再合并最新 `8e39bbee`（并行PR #162/#163）；保留其新工作，没有reset或覆盖。该合并不改变上述固定测试/部署基线，也未将其他新产品部署到VPS。

回滚使用本次私有备份恢复9fdef72e，或既有legacy路径；同样quiet drain与通知保护，保留快照和accepted/unknown journal，不重开已消费按钮。安装中断recover不等于成功安装后的卸载。离线patcher/legacy回退证据保留，本次没有执行线上回滚。

## 首轮深色修复 `09293344`（历史部署，后续文字兼容补正见下）

主控从真实Dark桌面FAIL定位到renderer和wire恢复更新均保留`cus-btn`浅底，却把未选/文字关闭按钮文字改为`cus-text-3`浅灰。产品 `1cf9751bbd9de90adf65e6175cf4afc47eae63d6` 仅将这类禁用按钮底色改为既有`cus-group`；选中按钮保留原底、文字和勾选，不改任何令牌色值。两条入口及三个直接测试文件共+64/-2，主控已审diff。

RED两项/0.035s、四个失败；最新main受影响result+delivery以Hermes venv Python及完整scope环境通过81项/5.270s、0 skip。首次组合82项/11.609s中安装E2E通过，但四项并行PR154测试在系统Python3.9上因类型语法失败，整组记FAIL；中间补跑漏scope环境造成1 skip，随后完整环境81项0 skip通过，没有放宽timeout。安装后E2E不因整体环境错误冒称整组通过。

为避免把并行PR154一同部署，主控从线上原PR158 merge基线建立独立release branch，精确cherry-pick同一修复为 `09293344b6e902bf756fb71849f559b29a78b0ad`；相对线上源码只有上述五文件。该精确backport在完整四项环境与Hermes venv下，受影响result/delivery+AuditedInstalledNativeTests **68 tests / 11.067s / OK / 0 skip**。已push并远端确认；随后按同一严格来源及静默重启流程只更新两个运行文件。旧A/B快照和已消费回执保留；修后只更新原卡显示，不重开选择或重派业务。

精确release `09293344`已部署：strict plan仅renderer+delivery，compile/check/NOOP通过；新进程running、5个profile connected，restore前boot完成、无timeout/failure，五配置恢复原字节，drain/quiet清除，另存两个运行文件加五配置共7份私有备份，旧备份未动。运行文件读回与release对应字节一致，总控独立systemd读回active/running、Result=success。

独立原卡更新脚本曾在导入阶段失败，尚未发SDK请求；修正脚本入口后，从可信snapshot跨进程恢复A/B原卡，两次Patch API均code0。A仍selected/event1，B仍text_replied/event0；journal原字节、状态、事件数、两条结果消息记录不变，新发送/接纳/dispatch均0。这是真实重启后的原消息恢复更新，桌面最终Dark可读性另行确认。回滚恢复本次两个运行文件备份即e1bebead状态，保留snapshot和所有接纳/unknown回执；legacy离线回退证据不变，未做线上回滚。

### 09293344 深色复验未通过与原生禁用兼容探针

09293344修后Dark的B按钮仍过暗；桌面worker和总控直接只读截图均确认，不计视觉PASS。仅变中性背景不能解决自定义半透明文字叠加客户端disabled衰减的问题。没有重设计调色板：唯一writer从可信B原卡生成wire，仅将两枚已禁用callback按钮文字从`cus-text-3`改为飞书既有`default`，让原生禁用态自身降灰，背景仍`cus-group`、footer仍`cus-text-3`；其余字段逐项相等。

该B原消息探针仅Patch一次、API code0，总控直接查看Dark截图，两个标签恢复可读灰字、与footer接近。B仍text_replied/event0，journal原字节和原消息记录不变，新发/接纳/dispatch均0；回滚wire仅私有保存0600。该探针不是已部署产品声明，须将相同规则固化、RED→GREEN、精确backport及部署后才记产品通过。浅色兼容与最终固定基线另见后续回执。

来源导航独立项：箭头一次及随后首行文字主体一次均没有观察到页面打开；桌面worker和总控只读清单均未找到example.org目标tab。保持FAIL/待定位，不再盲目点击或新开目标页伪造成功；该局部缺口不否定其他已通过的交互验收。

### 原生禁用兼容固化：主线73b2368c / 发布fc5476ae

B原卡协议探针随后由桌面worker确认Dark两标签可辨、灰度接近footer，Light两标签清楚且仍禁用；已恢复Light/Horizon/100%。总控只读截图独立确认Dark前后变化，没有上传含私人侧栏的原始截图。

相同规则固化为主线 `73b2368c4fcf763ebc4a8abd8e4bc36acf378ae6`（PR #161），精确发布backport `fc5476aea246572f6f205ff324938ca679e1c6a8`，两分支均已push并远端确认。相对上一颜色候选五文件+5/-5；不是改令牌色值，而是避免原稿灰字与客户端禁用衰减叠加。RED两项/0.031s、6 failures；GREEN两项/0.031s；主工作区受影响result/delivery在完整四项环境与Hermes venv下 **81 tests / 4.941s / OK / 0 skip**，未重复该分支安装E2E。最终release `fc5476ae` 在完整四项环境与Hermes venv下独立通过 **68 tests / 11.026s / OK / 0 skip**，包含安装后E2E；不借用09293344的测试结果。主线73b2368c的required CI已[通过](https://github.com/mor765504-gif/assisthub/actions/runs/37130836813/job/111225440838)。最终fc5476ae已部署，回执如下。

最终发布fc5476ae：严格plan仅renderer+delivery，0929旧字节校验、安装后readback/compile/check/NOOP通过。新进程running、5 profile connected；首次boot完成标志尚未到时restore被gate阻止，随后确认完成才恢复五配置原字节，drain/quiet清除，另存7份本次私有备份。总控独立systemd确认active/running、Result=success。

最终由已安装函数从可信快照生成B wire，与已通过Light/Dark的探针逐字段相等；A选中原色/icon保持，其余禁用文字default。两条原消息Patch均API code0，A仍selected/event1、B仍text_replied/event0；journal原字节、状态、事件数、两条结果消息记录不变，新发送/接纳/dispatch均0。该回执固定到fc5476ae，不由后续docs/merge commit替换测试基线。

## 历史真实失败（2026-10-03 21:07，UTC+8）：收到确认，旧卡显示同步 FAIL

VPS只读核对仍为 `9fdef72e` 的部署字节，服务active。Mac已解锁，在原合成甲乙卡仅点击一次「测试甲」，21:07:55开始；30秒内收到一条普通确认。原卡却没有selected/footer/持续禁用或toast；因此没有执行第二次点击，没有额外发送新请求。手机仍按用户要求延期。

只读核对：journal只有1个事件、状态processed，原卡selected；对应native assistant行1条，input-owner持久user行2条。两条user行不能直接等同两次业务执行，本包不扩查；单次确认也不替代重复点击验收。卡片GetMessage成功返回1 item，但content只有 `elements` / `title`；`update_choice → disable_choice_wire` 读取 `body` 时KeyError，尚未调用Patch API。

这是离线SDK替身使用完整卡片结构而遗漏的真实恢复边界。原旧测试卡未找到能通过原投递digest核验的完整present_result参数，不能无损重建；保留已接纳/处理回执，不拼造原卡、不新发消息遮盖失败。后续修复仅为新可选卡添加独立私有恢复快照，发送前保存完整wire并绑定TrustedTurn/card/revision/原投递digest，沿现有24h有效期；不把完整内容混入轻量接纳journal，不新增数据库/调度平台、不改视觉或业务权限。e1bebead随后完成54项离线验证并部署，新卡回执见上；该历史卡仍无法追溯恢复。

当时U5：真实按钮接纳和普通确认已观察到；旧卡显示同步FAIL，重复点击、文字关闭、动态进度尚未验收。不能标完整DEVICE_VERIFIED/USER_ACCEPTED/LIVE_VERIFIED。

## 历史部署基线：`9fdef72e`，离线 CODE_VERIFIED


产品固定为 `9fdef72e8f8030eca2b1dc33e89a1e0cfb7af7bc`。实际失败链为 `bind_turn → ui_env → get_secret('HERMES_FEISHU_UI_MODE')`：UI callback、普通文字入站的前置处理及恢复入口未进入原生 runtime profile scope，multiplex secret guard 正确拒绝。只在上述 UI 边界复用 runner 的 `_profile_scope_for_source`，scope 持续覆盖接纳、后台任务创建及恢复 dispatch；原 actor/app/chat/message/session 校验保持，其他 namespace 沿旧入口，不使用 callback 值选 profile，不关闭 guard、不改业务权限/模型路由。

- RED：真实原生 guard，callback 单项1.102s失败；扩展为 callback/text/recover 三个失败子项，1 test/2.375s。过程中的恢复隔离回归由总控审diff发现，首条绑定异常使整批中断的RED为1 test/3.144s。
- GREEN：恢复原逐条绑定异常隔离，保留 dispatch 异常传播；7项定向检查/3.159s通过。完整受影响 delivery + `AuditedInstalledNativeTests` **46 tests / 10.605s / OK / exit0 / 0 skip**，原测试命令和60秒子进程门未放宽。
- 新测试使用实际 audited Hermes 的 `secret_scope`、原生 profile context 和 `GatewayTurnMixin`，独立合成 home/env；身份/发送端口保留 fake，安装后 E2E 保留原真实源码/SDK、native SessionStore/TurnRunner。验证默认profile、ambient secondary不泄漏、foreign profile/actor拒绝、context恢复、后台task继承、重复接纳不新增事件；失败条 journal 保留且后条可恢复。
- 总控审最终两文件diff、修复反馈及scope退出语义；不重复未改动renderer/完整patcher测试。writer已停止产品修改。该修复随后已部署，见下方回执；离线验证不能代替新的真实点击、文字关闭和动态进度验收。

### 修复 VPS 部署与当前阻塞（2026-10-03）

修复 [PR #156](https://github.com/mor765504-gif/assisthub/pull/156) 已合并为 `2759da14f280ca8a29336ad9bd489559b57ea66e`；required CI [通过](https://github.com/mor765504-gif/assisthub/actions/runs/37121507467/job/111198353386)，1m40s。固定测试/部署产品仍是 `9fdef72e`。

实际仅更新 delivery 一个运行文件，另存旧delivery及五config共6项私有备份，原始、c591、诊断备份和journals均保留。首次prepare的上一版本字节检查拒绝，旧diag bundle对live仍NOOP、live字节与已记录bd0部署一致，未改配置/服务；纠正部署包基线后严格校验继续通过。发现前一PID在19:48:35–43间干净stop/start，systemd无失败或自动重启计数；原因未从记录确定，未冒称本轮操作。未发现活跃部署进程或产品漂移，实际currentPID新鲜零活动后才继续。

备份、quiet drain、停服安装、compile/check、重复安装NOOP通过；新进程running、5个profile connected、session store OK、活动0。五config恢复原字节/权限/属主，pending markers=0、drain/quiet=false。总控独立systemd读回active/running、Result=success。补充定向启动窗口核对：当前PID对应窗口存在 `Press Ctrl+C to stop`，无boot-send超时/失败及startup ERROR/CRITICAL；结合源码先await启动发送、完成finish wiring、再打印该标志的顺序，支持启动等待已结束。未收集到逐profile的通知抑制日志（计数0），不宣称完成了逐目标外发审计；不能仅由pending=0推定协程完成。

修后首次桌面复测启动时Mac已锁定，CUA无法操作；**没有检查卡状态、没有点击、没有新发送**。主控已请求用户手动解锁，此条件只阻桌面修后验收；手机另由用户明确延期。之前电脑浅/深色布局、关注项可见及静态警告/summary实测保留，但当前版本的按钮/重复点击/文字关闭/动态进度仍待真实复验，不宣称DEVICE_VERIFIED、USER_ACCEPTED或完整LIVE_VERIFIED。

回滚：本次私有备份可恢复此前bd0诊断delivery，原始备份及legacy回退继续保留。成功安装后的回滚按同样quiet drain/通知保护执行，不使用仅处理安装中断的recover当卸载；不删除accepted/unknown记录、不重新开放已消费按钮。本次未实际线上回滚。

## 安全诊断部署历史：`bd0bf619`（2026-10-03）

在 PR #155 合入后由实际核实为 Sol 6.1 High 的唯一 writer 更新既有 VPS。实际 plan 精确为 `assisthub_feishu_ui/feishu_ui_delivery.py` 一个文件；当前文件和五份临时通知配置另行备份，最初及 c591 备份均保留。首次 prepare 误用20秒新鲜度门而失败，未做 live mutation；只恢复既有 prepare90秒门，drain/stop仍20秒、当前PID、零活动，随后通过。

静默 drain、停服安装、compile/check、重复安装 NOOP 均通过。新进程的 fresh health（0.423秒）确认5个 profile connected、session store OK、活动0；启动通知任务无失败/超时并完成。五份通知配置已恢复原字节和权限元数据，仅本次 drain/quiet 标记已移除；恢复后 running，新鲜状态0.503秒。INFO 日志通路可用；诊断函数的实际 callback 命中仍须以下一次真实点击证明。总控独立 systemd 读回 active/running、Result=success。

回滚可恢复本次私有备份中的 c591 delivery 原字节，沿相同静默 drain/通知保护流程重启；或按既有策略回退 legacy。完整原始备份保留，不删除 journal、accepted/unknown 记录，不重新开放已消费按钮。**本次未实际执行线上回滚**；离线 patcher/legacy 回退证据沿用既有固定基线。

### 诊断后的真实点击：回调已到达，绑定 scope 异常

本地19:36仅点击既有可用卡「测试甲」一次；桌面30秒内短暂 loading/按钮灰显后恢复，没有 toast、selected/footer、持续禁用或确认回复，随后停止。新进程日志19:36:09确认 `arrival`，open_id/user_id/union_id三种字段均存在；`same_loop=false`。随后 `binding_exception` 与 `dispatch_exception` 的异常类均为 `UnscopedSecretError`，响应 `unknown`。该群 journal 仍 card1/available/revision1、event0，未接纳、未产生业务重放。

这定位到原生会话绑定缺少受信 profile 上下文；不是事件未送达或缺少 operator 字段的证据。下一修复仅复用原生作用域，不放宽身份、权限或secret guard；修复及真实复验前，按钮仍为 FAIL。后续入站未响应是否同根仍须验证。

## 布局修复部署：`c591302f`（2026-10-03）

修复 PR [#153](https://github.com/mor765504-gif/assisthub/pull/153) 已合并为 **`74baa791e2f70e1928913f83804290bf319b3fbf`**；固定产品测试基线 **`c591302f`** 不因后续规划、主干对账或验收记录提交改变。对账保留 main 的 Mimi expansion 文档 PR #152，无产品代码重叠；最终 required CI [通过](https://github.com/mor765504-gif/assisthub/actions/runs/37116320595/job/111183724479)，1m33s。

已在既有 VPS 更新该产品：保留最初备份并另存更新前备份，仅4个运行文件变化；鲜活 quiet/draining 活动合计0后干净停服，安装/compile/check/重复安装 NOOP 通过。新进程 running、5个已服务 profile connected、session store 正常；唯一验收群 allowlist 未扩大，5份通知配置恢复原字节，quiet marker 清除。总控独立再次读回服务 active/running、Result=success。

修复后的静态 warning fixture 已发送/读回，**不是动态进度 canary**。真实群入站按钮/文字关闭/动态进度验收继续记录于本节；不把协议 probe 或静态 fixture 当作原生业务接纳证明。

### 原生群入站与按钮真实验收：尚未通过

桌面已发送一次真实蓝色 @mention 的合成请求。先出现 Hermes 既有一次性 home-channel onboarding 提示（可忽略，未设置 home），随后生成甲/乙选择卡；没有额外普通复述。静态警告卡的会话预览精确为“完成 · 4 步 · 1 步出错”，展开四行、三个耗时和红色“出错”标签可见，标题橙色警告图标正常。

VPS 实际 journal 与 SDK 读回：本群 card=1、event=0；卡 available/active，default profile/app、可信用户/native session/root、群 route 均完整，唯一 result slot delivered 且 message 匹配，没有 progress slot。真实点击“测试甲”及仍可用时的“测试乙”均有 UI 加载反馈，但尚无 selected/footer/确认回复，journal 仍无接纳事件；**callback 与重复处理检查 FAIL，不宣称成功**。

身份诊断的限制：消息读回为 open_id，原生 source 优先 tenant user_id；contact 返回未提供 user_id，显式 message user_id 请求被230027拒绝。跨类型比较产生的 false 是不可比较，不是证明不同用户。现有日志不区分未收到 callback 与静默拒绝，继续最小脱敏诊断，不放宽 actor/scope、不开新权限。第二请求/文字关闭/动态进度的真实状态仍在核实；本节不是完整电脑 U5 交付。

## 2026-10-03 VPS 测试群部署与首轮真实回执

- 功能 PR #143 已合并为 `88e392e6`；部署兼容 PR [#151](https://github.com/mor765504-gif/assisthub/pull/151) 已合并为 **`ecac1fede883354fa689d37597ba309b2f0d70cc`**。兼容修复测试基线 `1ded0cdc`，文档提交 `cd8063bb`；required CI [实跑通过](https://github.com/mor765504-gif/assisthub/actions/runs/37114240593/job/111177821321)，1m39s。CI 不替代下方私有源码安装测试。
- 原 worker 按授权在既有 VPS 对同一 gateway 完成部署：先严格检查和私有备份，5 个服务 profile 的通知开关临时关闭，当前 PID 的新鲜 drain 状态确认活动合计为 0，干净停止后安装、compile、check，重复安装 NOOP；启动后默认 Lark connected、session store ok。5 份通知配置已恢复原字节/原 unset，仅移除本次 drain marker。UI 保持 **test，唯一独立群 allowlist**；没有扩大到工作私聊。
- 总控独立 `systemctl show` 读回 **ActiveState=active / SubState=running / Result=success**。这只证明服务状态，不代替消息或设备验收。
- 真实 Lark 外发首轮：标准 11 行 disabled 合成结果卡已发送到「秘秘 UI 验收」并经 API 读回；警告进度卡被明确拒绝，**230099 / 11310**，路径 `body.elements[0] (collapsible_panel)`，原因 `background_color` 无效。没有将拒绝记为 unknown 或成功，也未盲目重发。
- 实际拒绝已交原 writer 最小修复共享 panel 的 wire 字段，先失败测试再实现；结果卡电脑端浅/深色可独立继续。该结果样例分组 5/4/2，不包含结果折叠面板，因此其成功不能证明 result panel 合法。
- 当前为 **测试群部署成功、U5 部分进行中**；DEVICE_VERIFIED / USER_ACCEPTED / 全面 LIVE_VERIFIED 尚未取得。手机镜像无法连接仅阻手机检查。以下“尚未部署”是当时前置记录，不是当前状态。

### 桌面 U5 第一轮：FAIL，保留真实失败

国际 Lark **8.0.3 (7727.149)**；Light/Dark 两主题实测结果行纵向堆叠，未实现原稿横向三栏；整卡自动 Show More 默认隐藏两个待查关注项。已交同一 writer 集中修复横排协议根因，再验证截断，不把“业务未折叠”当作“客户端可见”。

本轮桌面非阻断观察：绿/橙/灰状态可辨、背景随主题变化、主按钮反色；统计胶囊/分组外缘未见额外 hover 高亮；来源 hover 为“打开来源”（未打开链接）；divider 可见内缩，修复后需复验文字列对齐；标题加粗与 SYN 两轴居中可见；两按钮横排左对齐；会话结果预览为“合成数据：11项结果演示”。这些不代表手机映射或全项通过。

未验证：手机、真实选择/重复点击/文字竞争、超过六行分组折叠、进度卡及 summary。桌面 executor 已恢复 **Light / Horizon / 跟随系统关闭 / 缩放100%** 并保留验收群。只留工具内联截图，没有另存或向 Git 上传含私人侧栏的原始截图。

### 第一轮修复候选历史验收：`c591302f`（部署结果见上）

共享 panel 省略无效 `background_color="transparent"`，使用官方默认透明；结果/进度文字容器 `fill→auto`，避免占据整张卡片宽度导致同一行元素换行。两份合成 JSON 同步，未改原稿视觉、内容、业务或权限。

- panel RED：3 tests、4 个预期失败；修复后相关 76 tests PASS。宽度 RED：结果/进度两项失败，修复后两项 PASS。
- 最终 worker 受影响 style/result/task/delivery **78 tests / 1.940s / OK / 0 skip**，audited 安装后 fake E2E **1 test / 8.028s / OK**。总控独立同四模块 **78 tests / 1.965s / OK / 0 skip**，检查最小 diff 与 fixture 变更；没有重复不受影响的完整 patcher。
- 真实 panel 合并 probe：警告进度与七条结果的两类折叠面板同卡发送/读回成功，**98 components / 4 container depth**。它不是生产回合形状或已安装版本证明。
- 真实 11 行宽度 probe 发送/读回成功，仍为 **190 components / 3 container depth / 5 tag depth**。桌面国际 Lark Light/Dark 均确认 tile/文字/状态同一行，divider 从文字列起始（距 tile 左缘约38逻辑像素）；未点击 Show More，普通滚动可见第1项“八成”和第10/11项“待查”，整卡不再出现 Show More。底部按钮横排、状态颜色可辨；已恢复 Light。
- 协议探针和桌面复验不能代替新版本安装、真实 callback 接纳或手机验收。线上仍是前述 `1ded0cdc`，本候选待主控合入后沿同一静默流程更新。

## 2026-10-03 U5 前置安装兼容候选历史记录（部署结果见上）

**READY，文档交回总控集成。** 本轮兼容修复产品基线 **`1ded0cdc`**（代码/测试两文件，主控已固定并 push）；后续文档提交不改变该测试基线。本轮仅修改 `patch_hermes_feishu_ui.py`、直接测试及本记录；基于 `3d41aa005729659eca4bd26810cfd96d28e888ae` 的 `codex/secretary-lark-ui-u5-20261003`。PR #143 已合并（`88e392e6`），下方原产品基线 `2a3ccbd8` 和历史验收不变。未改 UI renderer、delivery、业务、权限、人物卡或其他 profile 配置。CONTROL 的并行修改属于总控，本 worker 未触碰。

### 精确来源与允许范围

- 经既有 SSH 入口只读读取实际 VPS `/opt/hermes-agent`：Hermes `0.21.4`，运行解释器 `/opt/hermes-agent/venv/bin/python` 为 **3.12.14**，实际 SDK **lark-oapi 1.6.8**。目录无 `.git`、无 `.hermes-source-commit`；`.install_method=git` 不能证明 commit。**不声称整个远端源码来自 c07501ec。**
- 唯一新增 profile：`vps-0.21.4-20261003`。只在无 Git/marker 时匹配四个完整受影响文件与 `pyproject.toml` 的 SHA256；未知显式 Git/marker 仍拒绝。归一化仅移除本 UI patch 精确 footer/gate/shutdown glue 和已知旧 task 的精确 adapter block / turn gate，限制出现次数与位置；不移除诊断、注释、空白或任意未 pin 方法。完整文件指纹包含这些字节。
- 五个固定指纹见 patcher `AUDITED_FILES`：`gateway/platforms/base.py`、`plugins/platforms/feishu/adapter.py`、`gateway/run_turn.py`、`gateway/run_shutdown.py`、`pyproject.toml`。16 个方法 PINS 仍检查，只有本 profile 的 `_run_agent_display_settings` 接受实际九行 `assisthub-cards-diag` AST 变体；安装后逐字保留该诊断片段。普通 c075 profile 不接受此变体；不造 marker，不提供 force/skip-check。
- Fixture 是实际远端代码字节，非合成上游：私有本机 `/private/tmp/assisthub-hermes-audited-20261003`。按本机精确 c075 Git 对象的文件名白名单，仅复制实际远端存在的根层 `.py`、`gateway/plugins/tools/hermes_cli/agent/acp_adapter` 内 `.py` 与 `pyproject.toml`，共 1649 个代码文件。文件名清单不代表远端 commit；未复制 `.env`、运行时 home、会话、数据库或凭据。目录 0700、文件 0600，不入 Git。
- 目标解释器实跑使用 VPS 私有 `/tmp/assisthub-ui-audited-wo_um0ja`：同一代码白名单从 live **只读复制**到 source；patch bundle 是本轮工作树文件，测试在额外临时副本安装。独立空 HERMES_HOME、最小环境、synthetic app/secret/chat；真实 SDK / SessionStore / TurnRunner，网络 socket 和业务执行均 fake。未写 live 源码或真实 home，未启动 gateway、重启服务或发消息。
- 测试入口新增 `HERMES_UI_AUDITED_SOURCE_ROOT`，依赖必须是上述真实代码副本；缺失明确 skip，不以 fixture 冒充实测。CI 没有私有快照/SDK/精确 Git 对象时，对应分支未执行；以下本机及 VPS 执行均 **0 skip**。

### 本轮实际 RED → GREEN

1. 初始本机 RED：`python3 -m unittest test_patch_hermes_feishu_ui.AuditedPatchTests.test_audited_snapshot_keeps_diagnostic_bytes_and_has_no_fabricated_marker test_patch_hermes_feishu_ui.AuditedPatchTests.test_every_whole_file_and_unapproved_diagnostic_variant_refuse -q`，设 `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=deploy/hermes HERMES_UI_AUDITED_SOURCE_ROOT=/private/tmp/assisthub-hermes-audited-20261003`。**2 tests / 0.118s / 1 failure / exit 1**：真实快照 `--check` 因缺 marker 返回 1，正例期望 0；五个完整文件的额外注释、变更/移除诊断负例均被拒绝且无写入。
2. 固定 profile 后，本机首次 **19 tests / 31.975s / OK / 0 skip**，但这不能证明目标 Python 兼容。
3. 目标 VPS Python **3.12.14** 隔离副本实际 `patch_hermes_feishu_ui.py <source> --check` **exit 1**：`native boundary drift: gateway/platforms/base.py:send_final_ledgered`。证实 3.12 新增空 `type_params=[]` 改变 `ast.dump`。补单测 RED：`PortableSourceTests.test_only_empty_type_params_are_ignored_across_python_versions`，**1 test / 0.005s / ERROR / exit 1**（缺 `boundary_digest`）。
4. 最小修复只对 ClassDef/FunctionDef/AsyncFunctionDef 的 **空** `type_params=[]` 规范化；非空泛型和任何其他未来字段仍参与 digest。文件字节 SHA256 完全不受 AST 规范化影响。

最终本机命令：

```sh
HERMES_UI_AUDITED_SOURCE_ROOT=/private/tmp/assisthub-hermes-audited-20261003 \
HERMES_UI_SOURCE_ROOT=/Users/run176504/.hermes/hermes-agent \
HERMES_UI_PYTHON=/Users/run176504/.hermes/hermes-agent/venv/bin/python \
HERMES_UI_SDK_PATH=/private/tmp/assisthub-lark-ui-sdk.ASkcj7:/tmp/assisthub-lark-ui-sdk-20261002/lib/python3.9/site-packages \
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=deploy/hermes python3 -m unittest test_patch_hermes_feishu_ui -q
```

**20 tests / 30.155s / OK / exit 0 / 0 skip**。含原 c075 路径和 VPS snapshot 各自的安装后 E2E；本机测试驱动 Python 3.9、E2E Python 3.11.16。

主控独立验收回执（2026-10-03）：patcher 整组（含 audited/source root）**20 tests / 29.202s / PASS / 0 skip**。此为主控提供的实跑结果，不冒充 writer 重跑。产品代码已暂停；本记录收尾完成，兼容补丁产品基线已固定为 `1ded0cdc`，PR/合入由主控继续。

VPS 隔离 bundle 内实际命令（最小环境中 PATH=/usr/bin:/bin）：

```sh
HERMES_UI_AUDITED_SOURCE_ROOT=/tmp/assisthub-ui-audited-wo_um0ja/source \
HERMES_UI_PYTHON=/opt/hermes-agent/venv/bin/python \
HERMES_UI_SDK_PATH=/opt/hermes-agent/venv/lib/python3.12/site-packages \
HERMES_HOME=/tmp/assisthub-ui-audited-wo_um0ja/home \
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/tmp/assisthub-ui-audited-wo_um0ja/patch \
/opt/hermes-agent/venv/bin/python -B -m unittest \
  test_patch_hermes_feishu_ui.AuditedPatchTests \
  test_patch_hermes_feishu_ui.AuditedInstalledNativeTests \
  test_patch_hermes_feishu_ui.PortableSourceTests -q
```

**12 tests / 22.877s / OK / exit 0 / 0 skip**。实际 Python 3.12.14：check 只读、首次安装 compile、重复安装字节相同、完整文件及非允许诊断漂移拒绝、显式错误版本拒绝、旧 task 顺序兼容、普通写异常恢复、KeyboardInterrupt 后 check 拒绝且不自修、显式 recover 恢复原字节、恢复拒绝外部新编辑全部通过。真实安装 E2E 覆盖 progress/final/callback/原生接纳与恢复三分支；没有 HTTP。私有运行日志为该临时根的 `runtime-tests.log`，不入仓库。没有重跑无关产品包。

### 群目标与重启通知事实（只读；待主控执行授权）

2026-10-03 主控最新裁定：本轮 gateway 共享 unit 已服务 profile 的短暂中断属于已授权重启范围，school 等独立 unit 不得操作。允许临时把该 unit 所有已服务 profile 的既有 `gateway_restart_notification` 设为 false，仅改通知字段；私有备份并保留原 unset 状态，不改业务路由、权限或 home target。旧进程必须 quiet/draining 且实际活动数归零后才停止。只要求本次受控重启不向工作聊天发通知，不要求恢复磁盘后长期内存静默；启动/marker 通知阶段确已结束且恢复不会重发时恢复原字段。否则保持 false 至本轮 U5 结束后安全恢复，仅该恢复步骤可留待办。Git 集成后的 live 执行指令尚未下发，当前没有远端配置写入。

- 默认 bot 使用现有 **Lark domain**，显示名 **Jeon的秘书小姐**。SDK list/get 唯一匹配 **秘秘 UI 验收**，群模式，API 读回 **1 user + 1 bot**。真实目标只写私有 `/private/tmp/assisthub-lark-ui-u5-target-20261003.json`（0600）；未输出或写入仓库 chat ID/token，未读聊天内容。后续精确 allowlist 从该私有记录取值，不投工作私聊。
- `gateway_restart_notification` 可通过 `platforms.feishu`（兼容 extra）、原生 root `feishu` 或 `gateway.platforms.feishu` 配置；原生默认 true。只读核对 default/frugal 的这三个位置均无显式通知设置。default 的 legacy `gateway.json` 不存在，所查 default 配置及环境未配置 home target；`display.suppress_warning_notifications=false`。这不是已关闭通知。现有 `.drain_request.json` 与 `.restart_notify.json` 均不存在。
- 实际远端 `gateway/run_shutdown.py:_notify_active_sessions_of_shutdown` 先通知活动会话，再广播 home；`drain_control.write_drain_request(suppress_notification=True)` **仅屏蔽 home 关机广播**，不屏蔽活动会话。`gateway_restart_notification=false` 门控 shutdown、requester restart、startup/planned replay；新进程会读取新配置，不能假设改磁盘即可改变旧进程内存配置。SIGUSR1 / systemctl reload 是 drain+restart，**不是无重启的配置热加载**。
- 当前运行状态读回 `served_profiles=[default, ai-daily, frugal, link-intake, maint]`；是共享 unit，不能声称只影响 default。仅读取这些已服务 profile 的通知字段，发现 **frugal 的环境存在非空 `*_HOME_CHANNEL`**，其余四个没有；未读取目标聊天内容、未输出目标 ID、未改任何 profile。quiet 不能阻止原生 `_send_home_channel_startup_notifications` 对其他 served profile 的启动广播；主控现已授权所有已服务 profile 临时使用既有通知开关，覆盖 frugal，不再等待该范围裁定。最近一次状态 active_agents=0，active_work 为空；这只是 preflight 快照，不能替代部署当时的清空证明。原生 `_persist_active_agents` 使用包含消息/API/cron 的 `_active_work_count()`，外部 drain watcher 会刷新该合计。
- 后续最小执行顺序：先总控集成并固定候选；私有备份精确 patch 目标/配置及原不存在文件清单；核对源指纹；配置 default 的 test UI_MODE、精确群 allowlist 和既有通知开关。用现有 quiet drain 阻止新回合，等**当前 PID、状态新鲜且 draining、active_agents=0**；不以普通 running 时的旧零值或空 active_work 代替。保留 quiet marker 跨停止阶段，关闭启动通知后再启动；恢复服务健康后清除本次 marker。任一活动回合未清空、其他 served profile 的通知目标不能排除、或共享重启影响未获裁定即停在该 gate，不改其他 profile / school / SRE，不发送 `/restart` 到工作私聊。
- 回滚：包安装中断用已验证 `--recover`，它保留/拒绝外部编辑；成功安装后的运营回滚须依赖执行前私有原字节备份（journal 在成功后会删除），恢复原目标文件与配置、移除仅本次新增文件，并按同样静默 drain 门槛重启。不能把 `--recover` 宣称为成功安装后的卸载功能。
- 尚未部署、重启、真实外发或取得 U5。桌面国际 Lark 8.0.3 Light 可用由桌面 executor 报告；手机镜像连接失败只阻手机验收。电脑/手机 × 浅/深色、悬停、交互和真实网络行为仍待 U5，离线 E2E 不替代设备验收。

具体安全重启计划（仅计划，等待主控集成后下发 live 指令）：

1. 固定已合入 SHA，仅操作已授权共享 `hermes-gateway-7944f2ae.service`。按裁定临时关闭该 unit 所有已服务 profile 的既有通知开关，私有记录每处原值/原 unset，核实所有可能外发平台均被覆盖；不操作 school 等独立 unit。
2. 私有备份将修改的源码、配置、文件权限和原不存在文件清单；用实际 Python 3.12.14 对 live 目录仅执行 `--check`。任何指纹漂移即停止，不改 pin、不强制安装。待新进程采用的配置限定 default `UI_MODE=test`、唯一验收群 allowlist、既有 Lark domain，并核对启动通知关闭及待发 restart marker 不会另投工作私聊。
3. 使用现有 `write_drain_request(suppress_notification=True)`。确认当前服务 PID 对应的新鲜状态已进入 `draining`，且合计 `active_agents=0`；同时复核没有残留活动工作。未清空或读回失败则等待/停止，不用超时强杀推进，不以 quiet 代替该条件。
4. 保留本次 quiet marker，停止该 unit；确认旧进程退出后再安装，避免运行中混用源码。安装后用同一解释器 `--check`、compile 和幂等检查；不启动第二个 gateway。安装异常按 journal `--recover`，成功安装后的回退使用步骤 2 的私有备份。
5. 通知 gate 全部成立才启动同一 unit；核对新 PID、服务 active、默认 Lark 连接、test 模式与精确 allowlist。检查仍处于 drain 的状态，健康后清除仅本次创建的 marker，确认恢复接纳；不得通过工作私聊 `/restart`。健康失败不发测试消息，按原字节备份回滚并沿相同静默流程恢复。
6. 仅在主控 live 指令下向已锁定的验收群发送合成 U5 样例。任何无法证明的通知抑制/共享服务边界均作为停止条件；手机连接故障仅阻手机验收，不冒充全设备通过。

通知源码核对增量（只读，Git 集成可并行；尚非完整 live 放行）：

- 关机活动会话/home 分别经 `run_shutdown.py:_notice_allowed`；quiet 只跳过 home 广播，旧进程须先排空。被中断 cron 经 `_restart_notification_allowed`，不允许用强制超时中断代替清空。
- `/restart` 回执经 `run_notifications.py:_send_restart_notification` 的 launch config 开关；startup home 遍历 launch config 与 `_profile_configs`，逐目标检查开关；planned replay 用同一配置过滤 owed，并调用同一 startup 发送函数。全为 false 时 owed 为空，可解除 pending marker；重连 replay 仍走同一门控。
- 恢复磁盘会触发 secondary rescan：`run_profile_reconcile.py:profile_serve_signature` 监测 config/.env，`_profile_reconcile_watcher` 每 30 秒 rescan，`_start_one_profile_adapters` 重新加载并替换 `_profile_configs`。**按最新裁定，这不再是长期静默 gate。** 对已有 profile 的配置 rescan 本身不调用 home startup 通知；已连接/已排队重连的平台跳过重复创建。重连路径仅在 planned restart marker 存在时安排 replay。因此恢复前须确认本次 boot 通知任务实际完成、相关 marker 已清除，不能把启动等待超时当作任务已结束；若不能确认则暂保留 false 至 U5 后安全恢复，不修改原生通知机制。
- 此开关也不是所有自动外发的总开关：启动时 `_send_session_db_warning_notifications` 走 `present_notification`，不读 restart 开关；`_start_finish_wiring` 还调度已有 resume/restore，`_start_post_connect_services` 可恢复 pending update 通知。相关待发状态是否为空仍需定向只读确认，不读取聊天正文、不清除业务凭据或待办来制造通过。当前没有找到一个已证实同时覆盖上述路径和恢复后静默要求的单一进程级开关。

---

状态：**CODE_VERIFIED — 2026-10-03，限定下述离线路径**。原三项 review 问题完成 RED→GREEN，总控独立复跑及修复 diff 检查通过；最终产品基线为 **`2a3ccbd8af8d00a31d1b2091f1d5a64f34b3c5dc`**，后续文档提交不改变该基线。沿同一 PR #143 交付，待合并；U5、用户及生产验收仍未取得。2026-10-02 的暂停于 2026-10-03 明确解除，从 `f10c4156` 恢复同一 writer，无重新设计或重复全审；writer 现已结束。

1. **P1 已修复：累计容量永久耗尽。** 移除 cards/deliveries/live 暂存的 256 条人为总量门及相伴暂存驱逐；不删除任何事件、unknown、已消费选择或防重放凭据。129 个双槽回合、累计 258 张卡及 258 个暂存回合通过，原 unknown/选择/事件及 replay fence 保留。单条输入边界不变；增长成本见下文。
2. **P2 已修复：呈现工具暴露为步骤。** 在 UI Turn 统一隐藏 `tool_name='present_result'`、原生 `title='present_result'` 和 `title='present_result - synthetic'`；真实业务工具的 preview 含该单词不会误隐藏。legacy 输出不变。
3. **P2 已修复：无工具 cleanup 多发空进度卡。** 无可见步骤且没有 progress slot 时普通更新不 create；cleanup 关闭 Turn 但不发送，final 前的迟到步骤也不 create。已存在进度只 patch，执行中的空步骤 soft-timeout 仍可首次创建警告卡。

本轮只改两个 UI 模块、三个直接测试文件和本记录。品牌缓存未接入新路径仍仅披露，standard_icon 属原稿允许方案。历史 required CI 对 `defea128` 通过（1m40s），但该 job 不收集 deploy/hermes 测试；历史 76 项为总控独立本机验收，不替代本轮下述实跑。

### 2026-10-03 修复回执

总控正常 merge `origin/main` 的 `4109ec2c` 为 `25684122`，随后将实测的五个产品/测试文件固定为 `2a3ccbd8af8d00a31d1b2091f1d5a64f34b3c5dc`。新增学习窗口路由/权限与 UI 无重叠，本 worker 未改动、未重测其包。历史 `defea128` 不代替修后基线。

| 失败复现 | RED | 最小修复及 GREEN |
|---|---|---|
| 累计 deliveries/cards/live | task+delivery 共 60 项，exit 1；明确断言第 129 回合 progress 被 ui_journal_capacity 拒绝、既有一张卡后第 256 张 inactive 卡拒绝、既有一个暂存后第 256 个 live 回合拒绝 | 移除三个总量门，保留全部状态。重开 journal 后早期 unknown 不可重复 claim、不同 payload 仍冲突；已接纳事件和已选卡字节数据保持。 |
| 原生呈现工具 title | 同次 RED 中四个输入形式 subtest 暴露 hidden 步骤，期望仅 real 步骤 | 过滤移至 UI Turn.update，delivery 调用同一路径；legacy 及包含该单词的普通 preview 保留。 |
| 空更新/真实 cleanup | 同次 RED 产生空 progress；安装后真实 c075 TurnRunner finally 调用 stop_native_task_card_progress(chat_id, reply_to=..., metadata=...)，创建“完成 · 0 步”，E2E 1 FAIL、exit 1 | 无可见步骤且无槽时不发送。真实安装 E2E 覆盖无 update、空 update、原生 title、tool_name 四种输入，各自最终仅一条引用的普通结果。 |
| 空 cleanup→迟到可见步骤→final | 补入这一最短顺序后定向 1 FAIL、exit 1：迟到 web_search 在 final 前 create | 空 cleanup 同时 finish Turn。该顺序加入单测及真实安装 E2E；已有 progress cleanup 仅 patch，之后迟到也不增发。 |

首次 task/delivery RED 为 60 tests、8 failures（含四个 title subtest）；最后实际命令：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=deploy/hermes python3 -m unittest test_feishu_task_cards test_feishu_ui_delivery -q
```

结果：**60 tests（task 18 + delivery 42），1.855s，OK，exit 0，0 skip**。包含 soft-timeout 空步骤首次警告可 create、cleanup 只 patch 和迟到抑制正例；日志中的旧 patch 漂移 refusal 是预期负例。

```sh
HERMES_UI_SOURCE_ROOT=/Users/run176504/.hermes/hermes-agent \
HERMES_UI_PYTHON=/Users/run176504/.hermes/hermes-agent/venv/bin/python \
HERMES_UI_SDK_PATH=/private/tmp/assisthub-lark-ui-sdk.ASkcj7:/tmp/assisthub-lark-ui-sdk-20261002/lib/python3.9/site-packages \
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=deploy/hermes python3 -m unittest test_patch_hermes_feishu_ui.InstalledNativeTests -q
```

结果：**1 test，10.296s，OK，exit 0，0 skip**。精确 c075 完整临时源码安装、compile/import、真实 SDK 和 SessionStore，网络/模型端口 fake；实际 TurnRunner cleanup 新负例与原有 final/callback/恢复三分支同次通过。未重装依赖、未写运行时、未外发；没有扩大重跑无关包或重开集中评审。

总控独立复跑回执（2026-10-03）：task + delivery + InstalledNativeTests **61 tests、11.441s、OK、0 skip**，修复 diff 检查通过，精确产品基线 `2a3ccbd8af8d00a31d1b2091f1d5a64f34b3c5dc`。本条不冒充 writer 重复执行。未变更的 U1 结果/样式复用此前固定基线，原 patcher 完整测试回执保留；没有重跑全仓。

## 基线、范围与依赖

- 授权 main：`e868d927438e9861afc066d60c4a7e8bbfa7a4eb`；施工树：`/Users/run176504/Documents/Codex/assisthub/.worktrees/secretary-lark-ui-20261002`。
- 修前精确产品测试基线：**`defea128d058aa1f1b8998dc969d95ba3b96caab`**。总控已 scoped commit、推送并读回 remote；该 commit 仅打包当时已测产品字节。2026-10-03 修后基线见顶部回执。
- U1/U2 已由总控提交：`3ae0aef5e946316aab810c8e5d3c89ec18243af1`，此前总控独立复跑 style 3 + result 10 + task 16 PASS、CI PASS。writer 本轮未执行任何 Git 写操作。
- 精确真实上游：`/Users/run176504/.hermes/hermes-agent`，Git `c07501ec411b5364e5b12b7258c25a6a4c758545`，Hermes `0.21.4`；其 `venv/bin/python` 为 Python `3.11.16`。安装测试使用此对象的 `git show` / 完整 `git archive` 临时副本，不以合成上游或最新版代替。
- 上游 `pyproject.toml` 固定 `lark-oapi==1.6.8`。离线入口测试复用隔离 SDK 文件及依赖：`/private/tmp/assisthub-lark-ui-sdk.ASkcj7` 与 `/tmp/assisthub-lark-ui-sdk-20261002/lib/python3.9/site-packages`，未改 Hermes venv。
- 仅写授权的 UI 模块、相关 tests、两份合成 JSON 和本记录。task 模块额外修复状态属性与已安装模块 loader 属性同名的问题；未改旧 patcher。CONTROL/NEXT/index 的变动属总控，writer 未写。
- writer 未执行 Git 写操作；Git 集成和上传由总控完成。无人部署、重启或真实发送；本轮 UI diff 未改 Core、人物卡、模型路由、权限及批准卡 patch。

## U0 真实接线表

以下路径均相对上述精确上游根；patcher 固定版本并校验相关原生方法 AST，漂移先拒绝。

| 原生路径 / 函数 | 接线与复用机制 |
|---|---|
| `gateway/platforms/base.py`：`_canonicalize`、`_source_session_key`、`send_final_ledgered` | 复用冻结的 `RoutingIdentity`、实际 adapter、transport/runtime profile 和 native session key；仅宿主绑定可信 turn，拒绝推断 transport。UI final 消费固定结果槽，legacy 仍走原方法。 |
| `plugins/platforms/feishu/adapter.py`：`_on_card_action_trigger` | 仅截取 `assisthub.ui.v1` 的严格 card/revision/button ID；SDK app/chat/message/operator 与原卡范围校验。label 从本地原记录读取，以普通 TEXT 入站，不把按钮当命令/批准。其他 namespace 调回原入口。 |
| 同文件：`_dispatch_inbound_event`、`_process_inbound_message`、`_handle_message_with_guards` | 真实文字入站前关闭匹配的有效选择；按钮经 native build_source、actor 解析和 guarded handle_message。返回/排队不等于处理成功。 |
| 同文件：`_build_reply_message_body/request`、`_build_create_message_body/request`、`_run_blocking` | 使用实际 SDK 请求构造，一次固定 UUID 请求；仅首次 reply，后续 create 到可信 chat/thread。原发送重试器不用于 UI unknown 的重派。Patch/Get 使用 1.6.8 builder；编辑失败不另建消息。 |
| `gateway/run_turn.py`：`_hmwa_prepare_turn`、`_hmwa_user_transcript_entry`、`_handle_message_with_agent` | 宿主 PreparedTurn、persistence session/owner、active-turn token 绑定。窄 gate 放在 `event._heartbeat_execution_started = True` 后、业务 `_run_agent` 前，必须真实 transcript 写入并 `has_input_owner` 读回。 |
| 同文件：`_run_agent`、`_run_agent_display_settings`、`_proxy_stream_consumer`、`_hmwa_prepend_reasoning`、`_hmwa_runtime_footer_line` | 请求级呈现指引和 ContextVar；实际 `**turn_kwargs` 解析；注册仅呈现语义的 `present_result` toolset，使用原 registry 的 no-cache availability。UI 模式安静显示，不另发过程/尾随/推理消息。 |
| 同文件：`_run_agent_inactivity_warning`、`_run_agent_notify_long_running` | 仍执行的软超时更新原进度卡，不制造第三条消息；不把硬终止改成“仍在做”。 |
| `gateway/run_shutdown.py`：`_notify_active_sessions_of_shutdown` | 仅合格 UI source 的 active-chat 文案逐字替换；原生恢复仍负责接续，其他路径保留旧行为。 |
| `gateway/session.py`：`SessionStore.append_to_transcript`、`has_input_owner`、`mark_turn_active` | 复用实际 native transcript/active-turn 持久机制；本轮未修改 SessionStore 或 native 业务恢复。安装后测试真实调用临时 store，不以 mock receipt 代替。 |

现有 Feishu message-id JSON writer 与 card-action 内存去重没有原子业务接纳回执，不能据此宣称可靠接纳。本实现增加窄小私有 `feishu_ui_state.json`（runtime profile home），使用 flock、临时文件/fsync/replace 和目录 fsync；不新建数据库。只保存可信路由标识、按钮 label、选择/事件/发送状态及摘要，不保存整张卡或结果来源明细；journal 仍属于私人运行时数据，不应入 Git。

### 接纳 / 恢复合同

1. `available → selected` 与稳定事件 ID 同一持久写入；文字回复互斥关闭同用户/会话有效选择。先 commit 接纳，再持久 claim=`dispatching`，再经原生入口；UI patch 失败不会撤回接纳或阻止调度。
2. 业务之前记录 native session/input owner，并要求已成功持久化的 active-turn token；调用原生 user transcript 写入后读回 `has_input_owner`，只有明确读回才记 `native_admitted`。
3. 恢复先查原 native owner：明确未接纳且原 owner 不存活时仅恢复一次；已读回接纳交原生恢复、不重复注入；查询失败/不可判定持久 `unknown`，不报处理成功、不重新开放按钮。三个分支已在实际安装代码 + 临时真实 SessionStore 上执行通过。
4. 每个可信 turn 的 result/progress 各一个固定 slot；payload digest 只绑定首次内容，不参与 slot 身份。不同 payload 不能再开结果槽。发送 unknown 先读回，不重发、不走 fallback；只有明确未提交的拒绝才允许一次普通结果 fallback。SDK `code` 是业务码，HTTP 分类取 `raw.status_code`；408/429/5xx 和未分类响应保持 unknown。

## 官方 wire 字段与合成样例

核对日期 **2026-10-02**；下列官方正文由总控实际浏览器读取并提供字段证据。未发布额外文档快照，也未以本地 schema 缺失拒绝 wire renderer。

| 官方来源 | 实际采用字段 / 边界 |
|---|---|
| [Card JSON 2.0 结构](https://open.feishu.cn/document/feishu-cards/card-json-v2-structure) | `schema: '2.0'`、`body.elements`、`summary` object、`width_mode: default`；`style.color` 使用 **light_mode/dark_mode**，text_size 使用 default/pc/mobile。最多 200 tagged components（包括 plain_text），容器最多 5 层。 |
| [v2 interactive_container](https://open.feishu.cn/document/feishu-cards/card-json-v2-components/containers/interactive-container) | 正式 direction/margin/spacing/align/background_style/corner_radius/padding/width/height、behaviors callback.value/open_url.default_url、disabled/disabled_tips/hover_tips。空 behaviors 的悬停留 U5。 |
| [v2 plain_text](https://open.feishu.cn/document/feishu-cards/card-json-v2-components/content-components/plain-text) | div.text plain_text、text_size/color/align、**lines**；div width/margin/icon。无 font_weight/bold 字段，不虚构。 |
| [v2 collapsible_panel](https://open.feishu.cn/document/feishu-cards/card-json-v2-components/containers/collapsible-panel) | expanded=false，**background_color** 透明、border 省略；header title/icon/padding/width/vertical_align、icon_position/expanded_angle 正式键。 |
| [v2 markdown](https://open.feishu.cn/document/feishu-cards/card-json-v2-components/content-components/rich-text) | cus-* text_size、text_align、font color；tile/capsule 内转义后的单 markdown 替代 div+plain_text，保留容器几何。标题明确采用原稿 §7.5 的 **markdown 加粗 + 默认字号降级**，未宣称 cus-title 原生 bold 或设备字号已验收。 |

标准 11 行原结构 215 components；等效精简后 **190 components / 3 container depth / 5 tag depth**，未删关注行、来源箭头或悬停信息。tag depth 包含文本/图标，不等于官方容器层数。超出预算优先使用已存在 `detail_document_url`；无链接走普通结果，保留全部事实，不编造文档。复杂长列表视觉范围仍未覆盖。

允许目录内仅保存两个明确标记合成数据的 wire JSON：

- `deploy/hermes/fixtures/lark_ui/synthetic-result-11-disabled.json`：自洽 8 ok + 1 maybe + 2 todo，分组 5/4/2；**190/3/5**。与原稿 11 条却统计 9+1+2 的矛盾分开，不冒充真实课程结论。两个按钮默认 disabled、无 callback 绑定；来源均 example.org 合成路径。
- `deploy/hermes/fixtures/lark_ui/synthetic-progress-warning.json`：**44 components / 4 container depth / 6 tag depth**，summary 与面板标题均为 `完成 · 4 步 · 1 步出错`，warning_outlined/cus-maybe-fg。所有步骤/错误均合成。

两份 JSON 已实际加载、递归计数，断言 components≤200、container depth≤5、无 callback；结果两个 disabled，警告 summary 精确一致，exit 0。未发送。

## 2026-10-02 历史 RED → GREEN 与执行结果

公共前缀：`PYTHONDONTWRITEBYTECODE=1`；工作目录为施工树。RED 表为施工时的失败回执，GREEN 为实现后实际命令；不把缺依赖 skip 计作接线通过。

| 包 / 具体失败 | RED | GREEN / 实际覆盖 |
|---|---|---|
| U1/U2 渲染与进度 | 此前观察到缺 renderer/预算结构等失败，后实现真实 wire；原始逐条 stdout 未在本记录重放 | 总控固定 `3ae0aef5`，独立 style 3/result 10/task 16 PASS、CI PASS。本轮未重复无变更的全套 U1 检查。 |
| U3 journal、唯一槽与接纳 | 初始缺 delivery 模块；同 turn 不同尾随 payload 产生第二槽的断言失败 | `python3 -m unittest discover -s deploy/hermes -p test_feishu_ui_delivery.py -q` 最后 **37 tests、exit 0、0 skip**。覆盖持久 CAS、并发/范围、文字互斥、unknown、一次 fallback、native gate 与呈现消费。 |
| 原生入口具体修复 | 安装 E2E 实际 `_run_agent` 未绑定 UI：原函数参数是 `**turn_kwargs`；接纳后 UI render 抛错阻断调度；无链接长列表丢失语义事实；重启读回已选择 wire 未有精确图标/footer | 修正真实签名识别与 profile scope、接纳后的调度次序、完整语义普通 fallback、remote choice 更新；对应失败用例转 GREEN，含于 37 项及安装 E2E。SDK uri 模板断言另一次失败属于测试夹具，改查实际 paths.message_id，未以修改产品掩盖。 |
| HTTP 拒绝分类 | `code=230001, raw.status_code=400` 预期 failed，实际 unknown；37 项中 1 FAIL、exit 1 | 读取真实 SDK BaseResponse/RawResponse 后改取 HTTP 状态；同命令 37 PASS。503/408 保留 unknown。 |
| U4 patcher 七项 | patcher 不存在时七项 RED | 首装/重复/compile、check 只读、版本/方法漂移、预检失败不写、异常回滚、进程中断显式恢复/外部修改拒绝、旧新 task patch 顺序兼容 GREEN。 |
| 可移植测试入口 | 新断言 `require_source` 不存在，1 ERROR、exit 1 | 新入口使用 HERMES_UI_SOURCE_ROOT，默认 HOME/.hermes/hermes-agent；解释器使用 HERMES_UI_PYTHON 或 source/venv/bin/python。缺精确对象给 commit/路径原因 skip；缺解释器/SDK 明示 skip。无个人绝对源码路径硬编码。 |
| task 状态 / loader 属性冲突 | 已安装 adapter 的 `_assisthub_task_cards` 为模块，旧状态查找误复用；新增回归 RED | 状态改为 `_assisthub_task_card_turns`。`python3 -m unittest discover -s deploy/hermes -p test_feishu_task_cards.py -q` 最后 **17 tests、exit 0**。日志中预期漂移 refusal 是负例。 |

安装后完整检查命令（本机 **9 tests、exit 0、0 skip**）：

```sh
HERMES_UI_SOURCE_ROOT=/Users/run176504/.hermes/hermes-agent \
HERMES_UI_PYTHON=/Users/run176504/.hermes/hermes-agent/venv/bin/python \
HERMES_UI_SDK_PATH=/private/tmp/assisthub-lark-ui-sdk.ASkcj7:/tmp/assisthub-lark-ui-sdk-20261002/lib/python3.9/site-packages \
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s deploy/hermes -p test_patch_hermes_feishu_ui.py -q
```

9 项包括七项 patcher、一项入口可移植性、一条安装后 fake E2E。E2E 在完整精确 archive 安装后实际 import adapter/Base/RunTurnMixin、native frozen RoutingIdentity、真实 SessionStore 与真实 SDK；网络 socket 被拒绝，模型/业务执行及 im 端点为 fake。驱动 `_run_agent → 原生进度 → present_result → send_final_ledgered → SDK card callback → guarded TEXT → transcript gate`：正常链 create=2，其余原地 patch，首条 reply、次条 create，尾随/重复/迟到不增发；接纳处理一次。实际 store 恢复三分支为明确未接纳恢复一次、已读回不注入、查询失败持久 unknown/按钮仍消费。此为真实安装代码的离线跨边界证明，不是线上业务或客户端证明。

总控独立整组验收回执：显式 `PYTHONPATH=deploy/hermes`、`HERMES_UI_SOURCE_ROOT` 真实目录和 `HERMES_UI_SDK_PATH` 隔离目录，运行 style/result/task/delivery/patch 五个 unittest 模块，**76 项（3+10+17+37+9）、13.869s、OK、0 skip**。精确产品 baseline 为上述 `defea128d058aa1f1b8998dc969d95ba3b96caab`；此条为总控独立实跑回执，不冒充 writer 又重复执行。

可移植性负环境实际命令：`HERMES_UI_SOURCE_ROOT=/nonexistent/synthetic-hermes PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s deploy/hermes -p test_patch_hermes_feishu_ui.py -v`：**9 tests，8 explicit skips + 1 portable test PASS，exit 0**。因此 CI 没有源码/解释器/SDK 时，七项安装检查和 E2E **未执行**；不能依据该 exit 0 声称 CI 已接线验收。未新增下载平台。

原运行时只读检查：`PYTHONDONTWRITEBYTECODE=1 python3 deploy/hermes/patch_hermes_feishu_ui.py /Users/run176504/.hermes/hermes-agent --check` exit 0；随后 `git diff --exit-code c07501ec411b5364e5b12b7258c25a6a4c758545 -- gateway/platforms/base.py plugins/platforms/feishu/adapter.py gateway/run_turn.py gateway/run_shutdown.py` exit 0，四文件未改。`--check` 输出拟安装路径，不代表已安装。

总控独立 SDK 回执（writer 未重复安装/跑此项）：`/tmp/assisthub-lark-ui-sdk-20261002/bin/python`，Python3.9.6、官方 PyPI lark-oapi1.6.8；真实 CallBackToast/P2CardActionTriggerResponse/CallBackCard 经 `lark.JSON.marshal` 读回 `toast={'type':'info','content':'已经选过了'}`、card.type=raw/schema2.0；PatchMessageRequest/Body、GetMessageRequest 的 message_id/path/content 断言均 PASS。无 HTTP。urllib3/LibreSSL 警告不影响此序列化证明，也不据此声明网络兼容。版本对应 SDK [callback 源码](https://raw.githubusercontent.com/larksuite/oapi-sdk-python/v1.6.8/lark_oapi/event/callback/model/p2_card_action_trigger.py)。

## 未证明 / 非设备缺口

- unknown 没有 native message ID 时，im.get 不能按 UUID 证明消息存在/不存在；保持 unknown，无自动清除或重发。native owner 查询不可判定也保留 unknown；自动解决 unknown 未覆盖。PID 重用或原进程仍活着保守不重派。
- 普通回复采用请求级指引及诊断验证，不截掉事实；未证明模型输出始终满足全部段落/句子规则。超大普通 fallback 的平台字数/运输上限未做实际外发验证。
- 2026-10-03 已移除 journal/live 的人为终身总量门，不做回执清理。journal 单文件随历史增长，每次事务整体读取/比较、变更时整体序列化/fsync，内存、锁持有时间和磁盘写入成本随记录数增长；adapter 暂存也随该进程回合数增长。未做长期规模性能测量，不声明无限容量，不引入数据库/后台清理平台。单条语义输入、按钮数、卡片协议预算仍保留。
- 新 UI 进度渲染支持传入品牌 img_key，旧上传/cache 与 fallback 保留；新运行时 progress 调用尚未证明接入品牌缓存，standard_icon 为允许方案。本轮已证明原生 title 和 tool_name 的 present_result 隐藏，见顶部回执。
- 新旧模式、其他 profile/namespace 放行已做定向离线断言；未运行整套其他平台服务、生产 #99 批准卡或真实业务回归，不能由 fake 扩大承诺。
- 无设备、用户或生产验收：DEVICE_VERIFIED / USER_ACCEPTED / LIVE_VERIFIED 均未取得。原集中 review 的三项已按限定范围修复，其余披露项不冒充 U5 已通过。

## U5 本地清单与回滚

只在另行授权的独立测试群，绑定明确测试 chat；合成 JSON 默认 disabled，不能直接作为生产绑定卡。记录固定 commit、电脑/手机版本、浅/深色与脱敏截图/消息引用。

1. 原稿 §7.1：cus-* 背景深浅适配；必要时按原稿枚举色降级。
2. §7.2：无动作容器无悬停高亮；必要时分栏背景/text_tag 降级。
3. §7.3：手机胶囊 10px 不变形；必要时 8px。
4. §7.4：分隔线内缩；必要时整行贯穿。
5. §7.5：显式 markdown 加粗/默认字号降级的手机映射与标题显示。
6. §7.6：tile 两方向居中；必要时 24×24 降级。
7. §7.7：电脑/手机选择同步、首次/重复/文字竞争/unknown 四状态；无降级，必须修。
8. §7.8：无 header 的进度 summary 会话预览；无降级，必须修。

全部八项未验收。另补来源箭头/hover、真实链接、关注长列表、窄屏两按钮、折叠展开中的进度 patch、软超时仍执行且有后续交付，以及原批准卡/其他 profile；原稿 11 与统计 12 的矛盾、info 不显示可选统计、>预算无文档普通结果范围需向用户明示。不得因此启用生产私聊。

回滚优先 profile scoped `HERMES_FEISHU_UI_MODE=legacy`（本轮未操作运行时）。patch 中断保留私有 `.assisthub-feishu-ui-transaction.json`，`--check` 拒绝且不修；授权 sandbox 上显式 `--recover` 校验当前文件是前/后版本后恢复，外部独有修改拒绝覆盖。测试已证明异常回滚与进程中断恢复，不把逐文件 replace 当整包事务。完成安装后的源码撤回由总控按固定 commit/备份执行；`--recover` 只处理未完成安装。任何回滚均不得删除已接纳事件/原生 transcript、重新开放已消费按钮或重发 unknown。
