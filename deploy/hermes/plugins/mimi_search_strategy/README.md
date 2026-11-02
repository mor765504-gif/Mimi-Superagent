# Hermes 搜索策略 v1

2026-11-02。交付对象：可安装的原生策略插件候选；未部署。基线为 AssistHub `52cc5cdc331c1d64bf7a500d9e6f1d2bba93ecd2`，接线依据为 Hermes `c07501ec411b5364e5b12b7258c25a6a4c758545`。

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

操作示例（仅说明安装方式，本次未执行宿主安装）：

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

## 本轮实施与核对

新增策略插件和来源导航，保持现有执行层、主模型和 provider 选择不变。按用户要求不增加测试套件、基准任务集或独立验收工程。仅核对 Python 3.11 语法、JSON/manifest 和已读取的原生 hook/tool 接口。

未运行真实 Hermes 会话，未读取或使用账户凭据，未调用搜索 API，未执行 VPS 部署。实际搜索质量、运行中工具权限与来源覆盖不由静态核对证明；没有在这里标为已经线上生效。
