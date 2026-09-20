# RuncaiHub 落地机基础设施

香港 VPS 上的**翻墙落地机 + AssistHub 生产服务**的配置、脚本与运维手册。

服务对象：2 人共享（私家小规模，非商业机场）。

> **私有仓库含敏感订阅链接。** 2026-09-20 经所有者明确授权，完整链接见 [私有订阅登记表](docs/subscriptions-private.md)。原始凭据表、私钥和密码原文仍只保存在服务器。
> 最新入口：[完整技术交接](docs/complete-handoff-2026-09-20.md)。

---

## 快速参考

| 项目 | 值 |
|---|---|
| 服务器 | `23.27.96.243`（Evoxt 香港，AS149440） |
| 主机名 | `rundong-cai-xuez-01.evoxt.com` |
| 系统 | Ubuntu 24.04 |
| 域名 | `23-27-96-243.sslip.io`（sslip.io 自动把 IP 编码成域名） |
| IPv4 | `23.27.96.243` |
| IPv6 | `2400:8d60:6::/48`（整段路由到本机） |
| SSH | `ssh root@23.27.96.243`（密钥认证） |

## 端口与暴露面

**只跑两种代理协议。**

| 端口 | 服务 | 用途 |
|---|---|---|
| `443/tcp` | Caddy | AssistHub HTTPS + Let's Encrypt + 订阅文件 |
| `80/tcp` | Caddy | ACME HTTP-01 挑战 |
| **`8445/tcp`** | **sing-box / REALITY** | **主协议**（TCP，伪装 `www.microsoft.com`） |
| `443/udp` | sing-box / Hysteria2 | 备用（QUIC，带 masquerade） |
| `8444/tcp` | sing-box / SS2022 | TW-AI：AI 流量经台湾出口 |
| `22`, `2222` | sshd | 管理 |

## 用户与独立入口

每人配置一个**独立的 IPv6 入口地址**；当前 HK 分组优先使用 IPv4 REALITY。独立 IPv6 不保证封锁范围仅限单个地址，也不能保证不被误封。

| 用户 | IPv6 入口 | 订阅 ID |
|---|---|---|
| u1 | `2400:8d60:6::a1` | 见服务器凭据表的 `sub_tag` 字段 |
| u2 | `2400:8d60:6::b2` | 见服务器凭据表的 `sub_tag` 字段 |

> 订阅 ID 与完整 URL 见 [私有订阅登记表](docs/subscriptions-private.md)，仅限授权人员访问。

> 早期按三人配置过 `u3`（`::c3`），**2026-09-19 已删除**（多余凭据）。
> `::c3` 地址仍留在 netplan 里，无副作用，需要时可复用。

> 订阅 URL = `https://23-27-96-243.sslip.io/<订阅ID>.{yaml,txt,conf,conf-safe}`
> **这个 URL 本身就是钥匙**，仅按本次授权保存在私有登记表，不要公开发。
> **两个人应各用自己的 URL**，便于认证隔离与撤销；没有证据支持不同密钥必然互踢。

## 已部署历史基线的分流策略（离线规则，2026-09-19）

```
私网地址   →  直连                8 条显式规则
AI 域名    →  台湾（TW-AI）        23 条，优先于 GFW
订阅域名   →  香港（HK）           精确 DOMAIN 规则
GFW 快照   →  香港（HK）           6,986 条内联规则
其余一切   →  直连（MATCH/FINAL,DIRECT）
```

HK 顺序为 REALITY IPv4 → REALITY IPv6 → Hysteria2，不含 DIRECT，节点故障不会让该组回退直连。
Mihomo 使用 fake-ip、`dns.ipv6: false`，加密 DNS 经 HK，节点解析有独立的 IP bootstrap DNS。
配置不含远程 provider、GeoSite 或 GeoIP 规则依赖；首启无需下载规则数据库。
Shadowrocket 仅调整 Rule 和分组，节点参数及 General 保留，仍待设备实机验收。
来源、许可与更新方式见 [离线规则交接](docs/routing-2026-09-19.md)。

## 客户端

| 客户端 | 导入什么 | 要不要手动选 |
|---|---|---|
| Clash Verge Rev | `.yaml`（**订阅**入口） | 不用，`fallback` 组自动切换 |
| Shadowrocket | `.conf`（包含规则的配置） | 核对当前配置与实际选中节点；待实机验收 |

### ⚠️ Shadowrocket 的坑：订阅 ≠ 配置

**Shadowrocket 里这是两个独立概念**，规则只存在于「配置」：

| | 订阅 | 配置 |
|---|---|---|
| 内容 | **只有节点** | 节点 + 分组 + **规则** |
| 来源 | `.txt`（URI 列表） | `.conf` |

本仓库 `.txt` 只提供节点，规则随 `.conf` 提供；须在设备上确认导入、选中并启用了正确配置。
历史交接记录的菜单操作尚未在当前 Shadowrocket 版本完成实机验收，不能据此断言客户端机制有问题。
新版 `.yaml` 内联规则，仍须确认已导入新版内容及请求实际命中，见 [五层验证流程](docs/runbook.md#五层验证流程)。

### 四种输出文件

| 后缀 | 用途 |
|---|---|
| `.yaml` | Clash Verge / Mihomo |
| `.conf` | Shadowrocket 配置（含 REALITY 节点） |
| **`.conf-safe`** | Shadowrocket 配置（**去掉 REALITY**，HK 只走 Hysteria2）——用于受控对比；两种变体均待 Shadowrocket 实机验收，不保证可用 |
| `.txt` | 纯节点 URI 列表（无规则），只作应急 |

> `/usr/local/bin/runcaihub-verify-conf` 检查必要 section 非空、分组引用和 Rule 目标；缺文件或缺订阅标识返回失败。
> 历史交接曾将导入失败关联到未定义节点引用；结构修复不等于客户端导入或分流验收。

---

## 文档

- [docs/architecture.md](docs/architecture.md) — 完整架构、数据流、组件职责
- [docs/decisions.md](docs/decisions.md) — **为什么这么做**（含被否掉的方案）
- [docs/runbook.md](docs/runbook.md) — 日常运维、五层排错与证据边界

## 脚本

巡检与校验脚本只读；生成器会写本地生产文件，必须先审查并备份。
仓库不保存密钥，运行时从 `/root/.runcaihub-cred.json` 读取。
`genkeys` 仅用于新机器初始化：必须显式指定用户和 IPv6，已有凭据一律拒绝覆盖。

| 脚本 | 作用 |
|---|---|
| `scripts/install.sh` | 把脚本与 systemd 单元安装到系统位置（复制文件与 daemon-reload；运行中的守护进程不会自动加载新 Python 代码） |
| `scripts/genkeys.sh` | 仅新建凭据（拒绝覆盖，显式 `--user NAME=IPv6`）→ `/root/.runcaihub-cred.json`（600 权限，不打印） |
| `scripts/buildconfig.py` | 在现有支持的配置中刷新用户凭据；保留 DNS / experimental / 9090 / 路由，校验临时文件后原子替换 |
| `scripts/subs.py` | 生成每用户订阅（`.yaml` / `.conf` / `.conf-safe` / `.txt`）。**订阅 ID 和 IPv6 入口地址从凭据表的 `sub_tag` / `v6` 字段读**（服务器本地，不进 git），增删用户即自动生效 |
| `scripts/status.sh` | 一键巡检（服务 / 端口 / 伪装 / 证书 / 流量 / 例外日志） |
| `scripts/verify-conf.py` | 检查必要 section、分组引用（含循环）与 Rule 目标，缺文件/空文件失败 |
| `scripts/verify-v6.py` | 逐个验证每个用户的 IPv6 入口能认证 |
| `scripts/traffic.py` | 流量估计守护进程及只读报告（按 source IP 估计，含采样新鲜度） |
| `scripts/addv6.sh` | 添加 IPv6 入口地址（netplan 持久化 + 立即生效） |
| `scripts/v6src.sh` | 钉死 IPv6 默认出口源地址 |

安装后的唯一维护入口是 `/usr/local/bin/runcaihub-{genkeys,buildconfig,subs,verify-conf,verify-v6,verify-reality}`；
实现与公共模块在 `/usr/local/lib/runcaihub/`，规则快照及许可在其 `data/rules/`，由仓库 `scripts/install.sh` 安装。
加固工具依赖 Python 3.9+ 与支持 X25519 DER 的 OpenSSL（1.1.1+/3.x）；安装前实际检查，
缺依赖即失败且不自动安装。REALITY 私/公钥长度、配对和 short_id 均在发布前验证。

停止使用 `/root` 下的历史脚本副本。安装不执行生成器，不重启服务，不改配置和凭据。
发布流程、原子性边界和本地测试见 [runbook](docs/runbook.md#安全生成与发布)。

## 密钥管理

**原始凭据与运行配置保留在服务器；订阅访问链接按授权另存私有登记表：**

```
/root/.runcaihub-cred.json          全部凭据总表（600 权限）
/etc/sing-box/config.json           REALITY 私钥 + 各用户凭据
/srv/runcaihub-subscriptions/*      面向用户的订阅文件
/etc/wireguard/                     （已停用，待清理）
```

**这个仓库里一根密钥都不许有。** `.gitignore` 已挡住常见密钥文件后缀。
提交前请自查：`git diff --cached | grep -iE "private_key|password|uuid|public_key"`

## 在服务器上维护

仓库在服务器上有克隆（`/opt/runcaihub-infra`），配了写权限部署密钥，
**日常维护完全不必依赖你的电脑**。

```bash
ssh root@23.27.96.243
cd /opt/runcaihub-infra
git pull && scripts/install.sh
```

### 历史网络故障与推送办法（原记录）

> 2026-09-20 更正：下面是当时网络条件下的失败记录，不是本地永久无法推送的结论。当前维护端需核对实际连接与仓库权限；不因本地历史失败自动进入 VPS。

**本地电脑（大陆网络）到 github.com:443 是不通的**——`git push` 会报
`HTTP2 framing error` 或连接超时（实测 75 秒后失败）。

在服务器上提交推送：

```bash
cd /opt/runcaihub-infra
git add -A
git commit -m "..."
git -c user.name="润" -c user.email="mor765504-gif@users.noreply.github.com" push origin main
```

> 本机 git 全局配置里**没有** user.name/user.email，所以每次提交都要用
> `-c` 显式指定，别改全局配置。

如果本地改了文件但推不上去，用 bundle 搬过来：

```bash
# 本地
git bundle create /tmp/rc.bundle main
cat /tmp/rc.bundle | ssh root@23.27.96.243 'cat > /tmp/rc.bundle'
# 服务器
cd /opt/runcaihub-infra && git fetch /tmp/rc.bundle main && git merge --ff-only FETCH_HEAD && git push origin main
```


## V2 施工状态（2026-09-20，未部署）

本轮仅仓库实现与隔离测试；生产仍以 [历史部署记录](docs/deployment-2026-09-19.md) 为准。
最终提交、121 项回归及独立审查见 [仓库阶段验收报告](docs/v2-phase1-acceptance-2026-09-20.md)。
V2 身份/订阅未上线；Windows、Mac、Shadowrocket `.conf` 与 `.conf-safe` 分别待实机验收，两个手机变体本轮均未测试。

C 巡检分层检查 DNS/TCP/可信 TLS/HTTP/应用 JSON；本地 schema 要求 status/database/query_database 全为 ok，
部署 schema 仍需运行时确认。REALITY 未认证探测仅为 handshake-target check，不能代表用户代理认证。
invalid connection 单独计数/趋势，原始日志脱敏，不自动改 IP/端口。
流量 UNKNOWN/STALE/HEALTHY，旧累计标 historical / last known，始终按 source IP 估计，非精确逐用户计费。
当前生产 9090 最近记录未配置；不开放、不新建未认证管理 API，不以统计恢复作为 V2 硬门槛。
状态优先级、分阶段恢复、同锁回滚 mode+订阅代和守护进程激活限制见 [V2 运维章节](docs/runbook.md#v2-施工状态2026-09-20未部署)。
