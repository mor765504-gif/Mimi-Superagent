# 机票比价（勤俭持家的秘秘）：刻意冻结

**状态：2026-10-02 起刻意冻结（FROZEN ON PURPOSE）。** 这是用户的明确决定，不是遗忘或半途而废。
原因：要做到"完全省心比价"，下一步必须长期维护各 OTA 的登录态，投入远大于当前收益。
冻结期间不扩渠道、不加功能；生产上现有的 frugal 窗口照常运行，坏了只修到能用。

## 冻结时的样子

- 代码基线：`main` 合入 PR #140（`f903e54e`）后的状态。生产发行目录
  `/opt/assisthub-lean/releases/159d4592afb1-mail-openrouter-si-nothing-fare-order`，
  frugal profile 启用 `google_flights,tongcheng,agoda`。
- 能做到：一次查询拿到几十到上百条报价；摘要按票面价给最便宜的 10 条，可翻页读完全部、可单条展开；
  外币按中行现汇卖出价折人民币排序（保留原币和牌价时间）；不自动建盯价，不下单不支付。
- 2026-09-28 实测 SZX→PEK 92 条（Google 22、同程 66、Agoda 4）；重放验证见 PR #140。

## 已知缺口（冻结时未解决）

1. 新格式还没在飞书里真实跑过一次。
2. 税费、行李、退改基本都是"未知"：Google 与同程不给，同程要登录才给卖方报价。
3. 携程、Trip.com 被人机校验挡（WhaleGuard / HTTP 432），飞猪跳登录，去哪儿、途牛、Skyscanner、Kayak、
   Expedia、Booking、Traveloka、Kiwi 各有各的墙；航司官网直连和 Duffel 没做。
4. 2026-09-28 记录过 `/card` 按钮回调被 gateway 命令路由拒绝，之后没有单独复核。

## 解冻时从这里接（2026-10-02 调研结论）

没有一个开源项目能覆盖全部主力渠道。按投入从小到大：

1. 移植飞猪、途牛的 httpx 逆向接口做新 provider（参考 MIT 项目
   `zhanglong-ustc/flight-price-monitor`、`leoli797979-sys/cz3417-flight-monitor`）。需先在香港 VPS 实测；
   途牛同 IP 约每 10 分钟 3 次触发风控。
2. 实测 Duffel（南航 NDC、国航经 Travelport，含税总价与行李）与 Ignav（1000 次免费后 $2/千次），
   看能否拿到人民币到手价。Kiwi Tequila 2024-05 起仅限 B2B；Amadeus 自助 API 已于 2026-07-17 关停。
3. 用户倾向的方向：在 VPS 上常驻一个专用有界面 Chrome（Xvfb，持久配置目录，固定 IP 与指纹），
   用户经 SSH 隧道 + noVNC 用手机 App 扫码登录携程、飞猪（淘宝）、去哪儿、同程；登录状态面板 + 掉线飞书提醒 +
   低频保活，比价程序只连这个已登录的浏览器查深链。风险：香港 IP 登录大陆站点可能被判异地、掉线更频繁
   （需实测一两周）；自动化查询有账号被限风险；登录态等于账号钥匙，永远不点下单/支付，不进 Git。
   2026-10-02 时 VPS 7.8G 内存（可用约 5G）、2 核，够常驻一个 Chrome；尚未安装 Xvfb/VNC。

解冻请从最新 `main` 新开分支。`area/frugal` 落后于 `main`，其工作树里 2026-09-28 未提交的分页半成品
已被 `8e3bdc71` 与 PR #140 取代，不要再应用。
