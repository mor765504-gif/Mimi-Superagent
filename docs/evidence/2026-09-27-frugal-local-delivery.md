# 勤俭持家的秘秘：本地施工记录（2026-09-27）

状态：本轮本地施工交付，T9 公开来源已执行并逐项记录；完整规格的真实验收仍未完成。未推送、合并或部署，未写真实密钥、未发送真实消息，未创建订单/支付。独立飞书会话、手机收到消息及完整渠道覆盖尚未完成真实验收。

## 实现与改动

- `core/assisthub_core/travel/` 与 v8 增量迁移：规范查询、完整票品、整数金额、条件优惠、分层排序、盯价及回执；现有 Core/Store 仍为唯一 SQLite writer，复用 jobs、leases、blobs。
- `adapters/flight_compare/`：五工具 MCP、真实 Google Flights/同程/Agoda 搜索、Trip.com 公开活动读取、可信材料、卡片、核价入口和 due worker。所有未实现来源均明确报告，不能返回 success。
- `deploy/hermes/frugal/`、`frugal_ingress`、业务 skill 及同源人物增量：原生 Hermes hook 绑定每条消息的 owner/chat/ID；旧三个 profile 人物构建结果不变。独立应用凭证和真实 gateway 尚未安装。
- 同一次查询不建盯价；明确请求后持久化，可暂停/恢复/取消。未知税费不当零，返现不扣当前付款，条件机会与确定低价分开。

施工基线：最新 `origin/main` 的 `fec9ddf1b6a53ca6cf792c28f905cc15eec14c4b`；分支 `area/frugal`，worktree `.worktrees/frugal`。分组实现提交：`96c71b6`（Core）、`8b0a26a`（adapter/profile）、`5e41515`（材料类型句柄修复）。本次真实五工具验收固定代码基线：`5e4151562da947dc5367852d8c00e76be7160320`。后续来源实现提交 `94853beb975788c884811f67c2082627093227b7` 新增 Agoda，单独完成 provider 与 Core 链路检查，不将早先五工具验收改标为新提交。文档提交不改变测试基线。

## 实际检查

在上述提交上，真实 Hermes PluginManager → Core socket → 五工具实际调用通过：SZX→PEK 2026-10-16 一成人 88 个搜索报价，公开活动自动读取成功、转发优惠保存为 conditional，18 渠道目录可见；重复消息仅一个查询任务、无自动盯价，隔离测试显式盯价依次 paused/active/cancelled。查询部分 19.96s，零真实 Lark 发送。该调用链通过不代表卖方核价通过：本次候选返回 parse_error / seller_detail_parser_unavailable，仍处 search，checkout 总价 null；另对 ZH9103 实际点击详情验证得到 allyLogin 手机验证码页面，login_required。已有产品实测：SZX→PEK 2026-10-16 一成人 Google 22 条、同程 66 条；HKG→ICN 10-16/10-23 两成人 5 个往返组合；JFK→LHR 10-16 一成人 22 条。全部明确保留搜索层证据和缺失票品条件；往返上游总价不一致时金额待确认，不相加或再乘人数。

Trip.com 固定官方页产品读取在 13:38:14Z 成功，10.17s；提取 TRIPFLIGHT26 的最高 USD15 与 2026-12-31 来源日期，资格/市场/名额/叠加均未确认。随后 Core socket 双来源+自动活动+持久化/卡片完整链路成功，18.86s；此前确有 timeout，保留失败边界，不以旧成功替代每次状态。

一次集中评审的九项离线缺陷已修复，补了失败复现与受影响回归。旧 Core 76 项检查通过；Hermes 原生配置加载、stdio MCP 五工具、真实 PluginManager 跨线程及 fake Feishu SDK 回调通过。人物实际构建四个 profile，旧三个 SOUL 字节完全一致。主协调者检查：Core travel 67 项通过（0.745s）；adapter 27 项运行、26 项通过、1 项 native 环境检查跳过（5.057s），原生 hook 由真实 Hermes 检查覆盖。提交后五工具验收曾发现正文/转发同内容材料句柄碰撞；按 kind 区分句柄后，9 项 Core 状态+真实 Hermes hook 检查及 1 项句柄/blob 去重复现通过，随后上述真实五工具验收通过。

实际命令：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. /tmp/frugal-source-probes/venv/bin/python -m unittest discover -s core/tests -t . -p 'test_travel_*.py' -q`；adapter 命令将 `-s` 改为 `adapters/flight_compare/tests`、`-p` 改为 `test_*.py`。最终真实边界由实际 Hermes `venv/bin/python /tmp/frugal-source-probes/final-boundary.py` 运行，时间为 2026-09-27 14:10 UTC；读取公开活动、机票及点击详情，无订单或付款操作。

Agoda 增量：HKG→ICN 2026-10-16、一成人、经济舱、最多两次中转。实际产品 subprocess 搜索 3.14s，11 条 ICN 候选；仅首屏，过滤邻近 GMP，并有 1 条解析失败。2026-09-27 14:42 UTC 又实际经过 Core socket → worker → provider → 持久化 → 卡片，9.73s、11 条、16 个卡片元素，公开活动读取成功、无自动 watch、零真实消息。所有价格保留 HKD 展示币种、市场 unknown，完整付款总价为 null；页面可能包含未经确认的付款方式最大优惠，不进入确定低价。本次新增/受影响检查 19 项通过（1.648s）：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. /tmp/frugal-source-probes/venv/bin/python -m unittest adapters.flight_compare.tests.test_agoda adapters.flight_compare.tests.test_provider_contract adapters.flight_compare.tests.test_card_delivery adapters.flight_compare.tests.test_promotions adapters.flight_compare.tests.test_compare_promotions -q`。共享 browser 改动仅新增可选 desktop 上下文，原移动端默认保持不变。新增 fixture 是删去会话/标识的公开响应形状，仅用于离线解析测试，绝不由生产 adapter 返回。

## 来源及真实验收缺口

| 范围 | 已观察/剩余状态 |
|---|---|
| Google Flights | 国内、国际和两成人往返搜索实测；卖方、税费、行李/退改及结算未核实，儿童/婴儿不伪装为成人价格。 |
| 同程 | 国内经济舱一成人单程实测；报价详情要求本人登录，其他人数/往返未实现。 |
| 携程/飞猪/去哪儿/途牛 | 公开查询分别遇 HTTP432、登录、ret=false/-1/1999、HTTP500；产品搜索 adapter 尚未实现。 |
| Agoda | 已接通上述一成人单程 web 搜索；仅首屏，部分解析失败。市场、卖方、付款优惠资格、税费、行李/退改未知；核价未实现。 |
| Trip.com/Booking/KAYAK | 本次带日期实际查询分别 HTTP432 whaleguard、搜索 API 403、明确 bot 拒绝；搜索 adapter 未实现。Trip 公开活动成功不代表机票搜索成功。 |
| eDreams/Opodo | 正常表单提交带日期查询后进入 /travel/，限时内结果页空白、无结构化报价；parser_unknown，搜索 adapter 未实现。不能声称无票，也不能归咎缺账号。 |
| Expedia/Traveloka/Kiwi/Skyscanner | 分别遇人机挑战/429、403、导航失败、人机验证；产品搜索 adapter 未实现。Skyscanner 商业 API 另需资格和 key。 |
| 航司直连/Duffel | planned；未接入商用凭证，未获付费授权。 |
| 飞书/本人权益 | 缺新应用绑定及上线授权；真实窗口、手机、真实盯价触发未验收。本人券包/付款会话整合未实现；图像 reader 不可用时明确返回未解析，不猜截图。 |

其余来源的运行目录已逐项暴露当前未查询/未实现/限制；没有用空 adapter 的 success 填满渠道。上述来源受访问或未取得可解析响应限制；本人券包、图像读取、航司具体适配仍是未实现范围，不统称为缺凭证。更细能力、日期与查询范围见 `adapters/flight_compare/sources.yaml` 及 sources 工具视图。没有宣称 T9 全覆盖、供应商核价或结算闭环已完成。

## 运行成本与回滚

本机临时 provider venv 复用现有 Chromium；Fli 固定 commit `881aee5ff4321e81ea2157cb44be94ce6a21dc1b`，机场时区数据带 MIT 版权。一次 Fli 子进程组观测峰值约 84.7 MiB，只代表该组进程，不是浏览器/整服务峰值；生产资源与商用计费未知。最终五工具进程树每 100ms 采样的 RSS 求和峰值为 1577517056 bytes（约 1.47 GiB，包含 Hermes/Core/provider/Chromium，共享页可能重复计数，非物理内存精确峰值）；结束时追踪到的 provider 子进程剩余 0。原始 payload、会话和私有 evidence 未提交。

本次未部署，生产无须回滚。将来上线回退时先停 frugal 入口和 watch 调度，禁止旧租约晚到写入，再恢复旧代码/profile；保留 v8 新表、报价、watch 和回执，不清库、不覆盖上线后状态。当前本地更改可通过所列功能提交逐组撤销，旧 main 未修改。
