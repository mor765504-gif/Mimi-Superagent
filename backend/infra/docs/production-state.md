# 当前生产状态

> **最新增量更新（2026-11-23 16:22 +08:00）**：生产代理面已演进为三机协同架构（`115.42.60.253` CMI 入口 → `103.69.128.18` 香港主出口 / `38.147.163.24` 韩国隐蔽中转），并完成故障注入验收与隐蔽加固，详见文末 [2026-11-23 增量节](#2026-11-23-三机协同架构故障注入与隐蔽加固) 及 [完整证据记录](../../docs/evidence/2026-11-23-three-node-proxy-hardening-acceptance.md)。以下早期章节按历史快照保留。

文档整理日期：2026-09-21。最后可追溯的生产发布：**2026-09-21 10:02:59 HKT（UTC+08:00）**。本页重建已记录状态，本次没有登录 VPS/Mac、读取运行配置或重新执行生产探针。

## 证据与版本

核心来源：[V2 部署记录](deployment-v2-2026-09-20.md)，尤其“正式发布”及“u1 原链接刷新与本地策略保留”；[客户端覆写记录](client-hk-default-2026-09-20.md)；[订阅生成器](../scripts/subs.py)；[规则生成器](../scripts/routing_policy.py)。

| 检查点 | 精确提交与含义 |
|---|---|
| 整理前旧 main | `561ccbf63e6b7e0350b477ac75d84fd10be60cdb`，不含后续 V2 部署记录 |
| V2 测试及部署源码基线 | `3804d3e4d22172c8d41a8ad9cf04c3003f21d6fa` |
| V2 正式发布记录 | `3cad58fdbe9b975b431ec18268277613b26a3cc1`，记录 9 月 21 日发布与 u1 刷新 |

`main` 用于当前维护；其 HEAD 可能含未安装工具或纯文档提交，不等于每台设备的运行版本。现存 V2 分支是历史检查点；本页不宣称已创建 production tag。未来审计先确定目标组件，再按观测时间、已加载内容及测试范围判读证据；分支名、文档日期或一次 HTTP 成功都不能单独证明生产状态。

## 服务器与部署范围

已记录主机：Evoxt 香港，IPv4 `23.27.96.243`，Ubuntu 24.04，sing-box 1.14.0。当前用户 u1/u2；历史 u3 已移除凭据，不表示对应旧 IPv6 地址已清理。

| 组件 | 最后记录状态 | 边界 |
|---|---|---|
| REALITY 8445/TCP | 原 HK 身份保留，两个用户各有新增 AI 身份；AI TCP 到韩国出站（`KR_TEST`，2026-09-23 起） | 不代表所有客户端已经更新 |
| HY2 443/UDP | HK/AI 身份通过服务器回环认证与出口探针 | Mac 外部路径曾失败，原因及修复未确认 |
| 旧 SS2022 8444/TCP | 保留，入站 `kr-test-in` → `KR_TEST` | 仍可手动回退，未退役 |
| V2 正式订阅 | u1/u2 各四种格式，共八文件，原 URL 不变，mode 为 v2 | 文件发布不等于设备启用 |
| 已安装 V2 模块 | `identity_model.py`、`infra_validation.py`、`buildconfig.py`、`subs.py` | 只记录这四项最小更新；不能推断全部工具安装一致 |
| V2 status/traffic | 仓库已有新版；该轮没有安装/重启这些工具 | 9090 统计源未恢复，不可宣称监控完整可用 |
| Caddy/AssistHub | V2 订阅发布时配置/PID保持不变 | 本次整理没有重测健康 |

AI 新身份路由包含 UDP reject、TCP 到韩国出站及其余 AI reject。部署记录核对了规则，未把静态检查写成设备侧 UDP 泄漏实测。

## 基础订阅

当前 V2 基础订阅的分流为：8 条私网 DIRECT → 23 条 AI 规则 → 订阅域名 HK → 强制 HK（`DOMAIN-KEYWORD,larksuite`、`DOMAIN-SUFFIX,ibyteimg.com`、`DOMAIN-SUFFIX,byteoversea.net`）→ 6,986 条 GFW 快照 HK → `MATCH,DIRECT` / `FINAL,DIRECT`。含规则格式共 7,022 条（2026-09-23 21:32 发布；12:13 为 7,020 条，此前 7,019 条）；TXT 只有节点，没有分流规则。

V2 增加 AI REALITY IPv4/IPv6 与 AI-HY2，保留旧 KR-AI（原 TW-AI）。Mihomo 的 AI select 可选 AI-AUTO 或旧 KR-AI；AI-AUTO 顺序回退到 AI-REALITY-V4、AI-REALITY-V6、AI-HY2。HK 仍按 REALITY IPv4、IPv6、HY2 回退，无 DIRECT 成员。它们不提供已验证的最低延迟自动择优。

`.conf` 的组是 select，不能照搬 Mihomo 的自动回退结论；`.conf-safe` 去掉 REALITY，HK 依赖 HY2，名称不保证可用。2026-09-24 u1 iPad 用 `.conf` 实机验证：原 `dns-server` 为 1.1.1.1/8.8.8.8 DoH，大陆网络下全部网站打不开；20:07 改为 `system, 223.5.5.5, 119.29.29.29` 并按原 URL 重新发布（仅替换 `subs.py`），关闭连接后更新配置，用户确认恢复上网。分流出口未逐项实测；u2 设备未验证。

## u1 Mac 最后验证的最终配置

实际配置由远程 V2 订阅、订阅级持久 merge/script 覆写及原有全局配置共同形成。大陆 provider 定义已从临时缓存迁入持久 merge；脚本补齐大陆 DIRECT 规则，保留学校前置规则，再执行 HK 默认覆写。详见 [客户端说明](../clients/README.md)。

因此该 Mac 的已记录策略为：学校相关既有规则 → HK；AI → 韩国；私网与大陆命中 → DIRECT；未匹配 → `MATCH,HK`。这里保留既有前置规则顺序，不能把此概括视为重新排序指令。

9 月 21 日实际刷新原链接，缓存 hash 与正式 V2 文件一致。刷新后记录：百度 200 / cn_domain DIRECT；Zotero 200 / MATCH HK；CUHK 200 / hk 后缀 HK；Monash Okta 302 / 原规则 HK；未认证 OpenAI API 401 / 新 AI REALITY；ChatGPT trace 200 / TW，链路 AI → AI-AUTO → AI-REALITY-V4。

这些证据覆盖当次请求、选择与出口。Okta 302 不证明已登录学校业务成功，API 401 不证明完成 AI 对话；浏览器完整业务与长期稳定性没有据此完成验收。

## 2026-09-23 Lark 分流修正

Lark 国际版因 ICP 备案被 geosite:cn 收录，u1 命中 `cn_domain` 直连境外，基础订阅也落到末尾 DIRECT。生成器新增强制 HK 层，源码 `feea348`；VPS 只替换 `routing_policy.py`、`subs.py` 两个模块后发布，八份文件与备份相比仅多一条规则。u1 刷新后 `DomainKeyword larksuite → HK`，百度仍 `cn_domain` DIRECT。详见 [Lark 分流记录](lark-routing-2026-09-23.md)。已安装模块中这两项现为 `feea348`，其余四项仍为此前版本（内容与该提交相同）。

## 2026-09-23 韩国上游与 Lark CDN

原台湾上游失效，VPS 于 21:08–21:11 改为韩国 HTTP 上游 `KR_TEST`，并把 `tw-test-in`/`TW-AI` 更名为 `kr-test-in`/`KR-AI`；该改动当时只存在于 VPS 已安装模块，本次收回仓库。同时强制 HK 层补充 `ibyteimg.com`、`byteoversea.net`。21:32 发布，u1 刷新后 AI 出口实测 `loc=KR`。详见 [记录](kr-upstream-lark-cdn-2026-09-23.md)。已安装的 `subs.py`、`buildconfig.py`、`infra_validation.py`、`routing_policy.py`、`identity_model.py` 与仓库 main 一致。

## 2026-09-24 火箭：节点与规则分层

u1 手机、iPad 用 `.conf`（节点写在 `[Proxy]`）时，走代理的流量全部失败：sing-box 3 小时内 1516 次 `REALITY: processed invalid connection`，都来自家里 IP，成批出现在使用设备的时段；用服务器私钥解密握手，Mac（mihomo）全部认证通过，旧配置下的火箭握手解密失败。排除项：sing-box 1.14 对不带 X25519MLKEM768 的握手照常放行。

修法（源码 `infra/shadowrocket-split`，PR #64）：节点只来自 `<tag>.txt` 订阅（标准分享链接）；新增 `<tag>.rules.conf`，只含 General / Proxy Group / Rule，不含节点和密钥，HK/AI 两组 url-test 按名字从订阅挑节点，末尾 `GEOIP,CN,DIRECT` + `FINAL,HK`。21:15 HKT 仅替换 `subs.py`、`infra_validation.py` 两个模块后按原 URL 原子发布：原 8 个文件逐字节不变，新增 2 个 rules.conf。备份 `/root/runcaihub-backups/modules-20260924-211500/`。

实测：东莞移动直连（绕过 Clash）按订阅解析，HK-REALITY-V4 / HK-HY2 / AI 三条 / KR-AI 各 10/10，出口 HK/KR 正确；IPv6 节点 0/10（该宽带无 IPv6）。u1 手机导入订阅后火箭（握手版本 26.7.11）31/31 认证通过、访问正常；切到 rules.conf 后 u1-ai 身份有流量（AI 走韩国）。未验证：u1 iPad 仍在用旧 `.conf`（家里 IP 仍有少量握手被拒）；u2 设备。

VPS 状态（含本页各项）此后每分钟同步到 assisthub 分支 `state/vps`，见 [SRE 私有镜像边界](../../sre/README.md#private-state-mirror-and-authority)。

## 2026-11-23 三机协同架构、故障注入与隐蔽加固

最后现场验证时间：**2026-11-23 16:22 +08:00**（详见 [验收与加固记录](../../docs/evidence/2026-11-23-three-node-proxy-hardening-acceptance.md)；私有密钥、密码、UUID 与完整订阅 URL 不入库）。

- **已安装 / 已启用 / 已验证（服务端三机）**：
  - `115.42.60.253`（香港 CMI 前置入口，Ubuntu 24.04，`sing-box 1.14.0`，BBR + `fq`）：`tcp-443-in` SNI 分流仅放行 `www.logitech.com -> 127.0.0.1:8445`（空 SNI / `example.com` / `www.apple.com` / `sslip.io` 均拒绝零证书泄露）；`hy2-in`（UDP 443 + `20000-40000` 跳跃，Salamander 混淆，LE 证书有效期至 `2027-02-20`）；`cmi-failover.timer`（45s，`AccuracySec=5s`）active；`sing-box` DNS 为 DoH，系统 DNS 为 `8.8.8.8 / 1.1.1.1`；SSH 仅公钥；`config.json` 权限 `600`。
  - `103.69.128.18`（香港主业务 + 出口机）：新增 `hk-relay-in`（`127.0.0.1:18446`，`www.icloud.com` + `h2mux + padding`，仅允许 `115.42.60.253/32`）；`reality-in` 收敛至 `127.0.0.1:8445` 且 UFW 已删除公网 `8445/tcp`；`kr-failover.timer` active；`config.json` 权限 `600`。
  - `38.147.163.24`（韩国隐蔽 BGP 中转，Debian 12，`sing-box 1.14.0`）：`nftables` 默认 drop，仅放行 `37943/tcp` 与 `{103.69.128.18, 115.42.60.253} -> 443/tcp`（非白名单外部 IP 实测静默超时）；分流 `KR_TEST`（`102.134.41.154`，低并发 Claude）与 `KR_MAIN`（`102.134.41.81`，高并发 ChatGPT/OpenAI）；`sing-box` DNS 为 DoH；SSH 仅公钥；`config.json` 权限 `600`。
- **已发布（订阅面）**：`u1–u4, u7–u9` 共 7 用户 42 份订阅已原子发布到 `/srv/runcaihub-subscriptions/`；`HK-*`/`KR-*` 指向 `115`（REALITY SNI=`www.logitech.com`），`LEGACY-*` 指向 `103`（自动容灾备线）；`fallback` 周期已收紧至 `60s`；全系 Google/Gemini、OpenAI 静态 CDN、DeepSeek、X/Grok 走 HK，`ab.chatgpt.com` REJECT；模板、全部 42 份订阅及本机脚本中已彻底清除 `38.147.163.24`（`0` 命中）。
- **已验证（u1 Mac Clash Verge Rev，2026-11-23 16:22 +08）**：`HK-HY2` `24.7 ms`、`HK-REALITY` `27.3 ms`、`KR-REALITY` `208.7 ms`、`KR-HY2` `215.7 ms`、`LEGACY` `73.0 ms`；E2E Google 204 TTFB `75.4 ms`、Gemini TTFB `239.9 ms`、GitHub TTFB `160.6 ms`、Claude TTFB `740.0 ms`（出口 `102.134.41.154 KR`）、ChatGPT TTFB `1800.5 ms`（出口 `102.134.41.81 KR`）；服务端故障注入（隔离 `103` `62.4s` 切直出 / `34.0s` 切回、停 `38` `44.9s` 切直连 KR / `39.2s` 切回、50s 防振荡 `0` 次）及 `daily-cloudcode-pa.googleapis.com` `15/15` 均通过。
- **已知瓶颈与未验证项**：`115` 宿主机/链路实测存在 ~10–25% 丢包与 ~20.7 Mbps 并发上限（`HK-HY2` 跑满 `17.3 Mbps`）；u1 Mac / iPhone Shadowrocket 实机验收（`UNVERIFIED`）、`u2–u9` 外部设备刷新（`NOT_RUN`）、`AI-CLAUDE` 并入 `KR-AUTO` 后的 `60s` 停机复测（`NOT_RUN`）、`103` 源站 IP 是否从普通用户订阅彻底隐身（待用户拍板）以及 `sing-box 1.16` 内联 ACME 迁移均待后续推进。

## 尚未完成

u2 实际设备的刷新/启用/业务验收；u1 iPad 换用订阅 + rules.conf；HY2 外部失败定位；9090 与新版巡检统计部署；旧 8444 退役；WireGuard 残留及其他系统清理。VPS checkout `/opt/runcaihub-infra` 已于 2026-09-24 删除：旧仓库归档后它不再更新，也没有服务依赖它；压缩备份在 `/root/runcaihub-backups/opt-runcaihub-infra-20260924-164003.tar.gz`。部署以本仓库 `infra/` 为源，已安装模块在 `/usr/local/lib/runcaihub`。均不因本次 GitHub 整理而变为已完成。

当前 Mac 的学校与大陆覆写未完整导出为可复现仓库资产；仓库内 HK-default 脚本只是其中一环。以后有明确授权再读取私有覆写、脱敏核对与收敛，不能以测试 fixture 代替真实配置。
