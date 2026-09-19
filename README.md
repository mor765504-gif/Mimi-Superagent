# RuncaiHub 落地机基础设施

香港 VPS 上的**翻墙落地机 + AssistHub 生产服务**的配置、脚本与运维手册。

服务对象：3 人共享（私家小规模，非商业机场）。

> **本仓库不含任何密钥。** 所有凭据只存在于服务器本地的
> `/root/.runcaihub-cred.json`。详见 [密钥管理](#密钥管理)。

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

每人一个**独立的 IPv6 入口地址**——同一个 IPv4 上不再出现"多个客户端连同一目标"的形状，
而且被封一个只影响一个人。

| 用户 | IPv6 入口 | 订阅 ID |
|---|---|---|
| u1 | `2400:8d60:6::a1` | 见服务器凭据表的 `sub_tag` 字段 |
| u2 | `2400:8d60:6::b2` | 见服务器凭据表的 `sub_tag` 字段 |

> **订阅 ID 不写进本仓库**——订阅 URL 就是钥匙。用
> `python3 -c "import json;print([ (u['name'],u['sub_tag']) for u in json.load(open('/root/.runcaihub-cred.json'))['users'] ])"`
> 在服务器上查。

> 早期按三人配置过 `u3`（`::c3`），**2026-09-19 已删除**（多余凭据）。
> `::c3` 地址仍留在 netplan 里，无副作用，需要时可复用。

> 订阅 URL = `https://23-27-96-243.sslip.io/<订阅ID>.{yaml,txt,conf,conf-safe}`
> **这个 URL 本身就是钥匙**，不要提交进仓库、不要公开发。
> **两个人的 URL 不能混用**——密钥不同，混用会互相踢线。

## 分流策略（白名单制）

```
AI 域名    →  台湾（TW-AI）        23 条内联规则
被墙的     →  香港（REALITY）      ACL4SSR ProxyGFWlist，约 7000 条
私有/国内  →  直连
其余一切   →  直连（MATCH,DIRECT）
```

比"非中国全走代理"的黑名单制**代理流量小得多**，对防封更有利。

## 客户端

| 客户端 | 导入什么 | 要不要手动选 |
|---|---|---|
| Clash Verge Rev | `.yaml`（**订阅**入口） | 不用，`fallback` 组自动切换 |
| Shadowrocket | `.conf`（**配置**入口，不是订阅！） | 不用；V6 不通时手动切 `HK-REALITY-V4` |

### ⚠️ Shadowrocket 的坑：订阅 ≠ 配置

**Shadowrocket 里这是两个独立概念**，规则只存在于「配置」：

| | 订阅 | 配置 |
|---|---|---|
| 内容 | **只有节点** | 节点 + 分组 + **规则** |
| 来源 | `.txt`（URI 列表） | `.conf` |

**订阅一个 URL 永远不会带来规则**——这是 Shadowrocket 的设计，不是配置能绕过的。
Clash 没这个问题，因为它的订阅体本身就是完整 YAML。

所以火箭必须走：`首页「+」→ 类型选「配置 / Config」→ 粘 URL → 设置 → 全局路由 → 「配置」`。

### 四种输出文件

| 后缀 | 用途 |
|---|---|
| `.yaml` | Clash Verge / Mihomo |
| `.conf` | Shadowrocket 配置（含 REALITY 节点） |
| **`.conf-safe`** | Shadowrocket 配置（**去掉 REALITY**，HK 只走 Hysteria2）——REALITY 在 `.conf` 里的语法未经实测，此版本只用**确定可用**的语法 |
| `.txt` | 纯节点 URI 列表（无规则），只作应急 |

> `scripts/verify-conf.py` 会检查 `[Proxy Group]` 引用的节点是否都在 `[Proxy]` 里定义。
> 组引用了不存在的节点会让 Shadowrocket **拒绝整个配置**——这个坑踩过一次。

---

## 文档

- [docs/architecture.md](docs/architecture.md) — 完整架构、数据流、组件职责
- [docs/decisions.md](docs/decisions.md) — **为什么这么做**（含被否掉的方案）
- [docs/runbook.md](docs/runbook.md) — 日常运维、排错、被封了怎么办

## 脚本

全部**幂等、只读优先**，且不包含密钥（从 `/root/.runcaihub-cred.json` 读）。

| 脚本 | 作用 |
|---|---|
| `scripts/install.sh` | 把脚本与 systemd 单元安装到系统位置（`git pull` 后跑它即生效） |
| `scripts/genkeys.sh` | 生成全部凭据 → `/root/.runcaihub-cred.json`（600 权限，不打印） |
| `scripts/buildconfig.py` | 从凭据生成 `/etc/sing-box/config.json` |
| `scripts/subs.py` | 生成每用户订阅（`.yaml` / `.conf` / `.conf-safe` / `.txt`）。**订阅 ID 和 IPv6 入口地址从凭据表的 `sub_tag` / `v6` 字段读**（服务器本地，不进 git），增删用户即自动生效 |
| `scripts/status.sh` | 一键巡检（服务 / 端口 / 伪装 / 证书 / 流量 / 例外日志） |
| `scripts/verify-conf.py` | 校验 `.conf` 里 `[Proxy Group]` 引用的节点都已定义（防呆） |
| `scripts/verify-v6.py` | 逐个验证每个用户的 IPv6 入口能认证 |
| `scripts/traffic.py` | 每用户流量统计守护进程（按客户端 IP 归属） |
| `scripts/addv6.sh` | 添加 IPv6 入口地址（netplan 持久化 + 立即生效） |
| `scripts/v6src.sh` | 钉死 IPv6 默认出口源地址 |

## 密钥管理

**所有凭据只在服务器本地：**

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

### ⚠️ 推送要从服务器做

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
