# 2026-11-21 – 11-23 三机代理架构部署、故障注入验收与隐蔽加固记录

记录时间：2026-11-23 16:22 +08:00（HKT）。涉及三台香港 VPS（`115.42.60.253`、`103.69.128.18`、`38.147.163.24`）及本机 u1 Mac Clash Verge Rev；每项生产变更均经用户在会话中明确授权。私有凭据、密钥、UUID、密码、代理账号与完整订阅 URL 不在本文记录。

---

## 1. 架构与状态矩阵

目标是将「大陆移动 → 香港入口路由质量」与「香港 → 国际/韩国出口能力」解耦，并隔离高并发 ChatGPT 与低并发 Claude 韩国上游：

```text
客户端（东莞移动 · Mac / iPhone）
  │  HY2 (UDP 443 + 20000-40000 端口跳跃) / VLESS+REALITY (TCP 443 · SNI www.logitech.com)
  ▼  ~24–27 ms
[115.42.60.253] 香港 CMI 前置入口（Ubuntu 24.04 · sing-box 1.14.0 · BBR + fq · cmi-failover.timer 45s/AccuracySec=5s）
  ├─ 普通海外 / Google / Gemini / DeepSeek / X ──(h2mux + padding · ~3ms)──▶ [103.69.128.18] 香港主出口 (hk-relay-in · 545M/1.4G 出口)
  ├─ Claude / Copilot / Perplexity (KR_PREF) ───(h2mux + padding · ~4ms)──▶ [38.147.163.24] 韩国隐蔽中转 ──▶ KR_TEST (102.134.41.154)
  └─ ChatGPT / OpenAI / Sora (KR_BULK) ─────────(h2mux + padding · ~4ms)──▶ [38.147.163.24] 韩国隐蔽中转 ──▶ KR_MAIN (102.134.41.81)

双层容灾：
  • 客户端侧：HK-AUTO / KR-AUTO (fallback, interval=60s) 优先 115，115 不可用时自动切 LEGACY-HY2 / LEGACY-REALITY (103.69.128.18)。
  • 服务端侧：115 的 cmi-failover.timer 每 45s 探测；103 不可用时 HK_PREF 自动切 115 direct，38 不可用时 KR_PREF/KR_BULK 自动切直连 KR_TEST/KR_MAIN。
```

| 组件 | 阶段状态 | 关键配置与边界 | 最后实测时间 (+08) |
|---|---|---|---|
| `115.42.60.253`（CMI 前置入口） | 已安装 / 已启用 / 已加固 / 已验证 | `sing-box 1.14.0` + `nftables`（默认 drop，放行 `22/80/443(tcp)`、`443(udp)` + `20000-40000->443`）；`tcp-443-in` SNI 分流仅放行 `www.logitech.com -> 127.0.0.1:8445`，其余拒绝；`hy2-in` 持 `115-42-60-253.sslip.io` LE 证书（有效期至 `2027-02-20`）；`sing-box` DNS 为 DoH，系统 DNS 为 `8.8.8.8 / 1.1.1.1`；SSH 仅公钥；`config.json` 权限 `600` | 2026-11-23 12:30 / 16:22 |
| `103.69.128.18`（主业务 + HK 出口） | 已安装 / 已启用 / 已加固 / 已验证 | 新增 `hk-relay-in`（`127.0.0.1:18446`，`www.icloud.com` + `h2mux + padding`，仅允许 `115.42.60.253/32` 源 IP 访问）；`reality-in` 收敛至 `127.0.0.1:8445` 且 UFW 已删除 `8445/tcp`；`kr-failover.timer`（45s，`AccuracySec=5s`）active；`config.json` 权限 `600`；Caddy 与 Cloudflare Tunnel 业务服务运行正常 | 2026-11-23 12:29 / 16:22 |
| `38.147.163.24`（韩国隐蔽 BGP 中转） | 已安装 / 已启用 / 已加固 / 已验证 | Debian 12 + `sing-box 1.14.0` + `nftables`（默认 drop，仅放行 SSH `37943/tcp` 及 `{103.69.128.18, 115.42.60.253} -> 443/tcp`）；入站 `h2mux + padding`；`sing-box` DNS 为 DoH；SSH 仅公钥；`config.json` 权限 `600` | 2026-11-23 12:29 |
| 正式订阅发布（`u1–u4, u7–u9`，共 42 文件） | 已发布 / 已抽检（`u1`） | `/srv/runcaihub-subscriptions/` 原子发布（`caddy:caddy 0640`）；`HK-*`/`KR-*` 指向 `115`（REALITY SNI=`www.logitech.com`），`LEGACY-*` 指向 `103`（REALITY SNI=`www.apple.com`）；Clash & Shadowrocket `fallback` 周期 `60s`；模板与全部 42 份订阅 `0` 处包含 `38.147.163.24`；全系 Google/Gemini、OpenAI 静态 CDN、DeepSeek、X/Grok 走 HK，`ab.chatgpt.com` REJECT | 2026-11-23 12:29 |
| u1 Mac Clash Verge Rev | 已更新 / 已启用 / 已验证 | 远程订阅 + 本地覆写脚本同步完成：`HK-AUTO` / `KR-AUTO` 为 `fallback`（`interval: 60, timeout: 5000, lazy: false`），`AI-CLAUDE` 并入 `KR-AUTO` 同步切换；已移除 `38.147.163.24` 与旧明文 `KR-FAST`；本地生效配置 `0` 处含 `38.147.163.24` | 2026-11-23 16:22 |
| u1 Mac / iPhone Shadowrocket | **已触发导入 / 未验证（UNVERIFIED）** | 已在 Mac 拉起配置导入 URL；受 macOS TCC 沙盒与 Caddy 无访问日志限制，Mac 与 iPhone 5G 端到端分流与容灾尚未实机验收 | — |
| `u2–u4, u7–u9` 其他用户设备 | **已发布 / 未验证（NOT_RUN）** | 订阅文件已更新，未观测外部设备刷新及实机连通性 | — |

---

## 2. 实测延迟与吞吐快照

### 2.1 最新下午实时延迟快照（2026-11-23 16:22 +08，东莞移动 → u1 Mac TUN）

| 节点 / 测试目标 | 3 轮延迟 / 耗时 | 均值 / 状态 | 路由链路 |
|---|---|---|---|
| `HK-HY2`（gstatic 204） | `23 / 24 / 27 ms` | **`24.7 ms`** | Mac → `115` (HY2) → `103` → 出口 |
| `HK-REALITY`（`www.logitech.com`） | `33 / 25 / 24 ms` | **`27.3 ms`** | Mac → `115` (REALITY) → `103` → 出口 |
| `KR-REALITY`（`www.logitech.com`） | `212 / 199 / 215 ms` | **`208.7 ms`** | Mac → `115` → `38` → `KR_TEST` |
| `KR-HY2`（gstatic 204） | `209 / 217 / 221 ms` | **`215.7 ms`** | Mac → `115` → `38` → `KR_TEST` |
| `LEGACY-HY2`（`103` 直连备线） | `82 / 67 / 70 ms` | **`73.0 ms`** | Mac → `103` (HY2) |
| `LEGACY-REALITY`（`103` 直连备线） | `80 / 72 / 67 ms` | **`73.0 ms`** | Mac → `103` (REALITY) |
| E2E `google.com/generate_204` | TLS `51.7 ms` / TTFB `75.4 ms` | HTTP `204` | HK (`103.69.128.18`) |
| E2E `gemini.google.com` | TLS `49.0 ms` / TTFB `239.9 ms` | HTTP `200` | HK (`103.69.128.18`) |
| E2E `github.com` | TLS `99.7 ms` / TTFB `160.6 ms` | HTTP `200` | HK (`103.69.128.18`) |
| E2E `ipinfo.io/json` | TLS `41.4 ms` / TTFB `260.1 ms` | HTTP `200` | 出口 `103.69.128.18 (HK)` |
| E2E `claude.ai/cdn-cgi/trace` | TLS `452.6 ms` / TTFB `740.0 ms` | HTTP `200` | 出口 `102.134.41.154 (KR)` |
| E2E `chatgpt.com/cdn-cgi/trace` | TLS `1321.5 ms` / TTFB `1800.5 ms` | HTTP `200` | 出口 `102.134.41.81 (KR)` |

### 2.2 吞吐与 `115.42.60.253` 宿主机瓶颈定位（2026-11-23 00:40 – 01:03 +08）

- **单流 10MB 下载（Cloudflare）**：`HK-HY2` `17.3 Mbps`（`2.06 MB/s`），`HK-REALITY` `8.1 Mbps`（`0.97 MB/s`）；同时段直连 `LEGACY-HY2`（`103` 晚高峰）20s 超时仅 `1.8 Mbps`。
- **同目标三机横评（`dl.google.com` 95MB）**：
  - `103.69.128.18`：`1,429 Mbps`（`178.6 MB/s`）
  - `38.147.163.24`：`185 Mbps`（`23.2 MB/s`）
  - `115.42.60.253`：单流 `6.6 Mbps`（`0.82 MB/s`）；切 `fq` 队列后 **6 线程并发总和仍精确封顶在 `20.7 Mbps`（`2.47 MB/s`）**。
- **丢包与重传根因**：`115` 虚拟机 CPU `94.3% idle`、`0.0% steal`、虚拟网卡 RX/TX drop = 0，但宿主机/线路层存在 **10%–25% 持续随机丢包**（`103 -> 115.42.60.1` 网关 0% 丢包，但 `103 -> 115.42.60.253` 丢 10–15%、`38 -> 115` 丢 15%、`Mac -> 115` 丢 20%、`115` 内核 TCP 重传率 `14.6%`，导致裸 SSH TCP 仅 `3.1 Mbps`，仅 HY2 Brutal 能逼近 ~20 Mbps 端口上限）。

---

## 3. 工程验收回执（故障注入 / 并发 / 稳定性 / 主动探测）

| 检查项 | 状态 | 实测证据（时间 +08） | 备注 / 后续处理 |
|---|---|---|---|
| **故障注入 #1：停 `115` 代理入口**（`systemctl stop sing-box`） | `PARTIAL -> FIXED` | 01:04–01:05 实测：`KR-AUTO` `47.2s` 切 `LEGACY-HY2`（ChatGPT 出口 `102.134.41.81 KR`），`HK-AUTO` `57.3s` 切 `LEGACY-HY2`（出口 `103.69.128.18 HK`）；暴露出旧配置 `AI-CLAUDE` 独立 600s 周期未自动切走 | 12:27 已将 `HK-AUTO` / `KR-AUTO` 周期缩至 `60s`（`lazy: false`）并将 `AI-CLAUDE` 并入 `KR-AUTO`；需在下次维护窗口补做 60s 复验 |
| **故障注入 #2：隔离 `103` 香港出口**（`115` 临时 `nft` drop `115->103:443`） | `PASS` | 01:06–01:08 实测：`62.4s` 后 `115` 自动切 `HK_PREF=direct`，Mac 保持 `HK-HY2` 未误切 `103`，出口变更为 `115.42.60.253 (HK, AS216411)`；解除故障后 `34.0s` 自动切回 `HK_EXIT`（`103.69.128.18`） | 12:25 已给 `cmi-failover.timer` 补上 `AccuracySec=5s` 消除 systemd 默认 1min 精度抖动 |
| **故障注入 #3：停 `38` 韩国中转**（`systemctl stop sing-box`） | `PASS` | 01:08–01:11 实测：`44.9s` 后 `115` 与 `103` 自动切直连 `KR_TEST`/`KR_MAIN`，Claude 保持 `102.134.41.154 (KR)`、ChatGPT 保持 `102.134.41.81 (KR)`（零国家漂移）；恢复 `38` 后 `39.2s` 自动切回 BGP 中转 | — |
| **恢复后 50s 防振荡观测** | `PASS` | 01:11 跨完整 45s 周期每 10s 采样 `115` 与 `103` 全部策略组：**振荡次数 = `0`** | — |
| **7 客户端并发压测** | `PASS`（受 20M 带宽上限约束） | 01:03 实测：HK 21/21（0% 失败，`p50=548.7ms`, `p95=2161.2ms`）；KR 7/7（4 ChatGPT `102.134.41.81` + 3 Claude `102.134.41.154`，`p50=2036.8ms`, `p95=2094.7ms`）；7×2MB 总聚合吞吐 `11.1 Mbps` | 确认 `102.134.41.154` 与 `102.134.41.81` 同属 `AS210528 Navox co.,Ltd`，仅做并发隔离而非独立故障域 |
| **`daily-cloudcode-pa.googleapis.com` 稳定性** | `PASS` | 00:56 实测：10 串行 + 5 并发 = `15/15`（0 reset / 0 timeout），TLS `48–142ms`、TTFB `86–229ms`，Fake-IP `198.18.0.46` | 前两次异常确认为部署重载 TUN 瞬态 |
| **加固后主动探测与隐蔽复验** | `PASS` | 12:29 实测：① `115:443` 对空 SNI / `example.com` / `www.apple.com` / `115-42-60-253.sslip.io` 全部拒绝（零证书泄露），仅 `www.logitech.com` 返回 `*.logitech.com`；② `103:8445` 外部 `nc` 超时拦截；③ 非白名单外部 IP（`102.134.41.154`）探测 `38:443` 静默超时；④ UDP 443/25000 伪造 QUIC 探测 100% 静默；⑤ `115` / `38` SSH 密码登录均返回 `Permission denied (publickey)`；⑥ `115` / `38` `sing-box` UDP 53 连接数 = `0` | 已知局限：`38` 出站因上游商业代理仅支持明文 HTTP `CONNECT`，商家侧出站流仍有非标端口（`5959` / `50100`）代理特征 |

---

## 4. 尚未完成 / 待决策项

1. **iPhone（5G 移动网络）与 Mac Shadowrocket 实机验收（`UNVERIFIED`）**：需刷新订阅后核对 `www.logitech.com` SNI、`60s` 容灾周期、HK/KR/国内分流出口与故障切换。
2. **`115.42.60.253` 宿主机丢包与 20 Mbps 上限**：如「香港 Speed Flex B」套餐标称高于 20 Mbps，可凭 §2.2 证据提交商家工单排查或换宿主机；若套餐本身限速 20 Mbps，后续升级带宽优先升级 `115` 入口机。
3. **`103.69.128.18` 源站 IP 进一步隐藏（方案待拍板）**：目前 `103-69-128-18.sslip.io` 仍绕过 Cloudflare 直达 Caddy（`/mimi/`、`/assisthub/`、`/share-intake/download/` 及 `/<sub_tag>.yaml`），且全员订阅保留了 `LEGACY-*` 指向 `103`。后续可按需决定：① 仅剥离 `103-69-128-18.sslip.io` 业务路径（保留全员容灾）；或 ② 撤掉普通用户订阅中的 `103` 并对其 443 实施仅 `115` 白名单放行。
4. **`115` 内联 ACME 弃用提示**：`sing-box 1.14.0` 提示内联 `tls.acme` 将在 `1.16.0` 移除，跨大版本升级前需迁至 certificate provider。
5. **修复后 `AI-CLAUDE` 60s 容灾复测（`NOT_RUN`）**：本次已修好配置并验证静态结构与常态连通性，尚未再做一次停 `115` 复测确认 `AI-CLAUDE` ≤60s 同步切 `LEGACY`。
