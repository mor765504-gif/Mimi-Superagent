# RuncaiHub 落地机 — 交接文档

> 给接手的技术助手：以下是完整背景，请读完再动手。
> 本文保留历史技术细节；最新状态见 [完整技术交接](complete-handoff-2026-09-20.md)。订阅链接经所有者授权存于 [私有登记表](subscriptions-private.md)，原始凭据、私钥和密码原文不上传。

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

## 二、历史交接状态（需按层复核）

### 服务与端口

| 端口 | 服务 | 用途 |
|---|---|---|
| `443/tcp` | Caddy | AssistHub HTTPS + Let's Encrypt + 订阅文件 |
| `80/tcp` | Caddy | ACME HTTP-01 |
| **`8445/tcp`** | **sing-box / REALITY** | **主协议**，伪装 `www.microsoft.com` |
| `443/udp` | sing-box / Hysteria2 | 备用，QUIC，带 masquerade |
| `8444/tcp` | sing-box / SS2022 | `TW-AI`：AI 流量经台湾出口 |
| `22`, `2222` | sshd | 管理 |

**原交接记录报告**（不代表本阶段重新验收）：WireGuard 已彻底停用（`disabled` + `inactive`）；SS2022 的 8443 端口已下线；
三名→两名用户的 REALITY 凭据逐个认证通过；REALITY 对无密钥探测者返回**微软真实有效证书**；
sing-box 自启动以来真实异常 **0 行**。

### 每用户独立 IPv6 入口

```
u1 → 2400:8d60:6::a1
u2 → 2400:8d60:6::b2
```

`::c3` 是早期第三人（u3）的地址，**u3 已删除**，地址仍留在 netplan 里备用。

**目的**：同一个入口地址不再显示"多客户端"形状，且被封一个只死一人。

### 历史分流策略（新版见下文离线规则交接）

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
**`sub_tag` 是访问凭证；完整链接按 2026-09-20 授权存入 [私有登记表](subscriptions-private.md)。**

---

## 三、悬而未决的问题 —— 请从这个开始

### 问题：Shadowrocket（iOS）上规则分流不生效，导致 ChatGPT 打不开

**历史症状**（原交接记录中的用户实测；当前设备状态需复核）：

- 全局路由切「**代理**」+ 手选 `TW-AI` 节点 → **ChatGPT 能用**
- 全局路由切「**配置**」→ **ChatGPT 打不开**（被墙网站也不行）

**已有历史证据及边界**：

1. 原记录在服务器经 `:8444` 测得台湾出口（`156.0.93.168`、`loc=TW`）；
   只证明当时该探针路径，不证明手机配置模式的完整链路。
2. 生成的 `.conf` 含 `DOMAIN-SUFFIX,openai.com,AI` 且 AI 组指向 TW-AI；
   只证明静态内容，不证明导入、规则资源加载或实际命中。
3. 原记录报告两个变体的组引用校验通过；不等于 Shadowrocket 实机接受或分流验收。

**已经修掉的一个真 bug**：

`conf-safe` 变体的 `[Proxy Group]` 引用了它自己**没有定义**的节点
（`HK-REALITY-V6` / `HK-REALITY-V4`）。原交接将导入/规则失效关联到这处悬空引用。代码中的引用已修正，
但仍需实机确认导入与规则行为，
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

本仓库 `.txt` 只含节点，`.conf` 才包含规则。确认当前设备导入并选用了含规则的配置，
菜单位置以当前客户端版本为准；历史操作说明未经当前版本实机验收。
旧版 `.yaml` 含规则不证明远程 provider 已加载；新版已内联规则，仍需确认导入内容与实际命中。

**正确的分流验证探针**：

```
https://chatgpt.com/cdn-cgi/trace
```

| 结果 | 含义 |
|---|---|
| `loc=TW` | 该请求出口被识别为台湾；仍需关联命中规则、节点及实际应用请求 |
| `loc=HK` | 该请求出口与预期台湾不同；原因须结合连接日志定位 |
| `loc=CN` / 打不开 | 前者仅提供该请求出口信息；后者无出口证据，不能直接认定直连或规则失效 |

> ⚠️ **不要用 `www.cloudflare.com` 做探针**。它在白名单里属于「直连」，
> 显示 `loc=CN` 是**正确行为**，说明不了任何问题。（交接前的助手在这里绕过一次弯路。）

继续按 [五层验证流程](runbook.md#五层验证流程) 检查下载、导入、规则资源、命中和实际链路。
配置模式失败不足以认定客户端机制问题；更换客户端、IP 或协议不作为自动排错步骤。

---

## 四、关键决策与理由（**请勿推翻**）

本节保留历史决策背景，其中封锁归因等表述不作为本次故障的诊断证据；
当前排错须遵循上述五层流程，不据此自动更换 IP 或协议。

### 0. 核心认知：这不是加密问题

| 层 | 作用 | 谁有 |
|---|---|---|
| ① 加密 | 防 GFW **读到**内容 | 所有方案都有，包括 WireGuard |
| ② 伪装 | 降低协议特征暴露 | WireGuard 不提供 TLS 伪装；不能据此确定上次封锁原因 |
| ③ 抗主动探测 | 降低未认证探测的信息暴露 | REALITY 提供相关机制，仍需具体实现与威胁模型验证 |

不以增加加密层数替代诊断。采用成熟实现，分别验证认证隔离、可达性、规则和出口；不能承诺不被封锁。

### 1. 保持 WireGuard 禁用（上次封锁原因未证实）

WireGuard 握手包形状**明文固定**：包长恒定 148 字节、第 1 字节固定 `0x01`、
第 2–4 字节固定 `0x00`，且**不做任何填充**。无需深度检测即可指纹识别。

**已执行**：`systemctl disable --now wg-quick@wg0`。**不要重新启用。**
（`/etc/wireguard/` 下还留着 `server.key` / `server.pub` / `wg0.conf` 三个残留文件，待清理。）

### 2. 砍掉 SS2022（8443）

- 同 IP 上多个协议无法提供 IP 级故障隔离，但对协议或端口故障可能有不同表现，同时增加维护面。
- SS2022 是三者里唯一**没有 TLS 外壳**的（纯随机字节）。
- 历史日志：8443 端口收到 `209.38.248.17` 的反复异常请求，不能仅凭日志确定探测者或目的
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

### 维护仓库（历史服务器操作记录）

> 2026-09-20 更正：下述本地 push 失败属于当时网络证据，不是永久约束；当前是否可推送需实际核对。本轮不为此进入 VPS。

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
/usr/local/bin/runcaihub-verify-v6

# .conf 的组引用一致性（防 Shadowrocket 拒绝整个配置）
/usr/local/bin/runcaihub-verify-conf

# 台湾 AI 链路：仓库暂未收录专用探针，须独立验证；不依赖旧 /root 副本

# 重新生成订阅（改了凭据表之后）
/usr/local/bin/runcaihub-subs
```

### 本地维护加固后的工具边界

统一入口、初始凭据防覆盖、原子发布及回滚边界见 [runbook：安全生成与发布](runbook.md#安全生成与发布)。
`install.sh` 将生成器/校验器和公共模块统一安装到 `/usr/local/lib/runcaihub/`，
并提供 `/usr/local/bin/runcaihub-*` 入口；它不运行生成器、不修改生产配置、不重启服务。
不得继续依赖 `/root` 的漂移副本。
安装器在写入前解析 `--destdir` 的真实路径并拒绝根目录别名；同样先检查真实 OpenSSL
X25519 DER 能力，依赖缺失时不写入、不自动安装。运行时校验 REALITY 的 32 字节 base64url
私/公钥及配对、偶数长度十六进制 short_id（2–16 字符），失败保留已发布文件。
本机默认 LibreSSL 不支持该派生操作；本轮离线回归使用 bundled OpenSSL 3.6.2 真实校验，
测试密钥是运行时确定性合成的公开 TEST ONLY 数据，未使用真实用户凭据。


`buildconfig` 仅刷新现有支持入站中的凭据，保留 DNS、experimental/9090 及全部其他配置，
不用于重建或迁移协议；未来 `auth_user` 等身份模型必须另行适配。
`subs` 先校验所有用户的四种文件，再原子交换整个目录。配置与订阅之间仍无跨文件事务，
运行中服务也不会自动同步。部分步骤失败时先恢复/修正，不得盲目重启。
第一阶段 `9ca7191` 将 `.yaml` 改用 JSON 语法（YAML 子集），当时保留原分流/DNS/provider。
第二阶段在该基线上接入离线快照、HK IPv4 优先且不回退 DIRECT，以及 HK 加密 DNS 和独立 bootstrap；
详见 [离线规则交接](routing-2026-09-19.md)。Shadowrocket 只改 Rule/分组，仍待实机验收。

**主协调者补充的独立证据（2026-09-19，供后续阶段使用）**：同一份下载的 u2 原始 YAML，
在有缓存的 Mihomo 数据目录可解析；空数据目录执行 `-t` 时，DNS 的
`nameserver-policy: geosite:cn` 触发从 GitHub 下载 `geosite.dat` 并因 EOF 失败。
因此先前的原生解析 PASS 仅适用于该次缓存条件，不是冷启动通过；另有 GFW provider
规则数量为零、更新时间为零及拉取 EOF 的独立记录。
以上是第一阶段的历史限制，相关网络结果由主协调者提供。第二阶段移除了 GeoSite 与 GFW
运行时下载依赖；本地生成配置的空缓存原生 `-t` 已验证，不等于朋友设备或线上发布验收。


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

## 六、历史日志判读（保留原记录，已更正）

> 2026-09-20 更正：以下把所有 invalid connection 视为良性的推断不成立。V2 单独保留数量与趋势，突增只作为调查线索；未认证目标探测不证明合法用户代理健康。下列“已排除”仅描述旧脚本行为。

**`REALITY: processed invalid connection` 不是故障。**

那是一个**不带密钥的探测者**连上 8445，sing-box 把它**转发到真微软**，然后记一行日志。
**这正是 GFW 探测器会看到的处理方式——伪装正在生效。**

别把它算进异常统计。`scripts/status.sh` 已排除这一类，且只统计**本次启动以来**的异常。

---

## 七、绝不要做的事

1. **不要重新启用 WireGuard。** 上次封锁的直接原因尚未得到证实。
2. **不要提交原始凭据、私钥或密码。** 唯一例外是所有者明确授权的私有订阅登记表；订阅 URL 本身是访问凭证。提交前自查：
   `git diff --cached | grep -iE "private_key|password|uuid|public_key|secret"`
3. **不要交换或删除服务器现有的 IPv4。** `sslip.io` 域名把 IP 写死在域名里，
   一旦换掉，AssistHub 的 GPT Action URL 和所有订阅 URL 全要同步改。
4. **不要 `netplan apply`。** IPv6 地址是"写进 netplan 持久化 + 用 `ip addr add` 立即生效"，
   故意不 apply 以避免断线风险。
5. **不要在 .conf 里引用 [Proxy] 未定义的节点。** Shadowrocket 会拒绝整个配置。
   改完跑 `/usr/local/bin/runcaihub-verify-conf`。
6. **不要用 `www.cloudflare.com` 验证分流。** 它属于「直连」，`loc=CN` 是正常的。

---

## 八、还没做的事（按优先级）

1. **修好 Shadowrocket 手机端**（见第三节，最高优先级）
2. **REALITY 在 Shadowrocket `.conf` 里的语法**未经实测——
   `.conf-safe` 仅是去掉 REALITY 的对比变体（HK 依赖 UDP），两者均待 Shadowrocket 实机验收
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


## V2 施工状态（2026-09-20，未部署）

本轮仅仓库实现与隔离测试，未进入 VPS、开 API、发布订阅或重启服务。
最终提交、121 项回归及独立审查结果见 [仓库阶段验收报告](v2-phase1-acceptance-2026-09-20.md)；历史部署证据不因此升级。
Windows、Mac、Shadowrocket conf 与 conf-safe 分别待设备验收，两个 Shadowrocket 变体本轮均未测试。

C 使用可信 TLS/超时和分层巡检；本地成功契约为 status/database/query_database 均为 ok，部署 schema 仍需运行时核对。
REALITY 仅标未认证 handshake-target check；invalid connection 单独计数/趋势，日志原文脱敏。
流量按 source IP 估计，非逐用户计费：无成功 UNKNOWN，超过 60 秒 STALE，近期但最新失败 UNKNOWN，近期且最新成功 HEALTHY；
无效/未来时间戳不算新鲜，旧累计标 historical / last known。历史“已有统计”不代表当前有效，9090 最近记录未配置，本轮不开放。
2026-09-20 更正：当前记录为 u1/u2，独立 IPv6 无法保证封锁只影响一人；旧三人和防封确定性描述只作历史。

[运维 V2 阶段表](runbook.md#v2-施工状态2026-09-20未部署) 规定凭据/config 分开替换后的恢复，
订阅回滚须同锁恢复 legacy 模式与前代目录，有客户端依赖 AI 身份时保留两套服务身份。
现定序列只重启 sing-box；替换 traffic.py 不激活已运行进程，采样器激活需另行获准维护。
