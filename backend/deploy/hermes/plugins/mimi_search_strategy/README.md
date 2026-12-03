# Hermes 搜索策略 v1.1

2026-11-25 升级记录（VNext16 W03）：在保留 v1 全部查询、原文阅读、中文可靠信源、阅读范围诚实披露与停止规则的基础上，升级本地策略至 `v1.1`（`[秘秘搜索策略 v1.1]`，`_MAX_POLICY_CHARS = 9000`）。新增纯文本/纯视觉/混合任务按需分流、优先复用已读网页原站图集与图注后再按剩余视觉缺口调用 `image_search`、仅在运行时支持并发时并行提交独立工具调用、精确选用宿主签发的 `src:...` / `img:...` / `evd:...` 引用并分离正文事实引用与图片承载出处、同会话追问引用复用，以及在用户明确禁止中文来源或要求不联网时本地停用可选中文来源导航。本节仅记录源码候选与本地单测，不替代真实模型/图像供应商端到端验收或生产部署声明。

2026-11-03 历史核对（v1 基线）：原生策略插件 0.1.0 已安装 VPS default profile，原生桌面后台单题搜索与提取已跑通。后续调度部署已重启生产 gateway，并读回确认搜索插件仍在启用列表；生产 gateway 的搜索请求尚未单独取证。v1 代码集成状态见 [PR #453](https://github.com/mor765504-gif/assisthub/pull/453)。v1 实测插件实现基线保留为 `c6f79ed132631fc53a99f565ff0fb108162038af`，原生接口参考为 Hermes `c07501ec411b5364e5b12b7258c25a6a4c758545`。

## 固定设计

当前 Hermes 主模型负责：明确事实与视觉缺口 → 生成互补查询 → 选择原始资料 → 读取并定位 → 按剩余缺口追搜或回答。

本插件只通过 `pre_llm_call` 向当前轮注入工作方法、最多两个相关来源导航及必要的静态边界提示。执行继续使用原生 `web_search(query, limit)`、`web_extract(urls, char_limit)` 以及宿主在同一会话实际注册的检索/证据/图像工具（如 `search_sources`、`read_source`、`build_evidence`、`image_search`），长文继续用工具实际提供的保存路径和已授权阅读能力。原生与宿主真实 schema 是唯一调用契约；不把 Codex 的 `web.run` 字段当作 Hermes 已有字段，也不在策略插件内发起网络请求、模型调用或状态持久化。

选择本地策略 hook，而不是另建搜索 agent/service、复制整套 Pi/Codex 运行时，原因是现有 Hermes 已经有搜索、批量提取、截断后保存及工具循环。这是模型搜索与视觉取证行为的局部集成，不是搜索引擎、索引或新的持久化系统。

默认不切换检索后端，不引入 DeepSeek Search API，不读取 Codex 账户凭据，不强制依赖 OpenAI 私有端点。`lgwacker/codex-search-hermes` 是可选 provider 参考，不是本插件自动安装的依赖。策略运行在本地；现有后端是否访问外部服务仍由原来的宿主配置决定，本包不宣称把现有检索变成离线自建索引。

## 行为取舍（v1 → v1.1）

- 单一事实以 1～2 条查询起步；独立比较或多缺口以 2～4 条互补查询起步。这是可调整的行为默认值，不是程序强制配额。
- 纯文本、纯事实、学术、政策与统计任务在图片无新增证据价值时不调用 `image_search`；视觉比较、实体空间对比（外观/房间/公共空间）与具体型号/代际辨析任务先复用已获取原站网页图集、`<figure>` 图注或仓库 README 截图，仅在仍存未覆盖视觉缺口且工具可用时补查 `image_search`，绝不拿近似型号或错误实体图充数。
- 仅在当前运行时支持并发工具调用且各调用彼此独立时并行提交；依赖前一步定位或原站读取结果的调用保持串行。
- 查询语言跟资料产生地走；国内主体保留中文名称和文号，港澳台补繁体/英文正式名，跨地区分别查原文，不把中文任务统一翻译成英文。用户明确限制只用英文、禁止中文来源或要求不联网时，文字与图片检索均严格遵守，且本地自动停用可选中文来源导航。
- 先定位实体，再定向原始发布者。搜索摘要与图像标题/图注只作发现候选，正文读取或获准视觉核验后才能作相应细节判断。
- 查不到链接时调整查询；链接存在但提取失败时更换已授权读取方式。重复搜索不能代替 JavaScript 页面、PDF 或权限问题的处理。
- 可靠性按材料能支持的主张判断，不使用“官方域名即可信”的通用打分。公司宣传、官方表态、个人体验及独立研究分别使用。
- 优先选用宿主签发的作用域引用（`src:...`、`img:...`、`evd:...`），将正文事实引用与图片承载出处分开，绝不猜测图片/网页 URL 或自造引用 ID；同会话追问优先复用已读材料与已选引用，仅对新缺口或时效变化补查。预算耗尽时给出有边界的答案，不加固定多轮和多代理流程。

## 文件与接口

| 文件 | 作用 |
|---|---|
| `__init__.py` | 注册原生 hook；读本地文件（校验 `policy.md` 非空且不超过 9000 字符）、匹配主题与静态约束信号并生成临时 context，不做网络 I/O 或持久化。 |
| `policy.md` | v1.1 通用查询、模态分流、并发边界、阅读、追搜、中文实体、来源可靠性与可信引用规则。 |
| `source_guides.json` | 六类可选导航；域名是来源线索，不是访问 allowlist，也不证明内容为真。 |
| `plugin.yaml` | Hermes 原生 manifest。 |
| `tests/test_search_strategy.py` | 覆盖纯文本、视觉、混合、连续追问、严格用户来源限制及 9000 字符策略上限的单元测试。 |
| `README.md` | 本页合并设计、接入、来源、交付边界及回滚，保留历史实测原记录。 |

代码接口：`register(ctx)` 注册 `pre_llm_call`；该 hook 返回 `{'context': build_context(user_message)}`（不拼接或回显用户原文）。`select_guides` 与 `inspect_turn_signals` 只作本地关键词导航与明确限制识别，最终任务模态和地区仍由现有模型判断。不修改用户偏好、人物卡、工具参数、工具结果、Core、权限、记忆和运行账本。

本地单元测试命令（仓库根目录执行）：

```sh
python -m unittest discover -s deploy/hermes/plugins/mimi_search_strategy/tests -p 'test_*.py'
```

文件读取或校验出错时记录不含用户内容的诊断并返回 `None`，原生会话继续运行。`MIMI_SEARCH_STRATEGY_DISABLED=1` 可以停用注入。缓存仅包含本插件发布的静态文件；策略更新随新进程加载，不跨用户保存查询或研究状态。

## 接入现有 profile

在实际 Hermes profile 宿主上，将本目录复制为该 profile 的 `plugins/mimi_search_strategy/`，并把 `mimi_search_strategy` 追加到原有启用列表；不要覆盖原有列表。插件使用的是现有上下文 hook，不需要覆盖任何原生工具，也无需重装 Harness。

操作示例（安装方式；2026-11-02 的实际操作和结果见下节）：

```sh
# 在已选中的目标 Hermes profile 环境中执行。
# 将 /path/to/assisthub 和 /path/to/profile 替换为该宿主的实际路径。
cp -a /path/to/assisthub/deploy/hermes/plugins/mimi_search_strategy \
  /path/to/profile/plugins/mimi_search_strategy
HERMES_HOME=/path/to/profile hermes plugins enable mimi_search_strategy
```

如目标目录已经存在，应在原版本上做正常差量更新，不要用上述复制命令产生嵌套目录。加载需使用该 profile 的后续新进程；不自动重启在线 gateway。检索、提取和文件工具只有本来被允许时才可调用；这个插件不授予权限。

回滚：在原 profile 停用本插件，或为进程设置 `MIMI_SEARCH_STRATEGY_DISABLED=1`；也可将本目录四份运行文件切回上一固定提交。不回滚业务数据库、人物或其他插件，不影响原搜索后端选择。

## 来源与采用范围

以下材料用于提炼策略，不视为 ChatGPT 全部后台实现的公开证明，也未把其行为统计当作当前 GPT 的固定参数。

- [pi-gpt-search 逆向记录](https://github.com/mateusdcc/pi-gpt-search/blob/main/HOW-IT-WAS-EXTRACT.md) 与 [工作流程](https://github.com/mateusdcc/pi-gpt-search/blob/main/HOW-IT-WORKS.md)：由活动模型推进 search/open/find 等动作，工具执行与模型规划分开。协议客户端不是可自托管的服务器端搜索引擎。
- [Codex backend SDK 笔记](https://github.com/B4PT0R/codex-backend-sdk/blob/main/docs/backend-api.md)：作为协议和有状态操作参考；本插件不发送该私有端点请求。
- [AgenticSearchLens](https://github.com/mahsaama/AgenticSearchLens)：采用搜索触发、查询改写、来源选择和答案支持这四个分析维度，不运行其评测项目。
- [社区网络流量观察](https://suganthan.com/blog/how-chatgpt-picks-sources/)：采用先展开查询、后用实体/域名/精确短语收窄以及页内定位的动作模式；不复制其频率统计或内部 provider 身份推断。
- [Hermes provider 参考](https://github.com/lgwacker/codex-search-hermes/blob/main/plugins/web/codex/provider.py)：说明可以继续使用 Hermes 原生 `web_search`/`web_extract` 边界，本轮不复制其凭据解析及端点请求代码。
- [Hermes 原生 web 工具](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/tools/web_tools.py)：确认 `query` 单查询参数、`urls` 批量读取以及截断后续读契约。
- [Hermes hook 契约](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/website/docs/developer-guide/observer-hooks.md)：确认 `pre_llm_call` 在当前轮工具循环前触发，并可返回临时 `context`。

中文导航的一手入口与访问范围记录在 `source_guides.json` 的 `source_notes`。数据库页面可能需要浏览器、下载或获得授权，不宣称所有入口均可直接抓取。

## 历史记录：v1 候选提交阶段的实施与核对（安装前）

新增策略插件和来源导航，保持现有执行层、主模型和 provider 选择不变。按当时要求不增加测试套件、基准任务集或独立验收工程。仅核对 Python 3.11 语法、JSON/manifest 和已读取的原生 hook/tool 接口。

未运行真实 Hermes 会话，未读取或使用账户凭据，未调用搜索 API，未执行 VPS 部署。实际搜索质量、运行中工具权限与来源覆盖不由静态核对证明；没有在这里标为已经线上生效。


## 2026-11-02 安装与唯一一次实际试用

该次 CLI 结论：**安装与当前轮策略注入 PASS；原文检索与引用检查未通过。** 原有
`default_ingress` 拒绝独立 CLI 会话的工具调用；没有搜索后端成功结果、原文读取或
已核验引用。本轮不改设计、不新增测试套件或评测工程、不修改入口权限、不再跑第二条。

### 对象与安装

- 固定实测插件提交：`c6f79ed132631fc53a99f565ff0fb108162038af`，PR #453，
  分支 `codex/hermes-search-strategy-20261102`。后续文档提交不改变这个实测基线。
- 线上 gateway 的解释器为 `/opt/hermes-agent/venv/bin/python`；同安装的 CLI 报告
  Hermes `0.21.4 (2026.9.21)`、Python `3.12.14`、OpenAI SDK `2.24.0`。
  `/opt/hermes-agent` 没有 `.git`，不能核定其 upstream Git SHA，也不把本机
  `c07501ec` 当作线上 SHA。现场源码具备 `pre_llm_call` 及当前轮 context 注入接口。
- 根据 gateway 进程环境核定目标：`HERMES_HOME=/home/hermes/.hermes`，profile `default`。
  安装目录：`/home/hermes/.hermes/plugins/mimi_search_strategy/`；五个文件与候选提交
  逐文件 SHA-256 比对全部相等。没有改装本机 Hermes 或其他 profile。
- 原启用项按原序保留：`mimi_tavern`、`default_ingress`、`group_claim`、
  `mimi_terminal_sandbox`、`mimi_capabilities`、`mimi_media_ingress`、
  `wecom_chat_guard`、`wecom_outbox`、`mimi_desk_ingress`；末尾追加 `mimi_search_strategy`。
  配置解析对比证明仅有 `plugins.enabled` 的这一项追加。
- 主模型仍为 `deepseek-official / deepseek-flash`，原端点
  `https://api.deepseek.com/v1`；`web.search_backend` 和 `web.extract_backend` 仍为
  `parallel`，提取上限仍为 60000。人物、记忆、权限和其他配置未改；原有 SOUL、memories
  及插件非缓存文件的前后比对无变化。
- 原配置备份：`/home/hermes/.hermes/backups/search-strategy-453-20261102/config.yaml`。
  回滚时从原启用列表移除本插件即可；若恢复备份，先确认没有后续配置更改。

### 加载及真实请求证据

使用 gateway 的现有环境、hermes 用户和该 profile 的原 CLI toolsets，启动一个新的原生
`hermes chat --oneshot --query-file … --format stream-json` 进程；没有 `--model`、
`--provider`、`--toolsets`、`--yolo` 或忽略配置/人物的选项。CLI 入口仍受原守卫控制，
没有伪造 Feishu/WeCom 消息或可信入口凭证。

- 独立 PID `1664312`，新 session `20261102_224849_2634d4`，2026-11-02 22:48（+08）。
- 一次性进程包装器只在 `httpx.Client.send` 发送边界观察实际 JSON，不修改请求，
  记录请求摘要、策略标记位置和响应状态，不保存凭据或完整私人提示词。
- 会话工具循环的 **6 次**真实 POST 请求，模型均为 `deepseek-flash`，每次
  `messages[1].role=user` 的内容均含一次 **“秘秘搜索策略 v1”**，HTTP 均为 200。
  用户题目没有这个标记，包装器没有添加它；这证明候选插件 hook 已在实际请求路径执行，
  不依赖模型自述。第一请求 payload SHA-256：
  `1504f1201d0563218615790be7240a6774cdcd31e50f2c5dc524161c02ae59da`。
- 另观察到结束后的第 7 次无工具模型请求，未包含策略标记；session 的
  `title_source=llm`、`api_call_count=6`。不把这次辅助请求算作主工具循环注入证据。
- 线上 `hermes-gateway-7944f2ae` 前后均为 PID `1457756`，启动时间仍为
  `2026-10-28 06:16:06 +08`。未重启，未声称旧 gateway 已热加载本插件。

### 唯一检索与实际调用

题目：国家统计局公布的 2024 年全国城镇非私营单位与私营单位就业人员年平均工资
分别是多少，统计口径有什么关键区别？要求读原文，附原始来源及发布日期；不保存记忆。

工具调用来自该 session 的持久化 `messages.tool_calls` 与对应 tool 回执：

| 顺序 | 工具 | 实际参数摘要 | 结果 |
|---|---|---|---|
| 1 | `web_search` | `query="国家统计局 2024年城镇非私营单位就业人员年平均工资 私营单位"`, `limit=8` | 入口拒绝 |
| 2 | `web_search` | `query="site:stats.gov.cn 2024年平均工资 城镇非私营单位 私营单位 解读"`, `limit=8` | 入口拒绝 |
| 3 | `web_extract` | `urls=["https://www.stats.gov.cn/sj/zxfb/202505/t20250516_1960220.html"]` | 入口拒绝；此 URL 未由成功搜索或读取核实 |
| 4 | `terminal` | `curl` 探测 `https://www.stats.gov.cn/`，超时 12 秒 | 执行前拒绝，没有实际 curl 结果 |
| 5 | `browser_exec` | 尝试打开统计局首页并读取页面信息 | 执行前拒绝 |
| 6 | `tool_describe` | `names=["mcp__public_research__research_public"]` | 入口拒绝；没有调用该 MCP 研究工具 |
| 7 | `execute_code` | 尝试通过 `hermes_tools.web_search` 查询同题，`limit=5` | 执行前拒绝；内部搜索未执行 |

七条回执均为 `可信default入口验证失败，P3/P4操作未执行。`。
现场 `default_ingress` 要求实际任务会话身份及 bridge 注册/签发；异常路径在
`pre_tool_call` 返回 `action=block`。这说明失败发生在既有入口守卫，不能归因于
Parallel 后端、统计局网站或正文提取质量。单次进程退出码 0 只代表正常结束，不代表检索成功。

最终回答承认没有打开原文，但仍给出标注为未核实的记忆数字及统计局栏目/数据门户入口。
这些不是本次成功检索得到的证据，不能当作已核验引用。观察到模型在守卫拒绝后仍尝试
多条工具路径；本轮只记录行为，不修改策略或权限来扩大检查。

### 错误与证据保存

- GitHub 连接器不可用，改用现有 Git/`gh` 读取 PR 和精确候选分支。
- 初始 SSH 沙箱访问失败；获工具执行许可后连通，未改网络配置。
- 安装临时脚本两次 YAML 拼接候选未通过写前校验（一次语法错误、一次列表等值失败）；
  均未写入配置。按实际块列表缩进修正后，通过“仅追加一项”解析比较再写入。
- CLI 启动提示 `GITHUB_PERSONAL_ACCESS_TOKEN` 未设置并保留原占位符。未修改凭据，
  本题未调用 GitHub 工具；这条告警与七条入口拒绝分开记录。
- 私有原始证据保留在 VPS
  `/home/hermes/.hermes/logs/search-strategy-pr453-20261102/`：
  `wire.jsonl`、`tool-events.json`、`stdout.jsonl`、`stderr.log`、单次启动/观察脚本及题目。
  全量会话、配置备份和凭据不进入 Git。公开交付仅为本节摘要和 NEXT 索引。


## 2026-11-02 桌面后台追加试用（用户后续授权）

**本次桌面后台单题链路 PASS：真实中文搜索 → 原文提取 → 有来源的最终回答。**
先前 CLI 的七次入口拒绝保留为真实历史；不能据此推断 Hermes Desktop 后台也不可用。
用户先要求改走 GUI，但 Computer 工具没有获准控制 Hermes，未实际操作 GUI；
随后用户明确要求后台测试，本节只报告原生桌面后台接口结果，不冒充 GUI 点击验收。

### 入口与注入证据

- 桌面连接配置指向 `hermes@103.69.128.18`，实际已运行的独立后台为 PID `1676152`，
  `hermes serve --isolated --host 127.0.0.1 --port 0 …`，现场端口 `35285`。
- 通过该后台正常提供的 loopback bootstrap 认证和 `/api/ws` JSON-RPC，执行
  `session.create(profile=default)`、`prompt.submit`，只发送与前次相同的中文题目。
  不改后台源码，不改会话认证或守卫，不伪装飞书/企微身份，不覆盖模型、工具集或权限。
  临时客户端不操作桌面窗口；认证 token 仅在进程内使用，不写入交付记录。
- 新 runtime session `2ee891db`，持久化 session `20261102_232526_f0ff75`，
  `source=desktop`，标题“搜索策略 PR453：桌面后台检索检查”；模型 `deepseek-flash`。
  后台返回 `status=complete`，`api_call_count=4`、`tool_call_count=4`。
- 本轮 user row `10132` 的显示内容不含“秘秘搜索策略 v1”，实际模型输入侧的
  `api_content` 含该标记（2967 字符），SHA-256 为
  `131e5866418e3e5965d1bdf14ae35459a091743a9fbea0905653859c86b9fdb0`。
  这是本轮持久化的模型输入装配副本，不是模型自述；与上一节 CLI 的 HTTP 发送边界观察
  是两种分别注明范围的证据，本次没有给正在运行的桌面服务注入抓包代码。

### 实际工具与引用

| 顺序 | 工具及参数 | 观察结果 |
|---|---|---|
| 1 | `web_search(query="国家统计局 2024年城镇单位就业人员年平均工资 非私营单位 私营单位", limit=8)` | `success=true`，8 条结果，约 1.23 秒 |
| 2 | `web_search(query="site:stats.gov.cn 2024年城镇单位就业人员年平均工资情况", limit=8)` | `success=true`，8 条结果，约 1.24 秒 |
| 3 | `web_extract(urls=[统计局主发布页], char_limit=30000)` | 提取 3310 字符，`error=null`，约 2.38 秒 |
| 4 | `web_extract(urls=[同文信息公开版], char_limit=40000)` | 提取 6122 字符，含统计范围等附注，`error=null`，约 0.99 秒 |

两次已成功提取的原文是
[主发布页](https://www.stats.gov.cn/sj/zxfb/202505/t20250516_1959826.html)和
[信息公开版](https://www.stats.gov.cn/xxgk/sjfb/zxfb2020/202505/t20250516_1959826.html)。
最终回答给出非私营 124110 元、私营 69476 元，2025-05-16 发布，并解释注册类型、
5 人及以上城镇法人单位、排除个体工商户/自由职业者、税前工资等口径；这些核心结论
在本次提取正文中有依据。第二次提取补齐第一份提取中没有完整给出的附注。

最终还引用了[统计局解读](https://www.stats.gov.cn/sj/sjjd/202505/t20250516_1959829.html)及
[英文版](https://www.stats.gov.cn/english/PressRelease/202505/t20250520_1959885.html)；
两者出现在本次真实搜索结果中，但没有单独执行正文提取，不能将四条引用全部称为
已经完整读过原文。“结构上自然偏高”等解释也不是本次检查证明的因果结论。
本节证明的是这一题的搜索、阅读和回答链路，不证明全面搜索质量提升。

### 保持现状与记录

本轮无工具错误，未再次触发 CLI 的入口拒绝。主模型、Parallel 搜索/提取后端、人物、
记忆、权限和原有插件文件未改。与首次安装备份对比，只有两项额外的
`display.in_app_tips`、`display.in_app_tours` 显示设置；配置 mtime 为
2026-11-02 23:00:42 +08，早于本轮 23:25 的后台请求，本轮没有回滚这些先前更改。
线上 gateway 仍为 PID `1457756`、启动于 2026-10-28 06:16:06 +08，未重启。

私有证据目录：`/home/hermes/.hermes/logs/search-strategy-pr453-desktop-20261102/`，
含原题、原生 RPC 事件、session 元数据及最终结果。全量事件不进 Git；没有新增测试套件、
评测工程或修改插件实现，实测插件基线仍为 `c6f79ed132631fc53a99f565ff0fb108162038af`。

## 2026-11-03 接入核对与生产进程后续记录

本次核对读取 PR #453 的 `676b5cf9f635ad3eefa7fabee8ae0aeeac45e5af`、
main 的 `b3ff7cc5f97f98a70e373658525dacb25686ce7a` 及后续 Actions 原始日志。
四个运行文件与已安装、已实测的 `c6f79ed` 相同；仅补正文档与状态索引，不重新安装、
替换配置、修改业务插件或重复启动搜索试用。

- **安装及注册：已有记录。** 目标仍是 `/home/hermes/.hermes/plugins/mimi_search_strategy/`，
  default 的 `config.yaml` 已追加启用项。无需再复制目录或重写整个插件列表。
- **真实生效：桌面后台单题已证明。** 沿用上节原生 session 的策略输入、两次
  `web_search` 和两次 `web_extract` 成功证据；未变代码无需因文档更新重新测试。
- **生产进程：后续已经刷新。** [PR #454](https://github.com/mor765504-gif/assisthub/pull/454)
  的[部署记录](https://github.com/mor765504-gif/assisthub/blob/b3ff7cc5f97f98a70e373658525dacb25686ce7a/docs/reports/mimi-orchestration-v1-deployment.md)
  记载旧 PID `1457756` 经原生 drain 后退出，新 PID `1787235` 启动。
  [后置检查原始日志](https://github.com/mor765504-gif/assisthub/actions/runs/41487433782/job/125421354929)
  在 2026-11-03 01:03:52 +08（2026-11-02 17:03:52 UTC）读回
  `configuration.enabled_plugins`，包含原九项、`mimi_search_strategy` 与后加的
  `mimi_orchestration`；同次控制 socket/API 为 running、HTTP 200，drain 标记已移除。
  因此上文“未重启”仅描述 11 月 2 日两次试用当时，不能继续作为待办。
- **证据边界：** 配置读回和进程重启不替代生产 gateway 某一真实请求的 hook/工具证据。
  本次环境没有 VPS SSH 凭据，以上是读取具名日志，不是本次现场操作；
  不声称所有生产入口或其他 profile 已完成搜索实测。

需要在宿主复读时，复用已有只读检查；不重跑部署脚本：

```sh
# 在 VPS 的 assisthub checkout 仓库根目录执行。
sudo systemctl show hermes-gateway-7944f2ae.service \
  -p ActiveState -p SubState -p MainPID -p User -p WorkingDirectory -p ExecStart
sudo bash deploy/gha/mimi-vnext-inspect.sh
```

该脚本已在上述后置检查实际运行，读取同一 default profile 的启用列表、原生控制状态及
现有 API 健康，不调用模型、不写配置。它是安装/运行状态读回，不冒充搜索 hook 调用检查。
无需因这次主线集成再次重启；也不把 `systemctl reload` 当成已证明的插件热加载方式。
若需要补生产行为证据，只在原已授权入口发一个检索问题，核对本轮策略输入及原生
搜索/提取回执；不通过修改 `default_ingress` 放行独立 CLI。

### 本次代码与 CI 边界

原生发现、manifest、`register(ctx)` 和 `pre_llm_call` 契约复核未发现需修补项。
现有 [required job 125369942667](https://github.com/mor765504-gif/assisthub/actions/runs/41472639554/job/125369942667)
在安装依赖时因 `OSError: [Errno 28] No space left on device` 退出，产品 suite 尚未开始；
installed-student/public-extract 的作业也停在依赖安装环节，两个 engineering 作业成功。
不将这些未运行检查记为通过，不修改 CI、依赖或分支保护来消除失败。PR 普通合并状态以
GitHub 为准，与以上安装、实测和 CI 事实分别报告。
