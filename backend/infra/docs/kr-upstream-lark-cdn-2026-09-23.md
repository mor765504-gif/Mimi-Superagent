# AI 上游换韩国 + Lark CDN 细化（2026-09-23）

发布时间：2026-09-23 21:32:20 HKT。范围：VPS 已安装模块、sing-box 出站、正式订阅、u1 Mac Clash Verge。仓库分支 `feat/kr-upstream-lark-rules`。

## 1. 台湾上游 → 韩国上游

原台湾住宅上游失效。当晚 21:08 起在 VPS 上改动（未经仓库，本次补录）：

| 层 | 改动 |
|---|---|
| sing-box `/etc/sing-box/config.json`（21:08） | 出站改为 `KR_TEST`（http，`102.134.42.8:50100`，认证只在服务器私有配置）；旧入站 `tw-test-in` 更名 `kr-test-in`；两用户 AI 身份 TCP 与 8444 入站都路由到 `KR_TEST` |
| 已安装模块（21:11） | `subs.py`、`buildconfig.py`、`infra_validation.py` 中 `TW-AI`/`tw-test-in`/`tw_password` 更名为 `KR-AI`/`kr-test-in`/`kr_password`，说明文字 Taiwan → Korea；无其他逻辑改动 |
| 订阅 | 节点名 `TW-AI` → `KR-AI`，端口 8444 与 SS2022 凭据不变 |

仓库收录：把上述三个模块逐字收回 `scripts/`（与 VPS 已安装版本 diff 为空后再叠加第 2 节改动）；测试夹具同步更名。冻结的旧版逐字节基线测试保留，新增 `frozen_taiwan_render` 把旧渲染器输出中的名称映射到新名称，其余字节仍须一致。

systemd 的 `EnvironmentFile=/etc/runcaihub/secrets/tw-proxy.env` 文件名未改，属历史命名。

## 2. Lark 规则细化

上午的 `DOMAIN-KEYWORD,larksuite` 覆盖 larksuite.com、larksuitecdn.com、larksuiteimg.com 及 ttdns 别名。对照 v2fly `lark-global`/`bytedance` 列表与离线 GFW 快照，发现字节海外专用 CDN（v2fly 标注 `@!cn`）中：

- `byteoversea.com`、`ibytedtos.com`：已在 GFW 快照 → HK，无需改动；
- `ibyteimg.com`、`byteoversea.net`：不在快照，基础订阅（u2、Shadowrocket）会落到 `MATCH,DIRECT`/`FINAL,DIRECT`。

`HK_RULES` 增加 `DOMAIN-SUFFIX,ibyteimg.com`、`DOMAIN-SUFFIX,byteoversea.net`，基础规则 7,020 → 7,022。飞书大陆域名（feishu.cn、feishucdn.com、larkoffice.com、lark.cn）和大陆共用的 bytegecko.com、bytedance.com 仍不强制，新增测试固定这一边界。

u1 实时连接采样（改动前约 45 秒）中 Lark 业务域名全部是 `*.larksuite.com`，已命中 HK；bytegecko、mssdk.bytedance.com、zijieapi.com 走 cn_domain DIRECT，属于大陆共用 CDN/SDK，维持不变。

## 验证

| 层 | 结果 |
|---|---|
| 离线回归 | VPS 临时 clone（Python 3.12.3）`unittest discover` 124 项 OK；`git diff --check` 通过；HK-default JS 测试 PASS |
| 安装前比对 | 仓库 `scripts/` 与 VPS 已安装模块：`buildconfig.py`、`infra_validation.py`、`routing_policy.py`、`identity_model.py` 无差异；`subs.py` 只差新增的两条规则及注释 |
| 安装 | 只替换 `subs.py`（644 root:root）；未重启任何服务 |
| 发布 | `runcaihub-subs` → "all users and formats validated; subscription directory atomically published" |
| 发布差异 | 与发布前备份相比：6 个带规则文件各只多两行，2 个 `.txt` 无变化 |
| u1 刷新 | 原链接拉取的新 YAML 写入订阅缓存；运行配置在 larksuite 规则后插入同样两行，Mihomo v1.19.29 `-t` 通过，热重载 204 |
| u1 命中 | 运行规则 7,029 条：larksuite 第 37 条，ibyteimg 第 38 条，byteoversea.net 第 39 条，cn_domain 第 7026 条，`MATCH,HK` 第 7028 条 |
| u1 请求 | open.larksuite.com 200 / HK；sf16-sg.larksuitecdn.com 200 / HK；*.ibyteimg.com 经 VPS u1 身份进入（测试主机名 NXDOMAIN，仅证明路由）；www.feishu.cn、www.baidu.com 200 / cn_domain DIRECT |
| AI 出口 | chatgpt.com、claude.ai `cdn-cgi/trace` 均 `loc=KR`，链路 AI → AI-AUTO → AI-REALITY-V4 |

## u2 与 Shadowrocket 订阅验证（21:41–21:46）

没有操作 u2 设备或 iPhone。验证的是它们会拉到的正式文件，以及用 u2 凭据走通的服务器路径。

| 项 | 结果 |
|---|---|
| u2 四份正式文件 | yaml/conf/txt 七节点、conf-safe 三节点，均含 `KR-AI`、无 `TW-AI`；yaml/conf/conf-safe 各 7,022 条规则，第 33–35 条为三条强制 HK，末尾 `MATCH,DIRECT`/`FINAL,DIRECT` |
| Shadowrocket 组 | `.conf`：`HK = select, HK-REALITY-V4, HK-REALITY-V6, HK-HY2`，`AI = select, AI-REALITY-V4, AI-REALITY-V6, AI-HY2, KR-AI`；`.conf-safe`：`HK = select, HK-HY2`，`AI = select, AI-HY2, KR-AI` |
| u2 yaml 实跑 | Mac 上临时 Mihomo v1.19.29（无 TUN，绑定 en0，仅回环端口），`-t` 通过 |
| 节点延迟 | HK-REALITY-V4 403 ms、HK-HY2 204 ms、AI-REALITY-V4 1700 ms、AI-HY2 1145 ms、KR-AI 1812 ms；两个 V6 节点失败，因为本机网络没有全局 IPv6，不代表服务端故障 |
| 出口 | AI 组选 AI-AUTO 或 KR-AI 时，chatgpt.com、claude.ai 均 `loc=KR` |
| 分流 | VPS 日志：open.larksuite.com、sf16-sg.larksuitecdn.com、www.google.com 经 `[u2]`（HK）；chatgpt.com、claude.ai 经 `[u2-ai]`；www.feishu.cn 为 `Match → DIRECT` |

附带发现：HK-HY2 与 AI-HY2 从本机外部网络可用，与此前"HY2 外部失败"的记录不同，但只是一次观测。

实际设备情况（sing-box 日志推断）：u2 当天有 `u2`/`u2-ai` 流量，说明在用 V2 订阅，但 `u2-ai` 最后一次使用在 20:13，早于换韩国。8444 入口的来源 `113.84.33.109` 同时出现 `u1` 身份流量，属于 u1 的另一台设备（推测是 iPhone Shadowrocket）；换韩国后该入口仍有成功连接，因为凭据和端口没变。

## iPhone Shadowrocket 更新后（21:42–21:46，VPS 日志）

用户在 iPhone 上手动更新了订阅。之后来自 `113.84.33.109` 的 AI 流量改走 `u1-ai`（AI-REALITY）身份：ab.chatgpt.com、ios.chat.openai.com、ws.chatgpt.com、oaiusercontent.com 共 7 条，全部经 `KR_TEST` 出站；同一时段没有 8444 入口连接。能用 AI-REALITY 说明加载的是 `.conf`（`.conf-safe` 没有 REALITY）。当天各设备都有零散的 REALITY `processed invalid connection`（Mac 77 次、iPhone 49 次，约 35 s 超时），更新前后分布相同，未视为本次问题。iPhone 的 Lark 流量本时段未出现，其分流没有实测。

## 凭据 ai_outbound 修正（2026-09-24 16:33）

9 月 23 日切换韩国时，sing-box 出站已改名 `KR_TEST`，但 `/root/.runcaihub-cred.json` 的 `transport.ai_outbound` 仍为 `TW_TEST`。订阅生成不读取该字段，所以订阅不受影响；但 `runcaihub-buildconfig`（加用户等场景）干跑会失败：`AI outbound must be an existing HTTP CONNECT outbound`。

在凭据锁内备份到 `/root/runcaihub-backups/cred-kr-20260924-163322/`，只把该字段改为 `KR_TEST`（权限 600 root:root 不变，其余字段与原文件一致）。复核：`update_config` 干跑结果与现行 sing-box 配置完全相同，未写配置、未重启；用新凭据渲染的 8 份订阅与线上逐字节一致。

## IPv6 入口现状（2026-09-24 观测）

9 月 23 日全天成功认证的连接全部来自 IPv4。IPv6 只有 4 次来自 `240e:47e…`（电信移动网络）的尝试，都以 REALITY `processed invalid connection` 约 35 s 超时告终。服务器侧已排除：v6 的 8445/443/8444 放行，ICMPv6 packet-too-big 放行，MTU 1500，服务器 IPv6 出站正常。原因在大陆到该前缀的 v6 路径，服务器侧无法修复。因此各用户独立 IPv6 的入口隔离目前没有实际作用，所有用户共用 `23.27.96.243`。

## 旧仓库副本清理（2026-09-24 16:40）

`runcaihub-infra` 已归档并入本仓库 `infra/`。核对结果：旧仓库 main 的文件树与 `infra/` 只有预期差异（README/AGENTS 措辞、本文件新增章节、测试改用固定副本；私有订阅登记表按设计不进 Git，链接可由服务器凭据中的 `sub_tag` 还原）。之后清理了：

- Mac 上 5 个旧 clone（均无未推送提交、stash 或未跟踪/忽略文件）移入废纸篓；
- assisthub 本地残留的 `infra-standalone/*` 远端引用（7 个）；
- VPS `/opt/runcaihub-infra`（没有 systemd、cron、脚本或 Caddy 引用），先打包备份到 `/root/runcaihub-backups/opt-runcaihub-infra-20260924-164003.tar.gz` 再删除。sing-box、caddy 保持 active。

GitHub 上的归档仓库当时保留；2026-09-24 用户确认后自行删除了 `runcaihub-infra` 与 `assisthub-attendance` 两个归档仓库。删除前逐分支逐文件比对：attendance 三个分支 119 个文件全部在本仓库（仅 README 多出归档说明）；infra 除私有订阅登记表（按设计不进 Git）外，代码、测试与最终文档都在，两份冻结测试基线与原 `561ccbf`、`9ca7191` 的 `subs.py` 逐字节一致。

## 未完成

- u2 设备本机尚未手动更新订阅；若其 AI 组记住了对 `TW-AI` 的手动选择，需改选 `KR-AI` 或 AI-AUTO。
- iPhone 的 Lark 分流未实测（规则已在文件中）。
- 韩国上游的长期稳定性与 AI 业务完整验收（对话、上传）未做。
- VPS checkout `/opt/runcaihub-infra` 已于 21:36 由 `8408436` 快进到 `3a893bf`（PR #1 合并提交）；`scripts/` 下五个模块与 `/usr/local/lib/runcaihub` 逐一 `cmp` 一致。

## 回滚

VPS 私有备份：`/root/runcaihub-backups/lark-cdn-20260923-213220/`（发布前订阅目录与三个旧模块）。u1 本地备份为 Clash Verge 数据目录下 `*.before-lark-cdn-20260923-213240`。韩国上游切换本身没有发现 VPS 侧备份；sing-box 配置旧备份只有 9 月 19 日之前的版本。
