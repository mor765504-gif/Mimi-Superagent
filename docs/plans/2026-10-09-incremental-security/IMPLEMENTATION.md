# AssistHub 增量安全 Implementation Plan

> 执行 Agent：沿用仓库并行工作流。具备 Subagent 时使用独立施工和独立验收；没有时使用 executing-plans 的逐任务方式，不虚报并行。所有复选框初始未完成。

**Goal:** 保留现有代理和主人 root 自由，交付三个有反例测试、可独立发布/回滚的安全补丁包。

**Architecture:** 复用 #249 验收候选、现有 sing-box 配置发布器和 SSH/GitHub 发布链路；仅附加目的地址隔离、业务出口强制和可信发布边界。离线施工与实机切换分开。

**Tech Stack:** Python 标准库/unittest、Bash、现场版本 sing-box、nftables、OpenSSH、现有 systemd/GitHub/SRE。

**Spec:** [DESIGN.md](DESIGN.md)。编排、许可与状态见 [CONTROL.md](CONTROL.md)。

## Global Constraints

- 保留既有节点、凭据、订阅 URL、日常分流、Mac 覆写、Caddy 和 D0.2；不开全机 TUN，不迁移服务器。
- 本轮不部署、不操作生产 key/SSH/防火墙/runner，不推 ops/mimi-deploy，不写 state/vps。
- 未启用新策略时旧行为保持；真实配置不得复制进 fixture。
- 三包独立 worktree/owner，共享文件只允许一个 owner；仅 I0 集成。
- 不从 README/PR 的 PASS 声明推导当前测试通过；验收必须记录本次实际代码和执行环境。

## Review Focus

1. #249 仍有采集失败当空集的路径；必须让模拟 ss 失败触发 UNKNOWN/非零。
2. 新内部地址 guard 与 `_ai_routes` 的严格结构校验、既有 loopback 18081/82/83 接线冲突；增加完整旧配置回归。
3. 域名到内网/宿主公网地址绕回、IPv6、共享 UID、备用代理端口和 DNS 旁路；纳入 S2 反例，不能靠字符串规则证明。
4. CI 可修改脚本却仍能调用 root；S3 必须验证可信入口/签名/路径，不用合法文件名充当安全边界。
5. 网络/密钥切换失联及恢复污染并发配置；部署 gate 要有带外恢复、逐字段回滚与基线冲突拒绝，不能恢复一份过期整机配置。

## C0：一次性开工核对

- [ ] 读取当前 main、准备分支、#249、ops/mimi-deploy、state/vps 的 SHA；核对相关 open PR、脏 worktree 和在途 CI，不取消现有任务。
- [ ] 固定本轮施工基线和路径 owner；main 前进时只按 diff/依赖更新，不 reset/rebase 他人分支。
- [ ] 读取 AGENTS.md、infra/AGENTS.md、docs/architecture/REPOSITORY.md 及相关模块；确认当前生产使用的二进制版本，而不是网上 latest。
- [ ] 建立三条远程分支对应的本地独立 worktree；已存在的 worktree 先检查，不覆盖。
- [ ] 把必需现场输入保持为明确阻塞状态；先启动能在离线环境完成的工作，不要求先购买/登录新服务。

验收 A0：相对基线的 diff 仅属于授权写集；无真实凭据/会话/订阅 URL；不改生产触发入口 `deploy/gha/RUN`；不新增自动部署 workflow。文档准备阶段无需跑产品全量套件。

## S1：接续 #249，修复验收闭环

**依赖：** C0；不依赖 S2/S3。**Owner：** S1。**现成候选：** #249。

**允许路径：** `deploy/gha/agy-remote-control-verify.sh`、`deploy/gha/tests/test_agy_remote_control_verify.py`、`deploy/gha/agy-remote-control-install.sh` 中脱敏输出局部、`deploy/agy/README.md`。#249 的根目录报告仅评审，不把未经核验内容原样纳入 main；可在本目录记录纠正，经 I0 所有。

**接口：** shell 探针退出 0/1/2；探针条目 PASS/FAIL/UNKNOWN；标准验收 receipt 按 CONTROL。继续兼容既有调用方式，不创建第二套常驻探针服务。

### S1.1 采纳前验证

- [ ] 获取 #249 的精确 head 和 diff，在独立临时 worktree 复跑现有 suite，保留真实 stdout/stderr/exit，先检查测试不能调用真实 sudo/生产路径/外部网络。
- [ ] 核对测试 fake 的路径替换与子命令分派确实命中；mock 未命中不能被无条件 exit 0 掩盖。
- [ ] 与 #249 当前 owner 交接后，从相关代码/测试接续；不盲目合并安装器、报告或整个旧分支。

### S1.2 补反例再小修

- [ ] 添加并先运行失败测试：ss 非零/空不可解析输出、pgrep 出错与无匹配区别、root/public IPv4/IPv6/UDP listener、双绑定、必需目录缺失、工作区读取失败、同 UID 不等于 sandbox。
- [ ] 添加脱敏测试：环境含虚假 key、凭据 URL、异常文本、日志中的假 bearer；输出不得包含测试秘密。安装器不再打印完整 Environment。
- [ ] 修复使断言可证明；仅发现并确认无违规时才能 PASS，观察失败报 UNKNOWN。保留实际环境支持的 ss 格式证据，不使用仅适配 fixture 的解析器。
- [ ] 不为通过审计而把 AGY 加入额外管理员/journal 组；审计身份与被审服务身份分离。

运行：`python3 -m unittest discover -s deploy/gha/tests -p 'test_agy_remote_control_verify.py' -v`；`bash -n deploy/gha/agy-remote-control-verify.sh`。先核对测试已存在且实际收集非零。目标是正向通过、反例确实被拒绝，无未解释 skip；本文件不是已通过声明。

**A1：** 重现旧误报，候选在相同反例下非零；真实观测失败不判安全；敏感输出为零。**回滚：** 仅撤销 S1 scoped 提交；不得因此改变生产服务或重新启用已知误报作为发布依据。

## S2：网络加固，不替换传输栈

**依赖：** C0；A1 只依赖到生产验收阶段。**Owner：** S2，内部可分测试与代码，但共享文件单写。

**允许修改：** `infra/scripts/buildconfig.py`、`infra/scripts/infra_validation.py`、`infra/tests/test_v2_transport.py`（先确认当前路径）、`infra/tests/test_policy_compatibility.py`、`infra/tests/test_routing_integration.py`。

**计划新增：** `infra/scripts/security_policy.py`、`infra/scripts/egress_guard.py`、`infra/tests/test_security_policy.py`、`infra/tests/test_egress_guard.py`、`infra/tests/security_netns_check.py`。这些是待施工文件，不是准备阶段已有实现。禁止默认修改 `subs.py`、`routing_policy.py` 或客户机配置；确需改动先由 C0 提供原因并重新分配窄写集。

**接口：**
- `security_policy.apply_security_overlay(current: dict, policy: dict) -> dict`：纯函数，返回候选，不写磁盘/执行命令；policy 使用 DESIGN 的 SecurityPolicyV1；未知字段/冲突布局拒绝。
- `egress_guard.render_guard(policy: dict, binding: dict) -> str`：纯函数，输出只属于 `inet assisthub_security` 的 nftables 候选，绝不执行；binding 使用 DESIGN 的 EgressBindingV1，必须明确单一试点 UID 与精确代理端点，拒绝 root UID、共享 UID 未确认或泛化 all-loopback。
- 发布仍由现有基线锁/原子流程控制，新增策略保持 opt-in；`security-strict-in` 的端口 18084 仅在验证空闲后采用，`KR_SECURE` 需可验证 TLS。没有有效严格上游就不能生成可启用的严格服务绑定。

### S2.1 先固定兼容与目的地址反例

- [ ] 写默认关闭与重复应用的测试，断言原 inbounds/outbounds/路由顺序/凭据值保持，回环 AGY 接线及 `_ai_routes` 校验不受破坏。
- [ ] 写拒绝案例：loopback、RFC1918、link-local、ULA、mapped IPv6、元数据地址、宿主所有自地址、域名解析到受限地址、未知管理身份、泛化管理例外。
- [ ] 实现窄 patch；解析后的地址检查必须与最终拨号关联。HTTP CONNECT 上游重解析存在风险时，验证安全固定解析/拨号方式；无法证明则阻塞该通路，不能靠域名白名单消除结论缺口。
- [ ] 用现场兼容的 sing-box 二进制在合成配置上 `check`；不升级生产版本、不重载生产配置。

### S2.2 出口规则与加密候选

- [ ] 为独立 synthetic UID 写精确代理端点放行/其他出站拒绝的渲染测试；DNS、IPv6、备用代理 18081、环境去除、子进程、既有连接和 UDP/QUIC 均要反例。
- [ ] 实现 scoped guard，拒绝 flush ruleset/默认路由修改/其他表改动。保留 UFW、Docker 与端口跳跃规则逐字节基线。
- [ ] 在无生产凭据的隔离 Linux namespace/虚拟机中执行合成端到端测试；先确认具备显式授予的测试权限。Mac-only 环境列 NOT_RUN，不用测试跳过报完工。
- [ ] 用本地 TLS 代理 fixture 验证正确证书成功、错误/过期证书失败、不允许 insecure、不允许降级到 direct 或非加密 KR_TEST。
- [ ] 真实上游支持性仅由授权只读检查核对；不获得供应商正确 TLS 地址前保持 UPSTREAM_TLS_UNVERIFIED。无需等待该结果才能交付已完成代码。

运行：`python3 -m unittest discover -s infra/tests -p 'test_security_policy.py' -v`，同样运行 `test_egress_guard.py`、`test_policy_compatibility.py`、`test_routing_integration.py` 及实际受影响的 V2 测试。隔离实验调用 `security_netns_check.py` 的参数由实现提供 `--help`，默认禁止生产目标；必须有清理和超时。

**A2：** 旧配置/生成器兼容、策略明确拒绝、候选版本校验、未启用零行为改变。**A3：** 指定身份真实无旁路，代理失效停流，owner 与旧业务不受影响；仅隔离实验通过不能升级成生产通过。

**回滚：** 卸载本包持有的 guard/opt-in 配置，保留被禁用试点处于停用，不自动恢复为可泄漏直连；任何重新启用旧通路需要明确接受风险。回滚前核对基线，现场有并发变更则只回撤自有差异，不能覆盖整份 sing-box/UFW 配置。

## S3：主人与 CI 分权，发布入口保持窄

**依赖：** C0；可与 S2 的离线代码并行。**Owner：** S3。

**计划新增：** `deploy/ci/release_guard.py`、`deploy/ci/release_policy.example.json`、`deploy/ci/tests/test_release_guard.py`、`deploy/ci/owner-control.md`。

**允许候选修改：** `.github/workflows/vps-run.yml` 的后续受控模式接线；`.github/workflows/convergence-tests.yml` 与 `public-extract.yml` 只在与 CI owner 交接后做身份接线。当前不修改真实 runner、GitHub Secrets、分支规则、authorized_keys 或 SSH 配置。

**接口：**
- `validate_release_request(payload: dict, policy: dict, now: int) -> dict`：验证 DESIGN 中 ReleaseApprovalV1；未知动作/字段、过期、目标不匹配、任意 unit/path 一律拒绝。
- 签名验证调用固定 OpenSSH namespace `assisthub-release-v1` 和服务器配置的 allowed_signers；验证失败在解包前结束，不允许模型自报“已批准”。
- 执行器消费规范化数据，必须参数数组调用且 shell=false；nonce/CAS、重复请求回执、只读状态与副作用分开。默认 dry-run，无许可不激活。

### S3.1 离线权限与产物验证

- [ ] 写反例：伪造/过期签名、改 SHA/hash/target/action、重复 nonce、并发重试、命令注入、任意 systemctl、非法安装路径和 branch 名。
- [ ] 写恶意工件测试：穿越路径、绝对路径、软/硬链接、特殊文件、过大条目、解压炸弹；拒绝 root 执行工件中的脚本、unit、安装钩子或动态导入。
- [ ] 实现小入口；服务/路径来自服务器只读策略，不来自 PR。数据签名和产物 hash 两者都验证，不把 GitHub 写权限当主人管理身份。
- [ ] 使用合成签名 key 和 fake 执行器跑通安装/激活/回退/查询的有限流程；保留旧 release 状态、重试 readback、失败原子性。真实 owner key 不进测试。

### S3.2 CI 与管理切换候选

- [ ] 清点普通 CI、Mac 登录身份、发布身份可读资源及 sudo/组权限；只读取状态，不新增权限。不同标签/venv 不算隔离验收。
- [ ] 交付独立 CI 身份与受控发布密钥的安装清单/回退清单；硬件 key 可选，普通 CI 必须无法访问主人认证材料和签名进程。
- [ ] 工作流只做候选接线，保留现行默认行为直到许可切换；产品 PR 若修改工作流，在隔离 runner 审核后运行，不能让待审工作流接触生产 key。
- [ ] 真实 GitHub 分支保护/runner group 支持按账户权限核验；不假设 private repo 可用所有审批功能。不支持时报告并保留发布签名边界，不变公开仓库来解锁功能。
- [ ] SSH 收口另列现场 gate：确认 `ssh.socket`/sshd 的有效监听、替代主人通路、两个独立管理会话和带外恢复。未具备不关闭 22，不变更真实 key。

运行：`python3 -m unittest discover -s deploy/ci/tests -p 'test_release_guard.py' -v`。工作流候选做 YAML/触发范围/权限和 shell 静态检查；行为测试在无生产 key 的隔离执行器完成。

**A4：** 普通 CI 不能生成主人批准，合法文件名/仓库内容不能获取任意 root；负例全部拒绝，合成主人批次一次授权后完成有限流程。**回滚：** 保留 owner 恢复通道，撤销新部署授权/新接线；不自动恢复旧任意 root key，不动旧任务工件和数据。

## I0 与生产 gate

- [ ] I0 按依赖集成 scoped 提交到独立 RC 分支；不将 #249 报告、历史快照或其他产品改动整包搬入。
- [ ] 跑 A0 与受影响的 A1/A2/A4；A3 若未具备环境如实列阻塞。无需把全仓数千测试每包重跑。
- [ ] 两位独立 reviewer 分别看网络/兼容与身份/发布；若无独立执行能力，明确证据范围，不伪造审核。
- [ ] 交付每包 commit、实际命令/退出码、缺口与回滚，汇总 CODE_VERIFIED/RC_READY；生产验收未执行就写 NOT_RUN。

G1：用户批准本轮待审代码发布后，I0 才通过现有集成流程合 main。G2：另获具体试点、窗口、网络/服务变更许可，才运行限域 canary；不得经 push ops/mimi-deploy 偷渡授权。G3：真实设备验证和恢复演练成功后，才能撤旧部署权限或收口公网 SSH。三 gate 不替代用户原有更严格的许可边界。

部署顺序：修验收 → 部署最小目的地址 guard（先验证 owner 路径）→ 单服务严格出口 → 新受控发布身份 → 最后可选关闭公网 SSH。网络变更一次只有一个生产 writer；离线代码无需串行等待。
