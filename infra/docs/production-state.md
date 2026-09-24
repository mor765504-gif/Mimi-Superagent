# 当前生产状态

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

## 尚未完成

u2 实际设备及 Shadowrocket 的刷新/启用/业务验收；HY2 外部失败定位；9090 与新版巡检统计部署；旧 8444 退役；WireGuard 残留及其他系统清理。VPS checkout `/opt/runcaihub-infra` 已于 2026-09-24 删除：旧仓库归档后它不再更新，也没有服务依赖它；压缩备份在 `/root/runcaihub-backups/opt-runcaihub-infra-20260924-164003.tar.gz`。部署以本仓库 `infra/` 为源，已安装模块在 `/usr/local/lib/runcaihub`。均不因本次 GitHub 整理而变为已完成。

当前 Mac 的学校与大陆覆写未完整导出为可复现仓库资产；仓库内 HK-default 脚本只是其中一环。以后有明确授权再读取私有覆写、脱敏核对与收敛，不能以测试 fixture 代替真实配置。
