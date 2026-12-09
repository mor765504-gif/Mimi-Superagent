# 邮件查询委派：本地源码核对与配置

核对日期：2026-09-30。Hermes 源码根目录为 `~/.hermes/hermes-agent`，Git HEAD 为
`c07501ec411b5364e5b12b7258c25a6a4c758545`，核对时工作树干净。
下文 Hermes 的 `文件:行号` 均相对于该根目录；这是本地版本事实，不代表服务器版本或线上验收。
本交付没有调用模型、邮箱或服务器，没有部署。

## 结论与推荐配置

子代理的官方 API 路由、thinking 开关和迭代预算可以配置；**在这版 Hermes 中，不能通过
config.yaml 给 `delegate_task` 设置独立于主代理的工具白名单**。
公开 schema 没有 `toolsets`，正常构造路径硬编码 `toolsets=None`（`tools/delegate_tool.py:365-393,643-671`）。
不要添加 `delegation.toolsets`、`allowed_toolsets` 或 `delegation.thinking` 等未实现的键。

[config.snippet.yaml](config.snippet.yaml) 是最接近需求、可强制执行的回退配置：

- 子模型固定 `provider: deepseek` / `model: deepseek-flash`，`reasoning_effort: "none"`；
  六次迭代、一层深度、每批最多一个子任务、最多一个后台委派槽位，摘要正文上限 1000 字符。
- `platform_toolsets.feishu` 只保留 `delegation`、`mcp-google-workspace-ro`、
  `mcp-google-workspace-University-ro` 及这两个 MCP 的裸 server 名别名；配合显式禁用自动补回的
  Feishu / context-engine / connections 工具。子代理继承后剔除委派工具，仅剩两个只读 MCP 工具集。
  邮件查找不需要 Core，所以没有加入 `mcp-assisthub-core`。
- **这也会缩减主代理的工具集**，失去 web、Core、todo 等现有秘书能力；须由总控选择是否采用。
  它不是可以无影响地直接追加到当前 Feishu 列表的配置。保留其他平台的列表和 MCP server 定义。
  `agent.disabled_toolsets` 对整个 profile 生效，包括 cron；须保留原有禁用项并评估影响。
  若启用了其他工具插件，还须把它们的 toolset 名合并到禁用表，先检查实际工具解析结果再使用。

若必须保留 `default` 的全部秘书工具：仅在现有 Feishu 列表追加 `delegation` 与两个只读邮箱
toolset，可获得上下文隔离，但子代理也会继承其他允许的工具，这不满足严格邮箱白名单要求。
最近的完整方案是另设只读邮件 profile（该 profile 内主子代理共同受限），或在 Hermes 的
`_build_children` 路径加入由可信配置传入、与父工具集取交集的子代理白名单，并补测试。
当前内置 `delegate_task` 不能指定另一个 profile；不能把另设 profile 说成默认窗口已自动接通。
以上源码改动和 profile 接线均不在本次拥有路径内，尚未实现。

## 配置键及源码依据

委派块由 `_load_config` 读取当前 `HERMES_HOME` / profile 的配置（`tools/delegate_tool_config.py:437-455`）。
以下列出这一版本相关的配置，不要求全写入；片段只选用其中八个键。

| 键 | 源码语义 / 默认值 | 依据 |
|---|---|---|
| `delegation.model`, `provider` | 空值继承；非空固定子代理路由 | `tools/delegate_tool_config.py:370-435,488-513` |
| `delegation.base_url`, `api_key`, `api_mode` | 显式端点优先；端点分支未给 key 会继承父 key；协议自动探测或显式指定。官方 provider 方案不写这三项 | `tools/delegate_tool_config.py:328-368,416-435` |
| `delegation.fallback_providers` | 未固定路由可继承父 fallback；固定路由不借用父链；`[]` 禁用 fallback | `tools/delegate_tool_config.py:468-485,589-593` |
| `delegation.request_overrides` | API 参数覆盖；`extra_body` 合并一层；不需要用于本片段的 thinking 开关 | `tools/delegate_tool_config.py:287-307,424-435` |
| `delegation.reasoning_effort` | 空值继承父 reasoning；`"none"` 或 YAML `false` 关闭 | `tools/delegate_tool_config.py:568-588`; `hermes_constants.py:1276-1288` |
| `delegation.max_iterations` | 默认 250；配置为权威，调用方传入值被忽略；是迭代预算而非总 token / 秒数上限 | `hermes_cli/config_defaults.py:1333-1334`; `tools/delegate_tool.py:481-488,237-248` |
| `delegation.max_summary_chars` | 默认 24000，0 关闭静态上限；与父剩余窗口的动态预算取较小值；被裁剪正文附带额外文件指针和说明 | `tools/delegate_tool_results.py:187-223,266-294` |
| `delegation.max_concurrent_children` | 默认 10，下限 1，无硬上限；限制每批子任务数及后台槽位 | `tools/delegate_tool_config.py:93-108,121-132`; `tools/delegate_tool_tasks.py:80-85` |
| `delegation.max_spawn_depth`, `orchestrator_enabled` | 默认深度 1、开关 true；深度下限 1；关闭开关令子代理为 leaf | `tools/delegate_tool_config.py:151-173`; `tools/delegate_tool.py:187-191,472-479` |
| `delegation.inherit_mcp_toolsets` | 默认 true；**只有内部调用显式传非空 toolsets**时，false 才阻止额外继承父 MCP；正常模型委派无效 | `tools/delegate_tool_config.py:175-177`; `tools/delegate_tool_toolsets.py:98-109`; `tools/delegate_tool.py:391` |
| `delegation.child_timeout_seconds` | 默认无主动超时；正数是无进展超时、下限 30 秒，非总运行时间；可用环境变量 `DELEGATION_CHILD_TIMEOUT_SECONDS` | `tools/delegate_tool_config.py:134-149` |
| `delegation.oneshot_max_children` | 默认 2；有限一次性 CLI 运行的累计子任务预算，0 不限；交互/gateway 不计入 | `tools/delegate_tool_config.py:85-90`; `tools/delegate_tool.py:420-438` |
| `delegation.independent_completions` | 默认 false，后台批次一条合并完成消息；true 按任务/组分别送回 | `tools/delegate_tool_config.py:110-113`; `tools/delegate_tool_dispatch.py:367-382` |
| `delegation.subagent_auto_approve` | 默认 false，CLI 子线程危险命令自动拒绝；gateway 使用自身审批队列；不是 MCP 读写权限开关 | `tools/delegate_tool_config.py:35-59` |
| `delegation.compression_threshold_tokens` | 默认 0；可选子代理压缩触发上限，不是请求硬 token 上限 | `tools/delegate_tool.py:119-153`; `hermes_cli/config_defaults.py:1322-1329` |
| `delegation.worktree_isolation` | 默认 false；仅 Git / local backend 的工作目录隔离，邮件任务不需要 | `tools/delegate_tool_config.py:115-119` |
| `delegation.surface_child_process_notifications` | 默认 false；子进程通知控制，不屏蔽委派完成结果 | `hermes_cli/config_defaults.py:1364-1367` |
| `platform_toolsets.feishu` 中的 `delegation` | 平台列表由工具加载器解析；委派 toolset 的准确名称为 delegation，提供 delegate_task | `hermes_cli/tools_config.py:576-615`; `toolsets.py:157`; `tools/delegate_tool.py:737-747` |
| `agent.disabled_toolsets` | 全 profile 禁用表，工具解析最后应用，子代理继承；片段显式禁用 feishu_doc / feishu_drive / context_engine / connections | `hermes_cli/config_defaults.py:259`; `hermes_cli/tools_config.py:622-628`; `tools/delegate_tool_toolsets.py:112-122`; `toolsets.py:129-131,172-173` |
| `agent.system_prompt` | 主 profile 的临时系统规则；本仓库 sample 只追加四行 | `gateway/run_config_loaders.py:93-99` |

`delegation.max_async_children` 已废弃并忽略，不应填写（`tools/delegate_tool_config.py:121-132`）。

## 模型、provider 与 thinking

未配置路由时继承父模型/provider/有效客户端端点。显式 `base_url` 走直接端点分支；否则
显式 `provider` 通过 `resolve_runtime_provider` 取得完整端点、key 和协议，缺凭据或端点会拒绝创建；
`model` 优先于 provider 的默认模型（`tools/delegate_tool_config.py:370-435,488-548`）。
固定 provider 会清除父 ACP 传输及 OpenRouter 路由过滤；`fallback_providers: []` 禁止借 fallback
切回主代理路线（`tools/delegate_tool_config.py:468-485,543-548,589-596`）。

官方 provider 的 catalog 列表是 `deepseek-flash`、`deepseek-v4-pro`（`hermes_cli/models_catalog_static.py:216`）。
DeepSeek provider 实现明确识别无版本号的 `deepseek-flash`，端点是 `https://api.deepseek.com/v1`，
环境变量为 `DEEPSEEK_API_KEY`（`plugins/model-providers/deepseek/__init__.py:18-50`）。
因此本片段采用 catalog 的 `deepseek-flash`，不把 OpenRouter 的带斜杠 ID 填到官方 API。
源码的视觉元数据将它归入 V4.1 Flash（`agent/models_dev.py:619-636`）；没有在线确认厂商当前模型别名。

`reasoning_effort: "none"` 解析为 `{"enabled": false}`；DeepSeek provider 调用
`thinking_toggle_extras`，生成 `extra_body.thinking.type: disabled`，且不发送 reasoning_effort
（`hermes_constants.py:1284-1286`; `plugins/model-providers/deepseek/__init__.py:28-43`;
`agent/reasoning_effort.py:195-215`）。不需要虚构 `thinking: false` 配置键。
还需总控检查 profile 的 `DEEPSEEK_BASE_URL` 覆盖及凭据池端点，确保实际路由仍是官方 API
（`hermes_cli/providers.py:55`; `tools/delegate_tool_config.py:239-284`）。

## 工具、深度与并发：哪些真正受限

`_resolve_child_toolsets` 可以在内部 API 做交集限制，但普通模型调用总是传 `None`，继承父工具集。
父 disabled toolsets 继续继承；leaf 剔除 `delegate_task`、`clarify`、`memory`、`send_message`、
`cronjob_manage`，混合 bundle 里的阻止工具也按工具级别扣除（`tools/delegate_tool_toolsets.py:13-21,56-123`）。
这不是 Gmail 写操作过滤器：继承读写 Gmail MCP 时，MCP 的发送/回复/改标签工具不会因名字不同
自动被禁止。不能靠一句提示词或 `subagent_auto_approve: false` 把它们变成只读。

平台加载还有两处容易漏掉：它会补回原生 Feishu 工具、活动 context-engine 工具，并可能默认
启用未明确排除的工具插件（`hermes_cli/tools_config.py:538-545,604-611,654-675`）。
所以片段使用 `agent.disabled_toolsets` 扣除原生工具等，部署时仍须盘点额外插件。
MCP 白名单匹配的是裸 server 名；仅列 `mcp-*` 可能匹配不到任何 server，于是加载全部 server。
片段同时列出裸名，且要求这两个 server 确实存在并启用，以避免回退到全量 MCP
（`hermes_cli/tools_config.py:415-430,613-615,678-690`）。裸名由 MCP 注册器映射到相同的
`mcp-<server>` toolset，不是额外权限（`tools/mcp_tool_registration.py:114-129,323-360`）。

片段依赖既有的两个只读 server。仓库的 `GWS_READ_ONLY=1` 实现在 tools/list 和 tools/call 都拒绝写工具，
而不仅是 readOnlyHint（`adapters/google_workspace_mcp/mcp_server.py:179-194,233`，相对于本仓库）。
其读集也含 Drive、Calendar 等读取工具，因此强制的是“这两个只读工具集”，不是 Gmail-only 工具级过滤
（同文件 `94-95`）。Core 并非纯只读，邮件检索无须加它；若后来加入它，子代理将继承其暴露的写工具。

深度从父值加一，达到 `max_spawn_depth: 1` 的孩子成为 leaf，不能再委派。
`max_concurrent_children: 1` 会拒绝一次调用中的多任务；后台注册槽位满时会改为同步执行，
不是全进程所有同步/异步子代理总数的严格上限，也不是累计成本上限
（`tools/delegate_tool.py:187-191,472-501`; `tools/delegate_tool_tasks.py:80-85`;
`tools/delegate_tool_dispatch.py:415-456`; `tools/async_delegation.py:557-592`）。

“选对邮箱、≤8 行、不含正文、只有必要引用才主代理打开一封、绝不委派写信/回复/改标签”是行为规则，
不是校验/脱敏器。摘要字符预算会限制规模，但不能验证八行、阻止正文或保证短行；裁剪说明还会增加字符。
即使用 `output_schema`，校验失败后的原始最终文本仍会返回，所以它也不能作为正文泄漏的阻断器
（`tools/delegate_tool_child_run.py:627-640`）。

## 主代理实际收到什么

每次创建新 AIAgent、新任务 ID / 子 session、独立迭代预算，跳过 context files 和 memory；
只传该任务的 goal/context，且可能继承父配置的 prefill messages；不传父整段聊天记录
（`tools/delegate_tool.py:5-11,203-248`; `tools/delegate_tool_child_run.py:854-860`）。
主模型正常入口自动后台执行，先收到 dispatched 状态、任务描述、ID 和 transcript 文件路径；
主代理结束该轮后，完成结果作为新消息回来，不应轮询日志等待
（`tools/delegate_tool.py:720-726`; `tools/delegate_tool_dispatch.py:321-365`）。

完成结果为 `results[]`，包含子最终文本 `summary`、status、exit_reason、truncated、API 次数、
耗时、model、input/output tokens、估算 cost，以及 tool_trace；批次还有耗时和日志路径。
tool_trace 保存工具名、入参键/筛选后的目标、输入/输出字节数与状态，不携带工具结果正文
（`tools/delegate_tool_child_run.py:521-550,553-640`;
`tools/delegate_tool_results.py:81-132`; `tools/delegate_tool_dispatch.py:180-215`）。
**子完整 messages / 中间工具正文 / reasoning 不自动并入父模型上下文**；父仍会重传委派请求、
短摘要和这些元数据。子最终回答若抄正文，正文仍会进入父上下文；主代理后来读日志/邮件也会重新引入它。
“throw-away”指计算实例结束后关闭，不是保证删除所有私人数据：独立 session DB 与 live transcript
会保留本地记录，完整超长摘要还会落盘；路径不会自动展开进父上下文
（`tools/delegate_tool.py:232-277,513-517`; `tools/delegate_tool_child_run.py:1020-1048`;
`tools/delegate_tool_dispatch.py:180-203`; `tools/delegate_tool_results.py:168-223`）。

## 总控部署与回滚（本 worker 未执行）

1. 核对服务器运行的 Hermes 版本有上述调用路径；确认两个只读 MCP server 已注册，检查其
   tools/list 与对写工具的拒绝。不要启动邮箱/模型请求来冒充本地验证。
2. 目标是 `default` profile 的 `$HERMES_HOME/config.yaml`（标准布局为 Hermes 服务用户的
   `~/.hermes/config.yaml`；不是 `profiles/default/config.yaml`，见 `hermes_cli/profiles.py:260-261`）。
   先保留属主/权限备份为 `config.yaml.bak-mail-deleg-<时间>`。
3. 合并片段的 `delegation` 块。若选择严格回退，替换**仅 feishu 列表**；其他平台、server、
   原有配置保留；将片段的 `agent.disabled_toolsets` 与原禁用项及额外工具插件合并，不覆盖
   `agent` 整块。确认两个裸 server 名与注册配置一致并启用，离线解析实际工具表排除其他 MCP。
   若要求完整秘书能力，在实现可信子白名单前不能宣称严格限制已完成。
4. 将 `core/hermes_config.sample.yaml` 的四行新增规则追加到该 profile 原有 `agent.system_prompt`，
   不整份覆盖 sample；若存在 personality 或 channel prompt 覆盖，确认实际生效文本
   （`gateway/run_config_loaders.py:93-99,127-146`）。
5. 如缺凭据，由用户在服务加载的 default profile 私有 `.env` 中填写 `DEEPSEEK_API_KEY`；
   不放 config/snippet/Git。若动 `.env`，先在私有位置备份；无需把 key 粘入交付。
6. 用服务的 Python / PyYAML 解析合并后的配置，确认 parent 模型仍是原有 OpenRouter 配置；
   重启**承载 default profile 的现有 gateway 单元**以重建工具集和客户端。先核对真实 unit /
   ExecStart / HERMES_HOME，不凭历史单元名执行。该步骤由总控在部署授权内完成。
7. 用新会话检查可用工具及一次只读邮件查找：子路由正确、thinking disabled、结果含 ID/日期、
   ≤8 行无正文，父模型发送载荷没有子 messages；查看被拒绝的写调用和预算结束的返回状态。
   已有长会话中的邮件正文不会因改配置而消失，需新会话或正常压缩后再对比成本。
8. 回滚：恢复配置备份（如改过 `.env`，也恢复私有备份），保持属主/权限，再重启同一 gateway。
   无需改 Core 数据库、人物卡或其他 profile；子日志/session 数据不属于此回滚的自动删除范围。

## 验证与 token 收益边界

离线 YAML 检查：`python3.11 deploy/hermes/delegation/test_snippet.py`。
缺 PyYAML 时 unittest 明确 skip，不算解析成功。本机系统 Python 3.11 缺 PyYAML，
可使用本地已装 PyYAML 的 Hermes Python 3.11 环境：
`~/.hermes/hermes-agent/venv/bin/python deploy/hermes/delegation/test_snippet.py`。

本次系统 `python3.11` 缺 PyYAML，解析检查明确 skip；Hermes venv 的 Python 3.11.16 /
PyYAML 6.0.3 已实际解析两个 YAML 成功，原 prompt 七行逐字保留，追加四行，`git diff --check` 通过。
另用以下命令运行可选的真实源码 smoke（禁止 socket 连接和 DNS，临时空 profile，不启动 MCP）：

```sh
PYTHONDONTWRITEBYTECODE=1 HERMES_DELEGATION_SOURCE_ROOT="$HOME/.hermes/hermes-agent" \
  "$HOME/.hermes/hermes-agent/venv/bin/python" deploy/hermes/delegation/test_snippet.py
```

该 smoke 在同一配置中加入读写邮箱和 Core server，并启用 `mimi_tavern` context engine；验证平台
及 leaf 的实际解析结果仅含两个只读 MCP（含等价裸名别名），以及 thinking-off 的真实 provider
wire 参数。它不能验证 MCP server 的实际 tools/list 或厂商响应。
曾尝试运行 Hermes 上游 pytest 回归，因 venv 缺 `pytest` 在收集前退出；没有运行这些上游用例，
没有为此联网安装依赖。

已查阅源测试：`tests/tools/test_delegate.py:65-84` 固定 schema 无 toolsets/iteration 参数；
同文件 `1326-1352` 的 strict intersection 测试是**内部 API**，不证明普通调用可缩工具集；
`tests/tools/test_delegate_request_overrides.py` 验证 provider/请求覆盖；
`tests/plugins/model_providers/test_deepseek_profile.py:64-75,101-116` 验证 thinking-off 与 Flash ID；
`tests/tools/test_delegate_child_transcript_release.py` 验证 close 释放内存副本及父返回 JSON 不含 messages；
`tests/tools/test_delegate_summary_budget.py`、`tests/tools/test_delegate_depth_prompt.py` 覆盖摘要预算和深度。
这些是离线实现证据，不能证明线上 provider、路由、邮件权限或实际节费已验收。

调度输入给出的 129 轮、平均 600k input tokens、$2.35 是既有观测，本 worker 未复核。
若 600k 是每轮平均，则总输入约 `129 × 600000 = 77.4M`，但不能推断其中都是邮件。
设一次检索本来把 B tokens 正文留在父会话，委派后留下 S tokens 的任务/摘要/元数据，
它会在父上下文里再被发送 N 次，则父侧少重传约 `N × (B − S)` tokens；
净输入收益还要扣除子代理全部 input tokens，以及后台完成唤起主代理、额外工具 schema 等新增输入。
缓存/压缩会改变 N 和美元节省，子代理查多封时也仍支付自身中间正文重传。
预期收益来自把多轮全文重传换成短结果重传，随正文量和之后的会话轮数增长；
正文少或没有后续轮次时，委派甚至可能更贵。没有 B/S/N 和实际 usage 前，不能给节省百分比、
不能声称 600k 会变成某固定值、也不能把 $2.35 按同一比例折算。
上线对比应计入父子总 input/output/cache usage、同类问题的新会话，并检查父实际请求载荷。
