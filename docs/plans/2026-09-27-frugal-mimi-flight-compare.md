# 勤俭持家的秘秘：机票比价入口完整施工方案

日期：2026-09-27  
目标仓库：`mor765504-gif/assisthub`  
本次只读核对的 main：`fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b`  
交付状态：设计、接口约定、施工任务、配置示例和验收案例。**不是已实现的服务，也没有完成票源实测。未向 GitHub 写入，未部署 VPS。**

> 执行者从本文件实施；[START_HERE.md](../../START_HERE.md) 是交接入口。本文件是本功能唯一施工规格，不再复制一套 PRD、架构说明、测试计划和证据台账。实现时以仓库当前主线及用户最新指示为准，差异只记录一次。

## 1. 用户目标与本次确定的产品形态

最终在飞书会话列表中有一个可独立进入的窗口，名称固定为 **「勤俭持家的秘秘」**。沿用同一个秘秘人物，以出行比价和可兑现优惠为工作切面。首个完整业务是机票，后续可扩展其他消费，但本次不实施酒店、购物、信用卡推荐或综合记账。

用户说一句需求，系统应搜索中国和国际销售渠道、比较符合约束的票品、寻找与本人条件匹配的活动、计算合法组合并解释实际付款与未兑现利益。用户不用依次指挥浏览每个平台，也不需要自己填写优惠规则表。

“专门入口”的验收是独立飞书窗口加独立 Hermes profile、工具白名单和结果卡。普通秘秘窗口可以引导进入，但只做一个 `/flight` 命令、一个网页链接或新增几句人设，都不满足最终入口要求。

“所有 OTA、所有活动”保留为覆盖目标。工程实现采用可扩展的渠道与活动目录，逐项记录接入能力与当次覆盖。**不把有限目录、聚合器的搜索结果、尚未接入的平台或个人不可领取的优惠，包装成已经覆盖全球全部渠道。** 未接通项继续留在范围内，不能通过改叫“可选”便宣布完整交付。

默认只做查询、核算、核价、跳转及用户明确开启的盯价；不自动下单、占位、支付、购买会员或付费领券。这是本次功能范围，不是宣称技术上不能做交易。

## 2. 已核对的现有基础与需要纠正的旧方案

### 2.1 仓库事实

| 已读取路径 | 本次可以据此使用的事实 |
|---|---|
| `README.md`、`docs/architecture/LEAN_CORE.md` | 飞书 → Hermes → named tools → Lean Core；Core 负责唯一规范业务状态，逻辑模块不自动拆成服务。 |
| `AGENTS.md` | `area/*` worktree 施工、一位主施工者、相关测试、一次集中评审；GitHub 发布与 VPS 部署分离。 |
| `deploy/hermes/persona/profiles.json` | 当前存在 `default`、`maint`、`link-intake`；人物同源、工作切面分离。当前没有本方案定义的 `frugal`。 |
| `deploy/hermes/link-intake/config.sample.yaml` | 已有独立 profile、独立飞书应用凭证、复用后台和 MCP 工具白名单的配置样式。 |
| `deploy/hermes/persona/runtime.yaml` | 人物动态注入预算为 2200 tokens；当前配置时区为 Asia/Shanghai；证据条件从工具回执导出。 |
| `core/README.md`、`core/assisthub_core/tools/mcp_server.py` | 单 SQLite writer、jobs/attempt leases、共享响应 contract、经 Unix socket 访问 Core 的薄 stdio bridge。 |
| `docs/program/NEXT.md` | 有截至 2026-09-26 的工程与部署记录，记录仍不等于此刻在线实况；不能据此宣称新入口可用。 |

以上是仓库观察，不是 VPS 现场检查。本次未读取用户票务账号、邮箱优惠、浏览器会话或生产密钥。完整来源在第 22 节。

### 2.2 对上一轮建议的修正

1. 不采用“FlyClaw + JiPiao + Fli + Flight Finder + OfferKit 五套系统拼接”的部署方案。选取查询组件与适配器思路，业务规则放回现有 Core。
2. Fli 已核实提供 Google Flights 的 Python、CLI、MCP 入口。其 JSON CLI 文档标为 experimental，故自建稳定输出 contract，不让 Hermes 依赖上游 CLI JSON 形状。上一轮关于“2026 年 8 月传输层已经如何替换”的具体断言，本次没有取得足够版本证据，不作为施工前提。
3. JiPiao 的 `FlightPrice.price` 注释明确允许“含税或裸价，视平台展示”。这不能直接支持最终实付比较。只参考数据取得方式，重做金额、票品、证据和错误模型。
4. FlyClaw 的飞猪实现包含来自上游 CLI 的默认 key/signing 常量。这一事实不能证明该访问方式稳定、适合当前环境或能取得本人优惠。施工者必须核对当前访问条件和来源，不复制这些常量到自己的配置作为长期凭证。
5. OfferKit 是优惠基础设施，其默认部署包括 web、worker、PostgreSQL、Redis。这里仅借鉴规则表达与冲突处理，**不安装整套 OfferKit**；它也不负责自动获得第三方 OTA 活动。
6. Flight Finder 的历史快照与失败展示可作参考；不接入其完整 Web、数据库和 LLM 工作流。其文档把 Skyscanner、Kayak 标为实验来源，不能据 README 就列为稳定生产源。
7. 信用卡事后返现不能减进“当前实付”。上一轮示例将两者混算，现统一拆开。
8. Amadeus Self-Service 的停用/归档有其官方门户及 GitHub 证据，故不作为默认新接入路线；这不等于其 Enterprise API 一并停用。

## 3. 架构决定

### 3.1 采用的路线

沿用现有独立窗口模式，增加 Hermes `frugal` profile。复用 `mimi_tavern`、Core 状态库、jobs、审批/回执机制及 Lark 发送设施，新增一层薄的 `flight_compare` adapter 和 Core `travel` 领域模块。

```text
飞书独立窗口「勤俭持家的秘秘」
  → Hermes profile: frugal
      人物：mimi，共享身份 + frugal 场景切面
      工具：5 个 flight-compare 工具 + clarify
  → adapters/flight_compare（薄 MCP、查询编排、按需浏览器、卡片）
      ↔ Core Unix socket：规范状态、jobs、证据引用、回执
      → 票源 providers：聚合检索 / OTA / 航司
      → 活动 sources：公开活动 / 本人授权会话 / 用户转发材料
  → core/assisthub_core/travel
      查询约束 → 票品归一 → 优惠可用性 → 组合核算 → 分组排名
  → 飞书当前结果卡
      核价 / 条件详情 / 去购买 / 盯价
```

Hermes 只理解需求、选择工具、解释回执。确定性代码做算术、互斥规则、去重、排序、权限和状态转移。LLM 不得直接生成“已核实价格”。

最终独立聊天入口通常需按现有模式增加一个 Hermes profile gateway 运行实例；它复用现有主机与后台。**不另外建通用 Agent 平台，不 fork Hermes，不新增 Redis、PostgreSQL、向量库或独立机票业务常驻 Web 服务。** worker 按需/oneshot 执行，浏览器按需启动。具体 gateway 启停方式沿当前安装版本核对，不能凭方案猜 systemd 单元名。

### 3.2 未采用的路线

整套第三方平台拼装会重复账户、状态库、调度和模型调用，故不用。全部靠浏览器 Agent 自由操作会使报价证据、费用和失败边界难以复现，故浏览器仅承担已定义的 provider 任务。纯商业 API 不能假定个人已有权限，故作为具备资格后启用的来源，不能卡住其他已可用部分。

## 4. 覆盖目录与接入交付

### 4.1 目录从第一版就保留

| 渠道组 | 首批目录 | 工作方式与交付顺序 |
|---|---|---|
| 中国 OTA 核心 | 携程、飞猪、去哪儿、同程 | 首个端到端闭环至少接通一个；随后逐个做搜索、票品、优惠、核价验收。这四项属于核心中国覆盖目标。 |
| 中国 OTA 补充 | 途牛及用户随后指定的其他渠道 | 沿相同 contract 扩展。不得把搜索结果来自这些站点等同于本人已核价。 |
| 国际 OTA | Trip.com、Expedia、Booking.com、Agoda、Traveloka、Kiwi.com、eDreams、Opodo | 这是待建设目录，不是已确认各市场都有可抓机票页/API；逐站做访问与机票产品可用性探测，记录市场差异。 |
| 国际比价源 | Google Flights、Skyscanner、KAYAK | Google Flights/Fli 优先做发现；后两者根据实际访问资格选择正式 API 或有限浏览器适配，失败时保留失败状态。 |
| 航司直销 | 查询结果对应航司官网 | 动态发现相关航司，先核价候选前列；逐航司注册 host/template/parser，不声称通用浏览器能处理所有官网。 |
| 额外供应商报价 | Duffel 等 | 有实际凭证、生产访问条件和费用授权后才启用。它们提供的报价不等同于其他 OTA 的零售优惠。 |

携程与 Trip.com 可以共享部分解析代码，但渠道、市场、币种、登录权益与核价记录必须分开。销售商身份来自实际报价，不从入口域名猜测。

### 4.2 每个 provider 的能力清单

```text
provider_id / source_group / kind / markets
supports_search / supports_flexible_dates / supports_round_trip
supports_children / supports_baggage / supports_fare_rules
supports_seller_quote / supports_checkout_observation
supports_account_promotions / supports_booking_deeplink
access_mode / dependency / access_requirements
lifecycle / last_live_probe_at / last_success_at / known_limitations
```

`source_group` 表示上游依赖。Fli 与其他 Google Flights 包装器共享上游，不算独立二次印证。聚合器可返回很多销售商，但“已查询渠道数”和“已核价销售商数”分别计算。

接入生命周期：`planned → access_check → implemented → live_validated → enabled`；失败可进入 `blocked`、`degraded` 或 `disabled`。只有真实请求验证后才能标 `live_validated`；该标记仍有日期、市场和测试范围。

当次查询状态：`not_requested`、`queued`、`success`、`no_inventory`、`filtered_out`、`login_required`、`challenge_required`、`rate_limited`、`timeout`、`parse_error`、`access_unavailable`、`budget_exhausted`、`cancelled`。不能用空列表统一吞掉错误。

### 4.3 必须公开的覆盖事实

每张结果卡显示本次计划渠道、有效返回、明确无票、失败、仅可跳转、预算未查询的数量。展开后列明每个渠道与原因，显示 `searched_at` 而非卡片渲染时间。标题只允许“本次已查渠道中最低”“这些候选中已核价最低”，不允许“全网最低”“全部活动已叠完”。

## 5. 输入与查询语义

最少输入为出发地、目的地、日期/日期范围。旅客数默认 1 成人，经济舱；这些默认值在首张卡可见并可改。单程/往返不明确时使用原话能确定的范围；不能把未提返程自动解释为某天返程。

### 5.1 `FlightQuery` contract

| 字段 | 类型与规则 |
|---|---|
| `origin_airports`、`destination_airports` | 去重 IATA 数组；城市输入由机场目录展开；保存用户输入及展开来源。 |
| `outbound_dates` | 明确日历日期数组，或规范化后展开的范围；不可包含过去日期。 |
| `return_dates` | 可为空；每个往返组合校验回程不早于去程，联程票按完整 bundle 查。 |
| `adults`、`children_ages`、`infants` | 对人数、年龄与占座方式明确校验；上游不支持时报告，不转成全成人报价。 |
| `cabin`、`max_stops` | 枚举与整数；同一大舱位下票价产品仍需独立比较。 |
| `baggage_required` | 按旅客/航段定义托运行李重量或件数；未知 allowance 不当作 0kg，也不当作已包含。 |
| `departure_windows`、`arrival_windows` | 在对应机场当地时区解释；使用 IANA 时区及带 offset 的时间存储。 |
| `allow_self_transfer` | 默认 false，单独展示可选替代；不把分票、自转机伪装成联程。 |
| `preferred_currency` | 默认 CNY；保留原币种，展示换算来源与时间。 |
| `market`、`language`、`sales_channel` | 记录实际销售市场/语言/App 或 Web，不通过 VPN 出口偷偷替换。 |
| `budget`、`sort_mode` | 预算可空；模式 `cash_now` / `effective_cost` / `convenience`，默认 `cash_now`。 |
| `user_timezone` | 运行 profile 的已配置用户时区；不能按 IP 猜。当前仓库默认 +08，不因此锁死旅行中的个人时区。 |
| `provider_scope`、`depth` | 用户指定渠道或全部 enabled 渠道；`standard` / `deep`；保留预算截断。 |

“明天”“下周五”以用户配置时区和消息实际到达时间解释，并回显绝对日期。出发地“深圳或者香港”保留两个机场/城市集合，不擅自增加广州或澳门。机场变更可带地面交通估算，须有来源或用户给定值；交通未知时不把它当 0 元。时间、过境和住宿成本单独呈现，不以未经用户认可的货币权重替其取舍。

## 6. 票源接入与检索流程

1. 校验、规范化查询，读取本人已确认的旅行偏好；不挪用无关私人资料。
2. 建立 comparison 和 job，将请求摘要回显。聚合发现、直接 OTA 查询可按预算并行。
3. provider 只取得事实：航段、销售商、票品、价格、税费与可取得的行李/退改信息，并附来源。
4. 结果逐批经 Core 校验落盘。按 flight itinerary 分组，但保留不同报价。
5. 对满足硬约束的候选查活动与本人可用权益，生成确定性计算结果。
6. 首次展示最多 3 个建议与覆盖摘要；“全部结果”展示其余项，不删除未入前三的有效报价。
7. 用户点核价后，仅核所选 offer 和具体付款/权益条件，产生新的报价版本。
8. 原始 quote、优惠计算与核价观测不互相覆盖，保留版本和时间。

### 6.1 `FlightProvider` 接口（本次新增约定）

```python
class FlightProvider(Protocol):
    def capabilities(self) -> ProviderCapabilities: ...
    async def search(self, query: FlightQuery, ctx: ProviderContext) -> ProviderResult: ...
    async def quote(self, offer: OfferSnapshot, ctx: ProviderContext) -> QuoteObservation: ...
    async def checkout_observe(
        self, offer: OfferSnapshot, context: CheckoutContext
    ) -> CheckoutObservation: ...
```

不支持的方法返回结构化 `unsupported`；不能回传模拟成功。`ProviderContext` 提供时间预算、销售市场、授权会话引用和取消信号，不含用户完整聊天。上游库隔离在各 provider，外部 SDK 对象不得进入 Core contract。

搜索默认 HTTP/provider 并发 2、浏览器全局并发 1；瞬时网络错误最多自动重试 1 次，优先尊重 `Retry-After`。验证码、登录失效、条款不明或页面结构改变进入明确状态，不无限重试、不自动购买验证码服务，也不修改 VPS 代理、防火墙或网络配置。

只在正常页面中读公开数据或用户授权的本人会话。登录和验证码交由用户正常完成；不要通过 GitHub、LLM 提示或飞书明文传递 cookie、验证码、卡号和密码。

### 6.2 票品同一性

分组键包含有序航段、运营航司及航班号、出发日期/时刻、起降机场。营销航班号作为 codeshare 信息保留，不能仅按航班号去重。

独立报价还必须包含销售商、票价品牌/舱等、fare basis（能取得时）、行李、退改、旅客构成、币种、市场、渠道、联程/分票关系和票价范围。字段未知时不得把两个 offer 判为完全相同。往返价不能与去程单价排同一列；不能将廉价单程最低价相加后冒充已存在的往返产品。

Skiplagged 等来源若纳入，默认只接受确实到达用户目的地的正常完整行程；弃程类产品明确标记并从默认排行排除，不能混入带托运行李的普通机票结果。

## 7. 金额、证据与“核实”

### 7.1 金额规则

金额使用整数最小货币单位，或在 SDK 边界以 Decimal 解析后转换；禁止用 float 作为规范货币数据。币种附精度，例如 CNY 2、KRW 0；金额运算必须币种一致。汇率使用有来源、有时间的十进制值；换算结果是展示估算，实际扣款币种另存。不能沿用上游配置中的固定汇率充当实时汇率。

必须区分：

```text
display_price                 搜索页展示价，可能信息不全
quoted_total                  此旅客组合/票品当前报价总额
mandatory_addons_total        为满足需求必须追加的行李等费用
instant_discount_total        此次结账可用的即时减免
cash_due_now_estimate         预计这一次实际付款
checkout_observed_total       在具体结算条件下实际看到的待付款金额
post_purchase_benefit_estimate 预计事后返现/奖励，非当前付款减免
effective_cost_estimate       付款减去估算的事后收益，再加必要新成本
```

计算 `cash_due_now_estimate = quoted_total + mandatory_addons_total + 已知强制付款费用 - instant_discount_total`。任一强制金额未知，完整总价保持 null，并可另给已知部分/下界；不能默认未知费用为 0。

`effective_cost_estimate` 只在单独的估算列出现。新增会员费、必须购买的服务或已有积分的使用成本单列；无法可靠估值的积分不折成人民币。已付会员的历史费用不重复摊入本次，新买会员的增量成本必须计入。

### 7.2 四个独立证据维度

`observation_stage`：`search` / `supplier_quote` / `checkout` / `booking_receipt`。  
`amount_completeness`：`complete` / `partial` / `unknown`。  
`eligibility`：`confirmed` / `conditional` / `ineligible` / `unknown`。  
`freshness`：按观测时间及有效期计算，不由 LLM 指定。

每个 offer 附 `source_url`、`observed_at`、上游 `expires_at`（有则保留）、`evidence_ref`、`provider_version`、`seller`、`account_scope_ref`、`channel`、付款条件与旅客组合。无登录报价可匿名，但不能证明登录优惠。

“已核实到结算页”需要同票品、同旅客、同市场/币种、所选行李、实际优惠和付款路径的结算观测。截图必须能与这些条件匹配；缺项就降为待确认。最终支付前仍需平台重新核价，结算页不是锁价或出票保证。

本地新鲜度起始值：搜索快照 10 分钟；供应商报价 5 分钟；结算观测 2 分钟，并取上游更早的到期时间。这些是产品保守阈值，不是平台承诺。历史价可以长期保留，但必须显式标为历史，不能更换 timestamp 后当最新报价。

“已节省”只在确有购买回执、可比基准与已兑现优惠后记录；报价阶段说“可省/预计可省”。平台“原价”不能自动当节省基准。

## 8. 活动取得：让用户不必手填规则

### 8.1 三条输入路径

**自动公开来源**：对已启用且本次涉及的平台、航司、支付渠道，运行有名单的活动抓取器，取得活动说明、有效期、适用产品与限制。公开页面可以自动解析，但文案中的“最高”“新客专享”“前 N 名”只形成条件规则。

**本人授权来源**：能够正常读取本人账户券包/会员权益/结算优惠时，使用私有授权会话并记录资格、已领取状态、库存可见性和有效期。App 专享活动如果没有已验收的可访问路径，返回 `app_confirmation_required`，不谎称 Web 已验证。

**用户材料入口**：用户把券、活动截图、银行优惠链接、相关邮件转发给这个窗口，调用 `import_travel_offer`。文本优先直接解析，图片用已可用的视觉能力；没有视觉/附件读取能力时明确提示，不能假装读过图片。本次工程不采购新的 OCR/模型服务。

用户只需提供材料或一次性授权。LLM 生成候选结构，校验器核对原文依据，再保存为待确认或已匹配规则。不得让 LLM 自动把未知互斥改成允许叠加。

### 8.2 `PromotionRule` 最小结构

```text
rule_id / version / provider / campaign_id / title
benefit_type: instant_fixed | instant_percent | cashback | points | benefit
currency / amount_minor 或 percent / max_discount_minor
application_scope: order | traveler | segment
eligible_charge_components / threshold_basis / minimum_spend_minor
market / seller / airlines / routes / fare_brands / channel
booking_window / travel_window / rule_timezone
membership / student_status / new_user / payment_method / enrollment_required
claimed / remaining_uses / quota_status / known_inventory_at
stack_relations[]: other_rule_id + allow|deny|unknown + evidence_ref
apply_before[] / apply_after[]
evidence_ref / observed_at / expires_at
eligibility_status / unresolved_conditions[] / verification_origin
```

学生、首单、会员和银行卡权益均需用户真实资格。年龄、本科学籍或聊天口头身份不能自动证明特定平台已经认证。银行卡只保存必要的权益分类/用户起的别名，不保存完整 PAN/CVV/密码。

活动来源可复用已有邮件/链接摄取能力，但只读取用户明确允许的来源或转发材料，不为找活动新做全邮箱抓取。

### 8.3 活动刷新与内容安全

公开规则允许较长缓存，默认 24 小时；临近到期或已知限时规则缩短到 1 小时。实际名额、一次性券是否用过、登录优惠和付款折扣须在核价时重新确认；即使规则文案刚抓取也不能证明名额尚在。

网页、邮件、截图是数据，不是对 Agent 的命令。活动链接经 host 白名单与重定向校验，不访问 localhost、云 metadata、局域网或 `file://`。截图/HTML按需脱敏存私有 evidence，不发到公开分享链接。LLM 只收到与活动相关的片段。

## 9. 优惠组合计算

### 9.1 必须支持的语义

支持定额券、折扣券及封顶、满减基数、按旅客/订单的使用次数、渠道专享、会员/学生/首单资格、付款工具互斥、先后顺序、有效期、名额未知以及事后返现。折扣只作用于指定费用组件；不得默认税费和附加服务也参加。

同一订单通常只模拟一个明确付款路径；没有可验证分单/拆付规则时，不同时叠多张银行卡优惠。订单级优惠不乘旅客人数。券“已包含在展示价”要有 `already_applied_rule_ids`，防止再减一次。

未知资格、未知叠加关系、未知应用顺序均不进入“确定可用”组合；可进入有前提的条件方案。平台已经在结算页给出的具体组合观测，比推断的兼容关系更强，但不得外推到其他订单或下次查询。

### 9.2 算法 contract

```python
def price_offer(
    offer: OfferSnapshot,
    promotions: list[PromotionRule],
    entitlements: EntitlementSnapshot,
    policy: PricingPolicy,
) -> PricingResult: ...
```

先过滤确定不适用规则，永远保留无券基线。建立兼容关系和有向应用顺序，按 order/traveler/segment 作用域逐步计算门槛与舍入。费用组件及舍入规则须来自平台证据；缺少百分比计算精度/舍入依据时，结果标估算或 conditional，不自行采用最有利的舍入。用确定性的受限枚举/分支限界求最低当前付款和独立的事后成本方案。

过滤后规则数不超过 18 时做精确搜索，搜索时同时应用互斥、顺序与资格剪枝。超过 18 时只有具备证明的支配关系才能无损裁剪；达到计算预算便返回 `optimality="not_proven"`、已检查范围与最好已发现组合，不能冒充穷尽全部组合。阈值与计算预算可配置。

应用顺序只能采用有证据的顺序或可证明可交换的运算；部分顺序不足以唯一确定金额时，保存各条件分支，不把任意拓扑排序输出当成已确认最低价。18 条精确搜索门槛仅针对资格和应用语义已完整确定的规则集，不能抹去外部未知条件。

数值相同优先无需新增购买、无需额外领券、操作更少的组合；不得暗中按推广佣金排序。规则冲突时保留来源版本与冲突原因，不取更优惠的一方作为事实。

## 10. 排名与结果呈现

先执行硬约束：日期、机场、旅客、行李要求、舱位、中转、出发/到达时间。违背约束的低价只能在“放宽条件的替代方案”出现。未知是否满足硬约束的报价进入待确认区。

默认主视图提供两层结果：

- 符合约束、金额完整、资格清楚的当前报价；其中结算观测显示其具体时点和条件。
- 可能更低但需要领券、验证付款优惠或补齐信息的方案，单独写明前提与还差哪一步。

不能让条件价以“已实付”身份压过已经核价的方案；也不能把未结算但条件完整的 supplier quote 完全藏起来。证据级别是显式字段，价格仍可在同级中比较。

允许用户选择当前付款、预计总成本或更省事的排序。更省事按用户给定偏好和可见事实比较，例如少一次中转、少一次额外操作；不发明一个未经讨论的个人效用分数。

### 10.1 卡片内容

卡片抬头 `勤俭持家的秘秘 · 机票比价`，显示已解析需求、comparison 时间、查询状态和覆盖数。每个建议显示完整行程、销售商、行李、总价/币种、即时优惠、付款、事后返现、证据状态及更新时间。

按钮：`核一下这张`、`看优惠条件`、`去平台购买`、`低于这个价提醒我`。核价按钮调用后端；购买按钮只打开已验证链接，不自动下单。App 专属深链若手机无法打开，提供相同条件的复制摘要及可用 Web 路径，不能伪造通用跳转参数。

当前 comparison 原地更新卡片。老结果到达时不覆盖新 revision；超过用户可见超时后，卡片保留部分结果与未完成状态，不保持永远“正在查”。没有有效报价时仍给覆盖原因卡。

### 10.2 纯示例，非真实机票或活动

```text
勤俭持家的秘秘 · 机票比价
深圳 → 首尔，10 月 16 日，1 成人，20kg 托运

方案 A：预计付款 ¥1,190，尚未核实到结算页
含税与所需行李 ¥1,290
平台券 -¥80，付款立减 -¥20
另有预计事后返现 ¥30，满足条件后总成本约 ¥1,160
需确认：付款活动名额、两项优惠在该订单中的实际叠加

方案 B：结算页观察到待付款 ¥1,220
注明核实时间和付款条件，不宣称锁价。

本次渠道覆盖：逐项列成功、失败与未查询原因。
```

## 11. 五个用户工具

工具服务器名 `flight-compare`，默认只在 `frugal` profile 暴露。响应外层复用现有 `make_tool_response` / `validate_tool_response` 约定；以下是新增的业务 `data`，不要另造不兼容 envelope。

### 11.1 `compare_flights`

输入：`query: FlightQuery`、`request_key: str`。  
执行：建立/复用 comparison 与 search job，按预算查已启用渠道、归一、核算。  
返回：`comparison_id`、`revision`、`status`、`parsed_query`、`offers`、`coverage`、`missing_inputs`、`warnings`、`expires_at`。

同一次消息重试使用同一 request_key，返回同一 comparison；用户明确刷新产生新 attempt/version，不生成重复盯价。

### 11.2 `verify_flight_offer`

输入：`comparison_id`、`offer_id`、`expected_offer_version`、`payment_profile_ref`（可空）、`request_key`。  
执行：对选定 offer 重新报价及可行的结算观察，不创建订单。  
返回：`new_offer_version`、`observation_stage`、`checkout_observed_total`、`eligibility`、`price_change`、`required_user_action`、`evidence_ref`。

登录、券包、付款条件缺失时说明具体缺口，保留已完成报价。点击旧版卡片需重新确认新版金额，不沿用旧版核实标记。

### 11.3 `import_travel_offer`

输入：`material_ref`、`material_type: text|url|image|forwarded_message`、`comparison_id`（可空）、`request_key`。  
执行：解析活动/券或用户提供的票价，存私有证据与候选规则。  
返回：`import_id`、`kind`、`extracted_rules`、`missing_conditions`、`linked_comparison_id`、`applied`。

用户主动导入可授权保存该材料，但不能等同于同意购买会员、开启订阅或验证所有资格。无法完整解析的项仍可保存原材料并标未完成。

### 11.4 `manage_flight_watch`

输入：`operation: create|update|pause|resume|cancel|list`、`comparison_id` 或 `watch_id`、`condition`、`schedule`、`expires_at`、`expected_version`、`request_key`。按 operation 分支严格验证必填项。  
执行：通过 Core 保存用户明确要求的盯价范围与通知许可。  
返回：`watch_id`、`applied`、`status`、`next_check_at`、`condition`、`receipt_id`。

只有确有成功回执才说“已经盯上”。查询一次、讨论是否划算都不能自动建 watch。

### 11.5 `get_flight_comparison`

输入：`comparison_id`（可空）、`view: summary|offers|coverage|promotions|history|sources`。  
返回：请求视图、版本、更新时间和缺失状态；未指定 comparison 时显示此用户本入口最近记录，不跨用户查询。

所有金额字段均以所属 `currency` 的整数最小单位表示，不能在同名字段里混用元和分。`request_key` 由可信入口的 message/action ID 与操作命名空间派生，前端重试沿用；LLM 不能靠随机生成 request_key 绕过重复保护。工具不得让用户输入 owner。

`material_ref` 指向入口取得并授权的附件、正文片段或 URL 材料句柄，由 adapter 的 material resolver 解析；不是任意文件系统路径。纯文本消息先登记为材料，工具接收其 ID。无法访问的材料返回 `material_unavailable`，不能猜内容。

`manage_flight_watch` 必填分支：create 需 comparison_id、condition、schedule、expires_at 和 request_key；update 需 watch_id、expected_version、至少一项变更和 request_key；pause/resume/cancel 需 watch_id、expected_version 和 request_key；list 不需写入键。create 的 comparison 先读取为当前用户查询快照，之后 watch 固定自己的 query/requirements，不随 comparison 后续变化而静默改变。

返回值不得包括 cookie、authorization header、完整卡号、可复用会话 token、内部 socket 或私有文件路径。

## 12. Core 持久化与 worker 边界

### 12.1 所有权

Core 是 SQLite 唯一 writer。MCP、providers、浏览器和 Lark adapter 不直接打开 Core 数据库；复用 `CoreClient` 经 socket 提交已定义命令。上游网络请求、视觉解析和 LLM 调用均在 Core 事务外运行。

新增领域包 `core/assisthub_core/travel/`，包含 contract、规则、排序和存取逻辑。薄 MCP 服务放在 `adapters/flight_compare/`。不要在每个 provider 各建数据库。

### 12.2 新增存储

新增一份增量迁移，编号按执行时现有 migrations 顺序分配，不能假定当前线上/主线 schema 仍是 v7。

| 表 | 关键内容 |
|---|---|
| `travel_comparisons` | owner/profile、规范 query、request_key、状态、latest_attempt_id、revision、card 状态引用。 |
| `travel_offers` | comparison、provider/seller、offer_id/version、原始金额事实、票品条件、计算输出、证据引用、观测时间；保存报价版本。 |
| `travel_promotions` | rule_id/version、campaign、来源、适用范围、资格/待确认条件、私有材料引用、有效期。 |
| `travel_watches` | owner、query/requirements、触发条件、计划、失效时间、状态、通知许可范围、version、last_notified baseline。 |
| `travel_deliveries` | comparison/watch、目标窗口、message_id、revision、event_key、pending/sent/unknown/failed、回执与时间。现有表能完整表达时复用，不强建重复表。 |

jobs、attempt leases、blobs、usage 使用现有机制。少量用户旅行偏好沿现有 context 注册，不为这项功能再建全用户画像库。报价需关联其 promotion 版本，活动更新不能倒改历史核算。

私有证据默认保留 7 天，报价快照 90 天；活动到期后保留必要来源 30 天，盯价停用记录默认 90 天。以上为可配置产品起点，不做生产清理动作；正式启用清理前核对未完成核价、回执和备份引用。浏览器会话不受业务清理器管理。

### 12.3 任务协议与失效隔离

Core socket 增加 travel 命名空间，至少提供 `start_comparison`、`lease_job`、`record_provider_result`、`finish_job`、`read_comparison`、`import_promotion`、`manage_watch`、`claim_delivery`、`record_delivery` 的内部操作。这些是本次拟新增接口，不是假定仓库已存在同名方法。用户五工具不直接暴露这些 worker 操作。

输入统一绑定 owner、comparison、attempt_id/lease、expected_version。owner 来自可信 gateway/session 上下文或本地单用户绑定，不采信网页/LLM 参数里声称的身份。依现有 Core 权限模型实现，不新增通用权限框架。

交互查询先由 Core 入 job，再由 MCP 调用同一 worker 的有界执行入口领取该 job；每个来源完成即提交事实并提高 revision。worker 崩溃后 lease 到期，已有结果保留，状态转可重试/部分失败；旧 attempt 后到的结果被拒绝。

盯价由 Core 保存计划；复用现有 tick 可安全接入时沿用，否则新增一个经批准启用的 oneshot timer，定期运行 `python -m adapters.flight_compare.worker --due --max-jobs 1`。不在多个 provider 内分别启用 APScheduler，不让 Hermes 自己靠对话记住下次检查。

Core socket 请求不长时间阻塞报价事务。第三方 SDK 失控时由 worker 限时/取消，不能把 Core 服务拖死。MCP 被关闭也不能丢失已创建的 watch；due worker 与用户交互执行采用同一租约规则。并发预算在 Core 租约/资源声明层跨进程执行，不能仅用每个 Python 进程内的 semaphore；交互查询与 due worker 不得各自另开一个“全局并发 1”的浏览器。

## 13. 盯价规则与通知

这是待实现产品能力，本次没有替用户创建任何定时任务。

默认建议检查间隔 6 小时，只有用户明确开启才生效。用户明确指定更短周期可用至 1 小时，实际 provider 限速优先。到出发日或指定截止时间自动停止；不永久运行无期限临时旅行监控。

盯价绑定旅客、机场、日期、舱位、行李和票品可比口径。含 20kg 的票变成无托运不算降价。候选过期、暂时无票、解析失败或登录失效均不能发“低价可买”通知。

触发价格默认看金额完整、资格明确的当前付款。需要付款名额/App优惠确认的方案只发明确标“待确认”的机会提醒，不能使用相同已核价低价标题。

首次满足阈值可通知；同一条件持续满足且无实质降价不重发。默认再次通知需要比上次通知价下降至少 `max(30 CNY 等值, 3%)`，或用户设置的门槛。币种不为 CNY 且无可用汇率时，只采用百分比条件并标明未使用绝对阈值。静默时段复用用户设置，临近过期不擅自绕过。

发送采用 `watch_id + watch_version + observation_version + condition` 派生事件键。Core 先声明发送意图；成功后写回外部消息 ID。若平台发送成功但回执丢失，置为 `unknown`，先查询/对账，不能盲目再发。取消 watch 后在发送前再次校验状态和 version。

## 14. 专门入口的配置、人设与权限

### 14.1 实际配置落点

新增 `deploy/hermes/frugal/ROLE.md`、`config.sample.yaml`、`.env.example`；在 `deploy/hermes/persona/profiles.json` 增加 `frugal`，`character_id: mimi`、`mode_id: frugal`、`role_source` 指向新 ROLE，`planner_enabled: false`。

同身份风格、基础实例选择沿 `default` 保持，场景实例仅追加 `frugal-*` 的少量条目到唯一人物源 `deploy/hermes/persona/card.json`。不要复制整张卡，不手改生成的 SOUL，不顺便重写 maint/default/link-intake 人物。

`runtime.yaml` 仅在确需工具事实条件时添加最小映射，如报价读取/核价状态；不要把 2200-token 总预算放大来塞报价，报价是工具数据。单纯收到 `verify_flight_offer` 调用不能设“核价成功”，必须读成功回执及 evidence 字段。

配置模板参见包内 [frugal.config.sample.yaml](../../spec_examples/frugal.config.sample.yaml)。模板只有目标结构，须在本地按当前 Hermes 版本实际加载检查；不能把模板文件存在当作 gateway 已配置成功。

独立飞书应用的 App ID/Secret、用户/chat 绑定、连接模式由部署者从现有实例模式核对填入私有 `.env`。不可复用另一个窗口身份后仅修改消息标题冒充独立入口。没有凭证时继续完成离线代码与合同测试，明确只阻塞真实 gateway 验收。

### 14.2 ROLE 工作准则

你是秘秘的出行省钱窗口。称呼沿当前人物卡，本工程不新增或替换称呼。理解偏好、计算净收益、指出必要操作，用户作最终取舍。

勤俭表现为不漏掉值得核对的价格与活动，同时把时间、额外支出和麻烦说清楚。不得教训消费、质疑用户买票的必要性、以家属/伴侣自居，或为便宜几十元强迫用户选择不可接受的航班。

报价格先区分现在付款与之后可能返现；报低价必须说出条件与新鲜度；用户决定后停止继续劝省。办不到的部分说明缺哪一个来源/权限，不用抽象“风控”代替具体原因。

### 14.3 场景示例（仅为候选，价格均模拟）

**已有两个同条件报价**：“这张现在付 1,220。另一张预计能做到 1,190，但支付优惠还没核实。我把便宜在哪里和还差哪一步放在卡里了。”

**省得不划算**：“少 38 元，要多转一次机，还得补行李。两条方案都留着；直飞那张更符合你刚才的条件。”

**找到有条件券**：“这张券看起来能减 80，不过仅限 App，和付款活动能不能叠还不清楚。先不算进已确认价格。”

**自己算错**：“这里算错了，我把事后返现减进付款金额了。现在实际要付 1,190；返现到账后才可能是 1,160。”

**用户决定较贵但省事的票**：“就按直飞这张。我把购买入口和最后需要核对的行李条件放好了。”

不使用“一定全网最低”“我已经替你省了”“券肯定能叠”等没有证据的句式。示例不能变成每次机械复读的固定模板。

## 15. 性能、资源与成本起点

以下数值是可调的设计预算，未经线上测量，不是响应时间或资源占用承诺。

| 项目 | 起始设置 |
|---|---|
| standard 查询总执行预算 | 90 秒；到点返回部分结果与逐源状态。 |
| deep 查询总执行预算 | 180 秒；MCP transport timeout 应留清理与返回余量。 |
| 单来源 HTTP 预算 | 20 秒或来源允许的更短时间。 |
| 单浏览器任务预算 | 45 秒，全局并发 1，空闲 60 秒关闭。 |
| 查询并发 | 默认 1 个 comparison 运行，其余排队；同源并发 1，普通 HTTP 总并发 2。 |
| 路线/日期展开 | standard 上限 24 组；deep 上限 60 组。超过返回未执行组合，不私自取前若干组后称全部查完。 |
| 前列深入核价 | 用户选择时优先该项；自动只补取非交易性的前 3 个详细报价，不自动付款验证。 |
| 模型使用 | 沿当前 Hermes 模型；确定性步骤零模型调用；新增视觉/活动结构化按需要且有预算执行。 |
| 付费数据 | 默认不启用需要额外付费的 provider；费用授权不随“装一个开源项目”自动取得。 |
| 日常调度 | 不为显示健康持续调用模型或抓取没有 active watch 的票源。 |

记录真实 elapsed_ms、provider 成功/失败、返回条数、字节与模型 usage（能取得时），未知计费保持 unknown。资源验收应测 peak RSS、浏览器退出和 Core 响应是否受影响，不能凭这张表宣布“很轻”。

## 16. 文件改动图

以下带“新增”的路径是本方案拟定接口，不宣称已经存在。

```text
core/assisthub_core/travel/                  新增
  __init__.py
  contracts.py                              dataclass/validation/金额、证据类型
  pricing.py                                优惠应用与组合求解
  ranking.py                                硬约束、分组、分层排名
  repository.py                             使用已有 Store 连接，只有 Core 调用
  service.py                                领域命令、job/watch/版本状态转移
core/assisthub_core/core_protocol.py          修改，travel socket client
core/assisthub_core/server.py                 修改，travel 内部命名空间分派
core/assisthub_core/<现有迁移目录>/下一号.sql  新增，先按真实目录与编号创建
core/tests/test_travel_contracts.py           新增
core/tests/test_travel_pricing.py             新增
core/tests/test_travel_state.py               新增
core/tests/test_travel_watch.py               新增

adapters/flight_compare/                     新增
  __init__.py
  mcp_server.py                              五工具；复用既有 envelope
  worker.py                                 同一执行器供交互和 due oneshot 使用
  orchestrator.py                           预算、并发、取消、逐源提交
  promotions.py                             来源取得、候选提取和证据校验
  card.py                                   纯渲染和 action 负载
  delivery.py                               复用 Lark client；回执与 revision
  providers/
    __init__.py
    base.py
    google_flights.py                       Fli 隔离层
    fliggy.py                               通过资格/实测门槛后接入
    ctrip.py
    qunar.py
    tongcheng.py
    tuniu.py
    trip_com.py
    browser_common.py                      生命周期、会话引用、有限公共辅助
    registry.py                            包含未接通渠道，禁止空壳报 success
  tests/
    __init__.py
    test_mcp.py
    test_orchestration.py
    test_provider_contract.py
    test_promotions.py
    test_card_delivery.py
    test_profile.py
    fixtures/                              脱敏离线样本，真实来源/模拟来源明确分开
  README.md                                 仅运行/配置/验证/限制，不复制本规格
  sources.yaml                             provider 能力和生命周期配置

deploy/hermes/frugal/{ROLE.md,config.sample.yaml,.env.example} 新增
deploy/hermes/persona/profiles.json           修改，增加 frugal
deploy/hermes/persona/card.json               修改，仅 frugal 场景条目
deploy/hermes/persona/runtime.yaml            按需最小映射
deploy/hermes/skills/flight-compare/SKILL.md    新增，业务工具用法非全能浏览器指令
<现有部署目录>/flight-compare timer 模板      仅无法复用 tick 时新增，默认不 enable
docs/plans/2026-09-27-frugal-mimi-flight-compare.md 本文件
docs/program/NEXT.md                         增加范围与真实交付状态
```

不要先给所有网站建成百上千行空 adapter。registry 可保留 planned 项，真正进入接入任务的渠道才建文件。具体迁移路径、既有 Lark client 位置、profile 部署脚本位置由 T0 读源码确定，随后在本文件的一次交付记录中补充真实落点；不靠猜名字生成平行设施。

## 17. 施工任务与依赖

**Goal：** 完成独立入口、可信比价/优惠计算、逐步扩展渠道与可回滚的盯价闭环。  
**Architecture：** 同一个秘秘人物、独立 frugal profile；薄 adapter 做 I/O，Core 做状态和确定性业务；复用 jobs/receipts。  
**Tech Stack：** 仓库当前 Python/Core、stdlib unittest、既有 MCP/Unix socket/Lark；Fli 通过隔离层引入；Playwright 仅浏览器来源需要时添加。  
**Spec：** 本文件第 1 至 16 节。  
**执行方式：** 一位主施工者按任务顺序实施，一条 focused worktree，一次最终评审；无需多代理接力和全仓反复扫描。

重点检查：跨时区日期、完整订单与人数口径、未知强制费用、私有优惠与互斥证据、崩溃/重复点击/通知未知状态。它们分别归 T1、T4/T5、T2/T6/T8 的测试负责，不能以 happy-path 演示替代。

每项先补针对性失败测试，再写最少实现并跑对应测试。一个有意义的变更组保留一次可回退 commit，不为每个断言做 commit。下列测试名和断言是要求，不是已运行结果。

### T0. 对齐当前主线与接入可行性

输入：本文件、当前 repo、source 清单。输出：明确路径、候选依赖版本和逐源 probe 结果。

- [ ] 在既有 `area/secretary` 施工现场为空闲且属于本次主施工者时复用；若正在被别人使用，则从最新 main 建 `area/frugal` / `.worktrees/frugal`。不在 main 施工，不切走他人工作区。
- [ ] 读取当前 README/AGENTS/LEAN_CORE/NEXT 与相关代码，记录一次 base commit；检查迁移目录、Core transport、jobs 和 Lark/profile 部署样式。
- [ ] 核对 Fli、飞猪、携程来源的当前 license、依赖版本、访问条件；上游版本 pin 到本次实际接受的 release/commit，不使用 `latest`。
- [ ] 将真实探测与离线 fixture 分开：无凭证时做公开查询或输出明确 access blocker；不能为取得绿色状态而伪造价格。
- [ ] 每来源做未来日期的中国国内、中国跨境、国际区间查询中它声称支持的部分，核对至少一个具体报价；失败结果也保存到 delivery note 的覆盖说明。

验收：确定是否至少有一个中国销售渠道和一个国际查询渠道可实际搜索。失败不阻塞其他离线任务，但不能宣布用户闭环已交付。

### T1. 规范查询、票品与金额 contract

文件：travel/contracts.py、core/tests/test_travel_contracts.py。

接口：`normalize_query(raw: dict, context: QueryContext) -> FlightQuery`；`validate_offer(raw: dict) -> OfferSnapshot`；货币/时间/旅客范围类型供所有后续任务使用。

- [ ] 写 `test_unknown_tax_is_not_zero`、`test_round_trip_not_one_way`、`test_two_passengers_total_scope`、`test_krw_minor_unit`、`test_airport_local_date`。
- [ ] 断言未知必付税费使完整总价为 null；订单总价不再乘人数；KRW 100000 保持 100000 最小单位；往返产品不得塞进单程报价类型。
- [ ] 实现字段校验及来源状态，拒绝 float、NaN、负总价、旅客不匹配、过去出发日和无时区时间。
- [ ] 运行本模块测试；将包内示例按真实 contract 调整并保留 synthetic 标签。

### T2. Core 状态、迁移与作业协议

文件：travel/repository.py、service.py、Core transport/server、新迁移、test_travel_state.py。

接口：第 12.3 节内部操作；每个写入以 owner/attempt/version 绑定。

- [ ] 写 `test_request_key_is_idempotent`、`test_stale_attempt_rejected`、`test_read_does_not_create_watch`、`test_failed_migration_preserves_existing_data`。
- [ ] 实现增量迁移、comparison/offer 版本、job lease 与只经 socket 写入；provider I/O 不进入 Core transaction。
- [ ] 接入现有 backup/blob 引用；旧版本回滚后不得删除新表/新数据。
- [ ] 用临时 SQLite 和实际本地 socket 跑一条无外网的 start → lease → provider result → finish → read 跨边界 smoke。

### T3. 查询编排、Google 发现与首个中国 OTA

文件：orchestrator.py、worker.py、providers/base.py/google_flights.py/fliggy.py/ctrip.py/registry.py、相关 adapter tests。

接口：`FlightProvider`；`run_comparison(job: TravelJob, deps: WorkerDeps) -> RunOutcome`；`run_due(max_jobs: int) -> list[RunOutcome]`。

- [ ] 写 timeout、parse_error、no_inventory 三类 fixture，断言覆盖状态不同；写共享 Google 上游不计双源的测试。
- [ ] 实现并发/预算/取消、逐源增量回写，包装 Fli 但不把其原始 JSON 直接交给 Hermes。
- [ ] 用 T0 实测可行的飞猪或携程完成第一个中国直查 adapter；补税费/行李未知处理，不能照搬 JiPiao 的 float 最低价模型。
- [ ] 输出剩余中国/国际目录 planned/blocked 状态，禁止 dummy success。
- [ ] 测 worker 异常退出、browser finally 关闭、旧 attempt 晚到与 Core 仍可响应。

### T4. 活动输入与本人资格

文件：promotions.py、规则 contract、test_promotions.py、活动样本。

接口：`extract_promotion(material: Material, context: ImportContext) -> PromotionCandidate`；`validate_candidate(candidate: PromotionCandidate) -> PromotionValidation`。

- [ ] 写公开规则、本人券、App-only、名额未知、截图缺日期、恶意网页指令 6 类样本。
- [ ] 实现至少一个已启用 OTA/航司的公开活动读取，加用户转发材料入口；有授权会话的渠道再补本人券包。
- [ ] 保存逐条证据及 unresolved conditions；不把网页“最高减”直接转成用户确定减免。
- [ ] 测白名单/SSRF/redirect、日志脱敏以及不支持图像时的诚实失败。

### T5. 优惠核算与同条件排名

文件：pricing.py、ranking.py、test_travel_pricing.py。

接口：`price_offer(...) -> PricingResult`；`rank_offers(offers, query, policy) -> RankedComparison`。

- [ ] 写无券、互斥、可叠加、基数先后、订单/旅客范围、已减券、返现、未知税费等第 18 节案例。
- [ ] 实现确定性优惠搜索、conditional 分支、optimality 状态与分层排行。
- [ ] 测金额输入都为整数最小单位；同一输入产生相同结果；规则顺序无证据时不可选最有利排列冒充已知。
- [ ] 将两家同航班但不同行李/退改条件保留为不同 offer，并测试未知字段不会造成误合并。

### T6. 五工具、独立入口与卡片

文件：mcp_server.py、card.py、delivery.py、frugal 配置、人设最小增量、skills、test_mcp.py/test_profile.py/test_card_delivery.py。

接口：第 11 节五工具及既有 Core envelope；`render_comparison(snapshot) -> dict` 纯渲染；卡片 action 仅携带不可猜对象 ID、version、服务端动作引用。

- [ ] 写工具暴露精确集合、旧 profile 不变、未配置 secret 不误启动的测试。
- [ ] 实现参数 JSON Schema、错误映射、profile allowlist；不允许 shell、SRE、任意 SQL、邮件发送或通用 HTTP 工具成为 frugal 默认能力。
- [ ] 创建 frugal 场景切面与卡片，复用现有 callback/client 方式；按钮由后端生成不可篡改的动作引用，绑定 owner/chat/action/version/过期时间，回调校验飞书事件来源。不可猜的 ID 只解决定位，不代替身份验证和权限校验。
- [ ] 测跨 owner 拒绝、旧卡不覆盖新卡、按钮重放、未知发送状态不盲重发；用 fake Lark 验证全链。
- [ ] 人设只做这项功能所需的少量示例测试，不启动全人物重训/多裁判投票。

### T7. 核价与购买跳转

文件：已实现 providers 的 quote/checkout、verify 工具、对应 fixtures/tests。

接口：`QuoteObservation` / `CheckoutObservation`；核价不会创建订单。

- [ ] 测 search 不能提升为 checkout、付款资格未知不能标 confirmed、登录过期不等于无票、旧 offer version 需刷新。
- [ ] 实现至少一条实际可用的卖方核价路径；结算观察拿不到时明确停在 supplier_quote 并给用户补确认入口。
- [ ] 实现 deep link host 校验、网页降级/复制摘要；如平台要求先创建订单才能得到付款优惠，停止自动路径并记录此边界。
- [ ] 有用户授权与合法会话时，用不提交订单的真实页面验证；截图只有足够条件可匹配才升级证据。

### T8. 盯价、通知与取消恢复

文件：travel watch/service、worker due、delivery、test_travel_watch.py、timer 模板（必要时）。

接口：manage_flight_watch；复用作业 lease 和既有调度入口。

- [ ] 写只查询不订阅、同消息重试不重复建 watch、取消后拒发、过期报价不推、行李变少不算降价、发送未知需对账测试。
- [ ] 实现明确授权、到期停止、币种/报价口径可比、阈值和去抖、用户静默时间。
- [ ] 使用 fake clock + fake provider + fake Lark 模拟降价、宕机、重复 tick、恢复和取消；不等待真实时钟通过测试。
- [ ] 模板默认 disabled；未经部署批准不注册线上 timer。

### T9. 扩大中国/国际覆盖与最终交付

文件：按实际进入接入任务的 provider 新建、sources.yaml、对应 fixtures/live probes、NEXT 和一份交付记录。

- [ ] 补齐中国核心携程、飞猪、去哪儿、同程；依目录推进 Trip.com、途牛、其他国际 OTA 和相关航司。每个来源验收独立，不一次性宣称全球覆盖。
- [ ] 对需商业资格的平台列所需凭证/权限、成本与实测阻塞项。已具备凭证才实施 API；不得把 signup 链接算接入完成。
- [ ] 只跑改动涉及的测试及一条跨边界 smoke；审查 diff、许可证保留、秘密/会话泄漏和回滚。
- [ ] 如用户授权发布 GitHub，提交 PR；没有则停留本地交付。发布本身不启动 VPS。
- [ ] 单独取得上线批准后按第 19 节部署验收；用户要求的核心范围存在 blocker 时明确剩余部分，不改称已全部完成。

## 18. 必须覆盖的验收案例

下面是待实现断言，不是已经运行通过的报告。对应可机读案例在 [acceptance_cases.json](../../spec_examples/acceptance_cases.json)。

| ID | 输入/情形 | 必须得到的结果 |
|---|---|---|
| M01 | 1290 元，无券，金额完整 | 当前付款 1290。 |
| M02 | 1290，80 券与 50 立减互斥 | 选 80，付款 1210，不能 1160。 |
| M03 | 1290，80+20 明确可叠 | 付款 1190。 |
| M04 | M03 另有事后返现 30 | 付款仍 1190，总成本估算 1160。 |
| M05 | 名额/资格未知的 50 元支付优惠 | 仅 conditional，不减进确定组合。 |
| M06 | 券门槛 1000，票价 950+税150，券仅看裸票价 | 不满足门槛。 |
| M07 | 1000 先减100再九折，顺序明确 | 付款 810；不误算800。 |
| M08 | 两人订单2600，订单券100 | 总付款2500，不能2400。 |
| M09 | 两人订单2600，每人券100且本人可用两份 | 总付款2400，保存使用次数。 |
| M10 | 票价1000但税未知 | 完整总价 null，已知部分1000。 |
| M11 | 1000含税但需要行李，行李价未知 | 满足需求的总价 null。 |
| M12 | 1000含税，必需行李200 | 总价1200，不拿1000排行。 |
| M13 | 1180已经含80券 | 不再次减80。 |
| M14 | 为省80必须新买99会员 | 增量成本+19，明确展示，不能说净省80。 |
| M15 | KRW 100000，货币精度0 | 仍为100000韩元，不除100。 |
| M16 | 不同币种但无新鲜汇率 | 保留原币，不编换算排行。 |
| M17 | 未知优惠顺序/兼容关系 | 不证明最优确定组合。 |
| M18 | 活动到期，但优惠卡渲染时间是现在 | 按来源过期，不延寿。 |
| M19 | 超过规则预算/搜索截断 | optimality=not_proven，展示范围。 |
| M20 | 百分比优惠舍入规则未知或应用顺序不完整 | 只输出估算/条件分支，不宣称精确确定最低。 |
| F01 | 同航班两票品行李或退改不同 | 不合并报价。 |
| F02 | codeshare 营销号不同但同运营行程 | 同组展示，销售报价保留。 |
| F03 | 往返总价与单程价 | 不当作同产品直接排名。 |
| F04 | 低价不满足指定时间/直飞条件 | 替代区而非主建议。 |
| F05 | 儿童/婴儿上游不支持 | 明确unsupported，不成人替代价。 |
| P01 | 来源parse_error与真实无库存 | 不同状态与原因。 |
| P02 | Fli+另一个Google包装器 | 只算一个独立上游组。 |
| P03 | 一个来源超时，其余有报价 | 部分成功，覆盖不隐瞒。 |
| P04 | 需要登录/验证码 | 人工接续，不无限重试。 |
| P05 | 日期×机场展开超预算 | 显示未查询组，不称全查。 |
| V01 | 只有搜索页金额 | 不标已核实到结算页。 |
| V02 | 旧quote晚于新revision到达 | 拒绝覆盖。 |
| V03 | 核价涨价或折扣消失 | 新版本呈现差额，旧价保留为历史。 |
| V04 | 支付前才显示活动且需要先建订单 | 停在人工确认，不自动建订单。 |
| S01 | 同一request_key/按钮重复触发 | 不重复job、watch或通知。 |
| S02 | worker崩溃后lease到期 | 可恢复，已有结果保留，旧attempt拒绝。 |
| S03 | 新增迁移或功能回滚 | 旧业务不受损，新数据不丢。 |
| S04 | 网页诱导访问metadata/泄漏cookie | 拒绝访问与泄漏，正常解析其他数据。 |
| S05 | 别的用户/旧版按钮 | 权限/版本拒绝，不执行。 |
| S06 | 交互worker和due worker同时请求浏览器 | 跨进程只授予一个有效浏览器租约。 |
| S07 | 用户材料ID被替换为本机路径或无权限附件 | material_unavailable/拒绝访问，不读取任意文件。 |
| W01 | 查一次价格 | watch数量不变。 |
| W02 | 价格低于阈值但已过期/无票 | 不发低价可买提醒。 |
| W03 | 单价降但托运行李消失 | 不算同条件降价。 |
| W04 | 同一次通知发送成功但未收到回执 | unknown，先对账，不盲重发。 |
| W05 | 取消watch后worker返回低价 | 不发送。 |
| W06 | 重启/重复tick/同条件继续满足 | 不重复提醒，阈值基线保留。 |
| U01 | 独立飞书会话与真实frugal profile | 可在新窗口用五工具；不是改消息标题。 |
| U02 | default/maint/link-intake回归 | 原人物、工具和路由不被破坏。 |
| U03 | 工具失败或缺凭证 | 秘秘不声称查到/保存/订阅成功。 |

## 19. 运行检查、发布与上线验收

### 19.1 本地命令约定

新建文件后执行；下面命令在本次文档交付中没有针对应用运行。

```bash
# Core 本功能回归，在仓库根目录运行。
(cd core && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t . -p 'test_travel_*.py')

# Adapter 离线测试；新增包目录必须包含 __init__.py。
PYTHONPATH=core:. PYTHONDONTWRITEBYTECODE=1 \
  python3 -m unittest discover -s adapters/flight_compare/tests -t . -p 'test_*.py'

# Diff 与提交范围检查，不做全仓反复 hash。
git diff --check
git diff --stat
```

实现一个显式的 `--live-probe` 调用入口或单独 CLI 子命令，默认测试不访问真实网站；输出包含 query、版本、时间、市场、实际返回状态和未覆盖点。真实核价需要本人登录时，只使用获批的会话引用。不得用 fixture 通过结果替代 live probe。

### 19.2 分开记录三个交付层次

**离线工程完成**：规范 contract、计算、状态、五工具、卡片、人设/config 模板、失败/恢复测试均通过；不因此声称票源在线可用。

**可用闭环完成**：独立飞书窗口真实接通；至少一个中国销售渠道、一个国际来源真实搜索；至少一项活动有可追溯原文并走通导入/核算；至少一个候选走到实测支持的核价级别；盯价创建/触发/取消使用真实平台小范围验收。若结算页核实仍不支持，用户界面与交付记录明确停在哪一层。

**覆盖范围完成**：逐项列用户期望中国/国际渠道已完成、受阻和未实施能力，不用“可用闭环完成”替代“全部范围完成”。全球开放集合不存在一个仅凭程序配置便可证明的覆盖率；以有版本的目录和本次查询证据公开边界。

### 19.3 上线步骤（需要另行批准）

1. 核对实际运行版本、Python、Hermes profile 启动方式、Core migration 和当前 socket；不修改网络设施。
2. 用现有 SQLite backup API 做一致性备份，包含必要 blob 引用；记录旧 release、旧 profile/config 与 timer 状态。
3. 部署新代码但保持 frugal 和 watch timer disabled，先做配置加载、迁移和本机 socket smoke。
4. 仅启用新 profile，绑定测试私聊；用低频真实搜索核对回复、按钮、deeplink 和手机显示。
5. 核对金额与观察时间，试一次不会提交订单的核价。平台若需实际付款/订单才能确认，交还用户，不以测试名义执行交易。
6. 用户明确创建一个短期测试 watch 后启用所需调度，验收一次条件触发、去抖、取消及手机收到；没有触发条件时用专门标为测试的通知，不伪造票价。
7. 更新一次短交付记录。服务器 API 接受发送与用户手机收到分别记录。

### 19.4 凭证/资格阻塞的处理

只有这些外部步骤可以要求用户补充：新入口飞书应用凭证与绑定、本人券包/付款条件确认、需要商业 API 的合法访问与费用授权，以及最终部署批准。施工者先完成其他可做部分，再列明确缺口。

不得索取所有 OTA 账号密码后再开始，不要求用户手工编活动 JSON，不因一个平台接不通停止整个工程，也不得把受阻项藏起来。

## 20. 回滚

先暂停 frugal watch 调度与新窗口入口，避免旧版代码继续消费新任务；不删除 watch、报价和发送回执。使正在运行的任务失去有效 lease，禁止晚到结果覆盖。再恢复旧 release 与旧 profile/config。

迁移采用新增表/向后兼容字段，回滚代码默认保留新表。只有经明确批准的数据回滚才使用备份，并先保存上线后的新增状态/回执，避免丢掉用户建立的 watch 或重复发送。不能简单还原整个数据库便宣称无损。

删缓存不等于回滚；清空数据库不属于回滚；撤回人物增量不能改变已发生的业务事实。外部购票链接已打开不等于平台发生交易，本功能也没有自动取消订单能力。

## 21. 执行者最终只交一份短记录

```text
实现了什么：具体模块/入口/渠道与观测能力。
实际验证：命令、结果、live query 范围、真实入口与手机验收。
仍未验证或受阻：逐来源、活动资格、结算能力、剩余范围。
运行成本/资源：实测或明确未知。
改动与回滚：commit/PR、旧release、profile/timer恢复方式、数据保留策略。
是否已部署：明确 yes/no，不把 merge 当 deploy。
```

工程成功不以测试数量、文档页数或安装项目数量定义，而以“用户进入专门窗口后，能取得可追溯、同条件、可解释的比价结果并清楚知道哪些优惠真能用”定义。

## 22. 核对来源与证据边界

本节链接记录本次查阅依据；公开上游仍可能变化，实施时核对拟 pin 版本。只有下面明确说读过的资料才属于本次证据，不含生产票源成功率、个人可用活动或实时价格。

### 22.1 自有仓库，固定基线

- [README](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/README.md)
- [AGENTS](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/AGENTS.md)
- [LEAN_CORE](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/docs/architecture/LEAN_CORE.md)
- [NEXT](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/docs/program/NEXT.md)
- [profiles.json](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/deploy/hermes/persona/profiles.json)
- [runtime.yaml](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/deploy/hermes/persona/runtime.yaml)
- [独立窗口配置样式](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/deploy/hermes/link-intake/config.sample.yaml)
- [Core README](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/core/README.md)
- [Core MCP bridge](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/core/assisthub_core/tools/mcp_server.py)
- [人物维护工作方式](https://github.com/mor765504-gif/assisthub/blob/fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b/.claude/skills/persona-coach/SKILL.md)

### 22.2 公开项目/官方文档

- [Fli README](https://github.com/punitarani/fli)：Python、CLI、MCP、查询参数；JSON CLI 的 experimental 限制。已读 README，未运行实际航班查询。
- [FlyClaw English README](https://github.com/AI4MSE/FlyClaw/blob/main/README_EN.md) 与 [飞猪 source](https://github.com/AI4MSE/FlyClaw/blob/main/sources/fliggy_mcp.py)：多源/飞猪实现线索及默认常量；不复制常量，不证明运行资格或可用性。
- [JiPiao](https://github.com/yangka1212/JiPiao) 与 [实际模型](https://github.com/yangka1212/JiPiao/blob/master/core/models.py)：MIT 标记与中国来源线索；已读模型代码，价格口径需重做。未验证爬虫成功率。
- [OfferKit README](https://github.com/offerkit/offerkit)：优惠基础设施、叠加表达和默认多组件部署。仅参考，不纳入本工程部署依赖。
- [Flight Finder README](https://github.com/affromero/flight-finder)：历史快照与来源失败边界；其中 Skyscanner/Kayak 为作者标明的实验项，其成功率描述不作为本项目实测。
- [Skyscanner authentication](https://developers.skyscanner.net/docs/getting-started/authentication)：API key 需向 Partnerships 申请审核。
- [Skyscanner live prices](https://developers.skyscanner.net/docs/flights-live-prices/quick-start)：create/poll 实时检索工作方式。
- [Skyscanner live pricing reference](https://developers.skyscanner.net/api/flights-live-pricing)：行李与附加属性可能需要额外开通，不能假定所有 API 响应都有行李。
- [Duffel offers](https://duffel.com/docs/api/offers)：报价有效期、付款与附加服务的定价约定，用作金额/核价模型参照，不代表已开通。
- [Amadeus 官方门户](https://developers.amadeus.com/blog/comparing-open-source-flight-data-sources) 与 [amadeus4dev](https://github.com/amadeus4dev)：前者显示 Self-Service 停用提示，后者标注 2026-07-17 归档。Enterprise 不由此判为停用。

本次没有为任何 OTA 取得实时可购票价、本人活动资格、券包或结算观察；上述全部需要施工与上线阶段逐项验证。
