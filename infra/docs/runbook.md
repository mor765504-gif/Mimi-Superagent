# 当前运维手册

先读 [生产状态](production-state.md)，以其中的时间、组件和客户端范围为准。本页只保留当前操作边界；9 月 19 日及 V2 迁移的执行过程保存在 [历史索引](history/README.md)。本次仓库整理未执行本页的服务器操作。

## 分开处理仓库与生产

GitHub 分支/文档整理、VPS checkout 同步、工具安装、服务配置变更、订阅发布、客户端更新分别处理。仓库已有 V2 status/traffic，但服务器只记录最小四模块更新；不能将 `git pull && scripts/install.sh` 当作纯文档同步。

未来同步 VPS 前，先核对 checkout 的当前分支、HEAD、未提交变更，以及已安装模块、凭据 schema、订阅 mode 和实际运行配置。不自动 reset、clean、覆盖工作区或运行生成器。当前 `main` 的维护状态不证明远端 checkout 已切换。

## 日常体检

获准访问 VPS 后，可先读取 systemd 状态、监听、日志、配置元数据及工具版本，避免输出密钥、完整订阅 URL 或原始业务数据。已有 `runcaihub-status` 的输出必须结合安装版本解释：旧脚本的进程 active、HTTP 200、未认证 REALITY 目标检查或过滤后零异常都不足以证明端到端健康。

`runcaihub-traffic` 已于 2026-09-26 停用（`systemctl disable --now`）：它依赖的 sing-box 9090 统计接口从未开启，服务每 5 秒报一次“连接被拒绝”刷日志，统计一直是旧数据。网络表现和按网段统计的客户端数据改看 `runcaihub-netlog report`。旧统计不能用来决定用户限速、流量配额或判断线路故障。新版巡检/统计的代码契约见 [V2 仓库验收记录](v2-phase1-acceptance-2026-09-20.md)，部署须单独处理。

## 安全生成与发布

正式订阅已是 V2，保留 `subscription_policy.ai_mode=v2` 和现有 AI 身份；不为“清理仓库”重新发布。原 URL 与密钥不因文档维护而改变。

维护入口位于 `/usr/local/bin/runcaihub-*`，实现位于 `/usr/local/lib/runcaihub/`。当前 V2 四模块更新不表示所有 wrapper/校验器已一致升级，实际使用前核对安装版本。不要运行 `/root` 历史生成器或 V2 前的构建器，否则可能丢弃已在用的 AI 身份。

凭据 `/root/.runcaihub-cred.json`、配置 `/etc/sing-box/config.json`、订阅 `/srv/runcaihub-subscriptions/` 的备份都保留在服务器私有空间。`genkeys` 仅用于无凭据的新初始化，不能用于日常增删用户或修复现有身份。

后续修改服务配置时，使用已审查的 V2 构建器与当前输入基线，先生成候选、通过目标 sing-box 版本 check，再按独立批准的加载和回滚步骤执行。候选不通过不覆盖原文件；文件替换不等于运行服务已加载。

后续发布订阅时，读取真实凭据及服务配置基线，持有同一个共享锁，生成并验证两用户四格式，在交换前复核输入未变，然后做整目录原子交换。仅订阅发布不需要重启 sing-box/Caddy。发布后核对 HTTPS 正文/hash，再在目标客户端真正刷新、确认缓存、合并覆写、启用与命中。

不支持原子目录交换则停止，不退化为逐文件覆盖。锁文件不删除；共享锁只约束协作工具。凭据、配置、运行中进程与订阅不是跨资源事务，必须保持备份和逐步验收。

## 加一个用户

按 V2 身份模型另行审查：同时考虑 HK/AI 认证身份、订阅标识、IPv6、服务路由和旧路径兼容。禁止照抄旧版仅编辑 `users` 后连续生成/重启的流程。当前两用户与旧入口继续保留，新增用户不是本次整理内容。

## 停掉一个用户

分开处理订阅访问撤销、节点认证撤销及已建立连接。删 URL 不会撤销已下载凭据。先识别所有 HK/AI/旧入口依赖，再设计配置加载和验收；不得因删除历史分支而删除服务器身份。

## 排错

### 五层验证流程

| 层 | 要记录的内容 | 避免的误判 |
|---|---|---|
| 配置下载 | 实际 URL 对应正文、TLS 校验、hash及时间；秘密不进报告 | HTTP 200 不证明拿到正确配置 |
| 导入与启用 | 设备、版本、订阅、持久覆写、实际已启用配置 | 下载成功不等于已生效 |
| 规则资源 | 基础规则与覆写后的 provider、加载数量、缓存和错误 | u1 的大陆 provider 不应自动判为误用旧 GFW 配置 |
| 规则与节点命中 | 精确目标、规则、组、选中节点，必要时以源端口关联 | 单次手选成功不证明正常规则路径 |
| 实际请求 | 入口认证、出口、目标 TLS/HTTP、业务链路 | 302/401/trace 不是完整业务验收 |

u1 Mac 的最终默认为 `MATCH,HK`；基础订阅仍为 DIRECT。发现不同末尾规则时先核对所处层与覆写，不自动视为回退或故障。Monash/Okta 保留现有 HK 规则；完整登录是否成功仍要设备侧确认。

HY2 的服务器回环探针通过不能覆盖大陆设备到 VPS 的外部失败。记录网络、时间、用户和 IPv4/IPv6 后逐层定位，不由“慢”“TLS 失败”或未知探测日志直接断言封锁及其原因。

Shadowrocket 要核对包含规则的配置、实际选择和出口；TXT 只有节点。`.conf-safe` 的名称不保证可用，Mihomo fallback 的结论不外推到它的 select 组。

## 证书

Caddy 承担现有 HTTPS 与证书路径。检查实际证书有效期、续期日志与可信 TLS 请求；保持验证开启，不用 `-k` 掩盖证书问题。本次不改变 TCP 443、80、域名、IP 或签发方式。

## 网络表现日志

`runcaihub-netlog.timer` 每 5 分钟采样一次，写入 `/var/log/runcaihub/netlog/<日期>.jsonl`，每次写入时删除 7 天前的文件。每条记录包含：

- 韩国 AI 上游（sing-box 出站 `KR_TEST`）的 ping 延迟与丢包，以及经它访问 Cloudflare trace 的连接、TLS、首字节、总耗时；
- 同一请求从香港直连的耗时，作为对照；
- 最近 5 分钟 sing-box 按入站/身份统计的连接数，以及按类别统计的错误数（`mux_eof`、`reality_invalid`、`ss_replay`、`ss_probe`、`kr_upstream`、`direct_timeout` 等）。
- 客户端 → 香港这一段：当前 REALITY（8445）连接（SS 8444 已关闭）的 TCP 重传字节比例和 RTT，按端口统计，也按客户端 /16 网段（打码）统计。计数覆盖每条连接存活至今的全部时间；HY2 走 UDP，这里看不到。报表中的 `cl_retr%`、`cl_rtt` 两列就是 8445 的这两项。

上游凭据只在采样时从 `/etc/sing-box/config.json` 读取，经 stdin 交给 curl，不写入日志也不出现在进程参数里。

```bash
runcaihub-netlog report        # 最近 24 小时，按小时汇总
runcaihub-netlog report 168    # 最近 7 天
```

`kr_p50/kr_p95` 明显高于平时，或 `ping_ms` 与 `loss%` 同步上升时，问题在香港到韩国上游这一段；`hk_p50` 同时变高，问题在 VPS 本身或香港出口。安装后需手动 `systemctl enable --now runcaihub-netlog.timer` 才开始采样。

## WARP 中转（香港 → 韩国上游）

VPS 到韩国上游（KT 线路）默认经 HE 绕美国，RTT 约 190ms。2026-09-26 起，这一段经 Cloudflare WARP 走：

- 容器 `runcaihub-warp`：官方客户端，隧道模式（只支持 MASQUE，不能改用 WireGuard），容器内由 microsocks 在 40001 提供 SOCKS5，构建文件在 `infra/warp/`。2026-09-27 实测，隧道模式走内核 TCP 栈，每次请求比代理模式（WARP 自带用户态栈）快约 40%，与直连基本持平。登记数据在持久卷 `/var/lib/runcaihub-warp`，端口只开放在 `127.0.0.1:40001`，内存上限 300MB，`--restart unless-stopped`。
- sing-box：`KR_TEST` 的 `detour` 指向 urltest 组 `KR_DIAL = [direct, WARP]`，`tolerance: 150`。测速地址就是上游代理本身（`http://<上游IP>:<端口>/`）。sing-box 按顺序优先直连，只有直连不通或比 WARP 慢 150ms 以上才切 WARP，所以 WARP 是纯备用。迁到 HostHatch（2026-09-27）后，香港到上游直连 91ms，不再绕美国。生成器 `update_config` 干跑与该配置一致。
- 效果：AI 节点回环自测从约 1.0 秒降到约 0.55 秒。`runcaihub-netlog report` 的 `warp_p50` 与 `kr_p50` 分别是经 WARP 和直连的耗时，`warp_fail` 升高说明 WARP 掉线。

重建容器：

```bash
docker build -t runcaihub-warp infra/warp
docker rm -f runcaihub-warp
docker run -d --name runcaihub-warp --restart unless-stopped --memory 300m \
  --cap-add NET_ADMIN --device /dev/net/tun --sysctl net.ipv6.conf.all.disable_ipv6=0 \
  -v /var/lib/runcaihub-warp:/var/lib/cloudflare-warp -p 127.0.0.1:40001:40001 runcaihub-warp
```

**上游代理换 IP 时**，旧 IP 同时出现在 sing-box 的 `KR_TEST.server`、`KR_DIAL.url`，以及 `/etc/assisthub-core/share-intake.env`、`/etc/runcaihub/secrets/kr-proxy.env` 中。先备份，再用 `grep -rl <旧IP> /etc` 找出全部位置并一并替换，然后 `sing-box check`，最后重启 `sing-box` 和 `assisthub-share-intake`。

## 防封与主机加固（2026-09-27）

- **REALITY 伪装目标**：`www.cathaypacific.com`。选择依据：大陆能直连（从广东移动实测握手成功）、TLS 1.3 + h2、离 VPS 不到 1ms、不是常见 REALITY 目标。`www.hkjc.com`、`telegram.org` 在大陆被阻断，不能用。更换目标要同时改凭据文件 `reality.server_name`、sing-box 的 `tls.server_name` 与 `handshake.server`，以及 `subs.py` / `infra_validation.py` 的 `REALITY_SNI`，所有客户端都要刷新订阅。
- **HY2 混淆**：v2 的 HY2 使用 Salamander，密码存在凭据文件 `hy2_obfs`（不进 Git）。`buildconfig` 要求 `hy2-in.obfs` 与凭据一致。开启或更换密码后，未刷新订阅的客户端 HY2 会全部断开。legacy 回滚格式不带混淆，回滚前要先去掉 `hy2-in.obfs`。
- **端口跳跃**：`runcaihub-hy2-hop.service` 加载 `/etc/runcaihub/hy2-hop.nft`，把 UDP 20000–40000 重定向到 443。ufw 看到的是重定向后的 443，无需另开端口。
- **主机**：SSH 只允许密钥（`/etc/ssh/sshd_config.d/01-hosthatch.conf`，root 为 `prohibit-password`）；ufw 开启，只放行 22、80、443/tcp、443/udp、8445；`/etc/sysctl.d/60-runcaihub-net.conf` 把 `rmem_max`/`wmem_max` 调到 16MB 供 QUIC 使用；sing-box 日志级别为 `warn`，不再逐条记录客户端 IP（netlog 只统计 ERROR 行，不受影响）。
- **ufw 与 Docker → 宿主 Postgres**：`moodle-collector` 容器（网络 `moodle_default` 172.18.0.0/16）要连宿主机 `172.18.0.1:5432`。ufw 默认拒绝入站，会把这条流量也拦住（日志 `[UFW BLOCK] IN=br-… DPT=5432`）。2026-09-27 到 09-29 考勤 watcher 和 Moodle 全量同步都因此失败。放行规则是 `ufw allow in on <moodle_default 的网桥名> from 172.18.0.0/16 to 172.18.0.1 port 5432 proto tcp`，网桥名用 `docker network inspect moodle_default -f '{{.Id}}'` 的前 12 位拼成 `br-<id>`。重建这个 Docker 网络后，要按新的网桥名重新加这条规则。
- **数据库备份目录**：`assisthub-pg-backup.service` 要求 `/var/backups/assisthub` 事先存在，否则以 226/NAMESPACE 失败。新主机上安装 `deploy/tmpfiles.d/assisthub-pg-backup.conf` 到 `/etc/tmpfiles.d/`，然后运行 `systemd-tmpfiles --create assisthub-pg-backup.conf`。
- **尚未完成**：自有域名（`runcaihub.com` 在 Cloudflare）接订阅，使订阅不依赖代理 IP；备用节点；“客户端连接归零”告警。见 `docs/plans/2026-09-26-anti-block-hardening.md`。

## 应急：SSH 都进不去

如另行获准维护且 SSH 不可达，使用 HostHatch 控制面板的 VNC 继续只读诊断（SSH 只接受密钥，VNC 控制台可用 root 密码）。不自动重装、恢复快照、改防火墙、路由、netplan 或重启 VPS。

## 回滚

最新发布备份位置与作用见 [V2 部署记录](deployment-v2-2026-09-20.md)“正式发布”章节；不得直接拿更早备份覆盖后来的有效状态。

只回滚订阅时，核对备份的输入身份、mode、hash、权限及同文件系统交换条件，采用受控整代恢复并回读；不重启代理。已经有设备使用新 AI 身份时，即使恢复 legacy 订阅，也保留服务端新身份直到依赖解除。

服务配置回滚、进程加载与客户端覆写恢复各自审批、备份和验证。仓库文档回退不等于生产回退，不执行 force push 代替服务恢复。

## 本地离线回归

在完整仓库及所需依赖可用的隔离环境中，功能修改可按以下入口复验：

```bash
python3 scripts/infra_validation.py --check-dependencies
python3 -m unittest discover -s tests -v
node --check clients/clash-verge-hk-default.js
node tests/test_clash_verge_hk_default.cjs
git diff --check
```

完整发布另需真实目标版本的 sing-box/Mihomo 校验、秘密扫描及目标设备请求。本轮仅文档整理，历史 121 项回归结果仍属于原执行日期，不能当作本轮重新运行。无代码变化可用 V2 基线与提交的 blob/tree 比对证明，但该比对不替代未来功能修改测试。
