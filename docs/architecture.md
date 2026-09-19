# 架构

## 全景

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

## 为什么每个用户一个 IPv6 入口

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

## 协议选择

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

## 分流规则

白名单制。**只有真正被墙的才走香港。**

```yaml
rules:
  # 1. AI → 台湾（23 条内联，无外部依赖）
  - DOMAIN-SUFFIX,openai.com,AI
  - DOMAIN-SUFFIX,claude.ai,AI
  - ... (完整列表见 scripts/subs.py 的 AI_DOMAINS)

  # 2. 私有 → 直连
  - RULE-SET,private_domain,DIRECT
  - RULE-SET,private_ip,DIRECT,no-resolve

  # 3. 被墙 → 香港
  - RULE-SET,gfw_domain,HK

  # 4. 国内 → 直连
  - RULE-SET,cn_domain,DIRECT
  - RULE-SET,cn_ip,DIRECT,no-resolve

  # 5. 其余 → 本地网络
  - MATCH,DIRECT
```

**规则源（两个客户端共用同一份"被墙"列表，行为一致）：**

| 用途 | URL | 格式 |
|---|---|---|
| 被墙域名 | `ACL4SSR/ACL4SSR/master/Clash/ProxyGFWlist.list` | `DOMAIN-SUFFIX,x` |
| 国内域名 (Mihomo) | `MetaCubeX/meta-rules-dat/…/geosite/cn.mrs` | `.mrs` |
| 国内域名 (火箭) | `blackmatrix7/…/Shadowrocket/ChinaMax/ChinaMax.list` | `DOMAIN-SUFFIX,x` |

> ⚠️ **不要混用格式。** MetaCubeX 的 `geo/geosite/*.list` 是 v2fly 格式
> （`+.domain`），**Shadowrocket 不能吃**。

## 代理组

```yaml
- name: HK
  type: fallback            # 自动测速切换，用户无需手动选
  url: http://www.gstatic.com/generate_204
  interval: 300
  proxies: [HK-REALITY-V6, HK-REALITY-V4, HK-HY2, DIRECT]
- name: AI
  type: select
  proxies: [TW-AI]
```

`fallback` 保证：V6 通就用 V6；V6 挂了自动跳 V4；再挂跳 HY2。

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
