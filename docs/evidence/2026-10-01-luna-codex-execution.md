# Luna intelligence 接入验收 — 2026-10-01

结论：intelligence 的 Luna High 路径和当次 DS 回退已实现，隔离环境的真实 consumer 验证通过。
**未部署、未切换生产配置；扩大回归仍有两项已在原始基线复现的失败。**

## 基线与边界

- 原始基线：`e4d03749cf2b8cd9b5b52a8ce0fb3facd5c4f965`。
- 验收代码：`8997614b3c16da801a14d0f2e577dce673c4f2a0`，分支 `area/luna-codex`。
- 本记录的后续文档提交不改变上述代码验收基线。
- 继续原有 5 个修改文件及 2 个新增文件，没有重写 adapter，没有延续旧 EXECUTION 施工计划。
- 原则：DS owns conversation state; Luna performs disposable intelligence work; builders alone modify the system.
- 生产只读检查：5 个 Hermes profile 均为 `openrouter / deepseek/deepseek-v4-flash`；实际 gateway service 为 active。
- 未修改这些 profile、生产环境变量、代理或 OAuth 登录；未重启服务。

## 实际实现

1. 保留 Codex subscription adapter、独立文件凭据的锁定续期、usage 的 subscription/unknown 计费模式。
2. 修复真实接口兼容性：SSE done item 中的工具/消息结果必须收集，不能只读 terminal output；续传当前任务的 reasoning/function items，回退时不发送给 DS。
3. fallback 由已有 runner 管理，仅改变当前 execute 的局部 client；下一 execute 始终重新尝试 Luna。
4. 明确 quota / 401 / 403 / 404 / 发出模型请求前凭据不可用可回退；502/503 保留有界重试后回退，普通 429 保留重试。错误请求、模型拒答、请求执行状态未知、记账失败不触发额外 provider 请求。
5. 每次实际尝试都计入调用预算并记录 usage；回退前检查取消；DS 也失败时保留 Luna 原因及 DS 终止错误。
6. 实测 OR DS 路由忽略 response_format，因此只在回退分支明确提供 schema 定义及“返回数据实例”的提示，仍保留严格校验和一次有界修复。
7. 未授予 shell、仓库修改、部署或任意写工具。模型请求的未注册 builder 工具被拒绝。

## 实际调用链与配置

`Hermes/DS → research_public → p34_host.launcher → load_luna_env → SignedResearch → EventExecution → make_port(public_research) → execute → Luna High → host public read tools → Core research result / usage → DS`

当前 production launcher 读取 `/etc/assisthub-mcp/luna.env`，仍为
`openrouter / deepseek/deepseek-v4-flash / low`。代码不会自动改这个文件。

- `ebook-acquire` 也加载该 env，但当前 `default_ebooks` 没有构造 intelligence port；不能声称已获得 Luna 能力。
- SchoolBroker 的 book-note / skill-draft 通过 make_port，另读 runtime 的 provider_env_file；实查为 `/etc/assisthub-core/luna-closeout.env`。本次不改变它，学校 preflight 仍限定 OpenRouter。
- flight source extraction 的 port 支持该 factory，但本次没有新增生产接线。
- `inspect_github` 自身走确定性 GitHub adapter，不调用模型。

## 测试结果

运行时：Python 3.11；为隔离测试临时安装仓库固定版本
`httpx==0.28.1`、`pypdf==6.14.2`、`markitdown[pdf]==0.1.8`，复用已有 Hermes 源码/依赖。
没有修改 Hermes 原有解释器环境。

- intelligence 全模块：**114 tests，全部通过**。
- Codex 专项：**22 tests，全部通过**，包含原 8 项和新增回归；最后补强超预算工具不执行断言后复跑该文件通过。
- 扩大回归：**303 tests：300 通过、2 失败、1 跳过，0 errors**。覆盖 intelligence、public_research、secretary_school、flight 的 P7 intelligence、P34 host/launcher、web_search。
- 跳过项是需要用户私有官方 PDF 的额外材料验收；本次未取用该材料。
- 未运行未受影响的整个仓库测试。

两项失败分别为：

1. `adapters.public_research.tests.test_wire_contract.WireContractTests.test_profile_fragments_use_the_narrow_tool_allowlists`：既有 fragment 包含 `assisthub-skills-read`，旧断言只允许两个 MCP toolset。
2. `adapters.secretary_school.tests.test_runtime.RuntimeTests.test_pdf_conversion_cached_idempotent_text_only_selected_unit`：既有输入包含 `excerpt_choices`，旧断言列出的四个字段不含它。

用 `git archive` 提取未修改的原始基线，在同一完整依赖运行时单独执行这两项，均以相同断言失败。
没有通过修改无关配置、删除字段或削弱测试来制造全绿；“全部相关测试通过”的验收条件仍未完全满足。
此前缺依赖造成的多数错误，通过正确的临时验证环境消除；不沿用交接中的“15 失败”作为当前结果。

复跑模块命令：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:core python -m unittest discover -s adapters/intelligence/tests -q
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:core python -m unittest adapters.intelligence.tests.test_codex -q
```

## 真实 consumer 验证

在服务器临时目录运行本分支代码，使用真正的 stdio dispatcher、SignedResearch、
签名测试入口、AF_UNIX Core、SQLite、usage sink、GitHub HTTP 读取、Luna subscription HTTP 和 OpenRouter DS HTTP。
使用临时 Core 数据库及测试身份，未给生产 Core 写入测试研究记录、未发送 Lark 消息。
凭据只在内存中借用已有未过期 access token；**未复制 refresh token、未调用共享登录的 refresh、未写入凭据**。
验证前后共享 auth 文件未变；因此这不是独立生产凭据/续期的验收。

最后验证使用既有 **lookup 模式，最多 3 次模型调用**，没有提高默认预算：

| 场景 | 实际调用 | consumer 结果 | 来源/结论 | usage refs |
|---|---|---|---|---|
| 正常 | Luna High × 2（工具调用、结果） | ok | 各 1 | 2 |
| 注入明确 hard quota | 注入 Luna 429，然后真实 DS × 2 | ok | 各 1 | 3 |
| 下一请求 | Luna High × 2 | ok | 各 1 | 2 |

临时 ledger 共 7 条记录。quota 是受控错误注入，不是人为耗尽真实套餐；DS 返回和下一次 Luna 返回均为真实服务结果。
真实公开材料为 GitHub `openai/codex` 仓库元数据。每次结果有可回查来源及 schema 校验。

早期实测发现 SSE 漏收和 DS 未遵守结构化输出，均先保留失败，再补针对性修复；最终使用上述正常 lookup 预算通过。
独立 reviewer 的两个 P2（SSE 普通限流分类、输出预算）经修复复核关闭。

## 尚未部署的内容与限制

生产启用仍需：安装验收版本，给 adapter 建立独立订阅登录/安全凭据文件，把**实际 consumer**的
luna.env 切为 codex / gpt-6-luna / high 并配置现有 DS fallback，然后做部署后验收。
五个 Hermes 主模型继续为 DS。学校/其他独立配置文件不随 MCP env 自动切换。

订阅接口不接受 max_output_tokens 请求级上限。代码会在有 usage 时把超预算结果标为 partial，
且不执行其中工具，但不能限制 provider 已发生的生成消耗，也不能补出缺失的 token 计数。
独立凭据线上续期、真实套餐耗尽和生产 Lark 消费链均未验收。

回滚：恢复原有 MCP OpenRouter DS 配置及既有代码版本，保留研究结果、usage、登录和备份；不删除用户状态。
