# RuncaiHub 基础设施

两人自用的香港代理落地机与 AssistHub。当前入口：[生产状态](docs/production-state.md)、[架构](docs/architecture.md)、[运维手册](docs/runbook.md)、[客户端覆写](clients/README.md)。

## 当前已记录状态

最近生产发布记录：**2026-09-23 21:32:20 HKT（UTC+08:00）**：AI 上游由台湾换为韩国（节点 `TW-AI` 更名 `KR-AI`），强制 HK 层补充字节海外 CDN，八份订阅按原 URL 重新发布，u1 Mac 已刷新，见 [韩国上游与 Lark CDN 记录](docs/kr-upstream-lark-cdn-2026-09-23.md)。同日 12:13:53 新增 Lark 国际版强制 HK，见 [Lark 分流记录](docs/lark-routing-2026-09-23.md)。更早为 2026-09-21 10:02:59 的 V2 发布。服务端保留原 HK 身份、新增 AI 身份及旧 8444 回退入口。依据见 [V2 部署记录](docs/deployment-v2-2026-09-20.md) 的“正式发布”章节。

本次仓库整理没有访问 VPS 或 Mac，也没有重新验收线上服务。`main` 收录 V2 代码与当前说明，但**仓库代码、已安装工具、正式订阅、客户端最终运行配置必须分别核对**。

## 两种分流状态必须分开看

| 范围 | 分流与默认出口 |
|---|---|
| 服务器生成的基础订阅，包括 V2 | 私网 DIRECT；AI 走 AI 组；订阅域名、强制 HK 规则（Lark 国际版）和 GFW 快照走 HK；末尾仍为 `MATCH,DIRECT` / `FINAL,DIRECT` |
| u1 Mac Clash Verge 最后验证的运行配置 | 基础订阅叠加持久 merge/script 覆写；保留学校规则走 HK、大陆规则走 DIRECT、AI 走韩国；末尾为 `MATCH,HK` |
| Shadowrocket（2026-09-24 起） | 节点来自 `<tag>.txt` 订阅，规则来自 `<tag>.rules.conf`（不含节点和密钥，末尾 `GEOIP,CN,DIRECT` / `FINAL,HK`）；u1 手机已验证。旧 `.conf` 的内嵌 REALITY 写法火箭不认，只作回滚保留 |
| u2 实际设备 | V2 文件已发布；设备是否刷新、启用什么覆写、实际路由仍待分别验证 |

这里的客户端 DIRECT 使用设备当前网络。在大陆网络上通常是大陆运营商出口。u1 的 `MATCH,HK` 来自客户端覆写，**没有被本次整理写入通用订阅生成器**。基础订阅继续使用离线 GFW 快照；u1 运行配置另外含 `cn_domain` / `cn_ip` provider，不能把基础订阅的无远程规则依赖扩展为所有客户端都无该依赖。

## 入口与角色

| 端口 | 已记录角色 |
|---|---|
| 8445/TCP | sing-box VLESS/REALITY；HK 与 AI 使用不同认证身份，AI 路由到韩国上游（2026-09-23 起，原台湾上游失效）。伪装目标 2026-09-27 起为 `www.cathaypacific.com`（原 `www.microsoft.com`） |
| 443/UDP | Hysteria2；有 HK/AI 身份。2026-09-27 起 v2 启用 Salamander 混淆（密码只在服务器凭据文件 `hy2_obfs`） |
| 20000–40000/UDP | HY2 端口跳跃，`runcaihub-hy2-hop` 用 nftables 转发到 443；只有 Mihomo 订阅使用，分享链接和火箭格式仍用单端口 443 |
| 8444/TCP | **已关闭（2026-09-26）**。原 SS2022 KR-AI 入口持续收到重放/畸形探测，v2 订阅不再含 KR-AI；legacy 回滚格式仍需要它，回滚前要先恢复该入站、路由和防火墙放行 |
| 443/TCP、80/TCP | Caddy 的 AssistHub、订阅 HTTPS 和证书路径 |

V2 中 HK 与 AI-AUTO 使用按顺序回退的组；不能把它们描述成已经实现最低延迟择优。旧 SS2022 仍在，因此当前公网代理入口包含三类协议。

## 维护入口

[生产状态](docs/production-state.md) 是当前说明入口，每条状态保留来源、时间与适用设备；[历史索引](docs/history/README.md) 保存部署时间线与旧文档固定版本。历史文件中的“未发布”“待部署”按当时日期理解。

生产源码基线为 `3804d3e4d22172c8d41a8ad9cf04c3003f21d6fa`；发布记录基线为 `3cad58fdbe9b975b431ec18268277613b26a3cc1`。其中只有部分 V2 工具已安装，详见生产状态。GitHub 提交与 VPS checkout 同步、工具安装、订阅发布、客户端更新是不同操作。

原始凭据留在服务器；已授权的私有订阅链接只保存在服务器上，不进 Git（合并进 assisthub monorepo 时已从历史中移除）。不要复制到普通文档、日志或公开材料。规则快照及许可证位于 `data/`，本次不改动。

## Consolidated source authority

The development source is this assisthub `infra/` component under [root AGENTS](../AGENTS.md) and [infra rules](AGENTS.md). Historical standalone/monorepo divergence is preserved in the [dated area archive](../docs/history/guidance-20261111/nested/original/docs/areas/infra.md). Reconcile unique changes against their import base, preserving licenses and private credential boundaries. A documentation change does not perform network or client operations.
