# RuncaiHub 完整技术交接（2026-09-20）

> **最新正式发布（2026-09-21 10:02 CST）**：已获明确授权并发布 V2 八文件，原 URL 不变；八份 HTTPS hash 核对通过，u1 Clash Verge 原链接刷新及台湾 AI / 国内 DIRECT / HK 学校分流通过。无服务重启，旧 8444 保留。其他设备与 HY2 外部路径仍待观察。此前“未发布/legacy”状态为历史检查点，详见 [发布记录](deployment-v2-2026-09-20.md#正式发布--2026-09-21)。

> **后续生产检查点（2026-09-20 20:55 CST）**：V2 服务端已部署并通过九条新旧身份认证/出口探针；u1 Mac 本地候选分流与基础传输部分通过。HY2 外部设备路径失败，Shadowrocket、u2 实机及 V2 订阅刷新未验收，正式八文件仍是 legacy。不得标整体验收完成。详见 [V2 部署记录](deployment-v2-2026-09-20.md)。下文历史“未部署”描述仅对应原记录时点。

**已完成：维护工具加固、离线规则生成器部署、u1/u2 共八份订阅正式发布。**
**未完成：朋友 Windows/Mac 实机验收、Shadowrocket 实机验收、9090 统计恢复；身份与出口架构 proposal 未部署。**
本文汇总截至 2026-09-19 最近一次已记录部署与测试证据，2026-09-20 编写；本次仅通过 SSH 读取用户名称、IPv6 和订阅标识用于登记，没有重跑服务验收或修改线上服务。
本次整理前文档 HEAD 为 `bb8563baca182ce24c0af158aa70c3c3a03bf5e9`，不能用文档 HEAD 替换实际测试代码基线。
用户已授权把完整技术交接及订阅链接上传到本次已重新确认为私有的仓库。
八个实际链接统一见 [私有订阅链接清单](subscriptions-private.md)，由主协调者创建、核对并提交。
本文不重复 URL，不包含原始密钥、UUID、password、私钥或凭据文件内容。
历史文档“订阅 URL 不入库”的限制已被本次针对该私有仓库的明确授权覆盖；原始凭据仍不写入本交接。

## 1. 文档索引及证据优先级

| 文档 | 用途与边界 |
|---|---|
| [私有订阅链接清单](subscriptions-private.md) | u1/u2 各 yaml、conf、conf-safe、txt，共八个原订阅 URL；由主协调者维护 |
| [实机部署记录](deployment-2026-09-19.md) | 当前已发布基线、真实候选验证、八文件 hash、服务连续性、实际回滚位置；部署状态以此为准 |
| [离线规则实现记录](routing-2026-09-19.md) | 规则/DNS 策略、快照、许可、安装目录、本地测试边界 |
| [维护故障证据](maintenance-2026-09-19.md) | 最初 provider/GeoSite EOF、下载路径、隔离测试及客户端未验收证据；阶段性措辞按时间理解 |
| [架构迁移提案](proposals/2026-09-19-transport-migration.md) | 恢复配置部分已落地；REALITY HK/AI 独立身份、auth_user 路由和内网访问隔离尚未部署 |
| [运维手册](runbook.md) | 工具、锁/原子边界、用户维护、五层排错；“仅临时修复 u2/等待部署”等旧过渡期文字已被正式发布记录取代 |
| [架构](architecture.md) | 组件与流向、现行离线规则；历史三用户/防封推断不能当成当前实测结论 |
| [原交接](handoff.md) | 历史背景、约束和阶段说明；不能把历史“已验证”当成今天重新验证 |
| [决策记录](decisions.md) | 历史取舍与被否方案；诊断当前故障仍需分层证据 |
| [README](../README.md) | 快速入口、端口、用户与脚本清单；遇到历史措辞冲突，以本交接和部署记录为准 |

代码在 [scripts](../scripts/)，测试在 [tests](../tests/)，规则数据在 [data](../data/)，系统模板在 [templates](../templates/)。

## 2. 仓库、部署及测试基线

私有仓库：[mor765504-gif/runcaihub-infra](https://github.com/mor765504-gif/runcaihub-infra)。
服务器 checkout：`/opt/runcaihub-infra`。
本地交接 checkout：`/Users/run176504/Documents/Codex/2026-09-19/ni-h-3/work/infra-maintenance`。

| 基线 | 含义 |
|---|---|
| `90f359c86d5d24aa287a88447c8795cf3c5b4dc8` | 原仓库审计基线，旧生成器仍有覆盖、校验与配置重建风险 |
| `9ca71915a16cfc9ba760c694c5d508919af4277f` | 第一阶段工具加固，35 项测试；已部署，但该版本 subs 仍保留远程规则依赖，不得用于覆盖当前订阅 |
| **`8408436c2828ff0f3dee2353d227e305dce371df`** | **正式部署并固定验证的离线规则代码基线**；Mac 和 Ubuntu VPS 各 48 项测试通过 |
| `23a9afd`、`744297c`、`bb8563b` | 各阶段部署/证据文档提交；不会改变实际测试过的代码基线 |

第一阶段安装后旧生成器/校验器与原基线的对应文件一致，**本次订阅故障不能归因于这两个旧脚本漂移**；旧 buildconfig 副本存在差异。
第二阶段已在真实服务器用真实凭据生成全部候选，经验证后整代发布，当前不再仅依赖临时 u2 恢复文件。

## 3. 主机、服务与端口

| 项目 | 已记录值 |
|---|---|
| VPS | Evoxt 香港，AS149440；Ubuntu 24.04 |
| 主机名 | `rundong-cai-xuez-01.evoxt.com` |
| IPv4 / 订阅与 AssistHub 域名 | `23.27.96.243` / `23-27-96-243.sslip.io` |
| IPv6 路由段 | `2400:8d60:6::/48` |
| 两个当前用户 | u1：`2400:8d60:6::a1`；u2：`2400:8d60:6::b2` |
| 历史 u3 | 已删除其用户凭据；`::c3` 地址曾保留在 netplan，不表示仍有第三个用户 |
| SSH | `ssh root@23.27.96.243`，密钥认证；不在文档复制认证材料 |
| 服务端版本 | sing-box 1.14.0；OpenSSL 3.0.13 |
| 本机验证客户端 | Mihomo 1.19.29；本地 OpenSSL 3.6.2 |

| 端口 | 服务/作用 | 状态边界 |
|---|---|---|
| 443/tcp | Caddy：AssistHub HTTPS、证书和订阅静态文件 | 保留现状，不挪给 REALITY |
| 80/tcp | Caddy / ACME HTTP-01 | 证书签发路径 |
| 8445/tcp | REALITY / VLESS，主 HK 入口 | 伪装目标 `www.microsoft.com`，协议与认证身份本次未变 |
| 443/udp | Hysteria2 | HK 备用；不同网络可达性及朋友端未全面验收 |
| 8444/tcp | SS2022 TW-AI 入口 | 保留；AI 通过既有台湾上游出站，不是迁移后的 REALITY AI 身份 |
| 22、2222 | SSH 管理 | 文档记录的管理端口；使用前核对实机监听 |
| 9090 | 预期 Clash API / 流量采样源 | **实机未配置、访问失败，尚未恢复** |

现有服务端 `tw-test-in` 经 `TW_TEST` 出站到 `gw.thunderproxy.net:5959`；认证内容仅在服务器私有配置。
最近部署记录中 sing-box/Caddy active，PID 为 23623/895，发布前后不变；AssistHub HTTPS 200。
PID 是当次连续性证据，不是未来必须固定的健康值。WireGuard disabled/inactive；本轮未启用。

## 4. 当前八份订阅与规则

实际八个地址见 [subscriptions-private.md](subscriptions-private.md)。链接标识未因本次修复改变。

| 格式 | 内容/用法 | 已验证与未验证 |
|---|---|---|
| `.yaml` | JSON 表达的 YAML；Mihomo/Clash 完整配置 | 两用户空缓存原生解析、隔离请求通过；朋友实际加载仍待回传 |
| `.conf` | Shadowrocket：节点、组和规则，含 REALITY | 文件生成/结构/引用通过；设备导入、启用和命中未验收 |
| `.conf-safe` | 去掉 REALITY，HK 仅 HY2 的对比变体 | 不是“保证可用版”；仍依赖 UDP 和设备行为 |
| `.txt` | base64 编码 URI 节点列表 | 不包含分流规则，不能当作完整配置验收 |

每份含规则配置 **7,019 条**，顺序：

1. 8 条私网地址 DIRECT/no-resolve。
2. 23 条 AI 域名 → AI/TW-AI，优先于 GFW。
3. 精确 `DOMAIN,23-27-96-243.sslip.io,HK`，用于订阅更新域名。
4. 6,986 条固定 GFW 快照 → HK；有 flag 时目标插在 flag 前，如 `HK,no-resolve`。
5. Mihomo `MATCH,DIRECT` / Shadowrocket `FINAL,DIRECT`。

HK 顺序：REALITY IPv4 → REALITY IPv6 → HY2，**没有 DIRECT 回退**。
Mihomo 保留 fallback，探测 `https://www.gstatic.com/generate_204`；AI 保留 select/TW-AI。
Shadowrocket 常规 HK select 同顺序，conf-safe 只引用 HK-HY2；未发明新的节点协议参数。
Mihomo DNS：fake-ip、`dns.ipv6: false`；顶层 IPv6 与节点定义保留。
DoH 为 `https://1.1.1.1/dns-query#HK`、`https://8.8.8.8/dns-query#HK`。
`default-nameserver` 与 `proxy-server-nameserver` 独立使用 `223.5.5.5`、`119.29.29.29` 解析节点，避免代理尚未建立时的解析循环。
Shadowrocket General/DNS 和节点参数保持原值，仅 Rule 与分组调整。
客户端配置不依赖远程 rule-provider、GeoSite/GeoIP 数据库下载。
仓库快照 191,112 字节，SHA-256 `72d5f97cb3adedd7ef632962effda4aa3b9953da20427cd6050d55d1184de5ea`；
模块固定 hash/大小/数量，不允许 metadata 覆盖信任值，缺失或损坏则整批拒绝发布。
上游为 ACL4SSR，按模块来源记录采用 CC-BY-SA-4.0；[来源记录](../data/gfw.metadata.json)、[完整许可](../data/LICENCE-ACL4SSR)随安装保留。

## 5. 关键路径与维护工具

| 路径 | 用途 |
|---|---|
| `/root/.runcaihub-cred.json` | 0600 凭据总表，包含用户订阅标识和 IPv6；禁止以文档代替它 |
| `/root/.runcaihub-cred.json.lock` | 生成器共享锁，锁文件保留，运行中不可删除 |
| `/etc/sing-box/config.json` | 当前真实服务配置；本次规则发布未改动 |
| `/etc/caddy/Caddyfile` | AssistHub/订阅 HTTPS 服务；本次未改动 |
| `/srv/runcaihub-subscriptions/` | 当前公开服务的整代订阅文件；单文件 0640，默认 caddy 归属 |
| `/usr/local/bin/runcaihub-*` | 统一维护命令入口 |
| `/usr/local/lib/runcaihub/` | 安装后的生成器、校验器和公共模块 |
| `/usr/local/lib/runcaihub/data/rules/` | 固定规则、metadata 和许可；生成器显式使用该安装路径 |
| `/etc/netplan/99-virt-eth0.yaml` | IPv4/IPv6 持久化配置；不运行 netplan apply |
| `/etc/wireguard/` | 历史残留，清理状态仍待确认，不重新启用 |

常用只读入口是 `runcaihub-status`、`runcaihub-verify-conf` 和必要的真实网络探针。
`runcaihub-verify-v6` 仍使用既有固定用户/IPv6 映射，新增身份后须单独核对；仓库未收录独立台湾链路专用旧探针。
`runcaihub-traffic` 进程 active 不证明统计有效：其 9090 数据源当前缺失，不能相信旧文档的完整流量统计描述。
安装器从审查过的 checkout 复制模块/数据、更新已有两个维护 systemd 单元并 daemon-reload；不运行生成器，不重启业务。
`--destdir` 在任何写入前 realpath 并拒绝根目录别名；安装前实际测试 OpenSSL X25519 DER 能力。
Python 需 3.9+；OpenSSL 需支持 X25519 DER（已验证服务端 3.0.13、本地 3.6.2）。本机 LibreSSL 3.3.6 不支持，不能跳过校验。
`genkeys` 仅新建，显式用户/IPv6，拒绝覆盖和并发；不能用于增删现有用户。
REALITY 私/公钥须是规范 base64url 32 字节并真实配对；short ID 为 2–16 个偶数长度 hex 字符。派生通过 OpenSSL stdin，诊断不记录凭据。
`buildconfig` 只刷新支持的现有入站凭据，保留其他配置，临时文件经 sing-box check 后替换；它不是 bootstrap 或迁移工具。
**保留 existing experimental/9090 不等于创建它；本轮没有恢复 9090。未来增加 auth_user 身份前必须先适配该生成器，避免 users 重建删除新身份。**
`subs` 在私有 staging 生成并校验所有用户四种格式，再以一个目录交换发布；Linux 用 renameat2，macOS 用 renamex_np。
不支持目录交换则失败，不逐文件降级；发布后清理失败只 warning，不误报成未发布。
配置文件、凭据表、运行中 sing-box 和订阅目录**不是跨资源事务**；共享锁不能约束手工编辑和旧脚本。

## 6. 实际部署、测试及可复验依据

最近正式部署流程为：私有候选生成 → 全部格式/配对校验 → 下载两用户候选做空缓存 Mihomo 校验和真实请求 →
共享写锁内重渲染并确认候选逐字节未变 → 原子整代交换 → HTTPS 回读与外部下载核对。

| 验证 | 已记录结果 | 不代表什么 |
|---|---|---|
| 自动化回归 | Mac 与实际 Ubuntu VPS 各 48/48 通过 | 不替代朋友设备验收 |
| 原生 Mihomo | 两用户真实 YAML 空缓存解析通过，7,019 条规则 | 不代表 Shadowrocket 语法实机通过 |
| 真实候选请求 | 两用户 X/GPT/订阅 HTTPS 均 200，GPT trace 均 TW | 不代表所有站点、长会话、上传及全部网络条件通过 |
| 发布后内容 | 全八文件服务器 HTTPS 回读一致；u2 四文件另经外部代理下载一致 | 首次直连下载仍可能失败 |
| 服务连续性 | 凭据/config/Caddyfile hash 未变；两服务 PID 不变；AssistHub 200 | 不是未来任意改动的安全证明 |
| 代码与敏感信息检查 | Gitleaks 8.30.1 无发现、独立审查无阻断、编译/Shell/diff 检查通过 | 此扫描针对当时提交；新授权 URL 文档应按授权范围审查 |

八份正式发布文件的 SHA-256 完整表见 [部署记录的正式发布章节](deployment-2026-09-19.md#正式规则生成器与八份订阅发布)。
正式 u2 YAML hash 是 `f78463342f18acc3e87601db514551878dd60308f037519508ae4db5eaffcaa6`；
此前临时文件的 `e536b00ace1a4bfac118b696fe867bcd00ff57b0df80f3a484e2cba4dd99f334` 已不是当前正式版本，不能混作验收基线。
在安装了支持 X25519 的 OpenSSL 环境中，从仓库运行：

```bash
python3 scripts/infra_validation.py --check-dependencies
python3 -m unittest discover -s tests -v
git diff --check
```

Mac 已验证 OpenSSL 路径是 `/Users/run176504/.cache/codex-runtimes/codex-primary-runtime/dependencies/native/poppler/poppler/bin/openssl`，
运行上述命令前将其所在目录置于 PATH 首位；不要用不支持的系统 LibreSSL 替代。
以上命令是复验说明，本次文档汇总未重新运行服务器测试。

## 7. 故障结论与五层排错

已定位的旧配置故障是 GFW provider 下载 EOF/规则数零，以及冷启动 GeoSite 下载 EOF。
AI 原本内联，因此“GPT 能用、其他站点不通”与规则缺失证据吻合。旧四文件下载 200 且 hash 匹配，不能归因于文件不存在。
本地直连订阅域名曾在 TLS 握手失败，经已有台湾或香港代理可下载；这些结果不能直接推出 IP 被封、并发被检测或所有凭据失效。
依次核对：**下载 DNS/TCP/TLS/HTTP 与正文 → 客户端导入并启用 → 规则内容/资源 → 命中规则与节点 → 出口及应用请求**。
新版应有 7,019 条内联规则；若仍下载 GeoSite/provider 或 HK 有 DIRECT，先查是否加载旧配置。
首次下载尚未拿到新规则，可能仍需已有可用代理；文件内订阅域名走 HK 不能倒过来修复首次获取。
`chatgpt.com/cdn-cgi/trace` 的 TW 只证明该请求出口；`www.cloudflare.com` 预期直连，不能代替 AI 探针。
慢或失败不能自动归因于封锁；不自动换 IP、改协议或要求换客户端。

## 8. 回滚位置与边界

| 位置 | 当前含义 |
|---|---|
| `/root/runcaihub-maintenance-20260919-192927/` | 第一阶段前的完整私有备份：凭据、sing-box、Caddy、订阅、工具及相关单元，附 manifest |
| `/root/runcaihub-candidate-8408436/` | **发布交换后持有旧代订阅**，含临时恢复的 u2 YAML；不是当前新候选 |
| `/root/runcaihub-backup-20260919-170646/` | 更早历史改造备份；不得未核对就覆盖后来的正确状态 |

仅回滚订阅时先核实目标内容、hash、权限及版本，在相同凭据写锁内执行受控的反向整代交换，随后 HTTPS 回读并从客户端路径下载验证。
不能把 root 下跨文件系统的目录直接假定可与 `/srv` 原子交换；如需搬运，先在目标同文件系统的私有 staging 准备完整一代，再受控交换。
单文件恢复同样先写同文件系统临时文件、保留 caddy/0640 后替换。仅订阅回滚不需要重启 sing-box/Caddy。
旧代可能重新带回旧规则故障，回滚是明确的恢复操作，不是无风险的常规更新。
不要运行旧 `9ca7191` subs 覆盖当前离线配置。不要混淆“恢复订阅文件”和“撤销已经下载的节点凭据”。

## 9. 未完成事项与架构提案边界

1. **朋友 Windows/Mac 实机未验收**：须回传新版下载、实际启用、命中日志与 HK/AI/国内直连的访问结果。尚不能宣称朋友端全部恢复。
2. **Shadowrocket 实机未验收**：确认目标版本的导入/启用/Rule 命中及实际出口；conf-safe 不保证 UDP 可用。
3. **9090 未恢复**：实机配置缺少 API，统计 active 但无采样源；单独设计与维护，不因修订阅顺手重启代理。
4. **迁移 proposal 未部署**：两用户 REALITY HK/AI 独立身份、auth_user 出口路由、内网/管理端点隔离均仍待实现与审查；不是此次八文件发布的内容。
5. 未来迁移前先改凭据模型/生成器并测试；保持现有 8444，直到两用户各客户端新 AI 路径验收，不能提前关闭旧入口。
6. WireGuard 残留清理、限速/月配额、真实大陆侧预警、备用出口仍需独立处理；不承诺任何架构不会被封锁。
7. 新快照更新须在服务端维护阶段校验来源、许可、hash、规则种类/数量及关键域名；更新失败保留上一有效版本，不把首次下载依赖重新放回客户端。

涉及 sing-box 的未来变更需备份配置与凭据，经目标版本 check 后再按批准的维护/回滚步骤操作。
继续遵守：不 netplan apply、不启用 WireGuard、不擅改 IPv4、不挪动 Caddy/AssistHub TCP 443、不提前关闭 8444。
本交接及订阅 URL 上传授权，不表示架构提案已经执行，也不代替上述真实验收。


## 10. V2 施工状态（2026-09-20 后续追加，未部署）

保留第 1–9 节历史证据；前文“本次 SSH 登记”属于先前交接整理。
**本轮 phase one 没有进入 VPS、生产读取/探测/写入、发布、服务重启或 API enablement。**
历史实测基线 `8408436` 含义不变；后续文档提交不能替代测试基线。
身份/订阅及 C 巡检统计已完成仓库实现和隔离验收；**提交、121 项回归与独立审查见 [仓库阶段验收报告](v2-phase1-acceptance-2026-09-20.md)**。生产及设备验收仍未完成。

C 使用受信 CA/主机名验证、连接/总超时，分别展示 DNS/TCP/TLS/HTTP/应用健康。
本地源码契约为 status/database/query_database 均 ok，失败/缺失/非 JSON 不 HEALTHY；部署 schema 仍待运行时确认。
未认证 REALITY 仅标 handshake-target check，用户代理认证 NOT TESTED；invalid connection 单独计数/趋势，原文脱敏。
流量无成功 UNKNOWN，历史超过 60 秒 STALE，近期但最新失败 UNKNOWN，近期且最新成功 HEALTHY；无效/未来时间不算新鲜。
旧累计标 historical / last known，只有 HEALTHY 新鲜 API counter 0 可标 current valid zero；始终按 source IP 估计，非精确计费。
9090 最近生产记录未配置；本轮不开放、不新增未认证管理 API、不以恢复统计为 V2 硬门槛。

状态测试完全 stub 系统/网络命令，traffic 仅用受控样本，不证明实际 TLS/数据库/API/用户代理通过。
Windows、Mac、Shadowrocket `.conf` 与 `.conf-safe` 分别待下载、导入、启用、规则命中、认证和出口验收；两个手机变体本轮均未实测。
[运维阶段表](runbook.md#v2-施工状态2026-09-20未部署) 明确私有备份/manifest、逐次替换日志和 hash 恢复；歧义时阻止后续变更，不无条件重启。
订阅失败同锁恢复 legacy mode+前代目录；客户端仍依赖 AI 身份时保留两套服务身份。目录交换不是跨请求事务。
现定维护序列只重启 sing-box，静态订阅无需重启，Caddy/AssistHub/VPS/SSH/网络栈不在范围。
替换 traffic.py 不激活已运行守护进程；其激活需单独范围/批准，新 report 可独立显示 UNKNOWN/STALE 而不启动 API。
