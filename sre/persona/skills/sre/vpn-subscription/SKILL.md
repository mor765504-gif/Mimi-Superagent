---
name: vpn-subscription
description: "火箭/Shadowrocket、Clash 订阅、节点、翻不出去、REALITY/HY2 握手失败：怎么判断是服务器、线路还是设备配置的问题。"
version: 1.0.0
metadata:
  hermes:
    tags: [sre, vpn, shadowrocket, subscription]
---

# VPN 与订阅

## 结构（两层，别混）
- **节点（加密层）**：`<tag>.txt`，标准分享链接（vless REALITY、hysteria2、ss 2022）。火箭在首页「订阅」里添加。服务器密钥不因订阅问题而改。
- **规则（规则层）**：`<tag>.rules.conf`，只有 DNS、策略组、分流规则，不含节点和密钥。HK / AI 两个组是 url-test，从订阅里按名字挑节点（`^HK-`、`^(AI-|KR-AI$)`）。火箭在「配置」里选中它，首页全局路由选「配置」。
- 旧的 `<tag>.conf` / `.conf-safe` 把节点写在 `[Proxy]` 里，火箭不认其中的 REALITY 写法（2026-09-24 实测：握手全部被判无效）。只作回滚保留，不要再推荐。
- Mac 用 Clash Verge 吃 `<tag>.yaml`，另有本机覆写；不要拿 Mac 的结论套手机。

## 判断顺序
1. `ops_vpn_check`：七个节点回环自测。全 ok → 服务器和订阅链接没问题；某个 fail → 看 `ops_logs` 的 `sing-box.service`。
2. 同一结果里的「REALITY 被拒次数（按来源 IP）」：某个 IP 大量被拒而同一 IP 也有成功连接 → 那台设备的配置不对（多半还在用旧 `.conf`）；没有任何来自润的连接 → 设备根本没连到服务器（设备没开、DNS、或线路被墙）。
3. 线路被墙的迹象：所有设备同时断、回环却全通。先让润换 HY2 节点试（UDP，另一条路）；仍不行按 `sre/china-only-ops`。
4. 订阅文件本身：`ops_subscription_check`。
5. 能连但卡、慢（尤其 AI / 韩国）：`ops_netlog`（默认 24 小时，最多 168）。怎么读：
   - `warp_p50` 平时约 500ms，`kr_p50` 约 1000ms（直连韩国上游要绕美国，这是已知情况）；
   - `warp_fail` 升高：WARP 掉了，AI 会自动退回直连，变慢但不断。看 `ops_service_status` `docker.service`，以及 `ops_logs` 的 `sing-box.service`（grep `WARP`）；
   - `kr_fail` 和 `warp_fail` 同时升高，或 `kr_upstream` 错误大量出现：韩国上游本身坏了或换了 IP，告诉润去问代理商；
   - `hk_p50` 也跟着升高：问题在 VPS 或香港出口，不在韩国这一段。

## 能做的修复
- 订阅文件坏了或缺了：`ops_request_action` → `republish_subscriptions`（按现有凭据重新生成，链接不变）。
- sing-box 异常：批准后 `restart_service` `sing-box.service`，复测 `ops_vpn_check`。
- 要改节点、协议、端口、密钥：不做，写方案交给润。

## 说给润的话
需要他在手机上操作时，一步一行写清楚（在哪个页面点什么），并说明做完你会从服务器侧确认。
