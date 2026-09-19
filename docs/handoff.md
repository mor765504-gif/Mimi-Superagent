# RuncaiHub 落地机 — 交接文档

> 给接手的技术助手：以下是完整背景，请读完再动手。
> **本文档不含任何凭据**——所有密钥只存在于服务器本地，不在仓库、不在本文档。

---

## 一、这是什么

香港 VPS 上的**翻墙落地机**，2 人共享（私家小规模，非商业机场）。
同一台机还跑着 **AssistHub 生产服务**（Caddy + API + postgres）。

| 项目 | 值 |
|---|---|
| 服务器 | `23.27.96.243`（Evoxt 香港，AS149440，主机名 `rundong-cai-xuez-01.evoxt.com`） |
| 系统 | Ubuntu 24.04 |
| 域名 | `23-27-96-243.sslip.io`（sslip.io 自动把 IP 编码成域名） |
| IPv6 | `2400:8d60:6::/48`，整段路由到本机 |
| SSH | `ssh root@23.27.96.243`（密钥认证，从原维护者的 Mac 可直接连） |

**运维仓库**（私有）：`github.com/mor765504-gif/runcaihub-infra`
服务器上克隆在 `/opt/runcaihub-infra`，配了写权限部署密钥。

---

## 二、当前状态（均已实测验证）

### 服务与端口

| 端口 | 服务 | 用途 |
|---|---|---|
| `443/tcp` | Caddy | AssistHub HTTPS + Let's Encrypt + 订阅文件 |
| `80/tcp` | Caddy | ACME HTTP-01 |
| **`8445/tcp`** | **sing-box / REALITY** | **主协议**，伪装 `www.microsoft.com` |
| `443/udp` | sing-box / Hysteria2 | 备用，QUIC，带 masquerade |
| `8444/tcp` | sing-box / SS2022 | `TW-AI`：AI 流量经台湾出口 |
| `22`, `2222` | sshd | 管理 |

**已验证**：WireGuard 已彻底停用（`disabled` + `inactive`）；SS2022 的 8443 端口已下线；
三名→两名用户的 REALITY 凭据逐个认证通过；REALITY 对无密钥探测者返回**微软真实有效证书**；
sing-box 自启动以来真实异常 **0 行**。

### 每用户独立 IPv6 入口

```
u1 → 2400:8d60:6::a1
u2 → 2400:8d60:6::b2
```

`::c3` 是早期第三人（u3）的地址，**u3 已删除**，地址仍留在 netplan 里备用。

**目的**：同一个入口地址不再显示"多客户端"形状，且被封一个只死一人。

### 分流策略（白名单制）

```
AI 域名    →  台湾（TW-AI）        23 条内联规则，无外部依赖
被墙的     →  香港（REALITY）      ACL4SSR ProxyGFWlist.list，约 7000 条
私有/国内  →  直连
其余一切   →  直连（MATCH,DIRECT）
```

**为什么是白名单**：代理流量越小，"这个 IP 承载大量流量"的特征越弱。

### 输出文件（每人四种）

| 后缀 | 用途 |
|---|---|
| `.yaml` | Clash Verge / Mihomo（**订阅入口**） |
| `.conf` | Shadowrocket 配置（含 REALITY 节点） |
| `.conf-safe` | Shadowrocket 配置（**去掉 REALITY**，HK 只走 Hysteria2） |
| `.txt` | 纯节点 URI 列表（无规则），应急用 |

订阅 URL 形如 `https://23-27-96-243.sslip.io/<sub_tag>.<后缀>`。
**`sub_tag` 是钥匙，存在服务器的凭据表里，不在仓库、不在本文档。**

---

## 三、悬而未决的问题 —— 请从这个开始

### 问题：Shadowrocket（iOS）上规则分流不生效，导致 ChatGPT 打不开

**症状**（由用户实测确认）：

- 全局路由切「**代理**」+ 手选 `TW-AI` 节点 → **ChatGPT 能用**
- 全局路由切「**配置**」→ **ChatGPT 打不开**（被墙网站也不行）

**已经排除的**：

1. **服务端台湾链路是好的**。在服务器上实测：经 `:8444` 出网，出口 IP
   `156.0.93.168`（Taipei / TW），Cloudflare 看到 `loc=TW`。
2. **规则内容是对的**。生成出来的 `.conf` 里 `[Rule]` 第一行就是
   `DOMAIN-SUFFIX,openai.com,AI`，`AI` 组指向 `TW-AI`。
3. **`[Proxy Group]` 引用一致性已校验**（`scripts/verify-conf.py`，两个变体都无问题）。

**已经修掉的一个真 bug**：

`conf-safe` 变体的 `[Proxy Group]` 引用了它自己**没有定义**的节点
（`HK-REALITY-V6` / `HK-REALITY-V4`）。Shadowrocket 遇到组引用不存在的节点，
**会拒绝整个配置**——表现为"导入后规则完全不生效"。现已修正，
并加了 `scripts/verify-conf.py` 作为防呆。

**尚未确认的关键事实（请先问用户）**：

1. 导入 `.conf` / `.conf-safe` 时，**Shadowrocket 有没有弹错误提示**？
2. 火箭的「配置」列表里**能不能看到导入的那一项**？点进去有没有 `AI` 和 `HK` 两个组？
3. 修好 bug 之后重新导入 `.conf-safe`，问题还在不在？

**重要的领域知识**：

**Shadowrocket 里「订阅」和「配置」是两个独立概念**：

| | 订阅 | 配置 |
|---|---|---|
| 内容 | **只有节点** | 节点 + 分组 + **规则** |
| 来源 | `.txt`（URI 列表） | `.conf` |

**订阅一个 URL 永远不会带来规则**——这是 Shadowrocket 的设计，配置怎么写都绕不过。
Clash 没这个问题，因为它订阅体本身就是完整 YAML。
所以火箭必须走 `首页「+」→ 类型选「配置」→ 粘 URL → 设置 → 全局路由 →「配置」`。

**正确的分流验证探针**：

```
https://chatgpt.com/cdn-cgi/trace
```

| 结果 | 含义 |
|---|---|
| `loc=TW` | AI 走台湾，分流正确 |
| `loc=HK` | 走了香港 → OpenAI 封香港 IP，GPT 必然打不开 |
| `loc=CN` / 打不开 | 直连了，规则没生效 |

> ⚠️ **不要用 `www.cloudflare.com` 做探针**。它在白名单里属于「直连」，
> 显示 `loc=CN` 是**正确行为**，说明不了任何问题。（交接前的助手在这里绕过一次弯路。）

**如果排查后确认问题在 Shadowrocket 的「配置」机制本身**，建议方案：
让手机改用 **Clash 系客户端**（如 Stash，iOS，付费），直接吃 `.yaml`——
与电脑端行为完全一致，绕开"订阅 vs 配置"这整类问题。

---

## 四、关键决策与理由（**请勿推翻**）

### 0. 核心认知：这不是加密问题

| 层 | 作用 | 谁有 |
|---|---|---|
| ① 加密 | 防 GFW **读到**内容 | 所有方案都有，包括 WireGuard |
| ② 伪装 | 防 GFW **认出**这是代理 | **WireGuard 没有** ← 上次被封死在这 |
| ③ 抗主动探测 | 防 GFW **主动敲门** | 只有 REALITY 一类有 |

**在加密层继续加码（换算法、加密钥长度、套多层）毫无收益**——
GFW 从不尝试解密。所有努力必须投在 ②③。

### 1. 弃用 WireGuard（上次被封的直接原因）

WireGuard 握手包形状**明文固定**：包长恒定 148 字节、第 1 字节固定 `0x01`、
第 2–4 字节固定 `0x00`，且**不做任何填充**。无需深度检测即可指纹识别。

**已执行**：`systemctl disable --now wg-quick@wg0`。**不要重新启用。**
（`/etc/wireguard/` 下还留着 `server.key` / `server.pub` / `wg0.conf` 三个残留文件，待清理。）

### 2. 砍掉 SS2022（8443）

- 同 IP 上多协议**没有任何冗余收益**——封锁是 IP 级的，一封全死，
  多协议只多暴露面。
- SS2022 是三者里唯一**没有 TLS 外壳**的（纯随机字节）。
- 日志实证：8443 端口当时正被 `209.38.248.17` 反复**主动探测**
  （`bad header` / `message authentication failed`）。砍掉后异常归零。

### 3. REALITY 不放 443

TCP 443 被 Caddy 占着（AssistHub 生产服务）。挪走它有搞坏生产的风险，
而 443 的好处只是"噪音更大更好藏"——REALITY 在任何端口都能完成伪装（已实测）。
**收益边际、风险生产，不做。**

### 4. 每用户独立 IPv6 入口

GFW 封的是**目标 IP**。多人共用同一入口 = "一个境外 IP 服务多个大陆来源" = 代理服务特征。
`/48` 路由到本机，地址量近乎无限，免费给每人分一个。

**诚实说明**：好处①（摊平并发特征）是**推测性的**，GFW 是否真做多源聚合关联无公开确证；
好处②（封一个不连累另一个）是**确定的**。

### 5. 被否掉的方案（别重新提出）

| 方案 | 为什么不用 |
|---|---|
| Cloudflare Tunnel / CDN 前置 | 大陆无 CF 免费节点→更卡；CF ToS 2.8 禁代理；需自控域名而手上只有 sslip.io；CF 段本身常被整段封 |
| 大陆境内机器做中转 | ① 它自己也在墙内，出不去 ② 境内跑代理违反阿里云/腾讯云 ToS，会封号 ③ 境内跳板**够不到**被封的目标 IP |
| "正规服务商"的机器 | GFW 不认识"正规"，只看流量长相 + IP 历史。AWS/Vultr/DO 因翻墙用户多，**污染反而更重** |
| 中转机 / 专线 | 成本高一个数量级，且中转本身也会被封。是**升级项，不是前提** |

---

## 五、怎么操作

### 日常体检

```bash
ssh root@23.27.96.243
/usr/local/bin/runcaihub-status
```

### 维护仓库（**从服务器做**）

```bash
ssh root@23.27.96.243
cd /opt/runcaihub-infra
git pull && scripts/install.sh
```

⚠️ **本地电脑（大陆网络）到 github.com:443 不通**，`git push` 会报
`HTTP2 framing error` 或超时。要从服务器提交推送：

```bash
cd /opt/runcaihub-infra
git add -A && git commit -m "..."
git -c user.name="润" -c user.email="mor765504-gif@users.noreply.github.com" push origin main
```

> 本机 git 全局配置里**没有** user.name / user.email，每次提交用 `-c` 显式指定，别改全局。

### 验证命令

```bash
# 每个用户的凭据是否还能认证
python3 /root/runcaihub-v6verify.py

# .conf 的组引用一致性（防 Shadowrocket 拒绝整个配置）
python3 /root/verify-conf.py

# 台湾 AI 链路是否还活着
python3 /root/runcaihub-twtest.py

# 重新生成订阅（改了凭据表之后）
python3 /root/runcaihub-subs.py
```

### 关键文件位置

```
/root/.runcaihub-cred.json          全部凭据总表（600，含 sub_tag / v6 字段）
/etc/sing-box/config.json           sing-box 配置（含 REALITY 私钥）
/srv/runcaihub-subscriptions/       面向用户的订阅文件
/etc/caddy/Caddyfile                含 AssistHub 反代 + 订阅静态文件 + v6 测试页
/etc/netplan/99-virt-eth0.yaml      IPv4/IPv6 地址（**只写不 apply**）
/root/runcaihub-backup-20260919-170646/   改造前的全部原始文件（回滚用）
```

---

## 六、日志判读

**`REALITY: processed invalid connection` 不是故障。**

那是一个**不带密钥的探测者**连上 8445，sing-box 把它**转发到真微软**，然后记一行日志。
**这正是 GFW 探测器会看到的处理方式——伪装正在生效。**

别把它算进异常统计。`scripts/status.sh` 已排除这一类，且只统计**本次启动以来**的异常。

---

## 七、绝不要做的事

1. **不要重新启用 WireGuard。** 它是上次被封的直接原因。
2. **不要在仓库里放任何凭据。** 订阅 URL 本身就是钥匙。提交前自查：
   `git diff --cached | grep -iE "private_key|password|uuid|public_key|secret"`
3. **不要交换或删除服务器现有的 IPv4。** `sslip.io` 域名把 IP 写死在域名里，
   一旦换掉，AssistHub 的 GPT Action URL 和所有订阅 URL 全要同步改。
4. **不要 `netplan apply`。** IPv6 地址是"写进 netplan 持久化 + 用 `ip addr add` 立即生效"，
   故意不 apply 以避免断线风险。
5. **不要在 .conf 里引用 [Proxy] 未定义的节点。** Shadowrocket 会拒绝整个配置。
   改完跑 `scripts/verify-conf.py`。
6. **不要用 `www.cloudflare.com` 验证分流。** 它属于「直连」，`loc=CN` 是正常的。

---

## 八、还没做的事（按优先级）

1. **修好 Shadowrocket 手机端**（见第三节，最高优先级）
2. **REALITY 在 Shadowrocket `.conf` 里的语法**未经实测——
   如果确实不行，`.conf-safe` 是确定可用的降级方案（代价：HK 走 UDP）
3. **流量管控**：目前只有统计（`runcaihub-traffic`，按客户端 IP 归属），**没有限速/月配额**
4. **早期预警**：服务器看不出来"大陆连不上我了"。观测点只能在大陆侧。
   探针：`https://23-27-96-243.sslip.io/assisthub/health`
5. **清理 `/etc/wireguard/` 残留**（含私钥）
6. **备用出口**：目前只有一个 IP，被封就是全停

---

## 九、与本文档配套的资料

仓库 `runcaihub-infra` 里还有：

- `README.md` — 快速参考
- `docs/architecture.md` — 完整架构、数据流、组件职责
- `docs/decisions.md` — 决策记录（含被否方案与踩坑）
- `docs/runbook.md` — 巡检、加/减用户、换 IP、排错
- `scripts/` — 全部运维脚本
- `templates/` — Caddyfile / systemd 单元 / netplan
