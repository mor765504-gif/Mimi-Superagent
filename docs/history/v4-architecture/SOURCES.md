# 资料、权威与可核验范围

检索日期：2026-09-16。下列公开技术资料采用官方原始文档；没有使用中文网站。本包的功能选择来自用户，工程规则来自本次综合设计，不能冒充职业标准的原文。

## 用户与已有交付

|引用|资料|使用范围|
|---|---|---|
|U01|本对话原始112项《AssistHub 全功能目录》|需求范围；本包保留编号、名称、描述|
|U02|本对话后续用户明确选择|RA退役、自建PG、双视图、系统地图、自动日程、权限与结案|
|L01|AssistHub_Core_Refactor_Master_Plan_v2.0.md|旧设计契约与施工组织；模型/Neon/阶段状态已过时|
|L02|AssistHub_Control_Center_Package/CONTROL_CENTER_DESIGN.md|现有控制面方向与角色分工|
|L03|原压缩包内CAPABILITY_REGISTRY_112.json|逐字保留112项原要求、检查建议；不是实时manifest|
|L04|2026-09-14-attendance-realtime-design.md|专用Attendance设计边界；本次不改其领域算法|
|L05|2026-09-14-attendance-realtime-implementation-plan.md|历史拟定路径/测试组织线索；没有重新执行|
|L06|OBSERVATIONS_2026-09-14.json|历史观测，仅用于区分当时证据与今天状态|
|U03|用户转贴的Ops上线及61测试报告|reported_delivery，未独立重跑，不用于宣称今天全绿|

本轮未读取当前仓库源码/PR合并状态/VPS/新DB。部分历史聊天把不同日期的统计当实时、把未读工具报错当确定事实，本包不复用这种推断。

## 官方技术资料

|ID|来源|本包使用的具体事实|
|---|---|---|
|S01|[OpenAI Optimize Metadata](https://developers.openai.com/plugins/guides/optimize-metadata)|工具元数据影响调用选择；直接/间接/负例提示集、precision/recall评估|
|S02|[OpenAI Developer mode and MCP apps](https://help-lb.openai.com/en/articles/12584461-developer-mode-and-mcp-apps-in-chatgpt)|自定义MCP的计划、客户端、读写范围有限制；本轮页面列web及不同计划差异，不能泛化到全部插件入口|
|S03|[OpenAI GPT Actions](https://developers.openai.com/api/docs/actions/introduction)|Custom GPT Actions可作为与外部API交互的独立通路|
|S04|[Hermes Extending the Dashboard](https://hermes-agent.nousresearch.com/docs/user-guide/features/extending-the-dashboard)|Web Dashboard插件有manifest/JS/backend扩展；与Desktop SDK不同。已不采用（D19），仅作历史参考|
|S05|[PostgreSQL NOTIFY](https://www.postgresql.org/docs/current/sql-notify.html)|通知在commit后交付；payload与表中持久状态分开；长事务会延迟交付|
|S06|[PostgreSQL SELECT](https://www.postgresql.org/docs/current/sql-select.html)|FOR UPDATE SKIP LOCKED及其队列用途；不视为通用一致性读取|
|S07|[Google OR-Tools Scheduling](https://developers.google.com/optimization/scheduling)|有资源/任务调度示例；不会替用户定义个人偏好|
|S08|[Google Calendar Create events](https://developers.google.com/workspace/calendar/api/guides/create-events)|自定义event ID防重复；attendees/sendUpdates可能影响其他人的日历/邮件|
|S09|[Google Calendar Resource versions](https://developers.google.com/workspace/calendar/api/guides/version-resources)|etag/If-Match与412；insert冲突单独处理|
|S10|[Google Calendar Incremental sync](https://developers.google.com/workspace/calendar/api/guides/sync)|分页与sync token；410需重建该外部镜像|
|S11|[Apple Calendar subscriptions](https://support.apple.com/guide/calendar/subscribe-to-calendars-icl1022/mac)|订阅不可编辑；Auto-refresh由客户端设置；不能据此证明设备实时收到|
|S12|[Google OAuth 2.0](https://developers.google.com/identity/protocols/oauth2)|独立授权、refresh token生命周期；外部Testing配置的7天限制条件|
|S13|[Hermes Python library](https://hermes-agent.nousresearch.com/docs/guides/python-library)|独立Agent实例、enabled_toolsets、skip_memory、skip_context_files、max_iterations|
|S14|[PostgreSQL Backup and restore](https://www.postgresql.org/docs/current/backup.html)|SQL dump、文件备份、连续归档不同恢复方法|
|S15|[PostgreSQL pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html)|逻辑备份与一致性、版本/权限相关注意事项|
|S16|[PostgreSQL pg_restore](https://www.postgresql.org/docs/current/app-pgrestore.html)|归档恢复与选择性恢复工具|
|S17|[O*NET Executive Secretaries and Executive Administrative Assistants](https://www.onetonline.org/link/summary/43-6011.00)|日程、信息处理、记录检索等职业任务；不用于规定自动化阈值|
|S18|[BSBOPS303 Organise schedules, Release 1](https://training.gov.au/TrainingComponentFiles/BSB/BSBOPS303_R1.pdf)|任务与优先级澄清、预约安排与协调；已读取PDF文本及可用页面截图|
|S19|[Neon pricing](https://neon.com/pricing)|所读页面Free为每项目100 CU-hours/月、0.5GB；不是用户账号已超限的证据|
|S20|[Lark Card JSON 2.0 structure](https://open.larksuite.com/document/uAjLw4CM/ukzMukzMukzM/feishu-cards/card-json-v2-structure)|卡片body组件按数组顺序流式排列；2.0组件有element_id，用于定位组件做更新|
|S21|[Lark card chart component](https://open.larksuite.com/document/uAjLw4CM/ukzMukzMukzM/feishu-cards/card-json-v2-components/content-components/chart)|基于VChart的折线/面积/柱状/饼图/词云|
|S22|[Lark card table component](https://open.larksuite.com/document/uAjLw4CM/ukzMukzMukzM/feishu-cards/card-components/content-components/table)|表格组件，page_size分页，最多50列|

OpenAI文档各页面涉及的产品入口可能不同，不能把MCP开发模式限制推广成所有已安装app限制。执行阶段必须对用户实际订阅与客户端probe。工具自动选择是可测的可靠性目标，不是后端可强制保证的行为。

## 未核实或受限项目

DeepSeek pricing/models官方页面本轮访问失败。因此不提供V4.1价格、不假定其具体API model ID、vision支持、reasoning参数或工具调用性能。模型由B04对已授权的真实endpoint探测，结果写binding清单。

Hermes公开文档支持所述扩展，但没有核对用户本机版本；安装了Hermes不等于已安装控制插件。没有执行任何生产迁移/测试/发送/部署。

## 专业资料与工程综合的边界

O*NET和BSBOPS303支持日程、信息处理、确认与记录的重要性。[S17][S18] 0至6小时硬锁、70%容量、candidate/promotion、lease、Health灯色、四级权限、恢复指标和所有JSON schema都是本次工程设计或用户决定，不是“秘书学规定”。
