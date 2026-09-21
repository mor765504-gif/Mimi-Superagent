# 运维手册

> **最新正式发布（2026-09-21 10:02 CST）**：已获明确授权并发布 V2 八文件，原 URL 不变；八份 HTTPS hash 核对通过，u1 Clash Verge 原链接刷新及台湾 AI / 国内 DIRECT / HK 学校分流通过。无服务重启，旧 8444 保留。其他设备与 HY2 外部路径仍待观察。此前“未发布/legacy”状态为历史检查点，详见 [发布记录](deployment-v2-2026-09-20.md#正式发布--2026-09-21)。

> **当前 V2 检查点（2026-09-20）**：服务端已扩展 HK/AI 身份，旧 8444 保留；仅 u1 Mac 做本地试用。正式订阅 mode 仍为 legacy，八文件未变。四个身份/订阅模块已更新，status/traffic 未部署。设备端 HY2 问题和两用户验收尚未闭环；勿发布 V2 或删除新身份。实际状态、备份及下一步见 [V2 部署记录](deployment-v2-2026-09-20.md)。本页后文“未部署”是原 phase-one 历史说明。

## 日常体检（历史已安装脚本）

```bash
ssh root@23.27.96.243
/usr/local/bin/runcaihub-status
```

> 2026-09-20 更正：下述旧巡检格式不能用于 V2 健康判定。HTTP 200、未认证 REALITY 探测与过滤后零异常都不足以证明服务端到端健康。V2 仓库实现见文末，尚未安装。

输出涵盖：服务状态 / 监听端口 / REALITY 伪装检查 / 证书到期 / UFW / 磁盘 /
每用户流量 / AssistHub 健康 / 异常日志（已排除正常伪装）。

**看重点：**

| 项 | 正常值 |
|---|---|
| 核心服务 | sing-box/Caddy active；WireGuard disabled/inactive；统计进程 active 不代表有效采样 |
| REALITY 伪装 | 返回 `CN = www.microsoft.com`，`Verify return code: 0` |
| 证书剩余 | > 30 天（Caddy 自动续期，少于 30 天说明续期有问题） |
| 真实异常 | `0 行` |
| AssistHub | `200` |

## 看谁用了多少流量

**当前不能作为有效统计依据**：2026-09-19 实机核实 9090 Clash API 未配置，统计进程虽 active，但无法有效采样。以下是工具用法和示例，不是当前实测流量；持久化能力也须以实际配置核实。

```bash
/usr/local/bin/runcaihub-traffic report
```

```
总计(自 sing-box 启动): 12.34 GB
按用户归属(轮询捕获):   11.90 GB
  客户端 IP                  用量   占比
  113.84.x.x             8.20 GB  68.9%     ← 某个人
  27.115.x.x             3.70 GB  31.1%
```

**注意**：归属是按**客户端公网 IP** 做的（Clash API 不暴露代理用户身份）。
2026-09-20 更正：不同网络不等于可靠逐用户归属；**动态 IP 会分裂成多个桶**，
CGNAT 可能把两人合并。

清零：`/usr/local/bin/runcaihub-traffic reset`
（历史记录曾称 `grand` 可跨重启保留；2026-09-20 更正：它来自 API 计数器，是否持久化须核对实际运行版本与配置，不能保证。reset 只清本工具本地状态，不清 API 计数器。）

## 安全生成与发布

**当前部署状态**：已安装 `8408436` 离线规则生成器并原子发布两人共八个文件，见 [部署记录](deployment-2026-09-19.md)。
不得运行 `9ca7191` 或更早版本的 subs，否则会重新写回远程 provider/GeoSite 依赖。
后续发布须确认已安装相应离线规则生成器、routing 模块及快照，并核对下载内容。

以下为已部署维护工具的操作说明；后续变更仍须按风险与验证要求执行。
安装入口：在审查过的仓库执行 `scripts/install.sh`，只安装脚本并 daemon-reload，
不执行生成器、不启动/重启服务、不访问网络、不修改凭据或生产配置。
本地检查可执行 `scripts/install.sh --destdir /absolute/staging-directory`，不会运行 systemctl。
`--destdir` 在任何写入前解析真实路径，拒绝 `/`、`//`、`..` 归一化到根目录及指向根目录的符号链接。

**加固工具依赖**：Python 3.9+ 与 PATH 上支持 X25519 DER 的 `openssl`（OpenSSL 1.1.1+/3.x）。
Ubuntu 24.04 目标使用 OpenSSL 3；安装前以及运行时都会实际检查派生能力，缺失/不支持即失败，
不自动安装依赖、不跳过校验。可单独运行以下只在内存中处理公开测试数据的能力检查：

```bash
python3 scripts/infra_validation.py --check-dependencies
```

本机 `/usr/bin/openssl`（LibreSSL 3.3.6）实测不支持该操作；本地离线回归通过 PATH 明确选用
可用的 OpenSSL 3.6.2。测试环境不能以 mock 成功代替真实 X25519 配对校验。


| 系统命令（统一 `/usr/local/bin/`） | 仓库实现（安装在 `/usr/local/lib/runcaihub/`） |
|---|---|
| `runcaihub-genkeys` | `genkeys.py`（`genkeys.sh` 是源码目录入口） |
| `runcaihub-buildconfig` | `buildconfig.py` |
| `runcaihub-subs` | `subs.py` |
| `runcaihub-verify-conf` | `verify-conf.py` |
| `runcaihub-verify-v6` | `verify-v6.py` |
| `runcaihub-verify-reality` | `verify-reality.py` |

`infra_io.py` / `infra_validation.py` / `routing_policy.py` 随上述脚本一同安装。
规则快照、来源元数据和许可原样安装到 `/usr/local/lib/runcaihub/data/rules/`；
订阅生成器显式传入该路径，避免模块默认的源码目录定位在安装后指错位置。
不再调用 `/root` 下的旧生成器、校验器副本；安装器不删除旧文件。
仓库没有台湾链路专用校验器，不能把历史 `/root` 脚本当成受版本控制的验证入口。
`verify-v6` 仍是原有固定用户/地址映射的网络探针，新增身份要另行审查其映射。

- 所有生成器共用 REALITY 校验：私钥和公钥须为规范 base64url 编码的 32 字节
  （接受省略 padding 或单个 `=`）；short_id 须为 2–16 个偶数长度十六进制字符。
  使用 `openssl pkey` 从私钥派生公钥并核对配对；私钥仅经 stdin 传递，输出/错误被捕获，
  不写入日志或命令参数。无效凭据或后端故障在发布前失败，保留既有配置/订阅。
- `genkeys` 仅用于**没有凭据文件的新机器**，显式 `--user NAME=IPv6`（可重复）。
  不提供覆盖开关。存在文件、符号链接或并发初始化均拒绝；完整生成并验证后
  以 0600 权限、同文件系统无覆盖 hard-link 创建。新增/删除用户不得重跑初始化。
- `buildconfig` 不是安装器或协议迁移工具。必须已有唯一的 `hy2-in` / `reality-in`
  且类型分别为 Hysteria2 / VLESS；仅刷新其 users、REALITY 私钥与 short_id。
  保留所有其他字段（包括 DNS、experimental/9090、TW-AI、其他入站/出站和 route）。
  临时文件须通过本机 `sing-box check`；解析、校验、写入失败保留原文件。
  工具会按凭据表重建这两个入站的 users，不适用于未来额外 `auth_user` 身份或用户扩展字段；
  这类架构变更必须先改工具、补回归并审查，不能直接刷新。
- `subs` 先在服务目录外的私有临时目录生成并验证所有用户的四种文件，全部通过
  后以一个目录交换操作发布；每文件权限 0640、默认归属 caddy。
  `.yaml` 用 JSON 序列化（YAML 1.2 子集）完成语法与引用校验；新版使用固定本地快照，
  不含远程 provider/GeoSite 依赖。快照须符合模块固定的 SHA-256、字节数和规则数，
  缺失或损坏时整个发布失败；禁止因缺快照而生成空规则或运行时回源下载。
  DNS 与规则的新预期见 [离线规则交接](routing-2026-09-19.md)，仍须验证实际请求和客户端行为。
  `.conf`/`.conf-safe` 检查必要 section、引用和本生成器使用的 Rule 语法；`.txt` 检查 base64/URI。
  订阅目录必须预先存在、非符号链接；未知子目录/符号链接拒绝发布。
  `yaml/txt/conf/conf-safe` 后缀保留给订阅；不再生成的订阅整体下线，其他常规文件保留。
- Linux 使用 `renameat2(RENAME_EXCHANGE)`；文件系统不支持时**拒绝发布**，绝不逐文件降级。
  macOS 用 `renamex_np(RENAME_SWAP)` 做本地离线测试。发布后清理/目录 fsync 失败会明确 warning；
  已发布的状态不会被误报为未发布。中断可能遗留 `/srv/.runcaihub-sub-*` 私有目录，
  审查其归属与当前生产目录后再清理，不要公开或加入 Git。
- 三个生成器共享凭据文件旁的 `.lock` 文件。锁文件保留，不能运行中删除。
  锁只约束这些工具，手动编辑或旧脚本不受保护。单次配置文件替换和单次订阅目录交换各自原子；
  **配置、凭据表、运行中的 sing-box 与订阅不是一个事务**。暂停其他写入、保留备份，
  审查后在维护窗口按下面顺序操作；第二步失败不重启，恢复/修正后重试。
  跨发布时刻的多个 HTTP 请求可能分别读到旧/新版本；已经打开的文件描述符继续读旧版本。

## 加一个用户

1. 在服务器私有位置备份凭据、sing-box 配置与订阅，避免进入仓库。
2. 编辑 `/root/.runcaihub-cred.json`，新增 `name` / `uuid` / `hy2_password` / `ss2022_key`
   / `sub_tag` / `v6`。名字、订阅标识、IPv6 必须唯一；订阅标识只允许字母、数字、下划线、短横线。
   UUID/password/key 分别使用 sing-box 的 generate 命令生成；sub_tag 使用 `sing-box generate rand --hex 20`。
3. 另行审查并配置 IPv6 入口（只允许既定的地址添加流程，不运行 netplan apply）。
   不需要修改 subs.py 的 TAGS/V6 映射，订阅身份直接来自凭据表。
4. 按顺序运行：

```bash
/usr/local/bin/runcaihub-buildconfig && /usr/local/bin/runcaihub-subs && /usr/local/bin/runcaihub-verify-conf
```

5. 三步都成功且独立审查配置/订阅后，再执行 `sing-box check -c /etc/sing-box/config.json && systemctl restart sing-box`。
   需要在客户端验证真实认证和分流；本地结构测试不替代此验收。

## 停掉一个用户

备份后从凭据表 users 删除该项，按上述相同顺序更新配置、订阅并审核重启。
成功交换订阅目录后，其旧订阅不再对新的请求提供；旧连接/运行中配置的撤销依赖服务重启。

## 本地离线回归

```bash
python3 -m unittest discover -s tests -v
git diff --check
```

测试只使用临时目录中的 DUMMY 身份、`2001:db8::/32` 文档地址、假的 sing-box，
REALITY 密钥由明确标注 TEST ONLY 的确定性 seed 在运行时通过真实 OpenSSL 合成，
仓库不硬编码任何密钥；这类公开测试身份绝不能部署。
不运行生产 install/generator，不访问 VPS。第一阶段的完整语义相等仅适用于 `9ca7191`；
第二阶段测试与它比较未变字段，并单独断言离线规则、HK 顺序、DNS 和安装后快照加载。
OpenSSL 配对校验缺失则测试失败，不能 skip。
发布前还需 secret scan，以及独立原生 sing-box/Mihomo 验证。

## 证书

Caddy 自动续期，**不用管**。`23-27-96-243.sslip.io` 走 ACME HTTP-01（80 端口）。

**仅在换 IP 已另行批准后核对的依赖**（本节不构成换 IP 建议或授权；sslip 域名把 IP 写死在域名里）：

| 位置 | 改成 |
|---|---|
| `/etc/caddy/Caddyfile` 的站点名 | `新-IP-带横杠.sslip.io` |
| `/etc/sing-box/config.json` 里 hy2 的 `server_name` + 证书路径 | 同上 |
| `scripts/subs.py` 的 `DOMAIN` / `IP` | 同上 |
| GPT Action 的 URL | `https://新-ip.sslip.io/assisthub` |

改完 `systemctl reload caddy`，Caddy 会自动签新证书。

## 排错

### 五层验证流程

按以下顺序定位，记录时间、客户端版本、网络、用户和 IPv4/IPv6 路径；
原始凭据仅留在服务器；完整订阅 URL 经所有者授权记录于 [私有订阅登记表](subscriptions-private.md)。每层只支持该次测试范围内的结论。

| 层 | 验证内容 | 证据边界 |
|---|---|---|
| 1. 配置下载 | 对实际使用的文件分别检查 DNS、TCP、TLS、HTTP 状态与响应正文；必要时对比直连与已验证的代理路径 | HTTP 200 仍须核对正文；TLS 失败未到 HTTP 层，不证明文件不存在，也不能直接认定 IP 被封 |
| 2. 导入与启用 | 运行 `runcaihub-verify-conf`；在设备上记录导入提示，确认当前选中的配置、全局路由模式和可见分组 | 本地结构校验不等于 Shadowrocket 实机接受；下载成功不证明已启用正确配置 |
| 3. 规则资源加载 | 新版核对 7,019 条规则和导入内容；旧版另查 provider 数量、更新时间、缓存与下载错误 | 新版本无远程规则依赖；仍见 provider/GeoSite 下载说明需核对是否加载了旧配置，不能直接判断协议故障 |
| 4. 规则命中与选择 | 对具体目标查看命中规则、策略组和实际选中节点的连接日志；核对是否仍使用含 DIRECT 回退的旧 HK 组 | 手选节点成功不证明配置模式规则命中；某个 AI 域名成功不证明 GFW 规则或其他域名正确 |
| 5. 实际链路与应用 | 沿日志确认的节点检查 IPv4/IPv6、认证、出口、目标 TLS/HTTP；慢请求分段比较解析、连接、握手与传输耗时 | 单个探针只证明该请求；延迟或失败也可能来自拥塞、丢包、DNS、TLS、出口或应用，不能直接归因于封锁 |

### 大陆连不上，境外正常 / 某个用户失败

先比较五层证据，区分订阅下载路径、代理入口和应用目标。
`https://23-27-96-243.sslip.io/assisthub/health` 成功只证明该路径下该 HTTPS 请求可用，
失败也不定位到代理端口；第三方 IPv6 测试只能辅助检查客户端 IPv6 能力。
按用户核对已下载内容、启用配置和实际节点；`runcaihub-verify-v6` 仅覆盖其既有映射，
服务端探针不能替代失败设备的入口测试。证据不足时保留未定位状态，**不自动进入换 IP 流程**。

### Shadowrocket：规则不生效 / 只有手选节点才通

从第二层确认导入的是包含规则的配置，而不只是 `.txt` 节点列表；菜单路径以当前版本为准。
继续检查第三至第五层，不能因配置模式失败就认定是 Shadowrocket 的机制问题。

`.conf-safe` 去掉 REALITY，可用于与 `.conf` 做受控对比；它仍依赖 Hysteria2/UDP、TW-AI、
规则加载及设备行为，**两种变体均未完成 Shadowrocket 实机验收**，名称不代表确定可用。
历史上发现过组引用未定义节点的问题；修正该结构问题不证明完整配置已被客户端接受。

```bash
/usr/local/bin/runcaihub-verify-conf    # 必要 section、分组引用与 Rule 目标
```

验证 AI 请求时，在问题设备上访问 `https://chatgpt.com/cdn-cgi/trace` 并关联第四层日志：

| 结果 | 能支持的结论 |
|---|---|
| `loc=TW` | 该请求的出口被识别为台湾；仍需核对规则命中与实际应用请求 |
| `loc=HK` / `loc=CN` | 该请求的出口与预期台湾不同；结合节点/规则日志定位，不能仅凭位置确定原因 |
| 打不开 | 没有获得出口证据；继续区分 DNS、连接、TLS、HTTP 或应用层失败 |

`www.cloudflare.com` 按当前策略预期直连，不能代替 AI 分流探针。

### 网页能开但很慢

按第五层分段测量，并对照同时间的服务负载、流量、丢包和目标站点表现。
`runcaihub-status` 的流量统计只能提供关联线索；慢本身不是限速或封锁前兆的证据，
不能据此要求某个用户降速或变更 IP/协议。

### HTTPS 报证书错误

```bash
ls -la /var/lib/caddy/.local/share/caddy/certificates/acme-v02.api.letsencrypt.org-directory/
journalctl -u caddy -n 30 --no-pager | grep -iE "acme|error"
```

Caddy 签证书需要 80 端口开放且域名解析正确（sslip 自动满足）。

### 日志里一堆 `REALITY: processed invalid connection`

**这是正常的。** 见 [decisions.md](decisions.md#7-日志判读)。

## 应急：SSH 都进不去

Evoxt 面板 → VM → **VNC 控制台**（带外通道，不依赖网络可达性）。

## 回滚

改造前的全部原始文件：

```
/root/runcaihub-backup-20260919-170646/
    sing-box-config.json    Caddyfile    subscriptions-old/    wg0.conf
```


## V2 施工状态（2026-09-20，未部署）

本轮仅仓库施工与隔离验证，没有读取或修改 VPS，没有生产探测、发布、服务重启或 API enablement。
生产运行基线须在未来获准维护时重新读取，不能从历史文档、合成测试或当前仓库推断安装版本、schema、出站和健康。
最终提交、全量测试结果与独立审查见 [仓库阶段验收报告](v2-phase1-acceptance-2026-09-20.md)；历史测试基线保持原意。

### 可信巡检与本地健康契约

仓库 `status.sh` 用同一次直接 HTTPS 请求的 curl 观测分别展示 DNS、TCP connect、TLS verify、HTTP status、
AssistHub application health；未达到的层为 UNKNOWN。curl 禁用用户 curlrc 和代理继承，使用正常 CA/主机名校验，
`--connect-timeout 3` / `--max-time 8`；不跟随重定向、不降级为 `-k`。TLS 或请求失败不得给应用 HEALTHY。
HTTP 500 或 200 下的业务失败、非 JSON、缺字段、错误字段类型均不通过。

本地 `vendor/runtime/api/assisthub_api.py` 的 `/health` 成功响应为
`{"status":"ok","database":"ok","query_database":"ok"}`，对应主库和查询库各一次 `SELECT 1`；
失败路径为 503、`status=degraded/database=error`。本轮严格要求三个字段均为字符串 `ok`。
**这是本地源码契约，部署的实际 schema/版本仍需运行时确认**；HTTP 200 不等于数据库/业务健康。

`REALITY handshake-target check` 仅为未认证 TLS 目标检查，即使通过也始终显示用户代理 NOT TESTED。
失败只能说明该未认证探测没有成功，不证明合法用户代理故障。用户认证需各身份、各客户端独立端到端验证。

`processed invalid connection` 保留单独 recent_5m / previous_5m 计数、差值与趋势；
其他 error/fatal 另计，日志原文不输出（源 IP、UUID、密码、令牌、URL 均不进入巡检日志展示）。
突增只是调查信号，不能自动换端口/IP，也不能断言所有未知探测良性；journal 不可读报 UNKNOWN，不制造零异常。
窗口比较受日志保留、重启与采集时刻影响，不能单靠趋势定性原因。

### 流量状态优先级与来源限制

report 仅读持久化状态，不访问 9090。状态按下列顺序判定：

1. 从无成功采样：UNKNOWN；不把默认累计 0 冒充当前流量。
2. 有历史成功样本但时间戳无效、时钟倒退/样本在未来：UNKNOWN，旧值仅作 historical / last known。
3. 有效样本距今超过 60 秒：STALE，即便最新轮询失败也优先 STALE。
4. 最近 60 秒内有成功样本但最新轮询失败，或旧版状态缺少最新轮询成功标记：UNKNOWN；保留历史累计。
5. 最近 60 秒内成功，且最新轮询也成功：HEALTHY；恰好 60 秒仍在窗口内。

失败轮询持久化 `last_poll_ok=false`，保留上次成功时间、采样次数及累计，不写入原始异常、API 正文或来源地址。
完整合法样本才更新 `updated`、计数和 `last_poll_ok=true`；空列表与有效零计数可以成为成功样本。
只有 HEALTHY 的新鲜 API counter 0 标为 current valid zero，表示该样本的计数器确为零，不是测得瞬时速率为零。
其他状态中的旧累计一律标 historical / last known。

归属始终是**按 source IP 估计**，不是精确逐用户计费：动态地址拆桶、CGNAT 合桶、两次轮询间短连接漏采，
采样器重启时丢失内存连接去重信息也可能重复累计；API counter 的重置/持久化取决于真实源。
不要用两位小数显示为 0.00 GB 推断真实字节为零，报告同时显示 API 原始累计字节。
当前已记录生产 9090 不可用，本轮接受“UNKNOWN（数据源未配置/不可访问）”，不创建监听、不新增未认证管理 API，
不把恢复它当作 V2 完成硬门槛。

### 未来获准生产步骤：阶段日志与中断恢复

以下是后续维护约束，**没有执行**。先重读实际生产基线；在私有 0700 备份目录保存凭据/config/订阅及
mode、owner、hash manifest，暂停协作写入。在既有共享凭据锁内记录阶段、旧/新 hash 与私有备份引用，
不记正文/秘密。凭据与配置是两次独立原子替换，不是多文件事务；模式字段本身也不是事务。

| 阶段 | 已发生的变化 / 下一步失败时恢复规则 |
|---|---|
| PREPARED | 两个候选均完成校验，记录经审查 hash；线上尚未改变 |
| CREDENTIALS_REPLACED | 先替换凭据，模式保持 legacy；配置发布/check 失败则恢复原凭据，禁止重启 |
| CONFIG_REPLACED | 配置已替换后重查安装文件；验证或重启前检查失败则恢复凭据与配置，旧进程此时未切换 |
| SERVER_RESTARTED | 仅按获准步骤重启 sing-box，会中断代理连接；分别验证旧路径和新候选路径。若失败，且尚无客户端依赖新身份，才可恢复两文件/check/按批准步骤重启 |
| CLIENTS_DEPEND_ON_AI | 一旦有客户端依赖 AI 身份，回滚时必须保留新旧两套服务身份，直到确认这些客户端切回 |
| SUBSCRIPTIONS_PUBLISHED | 所有前置门槛通过后按原 URL 发布；失败须在同一共享锁内恢复旧完整订阅代和 `subscription_policy.ai_mode=legacy`，仍保留已被依赖的服务 AI 身份 |

每次替换前记录意图与候选 hash，完成后记录阶段；崩溃后以实际文件 hash 配合日志判定哪一步已经发生。
hash 未知或状态歧义时停止后续变更，从私有备份进行本地恢复，不得无条件重启。
订阅目录交换在单次命名空间操作上原子，多个 HTTP 请求仍可跨新旧两代；不能称所有读者的跨请求事务。
同锁恢复 ai_mode 与订阅代也需逐阶段日志，任一替换中断后按实际 hash 修复两者一致性。

### 回滚与激活边界

| 问题 | 恢复范围 |
|---|---|
| 仅仓库变更 | 正常 branch revert，无生产操作 |
| 服务扩展、尚无客户端迁移 | 恢复私有凭据+config，原生 check，获准 sing-box restart，重新验证原路径 |
| 已有客户端使用 AI 身份 | 先恢复订阅 mode+整代内容；保留两套服务身份直至客户端切回确认 |
| 仅订阅故障 | 同锁恢复前代完整目录与 legacy 模式，HTTPS hash 回读；无 Caddy/sing-box 重启 |
| 单个性能变量 | 只恢复该变量及持久化设置，不回滚身份/订阅 |
| status/traffic 工具故障 | 只恢复维护脚本，不改 VPN；守护进程代码激活另行安排 |

用户现定生产顺序只允许重启 sing-box；静态订阅发布不需服务重启，Caddy、AssistHub、VPS、SSH/网络栈不在重启范围。
**替换 traffic.py 不会使已运行的 runcaihub-traffic Python 进程自动加载新代码**；不得默默加入该守护进程重启。
新长期采样实现的激活需要单独范围与批准的维护动作。新 report 可以独立读旧状态并显示 UNKNOWN/STALE，
不需要启动 API；旧采样器没有失败标记，report 对近期旧状态保守给 UNKNOWN。

### 设备验收分别记账

Windows/Mihomo、Mac/Clash Verge、iPhone/Shadowrocket `.conf`、iPhone/Shadowrocket `.conf-safe` 分别记录
客户端版本、网络、下载 hash、导入/启用、规则命中、各 HK/AI 身份认证、出口及实际请求。
本轮四项均未做设备验收，两个 Shadowrocket 变体都不能标实机通过；conf-safe 依赖 UDP，不是保证可用版。
本地原生解析与文本结构校验只证明各自范围；Mihomo fallback 不能推断 Shadowrocket 自动切换。
