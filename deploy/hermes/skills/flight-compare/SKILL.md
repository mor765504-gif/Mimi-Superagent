---
name: flight-compare
description: "机票比价、优惠材料、核价、盯价与frugal卡片按钮；仅勤俭持家的秘秘窗口。"
---

P7 条款抽取复用 `import_travel_offer` 的宿主已核验正文，仅保存候选及回执，不成为可定价优惠；`find_travel_promotions` 公开发现尚不可用。

使用五个 flight-compare 工具。查询前补齐机场、绝对日期、人数与行李；人民币金额以分传入。未知税费、行李、卖方与付款资格不能当零或已确认。往返只比较完整订单。

写工具的 request_key 由 frugal_ingress 在当前可信消息上覆盖，不自行生成新键重试。用户截图/正文/链接通过同一入口登记材料句柄；不要给本机路径。图像读取尚不可用时明确说未解析。

`/card button {"frugal_action_ref":...}`：仅遵循 frugal_ingress 注入的已验证动作/参数；不要调用旧 share-intake card 技能。失效/越权回执不执行。看优惠条件读取 promotions；“低于这个价”先确定金额、检查周期、截止时间，再调用 manage_flight_watch create。查询一次不代表开启盯价。

同一条消息只调用一次 compare_flights，后续用 get_flight_comparison 分页读取。

compare_flights 后解释 data.coverage；有部分结果就说明失败或未查的范围。get_flight_comparison offers 展示全部保留报价。verify_flight_offer 的 search/login_required 不是 supplier_quote 或 checkout。无真实卖方链接时给完整条件摘要与标明用途的搜索页。

只在 applied/receipt 成功时说已保存或已盯上；import 的 stored 只证明材料和候选规则保存，applied=false 不代表优惠已可用。送达 unknown 不重发，须对账。不得购买或支付。
