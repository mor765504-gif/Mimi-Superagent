# FRUGAL：机票旧链恢复与智能增强

状态：已批准未施工。本文只描述本轮 Frugal 机票增量。既有五工具、Core travel、价格/优惠/盯价语义继续保留。

## 1. 现有资产必须复用

area/frugal 已实现：
- core/assisthub_core/travel/
- schema_v8.sql
- adapters/flight_compare/
- Google Flights/Fli、同程、Agoda
- Trip.com 公开活动读取
- 比价、核价、条件优惠、watch、卡片交付
- deploy/hermes/frugal/
- deploy/hermes/plugins/frugal_ingress/
- flight-compare skill

现有 MCP 五工具：
1. compare_flights
2. verify_flight_offer
3. import_travel_offer
4. manage_flight_watch
5. get_flight_comparison

不得另起 flight-v2、frugal-agent、第二套数据库或重写这五个接口。

## 2. P0：先对账，不假设

开工时重新取得：
- main HEAD
- area/frugal HEAD
- merge base
- 两边独有 commits/files
- 当前 production Core release/schema
- 当前 frugal profile config
- 实际 Hermes 版本
- 实际 PluginManager 中 frugal_ingress enabled 状态
- 当前 flight MCP tools/list
- 当前 systemd unit/release 指针

area/frugal 的 5849b1b 已修正“插件被发现但未启用”问题。若生产尚未包含该提交，做最小部署；若生产已经包含，不重复实现。

main schema 7 与 frugal schema 8 是第一风险。先做一致备份与迁移顺序设计，再考虑合并。旧 Core 代码不能对较新数据库直接覆盖启动。

## 3. P1：真实入口验收

真实用户路径：

    Lark 私聊事件
      -> 实际 frugal Hermes profile
      -> frugal_ingress pre_llm_call
      -> 可信 owner/chat/message 绑定
      -> 模型选择 compare_flights
      -> frugal_ingress pre_tool_call 注入可信 request_key
      -> FlightTools.call
      -> Core travel authorize_tool
      -> start_comparison
      -> run_comparison
      -> provider adapters
      -> record_provider_result / finish_job
      -> delivery
      -> 当前私聊可见结果

验收必须来自实际客户端，不以以下任一项单独替代：
- gateway connected
- plugin 目录存在
- tools/list 有五工具
- 手工直接调用 hook
- Core socket 单独可调
- provider 独立成功

至少真实验证：
- 一条未来日期、单人、经济舱查询；
- 生成 comparison_id；
- 至少一个真实来源有当次状态；
- 回复/卡片到当前窗口；
- 重复同一消息不创建第二比较单；
- 一个真实卡片动作，例如核价；
- 陌生用户/错误 chat/缺失 trusted ingress 被拒绝。

创建 watch 不是入口 smoke 的默认步骤，除非用户明确要求。

## 4. 可信身份与内部字段

frugal_ingress 继续负责：
- 同一已核验事件的 user_id/open_id 映射；
- 限定 owner 和 chat；
- message_id 生成业务 request_key；
- material handle 登记；
- tool call 前的授权上下文注入。

禁止：
- 从用户文字猜 owner；
- 要求用户填 frugal_action_ref；
- 把 request_key、open_id、chat_id 作为普通聊天参数让模型生成；
- 从另一个 Lark 应用复用未经核验的用户 ID；
- 一个 profile 的 secret scope 借给另一个 profile。

## 5. 现有五工具的调用路径

### compare_flights

    MCP validate_arguments
      -> travel.authorize_tool
      -> travel.start_comparison
      -> run_comparison
      -> lease_job
      -> collect_public_promotions（现有）
      -> providers registry
      -> provider.search(query, ProviderContext)
      -> record_provider_result
      -> finish_job
      -> read_comparison
      -> delivery

继续保留 provider source_group、resource lease、两次有限重试、deadline budget 和 per-combination evidence。

### verify_flight_offer

    authorize_tool
      -> prepare_verify
      -> lease_job
      -> acquire_resource
      -> provider.quote
      -> record_verification
      -> release_resource
      -> delivery

核价只能补齐实际取得的卖方、票价品牌、行李、退改、税费等字段；已知航段、人数、币种、渠道等关键绑定不允许被新结果悄悄改变。

### import_travel_offer

    trusted material
      -> resolve_material
      -> parse/extract candidate
      -> validate_candidate
      -> import_promotion

本轮把“非结构化文本理解”接到共享 intelligence，但不绕过 validate_candidate。

### manage_flight_watch

保留 create/update/pause/resume/cancel/list。普通查询不自动建 watch。watch 通知发送前重新检查版本、条件、市场及候选有效性。

### get_flight_comparison

只读 summary/offers/coverage/promotions/history/sources。sources 视图必须区分目录能力、历史探测和本次实际查询状态。

## 6. P7：Luna 在机票中的两个明确位置

### A. 活动条款抽取

新增 adapters/flight_compare/intelligence.py，内部调用 shared intelligence 的 source_extract。

输入必须是已经取得的 Material 和 ImportContext。输出候选字段：
- source_ref
- market
- sales_channel
- currency
- valid_from / valid_to
- minimum_spend
- fixed_discount / percent_discount
- cap
- payment_method
- membership / card eligibility
- quota
- claim_required
- stacking
- timezone
- unknowns
- field evidence

流程：

    material
      -> deterministic parser first when possible
      -> Luna source_extract when semantic parsing needed
      -> field evidence check
      -> validate_candidate
      -> Core import_promotion

没有原文支持的资格保持 unknown。广告“最高减 100”不能直接写成当前用户能减 100。

### B. 主动发现公开活动

拟新增一个窄 MCP 工具：

    find_travel_promotions

输入：
- comparison_id
- 可选补充 query
- 可信 request_key

路径：

    trusted ingress
      -> Core 读取 comparison + owner/version
      -> public_research 只接收公开行程条件
      -> 找活动页
      -> source_extract
      -> validate_candidate
      -> Core 以 candidate/conditional 形式写入
      -> 返回已查渠道和缺口

query 不能覆盖比较单中已确认的人数、日期、市场、币种等约束。要改变核心条件应新建比较单。

该工具只有同时完成：
- flight MCP schema
- frugal ingress tool mapping
- Core authorize
- skill 文档
- tests
才允许暴露。

## 7. 定价与排序仍由代码负责

以下逻辑禁止交给 Luna 决定：
- 当前现金支付
- 税费加总
- 人数乘数
- 往返组合
- 多币种
- 返现时间
- 优惠叠加顺序
- 排名
- watch threshold

规则继续保持：
- 未知税费不是 0；
- supplier search / supplier quote / checkout total 是不同层次；
- 返现不从当前付款直接扣；
- 市场 unknown 不进入确定最低价；
- 条件优惠和确定优惠分开；
- 成人、儿童、婴儿价格不互相冒充；
- 往返上游已是总价时不重复相加或乘人数。

## 8. 来源扩展策略

保留 sources.yaml 作为目录，不用“全来源都成功”这种布尔状态。

每个来源分别记录：
- implemented
- access mode
- source_group
- supported passenger/round-trip/cabin
- historical observation
- current run status
- limitations
- dependency/version

新的 OTA/provider 必须通过 providers.registry 接入同一 contract。一次只增加一个真实补缺口的来源。两个包装器如果背后同一个索引/source_group，不算两个独立覆盖。

失败状态至少保留：
- no_inventory
- filtered_out
- timeout
- rate_limited
- login_required
- challenge_required
- access_unavailable
- parse_error
- unsupported
- budget_exhausted

blocked != no_inventory。

不对验证码、登录、付费墙和 bot challenge 做绕过工程。

## 9. 测试

P1：
- test_profile：sample config 实际加载 frugal_ingress enabled；
- test_hermes_boundary：真实 PluginManager consumer 使用修改后的 args；
- Core travel scope/idempotency；
- 实际 Lark 一条查询；
- 实际一个 card action；
- 真实用户 ID / chat mismatch 负向测试。

P7：
- 新 test_intelligence.py；
- 活动字段有来源；
- 未知资格保持 unknown；
- 错市场/币种不会进入确定推荐；
- 模型返回不存在的片段被拒绝或降级；
- 不请求活动发现时不会额外调用 Luna；
- Luna unavailable 时已有机票结果仍返回；
- 相同材料重复导入幂等；
- 新来源故障不拖垮其他来源。

已有 pricing、market、conditional、watch、verification、delivery 回归只跑受影响集合一次。

## 10. 部署与回滚

Frugal 旧链恢复与 P7 智能增强分开部署。

入口恢复：
- 先备份 Core SQLite 与 blobs manifest；
- 确认 schema；
- 只更新必要 release/profile；
- 重载后看真实 PluginManager；
- 做真实私聊 smoke。

智能增强：
- 可通过功能 flag 关闭 find_travel_promotions/Luna 抽取；
- 关闭后保留已记录的活动版本和报价；
- 不删除 comparison/watch/history；
- 不重启或修改 VPN、防火墙、网络出口。

任何一次部署只报告本次实际观察，不把 9 月 27 日旧成功挪作今天成功。