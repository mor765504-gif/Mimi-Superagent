# EXECUTION：共享模型执行、公网调查与运行契约

状态：已批准未施工。本文定义运行时的共享语言执行能力和公共研究能力。它不是新的 Agent 平台，不拥有用户长期状态。

## 1. 设计目标

运行时把任务分成三类：
- deterministic：代码可以明确完成，例如金额、哈希、下载、状态、版本、重试和权限；
- external：外部 API、浏览器、文件读取；
- intelligence：需要语言理解、检索、筛选、抽取或归纳时调用模型。

DeepSeek 继续承担 Hermes 对话层；GPT-6 Luna 作为 cheap_semantic / public_research 执行资源。业务模块通过统一 Python 接口请求语义能力，而不是在每个模块散落 OpenAI SDK 调用。

建议目录：

    adapters/intelligence/
      __init__.py
      contracts.py
      policy.py
      openai_client.py
      runner.py
      evidence.py
      usage.py
      tests/

    adapters/public_research/
      __init__.py
      mcp_server.py
      service.py
      github.py
      web.py
      evidence.py
      tests/

## 2. 内部接口

建议 Python 接口：

    async def execute(
        request: ExecutionRequest,
        context: ExecutionContext,
        tools: ReadToolRegistry,
        usage_sink: UsageSink,
    ) -> ExecutionResult

ExecutionRequest 最少字段：
- execution_id
- workflow_id
- task_kind
- policy_role
- input_payload
- source_refs
- output_schema
- budget

允许的 task_kind 初版：
- public_research
- candidate_screen
- entity_resolve
- source_extract
- book_note
- skill_draft

新增 task_kind 必须有真实消费者和测试，不能先造一批“未来可能会用”的抽象。

ExecutionContext 由宿主生成，包含 owner/profile/task_scope/cancel_token 等可信上下文。模型参数中不能允许任意 owner、chat、profile 或本地文件路径。

ExecutionResult：
- execution_id
- status
- payload
- sources
- unknowns
- errors
- usage_refs

status 初版：
- completed
- partial
- budget_exhausted
- unavailable
- cancelled
- uncertain

## 3. OpenAI Responses 调用

运行时使用 OpenAI 官方 Responses API。模型角色配置放在应用自己的配置层，例如：

    cheap_semantic -> gpt-6-luna, low
    public_research -> gpt-6-luna, low

模型 ID 和账号权限在 P2 实测。不要把“官方文档存在该型号”当成当前账号可用性。

关键规则：
1. API key 只从执行进程私有环境读取，不能写进 Git、Core payload 或日志。
2. 显式传 model 和 reasoning effort；结构化任务优先 JSON schema / structured output。
3. 纯抽取默认不开 web_search。
4. 搜索任务才声明 web_search；本地 function call 由我们的程序执行，再按 call_id 回传 function_call_output。
5. 一次响应可能包含零个、一个或多个函数调用；未知工具、非法参数、越权参数直接拒绝。
6. 不把模型 reasoning 文本写日志；如 Responses 的继续机制需要加密 reasoning item，按官方契约原样续传，不自行解析。
7. 不把 previous_response_id 当业务状态仓库。业务状态必须在 Core。
8. 结构化输出失败最多做一次有界修复；超过预算返回 partial/unavailable，不无限自我纠错。

官方参考：
- https://developers.openai.com/api/docs/models/gpt-6-luna
- https://developers.openai.com/api/docs/guides/function-calling
- https://developers.openai.com/api/docs/guides/tools-web-search

## 4. 预算与停止条件

初版预算是工程保护值，不是质量标准：

| 类型 | 模型请求上限 | 内置 web/tool 上限 | 本地函数上限 | 单次输出 |
|---|---:|---:|---:|---:|
| entity/screen/extract | 2 | 0 | 0 | 4096 tokens |
| 普通公网 lookup | 3 | 4 | 4 | 4096 tokens |
| 明确深查 | 8 | 12 | 16 | 8192 tokens |
| 每个 book_note / skill_draft 单元 | 3 | 0 | 6 | 8192 tokens |

停止条件：
- 已取得支持主要结论的来源；
- 没有新的可执行线索；
- 同类来源连续失败且没有新增证据；
- 预算耗尽；
- 用户取消；
- 权限、凭据、登录或第三方挑战要求用户操作。

“预算耗尽”不能改写成“没有结果”。

应用层累计总调用次数；provider 的 max_tool_calls 只能按其实际语义使用，不能把本地函数和跨响应总次数误算成一个参数。

## 5. 重试、并发、取消

网络重试集中在适配器：
- 429 和明确暂时错误最多追加 2 次，遵循 Retry-After；
- 401/403、型号不存在、权限不足不重试；
- 请求发出后超时且服务端执行状态未知，记录 uncertain；
- SDK 自带重试和应用重试不要叠成指数级重试。

初版新增 LLM 总并发槽位建议 2。真正的跨进程限制要用宿主级文件锁、Core resource lease 或系统级限制；单个 Python 进程的 semaphore 不算全局约束。

取消时：
- 新模型调用前检查；
- 本地函数调用前检查；
- 持久化结果前检查；
- 外部发送前检查。
已经发出的第三方请求未必能撤销，其结果可丢弃但 usage 仍照实记录。

## 6. 用量与成本

复用 Core usage_ledger。每次 provider 请求有独立 attempt_id，至少记录：
- subsystem
- provider
- requested_model
- response_model
- billing_mode
- request_id
- started_at
- input_tokens
- cached_input_tokens
- output_tokens
- cost_usd
- cost_status
- pricing_version
- raw_usage

raw_usage 可以保存去敏后的 reasoning token 数、web search action 数、service tier、延迟和 provider usage 字段，但不能保存 prompt、密钥或完整私有正文。

费用规则：
- 能按官方费率和真实 usage 算出的分项标 known 或 estimated；
- 缺少数据时 cost_status=unknown 且 cost_usd=NULL；
- 模型费、搜索工具费、第三方 API 费、固定订阅费分开；
- GPT 输出 token 已经包含 provider 报告的对应输出范围时，不重复把 reasoning token 再加一次；
- 价格版本与官方来源写入配置/说明，价格变化不回写历史记录。

Core 临时不可用时，usage 写入受限本地 spool，按 attempt_id 重送；不能通过再次调用模型重建 usage。

## 7. 公网 research 工具

建议新增三个 MCP 工具：

### research_public
输入：
- question
- mode: lookup | research
- language_policy
- allowed_domains（可空）
- request_key（由可信入口注入）

返回：
- execution_id
- claims
- sources
- conflicts
- unknowns
- coverage
- status

### inspect_github
输入：
- query 或明确 repo/ref
- scope: public | owned
- request_key

返回：
- repo metadata
- files actually read
- source refs
- unverified gaps

### get_research_result
输入：
- execution_id

只读已保存结果，不重新发起搜索。

## 8. 公网与 GitHub 调用路径

普通公网：

    Hermes/DS
      -> research_public
      -> service.create_request
      -> intelligence.execute(public_research)
      -> OpenAI web_search / page evidence
      -> evidence validator
      -> Core 保存结果
      -> MCP 返回
      -> DS 组织人话

GitHub：

    Hermes/DS
      -> inspect_github
      -> github adapter
         -> search repositories / repo metadata / contents/ref
      -> 如需社区背景再调用 public web
      -> evidence merge
      -> Core 保存
      -> 返回

私有仓库内容不能送进公共 web_search。scope=owned 时先检查仓库 allowlist，再用现有只读 GitHub 能力或官方 REST GET。若当前 GitHub connector 不能在运行时复用，再写最小 REST 封装，不部署第二个通用 GitHub Agent。

初版只需要：
- search_repositories(query,page)
- read_repository(full_name)
- read_file(full_name,path,ref)
- fetch_public_text(url)

## 9. 证据契约

Source：
- source_id
- origin: provider_annotation | fetched_page | repository_file | api_record
- url 或 repo/path/ref
- title
- retrieved_at
- locator
- excerpt_hash
- verification_level

verification_level：
- source_linked
- excerpt_matched
- unverified

Claim：
- claim
- source_ids
- qualification: observed | reported | inferred | unresolved

模型 confidence 不等于 verification_level。关键数字、版本、发布日期、价格等必须能关联实际原文/API 字段。

最终给用户的来源应可点击或可定位；不要把“搜索到一个 URL”和“打开后支持这句话”混成一个状态。

## 10. 与 Hermes 现有 web 的关系

当前 Hermes 的 openai-native 是 Codex OAuth / provider-executed web_search 路径，与本轮直接 OpenAI API 的 Luna execution 不是同一条链。现有 Parallel 搜索/提取先保留，作为过渡和明确 fallback。

P3 通过后，每个 profile 只暴露一个默认公网调查入口。fallback 由代码显式选择并在结果里标记，不允许 DS 同时调用两套默认搜索互相补偿、造成不可控成本。

## 11. 测试

P2 最少：
- structured output 正常；
- 无工具纯抽取；
- 一个本地 function call；
- 同一响应多个 function call；
- 未知函数拒绝；
- 非法/越权参数拒绝；
- 401/403 不重试；
- 429 有界重试；
- 取消阻止下一步；
- usage 正常写入；
- usage Core 不可用进入 spool；
- 超时结果 unknown/uncertain，不写成 0 成本。

P3 最少：
- 中英文各一个公开查询；
- 一条结果有可回查来源；
- 公开 GitHub 项目发现；
- 指定 repo/ref 的文件读取；
- 私有仓库内容不会进入 public web 请求；
- get_research_result 不重复执行；
- 不足证据返回 unknown/conflict，而非自信补全。

## 12. 回滚

停用新增 research MCP 和 intelligence caller；保留已记录的 usage、source/evidence 和完成结果。回滚不能删除历史费用或已向用户展示的回执。现有 Hermes web/Parallel 在切换窗口内保留，回滚时显式恢复默认，不双开。