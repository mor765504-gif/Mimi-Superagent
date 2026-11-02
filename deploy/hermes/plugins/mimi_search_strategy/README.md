# Hermes 搜索策略 v1

2026-11-02。交付对象：原生策略插件 0.1.0；已安装到 VPS default profile，独立进程注入已验证，检索被原入口守卫拦截，在线 gateway 未重启。基线为 AssistHub `52cc5cdc331c1d64bf7a500d9e6f1d2bba93ecd2`，接线依据为 Hermes `c07501ec411b5364e5b12b7258c25a6a4c758545`。

## 固定设计

当前 Hermes 主模型负责：明确事实缺口 → 生成互补查询 → 选择原始资料 → 读取并定位 → 按缺口追搜或回答。

本插件只通过 `pre_llm_call` 向当前轮注入工作方法和最多两个相关来源导航。执行继续使用原生 `web_search(query, limit)`、`web_extract(urls, char_limit)`，长文继续用工具实际提供的保存路径和已授权阅读能力。原生 schema 是唯一调用契约；不把 Codex 的 `web.run` 字段当作 Hermes 已有字段。

选择本地策略 hook，而不是另建搜索 agent/service、复制整套 Pi/Codex 运行时，原因是现有 Hermes 已经有搜索、批量提取、截断后保存及工具循环。这是模型搜索行为的局部集成，不是搜索引擎、索引或新的持久化系统。

默认不切换检索后端，不引入 DeepSeek Search API，不读取 Codex 账户凭据，不强制依赖 OpenAI 私有端点。`lgwacker/codex-search-hermes` 是可选 provider 参考，不是本插件自动安装的依赖。策略运行在本地；现有后端是否访问外部服务仍由原来的宿主配置决定，本包不宣称把现有检索变成离线自建索引。

## 行为取舍

- 单一事实以 1～2 条查询起步；独立比较或多缺口以 2～4 条互补查询起步。这是可调整的行为默认值，不是程序强制配额。
- 查询语言跟资料产生地走；国内主体保留中文名称和文号，跨地区分别查原文，不把中文任务统一翻译成英文。
- 先定位实体，再定向原始发布者。搜索摘要只作候选，正文读取后才能据之作细节判断。
- 查不到链接时调整查询；链接存在但提取失败时更换已授权读取方式。重复搜索不能代替 JavaScript 页面、PDF 或权限问题的处理。
- 可靠性按材料能支持的主张判断，不使用“官方域名即可信”的通用打分。公司宣传、官方表态、个人体验及独立研究分别使用。
- 引用已有 URL/位置；原文、局部、摘要、转述和推断分开。预算耗尽时给出有边界的答案，不加固定多轮和多代理流程。

## 文件与接口

| 文件 | 作用 |
|---|---|
| `__init__.py` | 注册原生 hook；读本地文件、匹配主题并生成临时 context，不做网络 I/O。 |
| `policy.md` | 通用查询、阅读、追搜、中文实体、来源与停止规则。 |
| `source_guides.json` | 六类可选导航；域名是来源线索，不是访问 allowlist，也不证明内容为真。 |
| `plugin.yaml` | Hermes 原生 manifest。 |
| `README.md` | 本页合并设计、接入、来源、交付边界及回滚，不另设研究/验收项目。 |

代码接口：`register(ctx)` 注册 `pre_llm_call`；该 hook 返回 `{'context': build_context(user_message)}`。`select_guides` 只作本地关键词导航，最终问题类型和地区仍由现有模型判断。不修改用户偏好、人物卡、工具参数、工具结果、Core、权限、记忆和运行账本。

文件读取出错时记录不含用户内容的诊断，原生会话继续运行。`MIMI_SEARCH_STRATEGY_DISABLED=1` 可以停用注入。缓存仅包含本插件发布的静态文件；策略更新随新进程加载，不跨用户保存查询或研究状态。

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

回滚：在原 profile 停用本插件，或为进程设置 `MIMI_SEARCH_STRATEGY_DISABLED=1`。不回滚业务数据库、人物或其他插件，不影响原搜索后端选择。

## 来源与采用范围

以下材料用于提炼策略，不视为 ChatGPT 全部后台实现的公开证明，也未把其行为统计当作当前 GPT 的固定参数。

- [pi-gpt-search 逆向记录](https://github.com/mateusdcc/pi-gpt-search/blob/main/HOW-IT-WAS-EXTRACT.md) 与 [工作流程](https://github.com/mateusdcc/pi-gpt-search/blob/main/HOW-IT-WORKS.md)：由活动模型推进 search/open/find 等动作，工具执行与模型规划分开。协议客户端不是可自托管的服务器端搜索引擎。
- [Codex backend SDK 笔记](https://github.com/B4PT0R/codex-backend-sdk/blob/main/docs/backend-api.md)：作为协议和有状态操作参考；本插件不发送该私有端点请求。
- [AgenticSearchLens](https://github.com/mahsaama/AgenticSearchLens)：采用搜索触发、查询改写、来源选择和答案支持这四个分析维度，不运行其评测项目。
- [社区网络流量观察](https://suganthan.com/blog/how-chatgpt-picks-sources/)：采用先展开查询、后用实体/域名/精确短语收窄以及页内定位的动作模式；不复制其频率统计或内部 provider 身份推断。
- [Hermes provider 参考](https://github.com/lgwacker/codex-search-hermes/blob/main/plugins/web/codex/provider.py)：说明可以继续使用 Hermes 原生 `web_search`/`web_extract` 边界，本轮不复制其凭据解析及端点请求代码。
- [Hermes 原生 web 工具](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/tools/web_tools.py)：确认 `query` 单查询参数、`urls` 批量读取以及截断后续读契约。
- [Hermes hook 契约](https://github.com/NousResearch/hermes-agent/blob/c07501ec411b5364e5b12b7258c25a6a4c758545/website/docs/developer-guide/observer-hooks.md)：确认 `pre_llm_call` 在当前轮工具循环前触发，并可返回临时 `context`。

中文导航的一手入口与本轮访问范围记录在 `source_guides.json` 的 `source_notes`。本轮用户明确要求处理中文可靠信源；这不修改其其他任务的长期来源限制。数据库页面可能需要浏览器、下载或获得授权，不宣称所有入口均可直接抓取。

## 候选提交阶段的实施与核对（安装前）

新增策略插件和来源导航，保持现有执行层、主模型和 provider 选择不变。按用户要求不增加测试套件、基准任务集或独立验收工程。仅核对 Python 3.11 语法、JSON/manifest 和已读取的原生 hook/tool 接口。

未运行真实 Hermes 会话，未读取或使用账户凭据，未调用搜索 API，未执行 VPS 部署。实际搜索质量、运行中工具权限与来源覆盖不由静态核对证明；没有在这里标为已经线上生效。


## 2026-11-02 安装与唯一一次实际试用

结论：**安装与当前轮策略注入 PASS；原文检索与引用检查未通过。** 原有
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
