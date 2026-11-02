# 准备读博的秘秘

这是指定教材学习窗口，名称是玩笑，不负责读博申请。人物源仍为既有 `deploy/hermes/persona/card.json`；此包不修改人物卡、不写其他 profile 的记忆、人设、工具或 Skills。

P56-PREP 上线准备入口：[DEPLOY.md](DEPLOY.md)。样例已补齐新应用、独立账号/目录与模型的准备项，但飞书仍默认关闭；`plugins.enabled` 是待安装清单，不能证明 native 接线已完成。预检及手册明确列出仍未装配的可信入口、P2/P6 和人物映射，不改变下面的运行时限制。

本地版本：INT-3b（P5/P6 接线）。配置使用 JSON（合法 YAML 子集），飞书默认禁用。Core 已提供 learning worker op；`python -m adapters.secretary_school.mcp_server` 在设置 ASSISTHUB_CORE_SOCKET 后启动 stdio MCP，未配置 worker socket 时退出 78。CLI 不读取 host socket、owner 或静态 request_key。缺少可信当前事件时 enrollment 返回 failed；未注入 P2 runner 时 study 返回 unknown/SERVICE_UNAVAILABLE，且在 claim 前停止。进度、查询、管理经真实 CoreClient worker IPC；这不代表生产 gateway 已接通或部署。

## 学习流程

先上传一本 PDF/EPUB，再明确说「把这本书给你学：学习目标」。可信 gateway 必须把当前事件、用户、窗口、当前上传及选定单元绑定到授权。仅上传、下载、普通聊天或模型提议都不授权。内部 `/school enroll 目标` 是本地 host 测试入口，不应绕过生产 slash gate。

PDF 入学必须先由内置 reader 使用 MarkItDown 0.1.8 的离线 PdfConverter 逐物理页转换为 Markdown，再存入 Core blobs/units 缓存；这是运行时强制步骤，不需要额外 terminal 或 skill_manage 权限。流程见 [pdf-to-markdown](skills/pdf-to-markdown/SKILL.md)。学习请求只读选定缓存 Markdown 分块，后续 study 不重新转换、不发送整本 PDF 或页面图片。EPUB 保留现有文本读取路径。

学习按物理 PDF page_index（从 0 起）或 EPUB spine/href/heading/text_hash 定位，默认最多三个单元。PDF Markdown 标题的 page 从 1 起，仅表示物理页；长页拆分带 part，不猜印刷页码或 EPUB 页数。源 PDF SHA-256、converter 版本和文本/cache hash 保留；旧纯文本 PDF 缓存及进度不覆盖，继续学习需重新上传并明确授权。扫描空页、加密或转换失败的材料停止并标明不支持，不能说读完。显式范围完成不等于全书完成。没有 OCR；转换输出不等于人工逐字校对，不能声称固定 token 倍数。

学习工具仅 enroll_learning_book、study_book、get_learning_progress、query_learned_material、manage_learning。研究工具（2026-10-02 起）：web_search / web_extract（经 OpenRouter 的 Exa + Perplexity 检索，抓取用 Exa）和 scholar-raw 学术库（OpenAlex、引文链、Crossref、arXiv、Semantic Scholar、Europe PMC）；研究助手的结果可用 research_export 导出成 competitive atlas 压缩包发给用户。研究工具只读公开来源，不需要学习回合认证，不写学习进度。只走 API，不用浏览器。窗口模型是 DeepSeek；综述、研究设计、选题、方法论等深度研究由入口识别后委派给 Opus（delegate_task）。撤回最终生效；暂停可恢复；版本变化需要重新授权。作者观点、未经验证的转述、引用匹配、应用提议和 unknowns 分开。不要声称应用提议已生效，也不要把书中事实改为用户个人经历或偏好。冲突来源并存。

不展示 request_key、owner、材料句柄、租约/attempt 标识。用户用书名与 locator 识别内容；后台由可信上下文解析。P6 候选和发布不属于公开 MCP 工具。

## 集成端口和权限

- Core 使用正常 Store 迁移至 contracts.SCHEMA_VERSION（当前 v14），adapter 不开 SQLite；学习请求固定选择 secretary-school scope，由 Core 配置 owner/profile。测试不再手工执行 pending SQL。
- Core host-only `register_artifact` 接收受信上传 reader 的文件 SHA-256 和 manifest；`trusted_enrollment` 接收已认证事件。它们不得放入模型 tools 或通用 worker operation dispatcher。
- `deploy/hermes/plugins/school_ingress/TrustedSchoolIngress.turn` 是本地可测试的 request-local 入口。宿主在工具执行的整个请求期内包裹它，使用 `enrollment_key` 注入 Bridge。它尚未注册为 Hermes native plugin；禁止把 key 交给模型。跨 MCP 进程的认证事件传递仍由集成总控完成，不能仅填一段环境变量伪装接通。`build_bridge(worker_socket, runner=..., enrollment_key=ingress.enrollment_key)` 供可信宿主组装；ContextVar grant 只在当前 turn 内有效。
- adapter `LearningCorePort.call` 使用 CoreClient.learning 经 worker socket 调用；`ExecutionPort.execute` 由 P2 实现，Luna 经 OpenRouter。本包无独立模型 API、外网 transport 或 SQLite 连接实现。P2 shim 需绑定 owner/profile/task scope、取消和 usage sink，映射结果为 ok/partial/unknown/failed，不提升 uncertain 为成功。
- `ResourcePort.resolve_uploaded_book` 留给 P4；本地 host 用 reader→Core 注册测试。缺凭据/transport 不回退到 adapter 开库。
- P2 持久化 provider usage（包括撤回后返回的在途请求）；P5 只留 usage_refs，费用未查询 ledger 时固定 unknown/NULL。拒收的在途学习结果不会推进进度。
- 初版检索是 NFKC + 原文/标题/作者别名 + 中文双字/英文 token 词法匹配。source grant SQL 先过滤，不调用外部 memory；不宣称语义检索。文本索引可从版本 blob 和笔记重建。

- `PrivilegedSchoolCore(host_socket_path)` 仅供 Core-user 的可信 gateway 显式构造，缺 host 配置返回 SERVICE_UNAVAILABLE，绝不回退到 worker。它封装 learning_host 和 skills_release；批准凭据只能来自认证宿主。默认 MCP 不持有这个对象，也不读取 ASSISTHUB_CORE_HOST_SOCKET。Core 仍对 worker 的 host op 拒绝，P6 release_factory/publisher 未配置时拒绝发布。
- P2 使用现有 `make_execution_port`；宿主须注入可信 ExecutionContext、取消令牌、实际 provider 配置以及 Core usage sink/私有 spool。本次 CLI 不自动组装这些依赖。P2 不可用标记在 claim 前检查；执行中不确定结果保留 unknown，不自动重试 Core 写入。
- Core BAD_REQUEST/SERVICE_REJECTED 映射 failed；SERVICE_UNAVAILABLE/INTERNAL 和连接错误映射 unknown。公开响应不透出私有 Core 异常正文。

## Hermes 旁路基线与上线前重验

主线程只读核查版本 `c07501ec411b5364e5b12b7258c25a6a4c758545`：background_review.enabled=false 仅关自动路径，显式 /refine 仍可触发；curator.enabled=false 关调度；memory provider 为空并关 memory_enabled/user_profile_enabled 切断外部和内置写入。样例还设置非空 sentinel 管理员名单，DM/group 非管理员只允许 help/whoami/new/stop。真实 owner 不得成为 admin；空 admin 列表反而取消 gate。/learn、/refine、skills/reload-skills、terminal、curator 都须拒绝，包括 busy dispatch。

本包以最终样例数据直接加载真实 `gateway/slash_access.py` 的 policy_from_extra 验证 DM/group；其他开关语义来自上述主线程源码核查，不冒充运行时验收。用 `HERMES_SOURCE_ROOT` 指向同版本源即可离线重跑测试，不读取配置或凭据。

上线前须重新验证安装版本、实际工具列表、busy/普通命令路径和最终合并配置。没有 shell/terminal、memory、skills/skill_manage、public web、生产写工具。`skills.external_dirs=[]` 且不设置 create_dir；禁用的 platform 必须保持关闭直到接线完成。

文件系统隔离尚未部署：独立 OS 用户/HOME、HERMES_HOME、session 和 memory root；school 不得写其他 profile、正式 skills 或任意 Core 数据库。persona 同源只读加载需总控接入。工具 allowlist 和 prompt 不能代替目录权限。

## 回滚

停用独立 profile/MCP/入口，撤回代码即可；保留原书 blob、授权、阅读记录、jobs 和 usage。不得删除业务表或已保存进度来假装回滚成功。
