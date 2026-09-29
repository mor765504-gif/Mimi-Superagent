# SUBSCRIPTIONS：订阅资产、余额观测与续费提醒基础版

状态：已批准未施工。该包独立于电子书、学习和 Frugal，不因其他包阻塞而取消。它只管理订阅/资产事实与提醒，不接管支付，也不假定所有平台都有余额 API。

## 1. 目标

统一记录用户正在使用或需要跟踪的：
- ChatGPT / Claude 等订阅；
- OpenAI / DeepSeek 等 API；
- VPS、域名、备份、VPN/网络服务；
- Zotero、研究工具、其他 SaaS；
- 未来新增的按月/按年服务。

重点回答：
- 我订了什么？
- 当前套餐是什么？
- 每次多少钱、什么币种？
- 什么时候续费/重置？
- 是自动续费还是手工？
- 有余额/额度接口吗？
- 最近一次实际观测是什么时候？
- 哪些数据未知或已经过期？
- 哪些项目可能需要取消、续费或补余额？

## 2. 数据对象

SubscriptionAsset：
- asset_id
- service_name
- account_alias
- product_plan
- status: active | paused | cancelled | expired | unknown
- billing_currency
- recurring_amount_minor
- billing_period
- renewal_at
- auto_renew
- provider_account_ref（非密钥）
- source_refs
- version
- updated_at

SubscriptionObservation：
- observation_id
- asset_id
- observed_at
- kind: invoice | balance | usage | quota | renewal_notice | plan_change
- original_currency/value
- normalized fields
- source_ref
- confidence/verification
- raw_locator
- idempotency key

SubscriptionReminder：
- reminder_id
- asset_id
- reminder_type
- due_at
- status
- source_version
- last_notification
- next_notification

账单事实、余额、套餐额度、预计未来费用必须分开。API usage 不是账户余额；套餐周额度不是 API 余额；ChatGPT 订阅费用不是 OpenAI API 费用。

## 3. 对外工具

### get_subscriptions
输入：
- optional service/status/filter

返回：
- 当前资产；
- 最近观测；
- upcoming renewals；
- unknown/stale fields。

### record_subscription
输入：
- service_name
- account_alias
- plan
- billing facts
- source_ref
- expected_version（更新时）

用途：
- 用户手动确认；
- 从已核验账单/合同导入。

### record_subscription_observation
输入：
- asset_id
- observation kind
- value/currency/time
- source_ref
- request_key

仅写实际观测，不用模型推测覆盖旧事实。

### manage_subscription_reminder
操作：
- create
- update
- pause
- resume
- cancel
- list

提醒与现有 scheduling/reminder 机制对接，不另起 cron 系统。

## 4. 调用路径

手动登记：

    user -> Hermes -> record_subscription
      -> Core version check
      -> durable write
      -> receipt
      -> current view

邮件/文件账单：

    authorized Gmail/file read
      -> source material
      -> deterministic parser first
      -> Luna source_extract only when needed
      -> field evidence validation
      -> record_subscription_observation
      -> optional proposed asset/update

API 余额：

    scheduled/explicit adapter call
      -> provider read-only endpoint
      -> observation
      -> Core
      -> threshold evaluation
      -> reminder/status card

续费提醒：

    verified renewal_at + policy
      -> existing scheduling/jobs
      -> due reminder
      -> user notification
      -> renewal observation/update
      -> calculate next date from actual plan/renewal result

不能机械每 30 天滚动所有订阅。

## 5. 数据来源

初版允许：
- 用户明确输入；
- 真实账单邮件；
- PDF/图片账单；
- 官方只读 API；
- 现有 usage ledger 的调用成本；
- 已有 VPS/域名等配置中的非敏感到期事实。

不允许：
- 从 remembered price 猜当前套餐；
- 从模型常识填写 renewal_at；
- 把未核实的促销价写成 recurring_amount；
- 把 API key、银行卡号、完整账单内容放进 Git。

## 6. Luna 的作用

Luna 可做：
- 从非结构化账单/邮件抽取 plan、金额、账期、到期提示；
- 对服务名/套餐名做规范化候选；
- 解释复杂价格说明；
- 发现同一服务多个 observation 的冲突。

代码负责：
- 金额和币种；
- 日期计算；
- 去重；
- 版本；
- threshold；
- reminder；
- usage 汇总；
- 续费后的下一日期。

模型抽取的字段必须带 source locator。没有证据的 renewal_at 保持 unknown。

## 7. 与 usage ledger 的关系

P2 产生的 OpenAI/DeepSeek API 调用继续进入 usage_ledger。

SubscriptionAsset 只引用：
- 当前计费账户；
- plan；
- fixed recurring fee；
- provider balance/quota observation。

月度费用视图可组合 usage_ledger 和固定订阅，但底层仍分开。费用换算保留原币种和用于显示的汇率来源。

## 8. 与 VPN / VPS / SRE 的边界

订阅模块可以记录：
- VPS 账单与到期；
- 域名到期；
- VPN 服务费用；
- 备份服务费用；
- API key 对应的计费账户别名。

它不能：
- 修改 sing-box/mihomo；
- 改订阅 URL；
- 改防火墙；
- 重启服务；
- 自动购买/续费；
- 读取 SRE 私有密钥。

SRE 只需提供健康/资源观测；订阅模块只管理商业/期限事实。

## 9. 去重与变更

同一账单重复导入：
- source + external id 优先；
- 无 external id 时使用 service/account/period/amount/content hash；
- duplicate 不重复算费用。

套餐变化：
- 保留历史 observation；
- 更新 current asset version；
- 新旧套餐生效时间分开；
- 不回写历史账单。

取消：
- status=cancelled；
- 保留历史费用；
- 取消未来提醒；
- 若有到期使用期，cancelled_at 与 access_until 分开。

## 10. 提醒策略

默认：
- 有明确 renewal_at 才建提醒；
- 具体提前天数由现有用户偏好或明确设置决定；
- 无 renewal_at 不自动编造；
- 余额阈值只有 provider 真能读取时才启用；
- “快没了”基于真实 quota/balance observation，不基于模型估计。

提醒成功、用户收到、实际续费完成是三个事实。

## 11. 测试

至少：
- 多币种保留原值；
- API usage 不当 balance；
- 同一 invoice 幂等；
- plan change 不改历史账单；
- unknown renewal 不生成假日期；
- 手工续费后下一日期按新事实更新；
- cancelled 停止 future reminder；
- provider API unavailable 不写 balance=0；
- Luna 抽取无来源字段被拒绝/unknown；
- VPS/VPN asset 记录不会调用 infra write；
- get_subscriptions 展示 stale/unknown。

## 12. 回滚

关闭订阅工具和提醒 worker；保留资产、观测和历史提醒回执。回滚不能删除历史费用，也不能触碰 infra/network 配置。