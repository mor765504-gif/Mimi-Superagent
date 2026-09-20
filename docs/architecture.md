# 架构

## 历史全景（原三用户设计图）

> 2026-09-20 更正：图中 u3 是历史设计，当前已记录用户为 u1/u2；9090 统计源最近实机记录未配置。下图不表示本轮部署状态。

```
                    ┌────────────────────── 中国大陆 ──────────────────────┐
   用户 u1 ──────────┤ 客户端(Clash Verge / Shadowrocket)                    │
   用户 u2 ──────────┤   规则分流:                                          │
   用户 u3 ──────────┤     AI 域名      → TW-AI                            │
                    │     被墙域名     → HK                               │
                    │     其余          → 直连（不经过本机）               │
                    └──────────────────────┬───────────────────────────────┘
                                           │
              ┌────────────────────────────┼──────────────────────────────┐
              │                            │                              │
         [2400:8d60:6::a1]          [2400:8d60:6::b2]            [23.27.96.243]
         REALITY :8445              REALITY :8445                 (v4 降级备用)
              │                            │
              └────────────┬───────────────┘
                           ▼
        ┌──────────────────────────────────────────────┐
        │  Evoxt 香港 VPS  23.27.96.243                │
        │                                              │
        │   sing-box                                   │
        │     ├─ reality-in     :8445/tcp  ← 主协议     │
        │     ├─ hy2-in         :443/udp   ← QUIC 备用  │
        │     └─ tw-test-in     :8444/tcp  ← AI 中继    │
        │                                              │
        │   Caddy                                      │
        │     ├─ :443  AssistHub + 订阅文件 + ACME      │
        │     └─ :80   ACME HTTP-01                    │
        │                                              │
        │   AssistHub 生产服务                          │
        │     ├─ assisthub-api        :8787            │
        │     ├─ assisthub-shadow-worker@1/2           │
        │     ├─ postgres             :5432 (仅本地)   │
        │     └─ docker-proxy         :6080 (仅本地)   │
        │                                              │
        │   runcaihub-traffic  每用户流量统计           │
        └──────────────────────────────────────────────┘
                           │
                           ├──► 直连出网（一般网站）
                           └──► gw.thunderproxy.net:5959（AI 流量 → 台湾出口）
```

## 为什么每个用户一个 IPv6 入口（历史设计推断）

> 2026-09-20 更正：以下“没有多客户端”和“封一个只死一人”不是实测保证；共享 IPv4、前缀封锁和动态客户端会破坏该假设。保留原设计背景，不用作自动换 IP 的依据。

**这是整套设计的核心。**

GFW 封的是一个**目标 IP**。三个人都连 `23.27.96.243`，从外部观察到的形状是
"一个境外 IP 同时服务多个大陆来源"——这正是代理服务的特征。

`2400:8d60:6::/48` 整段路由到本机，可用的地址数量是天文数字。给每人分一个：

```
u1 → 2400:8d60:6::a1
u2 → 2400:8d60:6::b2
```

> `u3`（`::c3`）2026-09-19 已删除（多余凭据）；地址仍留在 netplan 里备用。

于是**没有任何一个入口地址显示出"多个客户端"**。附带好处：**封一个地址只死一个人**。

> 服务端无需为此改配置——REALITY 的 `listen` 是 `"::"`，本来就覆盖本机所有地址。

## 协议选择（历史说明）

> 2026-09-20 更正：未认证 REALITY TLS 返回目标证书不能证明与目标不可区分或用户代理健康；可用性与出口限制须按实际请求分别确认。

### REALITY（主）

`VLESS + XTLS Vision + REALITY`，端口 8445。

- **REALITY** 借用 `www.microsoft.com` 的真实 TLS 证书。不带密钥的探测者连上来，
  会被**转发到真微软**，看到一张有效的微软证书——没有任何东西能把它和真微软区分开。
- **XTLS Vision 流控**（`flow: xtls-rprx-vision`）做流量填充，让包长不再有规律。
- 未用 443 端口，因为 TCP 443 被 Caddy（AssistHub 生产服务）占着。
  443 只是"噪音更大更好藏"，REALITY 在任何端口都能完成伪装——不值得为边际收益
  去动一个正常跑着的生产服务。

### Hysteria2（备用）

`443/udp`，QUIC，用 Caddy 签发的 `23-27-96-243.sslip.io` 证书，并配了
`masquerade` 指向 `www.microsoft.com`（非 Hysteria2 的请求会被转发过去）。

保留它是因为 REALITY 是纯 TCP，**跑不了 UDP**（游戏、语音需要）。

### TW-AI / SS2022（AI 中继）

`8444/tcp`。**不要删。** 订阅里的 `TW-AI` 节点靠它：AI 流量经
`gw.thunderproxy.net:5959` 走**台湾**出口。

原因：**OpenAI 封香港 IP**，所以 ChatGPT / Claude 这类必须从别处出去。

## 分流规则与 DNS

第二阶段规则全部内联：8 条私网地址直连，23 条 AI 域名走 TW-AI，
订阅域名精确匹配 HK，6,986 条固定 GFW 快照走 HK，最后 MATCH/FINAL 直连。
AI 在 GFW 之前；不依赖远程 provider、GeoSite 或 GeoIP 数据库。

HK 组保留原 fallback 类型，顺序改为 REALITY IPv4、REALITY IPv6、Hysteria2，移除 DIRECT。
选择仍取决于客户端检测结果，不保证节点可用；组失败不再静默直连。
AI 组仍为 select/TW-AI。Shadowrocket 常规 HK 组使用相同节点顺序，conf-safe 仅有 HK-HY2；
仅 Rule 和组成员改变，不修改节点协议参数或 General，仍需实机验收。

Mihomo DNS 使用 fake-ip、`dns.ipv6: false`。DoH 经 HK，
`default-nameserver` 与 `proxy-server-nameserver` 用独立字面 IP DNS 解析节点域名，
避免节点解析依赖尚未建立的代理。顶层 IPv6 与节点定义保持不变。

快照由 `routing_policy.py` 校验 SHA-256、字节数和规则数后生成，
安装路径为 `/usr/local/lib/runcaihub/data/rules/`。
源码、许可、更新和验收边界见 [离线规则交接](routing-2026-09-19.md)。

## 辅助服务

| 服务 | 作用 |
|---|---|
| `runcaihub-traffic` | 每 5 秒轮询 Clash API（`127.0.0.1:9090`），按**客户端 IP** 归属流量。Clash API 不暴露代理用户身份，所以按源 IP 归属（三人各用自己的网络，天然可分） |
| `runcaihub-v6src` | 开机钉死 IPv6 默认路由源地址（见下） |

### 两个容易踩的 IPv6 坑

1. **DAD 延迟**：新加的 IPv6 地址会经历重复地址检测（`tentative` 状态）约几秒，
   期间不可用。测试要等 DAD 完成，否则会误判为失败。
2. **出口源地址漂移**：给网卡加了新地址后，内核会把**最新的地址**选为默认出口源。
   功能上无害（GFW 只看入口），但不确定的行为要修掉——`runcaihub-v6src.service`
   负责钉回原地址。


## V2 施工状态（2026-09-20，未部署）

V2 HK/AI 角色身份、auth_user 路由与 legacy/v2 订阅是仓库实现，不代表线上启用。
legacy 保留四节点，V2 完整格式七节点、safe 三节点；Shadowrocket 保持手选，不推断手机自动切换。
生产证据仍以历史部署记录为准；最终提交、121 项回归及独立审查见 [仓库阶段验收报告](v2-phase1-acceptance-2026-09-20.md)。

C 观测分为可信 HTTPS DNS/TCP/TLS/HTTP/应用 JSON、未认证 REALITY handshake-target check、脱敏日志计数、流量样本新鲜度。
本地健康 schema 为 status/database/query_database 全部 ok，实际部署版本仍待确认；目标握手不代表用户认证。
invalid connection 保留独立数量/趋势，不一概视为良性，不自动改端口/IP。
流量状态按无成功 UNKNOWN → 时间无效 UNKNOWN → 超过 60 秒 STALE → 最新失败 UNKNOWN → 近期成功 HEALTHY 判定；
非 HEALTHY 的旧累计标 historical / last known。按 source IP 估计与认证角色不是同一身份域；
CGNAT、动态地址、漏采与采样器重启影响累计，不能精确逐用户计费。9090 最近记录未配置，本轮不开放。

凭据/config/运行进程/mode/订阅无跨资源事务；[V2 运维阶段表](runbook.md#v2-施工状态2026-09-20未部署) 规定逐阶段日志和 hash 恢复。
同锁回滚 legacy 模式+前代订阅；客户端依赖 AI 身份期间保留两套服务身份。
只批准重启 sing-box；traffic 进程不会因脚本替换自动更新，激活另行获准。本轮没有服务操作或设备测试，
Windows、Mac、Shadowrocket conf/conf-safe 各自待验收。
