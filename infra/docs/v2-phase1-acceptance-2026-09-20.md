# RuncaiHub 单机 V2：仓库阶段验收（2026-09-20）

> 仓库与隔离测试交付；不是生产部署报告。未连接 VPS、未修改线上凭据/配置/订阅、未重启服务。生产阶段等待所有者明确批准。

## 基线、提交与实际变更

起点：`561ccbf63e6b7e0350b477ac75d84fd10be60cdb`，开始施工时远端 main 与之相同；已核对仓库为私有。施工分支 `codex/v2-phase1-20260920`，未 reset、force-push 或覆盖 main。

| 提交 | 内容 | 提交后完整回归 |
|---|---|---|
| `b17831d045ebf3ac7d0f46c7a96d687b9aed5d7e` | A：身份展开、AI auth_user 路由、单锁与候选基线检查 | 70/70 PASS |
| `f247f05e7f58c36edb33537f2f989b1754dc37c2` | B：legacy/V2 订阅、全格式校验、原子发布、可复跑原生检查 | 94/94 PASS |
| C（本报告所在提交） | C：可信巡检、流量状态、运维与回滚文档 | 121/121 PASS |

本报告与 C 代码一同提交；A/B 的固定基线如上，C 的最终完整 SHA 由协调者交付消息及 GitHub 提交记录给出。全量 121 项已在本提交代码版本实际通过；提交后复验结果与远端 SHA 由最终交付消息核对。

- [完整实际 diff](https://github.com/mor765504-gif/assisthub/compare/8b02869939cf27f2293114cf8e8eb7383e2d70e7...5ab57b453ce5e6a828952acb5fd1366e0e8abd6e)（原仓库 `561ccbf...codex/v2-phase1-20260920`；原仓库 2026-09-24 删除，此为本仓库中对应的改写提交）
- [施工分支最终版本](https://github.com/mor765504-gif/assisthub/tree/5ab57b453ce5e6a828952acb5fd1366e0e8abd6e)（原 `codex/v2-phase1-20260920` 分支 HEAD `3cad58f`）

实现、测试与运维文档 diff（不含本验收报告）：

```text
 README.md                           |  24 +-
 docs/architecture.md                |  31 ++-
 docs/complete-handoff-2026-09-20.md |  22 ++
 docs/handoff.md                     |  25 +-
 docs/runbook.md                     |  99 +++++++-
 scripts/buildconfig.py              | 181 ++++++++++++--
 scripts/identity_model.py           |  66 ++++++
 scripts/infra_validation.py         | 231 +++++++++++++++++-
 scripts/install.sh                  |   2 +-
 scripts/status.sh                   | 107 +++++++--
 scripts/subs.py                     | 190 +++++++++------
 scripts/traffic.py                  | 118 ++++++----
 scripts/verify-conf.py              |  30 ++-
 tests/native_v2_check.py            |  77 ++++++
 tests/test_v2_status.py             | 322 +++++++++++++++++++++++++
 tests/test_v2_subscriptions.py      | 457 ++++++++++++++++++++++++++++++++++++
 tests/test_v2_transport.py          | 394 +++++++++++++++++++++++++++++++
 17 files changed, 2213 insertions(+), 163 deletions(-)
```

## 具体行为

A 保留原 HK 身份与非目标配置，在已有 REALITY/HY2 入站追加 AI 身份；AI 内层 UDP 拒绝，TCP 路由至私有元数据选定并与旧入口路由交叉核对的 HTTP outbound，其余 AI 流量拒绝。未知身份、歧义路由或参数漂移拒绝自动迁移。`publish` 唯一持锁，`publish_unlocked` 用于已有外层锁的内部调用；两个输入文件的原始字节 hash 在入口和替换前再次核对。

B 缺省仍为 legacy。V2 的 YAML/TXT/CONF 精确七节点，CONF-SAFE 三节点；AI 组只引用 AI 节点及手动兼容的 TW-AI。规则、DNS、文件名、原订阅标识保留。校验器检查角色凭据、端点、协议、REALITY 参数、TLS、节点/组集合及重复/未知选项。所有用户、所有格式通过后才进行整目录原子交换；失败不逐文件降级。

C 将证书验证、HTTP 状态与应用 JSON 健康分开报告，未认证 REALITY 探测不再被当作用户代理健康。异常连接独立计数并比较相邻时间窗口，不输出原始日志。流量采样明确区分 UNKNOWN/STALE/HEALTHY，非新鲜累计值标 historical / last known；不配置或开放 9090。

## 当前实际验证

| 检查 | 本次证据 | 边界 |
|---|---|---|
| 自动化回归 | A 70；B 94；最终 121/121 PASS | 本机 macOS、合成数据与临时目录，不是 VPS 回归 |
| 测试先行 | A/B/C 均记录新增测试先失败、修正后通过；最终新增 73 项用例 | 失败轮次未当作验收 PASS |
| diff / Python compile | PASS | 指定代码基线 |
| ShellCheck 0.11.0 | install.sh/status.sh PASS | 不等于实际 Linux 服务健康 |
| Gitleaks 8.30.1 | 工作目录与 Git 历史扫描 PASS | 扫描不是绝对无泄漏保证；另做授权 URL 范围检查 |
| 授权 URL 范围 | 八个 URL、两个标识仅存在于原授权登记文件；该文件逐字节未变 | 不复制 URL/标识到本报告或日志 |
| sing-box 1.14.0 | 合成 legacy/V2 服务端配置原生 check PASS | 本地 Darwin 构建，非 VPS 配置/认证/出口验证 |
| Mihomo 1.19.29 | 两用户 × legacy/V2，四个空数据目录原生 -t PASS，7019 条本地规则 | 无远程 provider/GeoSite 依赖；非实机导入/请求验收 |
| 独立审查 | A 修复后 PASS；B PASS；C 与全分支集成审查 PASS，无 P1/P2 阻断项 | 代码审查不替代部署验收 |

原生校验可复跑：

```sh
PYTHONPATH=scripts:tests python3 -m unittest discover -s tests -v
python3 -m compileall -q scripts tests
git diff --check
shellcheck scripts/install.sh scripts/status.sh
gitleaks dir --redact .
gitleaks git --redact .
python3 tests/native_v2_check.py --sing-box /absolute/path/to/sing-box --mihomo /absolute/path/to/mihomo
```

PATH 上 OpenSSL 必须真实支持 X25519 DER；本次使用 3.6.2，未以系统 LibreSSL 或 mock 替代密码学配对。原生 helper 只执行 `check`/`-t`，不启动代理服务，测试凭据仅在临时目录内生成和清理。下载的 sing-box、ShellCheck 资产已核对官方发布 SHA-256。

## 审查发现与修复

- A 初版按 UUID 文本去重，无法识别带横线/不带横线及其他受支持等价身份。审查复现了配置能通过原生 check 但有效认证身份重复的问题；已按固定版本的实际 UUID 解析/派生语义去重，保留原字符串并新增回归。
- 共享凭据校验补上 `subscription_policy.ai_mode` 的容器、类型和枚举检查。
- B 补齐 IPv6 URI authority 尾缀、重复字段/未知选项、身份 URI 编码及畸形输入错误脱敏回归。

## 未执行与生产门槛

下列均 **UNTESTED / 未完成**，没有用历史成功或静态解析替代：

- VPS 当前版本、配置、真实台湾 outbound、Linux 原子交换及原生候选验证。
- 新旧身份真实认证、两用户 AI REALITY/HY2 台湾出口、AI UDP 无 HK/DIRECT 泄漏。
- Mac 实际加载/规则命中/业务连接；iPhone Shadowrocket 两变体导入启用、出口、持续连接和上传；第二用户设备验收。
- 正式八文件发布及原 URL HTTPS 回读；观察期；任何性能 A/B 和性能改善。
- 9090 数据源接通；旧入口退役。

本轮未配置或开放管理 API。没有生产性能参数修改，没有性能收益结论。TXT 的历史 SS URI 不含可移植的 TCP-only 开关；旧 SS 入站的实际 TCP 限制必须在生产基线中核实。共享 flock 只约束合作写入者；凭据、配置、运行服务与订阅不是跨资源事务。

## 计划中的生产变更与重启

获批后先只读确认主机、版本、支持的路由布局及台湾上游，创建私有完整备份与 hash/权限清单。私有候选中新增每用户 AI UUID/HY2 password，保持原 HK、REALITY/TLS、监听、DNS、Caddy、AssistHub 与旧入口。

服务器扩展期间模式保持 legacy；候选检查和白名单 diff 通过后，按明确批准的维护步骤仅重启 `sing-box`，会中断现有代理连接。先验证旧路径与新 AI 路径，再做私有 Mac 和真实 iPhone 候选验收，最后切换 `ai_mode=v2` 并原子发布原 URL 的八文件、逐设备验证。

静态订阅发布无需重启 sing-box/Caddy/AssistHub。更新 traffic.py 不会重载已运行的 Python 采样进程；若未来要启用新的守护采样逻辑，需要另行安排 `runcaihub-traffic` 的维护动作，不能悄悄加入本次“只重启 sing-box”的步骤。

## 完整回滚路径

1. **当前仅仓库阶段**：保留 main，撤销施工分支提交可用正常 Git revert；无需操作生产。
2. **凭据已替换、配置未成功替换**：持同一锁核对阶段记录与实际 hash，恢复原凭据；不重启。若配置也已替换而重启前检查失败，恢复两者并重新校验。
3. **服务器扩展后、尚无新身份客户端**：恢复本次私有备份的凭据和配置，运行目标服务器 sing-box check，经批准重启 sing-box，验证旧路径及同机业务。
4. **已有客户端依赖 AI 身份**：先恢复旧订阅分发及 legacy 模式，服务器保留两类身份；设备确认切回旧配置后才撤新身份。
5. **订阅问题**：持同一写锁恢复上一完整目录代际及对应 ai_mode；核对权限/hash，HTTPS 回读。仅此操作不重启代理或 Caddy。
6. **性能回退**：只恢复此次单变量及其持久化设置，不联动回退身份和订阅。
7. **巡检脚本问题**：只恢复维护脚本，保留 VPN；运行中采样守护进程的代码启用另行处理。

私有阶段记录至少区分 PREPARED、CREDENTIALS_REPLACED、CONFIG_REPLACED、SERVER_RESTARTED、CLIENTS_DEPEND_ON_AI、SUBSCRIPTIONS_PUBLISHED。中断后以文件实际 hash 和备份清单判断；不明状态停止后续修改，禁止盲目重启。详细操作边界见 [runbook 的 V2 小节](runbook.md)。

仍是一台 VPS：两种传输、IPv4/IPv6 共用主机，AI 共用同一台湾上游，不提供单主机故障级独立容灾。旧入口继续保留，退役另行授权。

## 核对过的上游依据

- [sing-box route/auth_user](https://sing-box.sagernet.org/configuration/route/rule/)
- [sing-box Hysteria2 inbound](https://sing-box.sagernet.org/configuration/inbound/hysteria2/)
- [固定 VLESS 用户注册实现](https://github.com/SagerNet/sing-vmess/blob/3aed155119a1/vless/service.go)
- [Mihomo 策略组字段](https://wiki.metacubex.one/en/config/proxy-groups/)
- [curl TLS 与 write-out 文档](https://curl.se/docs/manpage.html)
