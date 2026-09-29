# 准备读博的秘秘

这是指定教材学习窗口，名称是玩笑，不负责读博申请。人物源仍为既有 `deploy/hermes/persona/card.json`；此包不修改人物卡、不写其他 profile 的记忆、人设、工具或 Skills。

本地版本：P5。配置使用 JSON（合法 YAML 子集），飞书默认禁用。现有 Core server/core_protocol 没有 learning handler；`python -m adapters.secretary_school.mcp_server` 会明确退出 78。这份样例尚不能直接启动生产 MCP，不代表已部署。

## 学习流程

先上传一本 PDF/EPUB，再明确说「把这本书给你学：学习目标」。可信 gateway 必须把当前事件、用户、窗口、当前上传及选定单元绑定到授权。仅上传、下载、普通聊天或模型提议都不授权。内部 `/school enroll 目标` 是本地 host 测试入口，不应绕过生产 slash gate。

学习按物理 PDF page_index（从 0 起）或 EPUB spine/href/heading/text_hash 定位，默认最多三个单元。长页拆分带 part，不猜印刷页码或 EPUB 页数。扫描空页、加密或无法提取的材料停止并标明不支持，不能说读完。显式范围完成不等于全书完成。当前 reader 没有 OCR。

仅提供 enroll_learning_book、study_book、get_learning_progress、query_learned_material、manage_learning。撤回最终生效；暂停可恢复；版本变化需要重新授权。作者观点、未经验证的转述、引用匹配、应用提议和 unknowns 分开。不要声称应用提议已生效，也不要把书中事实改为用户个人经历或偏好。冲突来源并存。

不展示 request_key、owner、材料句柄、租约/attempt 标识。用户用书名与 locator 识别内容；后台由可信上下文解析。暂不做 P6 候选和发布。

## 集成端口和权限

- Core `LearningService(store, owner)` 使用现有 writer 和 jobs，pending SQL `core/assisthub_core/migrations_pending/secretary_school.sql` 需集成时编号。单独执行可叠加于 v8；本包不修改 schema 版本。
- Core host-only `register_artifact` 接收受信上传 reader 的文件 SHA-256 和 manifest；`trusted_enrollment` 接收已认证事件。它们不得放入模型 tools 或通用 worker operation dispatcher。
- `deploy/hermes/plugins/school_ingress/TrustedSchoolIngress.turn` 是本地可测试的 request-local 入口。宿主在工具执行的整个请求期内包裹它，使用 `enrollment_key` 注入 Bridge。它尚未注册为 Hermes native plugin；禁止把 key 交给模型。跨 MCP 进程的认证事件传递和 Core handler 注册仍由集成总控完成，不能仅填一段环境变量伪装接通。
- adapter `CorePort.call` 只调用现有 Core 宿主；`ExecutionPort.execute` 由 P2 实现，Luna 经 OpenRouter。本包无模型 API、网络调用或 SQLite 连接。P2 shim 需绑定 owner/profile/task scope、取消和 usage sink，映射结果为 ok/partial/unknown/failed，不提升 uncertain 为成功。
- `ResourcePort.resolve_uploaded_book` 留给 P4；本地 host 用 reader→Core 注册测试。缺凭据/transport 不回退到 adapter 开库。
- P2 持久化 provider usage（包括撤回后返回的在途请求）；P5 只留 usage_refs，费用未查询 ledger 时固定 unknown/NULL。拒收的在途学习结果不会推进进度。
- 初版检索是 NFKC + 原文/标题/作者别名 + 中文双字/英文 token 词法匹配。source grant SQL 先过滤，不调用外部 memory；不宣称语义检索。文本索引可从版本 blob 和笔记重建。

## Hermes 旁路基线与上线前重验

主线程只读核查版本 `c07501ec411b5364e5b12b7258c25a6a4c758545`：background_review.enabled=false 仅关自动路径，显式 /refine 仍可触发；curator.enabled=false 关调度；memory provider 为空并关 memory_enabled/user_profile_enabled 切断外部和内置写入。样例还设置非空 sentinel 管理员名单，DM/group 非管理员只允许 help/whoami/new/stop。真实 owner 不得成为 admin；空 admin 列表反而取消 gate。/learn、/refine、skills/reload-skills、terminal、curator 都须拒绝，包括 busy dispatch。

本包以最终样例数据直接加载真实 `gateway/slash_access.py` 的 policy_from_extra 验证 DM/group；其他开关语义来自上述主线程源码核查，不冒充运行时验收。用 `HERMES_SOURCE_ROOT` 指向同版本源即可离线重跑测试，不读取配置或凭据。

上线前须重新验证安装版本、实际工具列表、busy/普通命令路径和最终合并配置。没有 shell/terminal、memory、skills/skill_manage、public web、生产写工具。`skills.external_dirs=[]` 且不设置 create_dir；禁用的 platform 必须保持关闭直到接线完成。

文件系统隔离尚未部署：独立 OS 用户/HOME、HERMES_HOME、session 和 memory root；school 不得写其他 profile、正式 skills 或任意 Core 数据库。persona 同源只读加载需总控接入。工具 allowlist 和 prompt 不能代替目录权限。

## 回滚

停用独立 profile/MCP/入口，撤回代码即可；保留原书 blob、授权、阅读记录、jobs 和 usage。不得删除业务表或已保存进度来假装回滚成功。
