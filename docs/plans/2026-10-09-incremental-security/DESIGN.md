# AssistHub 增量安全设计

## 1. 保留与非目标

保留 sing-box、REALITY/HY2、现有 HK/AI 身份、韩国出口用途、Clash/Shadowrocket 分流、订阅 URL、Caddy 既有业务、HostHatch、GitHub 与现有 SRE。主人独立 SSH 管理会话保留完整 root 能力，不增加逐条 shell 命令审批。

本轮不迁机器、不更换 IP、不引入新的 VPN 控制平台或全机 TUN，不重建 Mac 配置，不顺便升级 sing-box，不清理旧账户/节点。WireGuard、Tailscale、Cloudflare 等不列为前置依赖。现有公开 VPN 端点仍需可达，因此本轮不声称完整源站匿名或抵抗宿主机提供商。

## 2. 证据与边界

以下是已读代码/镜像，不是本轮部署结果：

- main 的 `deploy/gha/agy-remote-control-verify.sh` 仍有固定成功退出；#249 已提供三态修复和测试候选，须接续而非重复制造。
- `state/vpn/sing-box.json` 的 18081 按指定域名走 KR，其余 direct；18082/18083 各自路由 KR。环境代理不等于强制出口。
- 同一镜像的 KR_TEST 为 HTTP CONNECT，未配置 TLS。只能说这一段没有配置 TLS，不能把它当作 HTTPS 明文泄露已经发生。目标 HTTPS、代理认证及 DNS 分开评估。
- 宿主 IPv4/IPv6 仍有公网默认路由。回环监听减少直接公网暴露，但代理进程可代表已认证用户发起本机连接，因此必须测目的地址隔离。
- `vps-run.yml` 在自托管 Mac 登录身份运行，以部署 key 执行远端 root shell。地理位置在 Mac 不等于得到主人授权；runner 标签不等于权限边界。
- `infra/clients/README.md` 说明本机完整覆写没有全量导出；测试 fixture 不得替代真实配置。

来源固定入口：[main](https://github.com/mor765504-gif/assisthub/tree/cabc17e3d85e3dd3a1f1513999365227bde7e91f)、[镜像](https://github.com/mor765504-gif/assisthub/tree/8d382a823439ff4d438345a6f1aca9ee9f8679f4)、[#249](https://github.com/mor765504-gif/assisthub/pull/249)。C0 开工重新读取相关文件，不自动把较旧镜像更新到最新时间。

## 3. 固定不变量

1. 默认未启用安全附加策略时，既有配置/路由/订阅输出语义保持；不生成或轮换真实密钥。
2. 只对明确的业务身份实施严格出站。owner root、普通日常上网、现有 HK 路由不被整体改成韩国出口。
3. 普通代理身份及严格业务入口拒绝访问本机、私网、链路本地、元数据、宿主公网自地址和明示内部资源。管理例外只能绑定独立认证身份及精确目标端口，不以 u1/用户名或客户端 IP 代替管理授权。
4. 检查最终连接地址，不只检查原始 URL。IPv4/IPv6、IPv4-mapped IPv6、域名解析到内部地址、宿主公网地址绕回、上游重解析均在验收内。无法证明解析/连接一致时明确保留缺口，禁止宣称 SSRF 全覆盖。
5. 严格业务只有批准的代理/IPC 路径，不允许随意访问所有 loopback。18081 的 direct 能力不能成为旁路；DNS 和继承环境/子进程也不能旁路。
6. 故障时该业务失败并报错，不自动 direct，不回退不满足策略的上游。owner 恢复通道不依赖同一出口。
7. 新 nftables 策略拥有独立表/链，不 flush ruleset，不接管 UFW/Docker/HY2 NAT，不把普通 INPUT established 放行照搬成受限业务 WAN 豁免。
8. 共享 UID 不能假装按服务隔离。生产目标须确认 unit、UID、子进程与套接字归属；必要时采用独立 UID 或限定 netns，不能未经许可把同 UID 的 AGY 推理和 Remote Control 一起限流。
9. root 发布入口不执行仓库可修改的 shell、安装钩子、任意 systemctl 或任意路径；校验 hash 只能证明完整性，不能代替主人授权。
10. 采集失败、权限不足、缺少必需依赖、证据陈旧不得报 PASS；原始环境、会话和敏感日志不得进入 Git/Actions 输出。

## 4. 三个设计单元

### S1：复用并修补验收

以 #249 的实现为候选。保留它有效的故障注入，但检查是否仍把 `ss/pgrep` 失败当空集、把缺少生产目录当正常、将工作目录等同沙箱、用非精确 remote 字符串证明 Git 身份、用整段环境或错误文本输出泄密。

探针内部可保留 PASS/FAIL/UNKNOWN；退出码 0=必需项全通过，1=确定失败，2=必需项无法证明。总控标准回执把 1/2 都映射 FAIL，并区分根因类别。记录隔离等级是信息项，不得自动增加一项“安全已通过”。历史审计是否必需应按目标定义，不能为了缺旧日志而无限阻塞无关网络检查。

### S2：纯候选生成和强制出口

新增窄的策略补丁模块，复用 `buildconfig.py` 的基线锁、校验、原子发布模式。旧 `_ai_routes` 对规则结构有约束，必须一起更新兼容性测试；不能为了接纳新规则放宽到任意 auth_user/route 结构。

策略数据契约固定为 SecurityPolicyV1：`version`=1、`enabled` 为 bool、`protected_inbounds` 为字符串数组、`blocked_cidrs` 为规范 CIDR 数组、`host_addresses` 为规范单地址数组、`management_exceptions` 为精确例外数组、`strict` 为 null 或严格入口描述。例外仅接受 `inbound/auth_user/destination_ip/port/network`，network 固定 tcp；不接受通配用户、域名目的地或端口范围。strict 仅接受 `listen_ip/listen_port/inbound_tag/outbound_tag`，监听必须回环且 tag 已核验；不包含真实凭据。缺字段、额外字段、重复/冲突条目一律拒绝。关闭策略仍校验结构，返回不改变 current 的副本。

EgressBindingV1 固定字段：`version`=1、`uid` 为非零整数、`uid_scope_confirmed` 必须 true、`proxy_endpoints` 和 `internal_endpoints` 为精确 `{ip,port,protocol}` 数组，protocol 仅 tcp/udp，IP 不接受域名/网段/通配地址。内部例外为空是正常默认，不准自动加入 18081、DNS 或所有 loopback。真实绑定由主机可信配置提供，模型参数不能选择 UID 或新增内部例外。

可选严格入口建议使用新 tag `security-strict-in`、回环端口 18084；这只是保留编号，启用前必须查冲突，冲突则 BLOCKED，不偷占或自动换端口。严格出口目标必须是已验证加密的候选，例如 `KR_SECURE`，不得默认为 KR_TEST。默认不启用、不改变 18081/18082/18083。

`KR_SECURE` 优先复用现有供应商提供且证书可验证的 HTTPS CONNECT 端点。当前官方文档已有 1.15 字段，实施必须依据现场确切版本，仅使用该版本支持的字段。若现有上游不支持加密，本包仍可完成本地模拟与策略代码；真实严格出口状态为 UPSTREAM_TLS_UNVERIFIED，不擅自采购或替换现有线路，不加 insecure=true。

内核出口规则首先在隔离 Linux 和合成服务 UID 上证明。首选独立 UID 下的 nftables 约束；实际服务 UID 共享时，C0 先选择独立服务身份或限定命名空间并冻结最小影响，不用修改宿主默认路由解决。使用 netns 时本机代理不再自动共享 localhost，桥接的精确接口和端口必须进入设计和测试。

### S3：管理配对与窄发布

保留现有 SSH 主人会话；可选硬件密钥是增强而非购买前提。普通 CI 需隔离身份/工作区/凭据；依赖 Python venv、临时 HOME、另一个 runner 标签并不足以隔离同 UID 私钥。

新发布 key 绑定服务器拥有的 forced-command 验证入口，关闭 forwarding/PTY，不允许把 SSH_ORIGINAL_COMMAND 当 shell 执行。上层仍使用 GitHub 产物和既有 release 布局。默认流程先生成候选，主人可一次批准一个固定发布批次；不得要求主人每条 root 命令审批，也不默认让模型或普通 runner代替主人签批。

批准记录 ReleaseApprovalV1 为纯数据：version=1、target_ref、commit_sha、artifact_sha256、actions、service_ids、expires_at、nonce。动作只接受 install/activate/rollback/status；service_ids 与安装根由服务器只读策略映射，不能由输入指定任意 unit/path。带副作用的批次需要独立主人授权签名并绑定精确产物；nonce 持久化防重放，同一批次重试只返回已有回执。

使用 OpenSSH 签名能力时固定 namespace `assisthub-release-v1`、allowed_signers 与主人公钥由服务器可信安装；签名 key 不在普通 CI 可访问身份中。安装阶段拒绝路径穿越、符号链接/硬链接逃逸、特殊文件、解压膨胀；解包和应用代码不以 root 执行。root 仅进行白名单元数据/指针/服务操作，不加载工件自带 unit、sudoers、钩子或脚本。

公网 SSH 收口是末尾可选切换，不是本轮默认动作。替代管理通路、ssh.socket 有效监听、双会话验证、带外恢复和回滚定时器未验证前不关闭 22。仅把 SSH 改绑 localhost 不能证明只有 Mac 可达，因为代理身份可能绕回。

## 5. 验证与停止

离线安全属性和可用性一起验收；真实断流、证书、设备入口、服务隔离、恢复操作另列 live gate。Mac 上未运行的 nftables/Linux 测试写 NOT_RUN，不能以 mock 或 skip 抵充。生产 canary 的试点服务、窗口、观测阈值、回滚范围由 C0 依据现场基线提交主人，不凭单次回环延迟编造 SLA。

新增付费资源默认 0。未解析的必要现场输入：UPSTREAM_TLS_UNVERIFIED、TARGET_IDENTITY_UNBOUND、OWNER_RECOVERY_UNVERIFIED、RUNNER_POLICY_UNVERIFIED。它们仅阻塞各自生产节点，不阻塞三包离线施工。

## 6. 实际查阅的外部依据

- [sing-box HTTP outbound](https://sing-box.sagernet.org/configuration/outbound/http/)：HTTP CONNECT、Basic 认证和可选 TLS；注意 1.15 新字段。
- [sing-box route rule](https://sing-box.sagernet.org/configuration/route/rule/)：inbound/auth_user/IP 目的地址匹配；最终解析行为仍需版本级测试。
- [sing-box TLS](https://sing-box.sagernet.org/configuration/shared/tls/)：证书/主机名验证及 insecure 的语义。
- [GitHub secure use](https://github.com/github/docs/blob/main/content/actions/reference/security/secure-use.md)：持久自托管 runner 不提供干净临时隔离保证。
- [OpenSSH ssh-keygen](https://man.openbsd.org/ssh-keygen)：文件签名、namespace 与 allowed_signers；用 verify 而不是 check-novalidate 证明授权。
- [OpenSSH sshd](https://man.openbsd.org/sshd)：authorized_keys 的命令与转发约束。
- [nftables 手册](https://netfilter.org/projects/nftables/manpage.html)：规则、身份匹配与独立表的实现依据。
- [GitHub runner reference](https://docs.github.com/en/actions/reference/runners/self-hosted-runners)：runner 通信和生命周期边界。

这些文档支持技术选择，不证明本仓库已实现或实机已通过。
