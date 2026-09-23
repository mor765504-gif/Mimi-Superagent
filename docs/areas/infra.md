# 板块：网络基础设施（RuncaiHub VPN）

冻结基线 `freeze/2026-09-23` = `febb55b`。本板块分支 `area/infra`，本地 worktree `.worktrees/infra`。
负责路径：`infra/`。更严格的规则见 `infra/AGENTS.md`：仓库整理不触发 VPS 或 Mac 操作，私钥、UUID、完整订阅 URL 不进 Git。

## 已实现功能（按 `infra/README.md`、`infra/docs/production-state.md` 的记录）

- 两人自用的香港落地机。入口：8445/TCP 是 sing-box VLESS/REALITY，HK 和 AI 用不同身份，AI 走韩国上游（2026-09-23 21:32 起替换已失效的台湾上游）；443/UDP 是 Hysteria2；8444/TCP 是旧 SS2022，作为 AI 线路（现为韩国）的手动回退保留；80/443 由 Caddy 承载 AssistHub、订阅和证书。
- V2 按角色区分的订阅共 8 份，已发布。基础订阅用离线 GFW 快照分流，末尾是 `MATCH,DIRECT`；u1 Mac 另有持久覆写，末尾是 `MATCH,HK`。VPN 健康和遥测状态可信化。
- **本分支新增（2026-09-23）**：Lark 国际版强制走 HK。larksuite.com 有 ICP 备案，会被 geosite:cn 当成国内域名，但它的服务在新加坡和日本。做法是在订阅主机规则之后、GFW 快照之前插入 `DOMAIN-KEYWORD,larksuite`，国内飞书（feishu.cn、larkoffice.com）仍走 DIRECT。基础规则数 7,019 → 7,020。

## 本次对账：独立仓库与 monorepo 的分叉

- monorepo 在 2026-09-22 带历史导入了 `runcaihub-infra`，内容对应独立仓库的 `ab2ac88`（09-21）。导入时从历史里移除了私有订阅登记文档，因此提交哈希被改写；之后 monorepo 又单独改了测试 fixture 和文档（f662149、15dbb9e、c8154e2）。
- 导入之后，独立仓库 `main` 又收到 2 个提交：`feea348`（强制 HK）和 `410720a`（发布记录）。本分支已用 `git am --directory=infra` 原样移植，保留作者和日期，对应 `5c53127` 和 `e088bc0`。两个提交内容已检查，不含私密信息。
- 独立仓库仍在接收提交，以后还会分叉。下一轮要定下唯一事实源（见 program 板块的待批事项）。

## 运行状态

`docs/SERVER_STATE.md`（2026-09-23）记录 `runcaihub-healthcheck` 为 **failed**，尚未调查。设备端状态以 `infra/docs/production-state.md` 为准：u2 实际设备和 Shadowrocket 待验收；Hysteria2 外部路径曾失败，未确认修复。本次未访问 VPS。

## 工作记录

独立仓库时期：routing 发布、凭据初始化加固、V2 订阅和身份、健康遥测（09-19 至 09-21）。进 monorepo：#8（导入）、#7（VPS 地址更新为 23.27.96.243）。本分支：Lark 强制 HK（从独立仓库 09-23 移植）。

## 验证（本次实际执行）

用 Python 3.11 跑 `unittest discover -s tests`：`test_routing_policy` 12/12 通过，包含新增的 Lark 用例。`test_policy_compatibility`、`test_routing_integration`、`test_v2_subscriptions` 需要带 X25519 DER 支持的真 OpenSSL，本机只有 LibreSSL，跑不了。未移植的基线在本机同样跑不了，所以不是这次改动造成的。这三项要在 VPS 或装有 OpenSSL 3 的机器上补跑。

## 2026-09-23 夜间同步

- 独立仓库 `runcaihub-infra` 的 `410720a..f59ec11`（韩国上游、Lark CDN、iPhone/u2 验证记录）已按补丁同步进 `infra/`；`docs/subscriptions-private.md` 含完整订阅链接，照旧不进 monorepo。
- `runcaihub-healthcheck` 改为仓库管理（`infra/templates/`），检查 Caddy、sing-box、443/8444/8445 TCP、443 UDP 和韩国上游出口；站点与探测文件名在服务器 `/etc/runcaihub/health/healthcheck.env`，韩国上游凭据在 `/etc/runcaihub/secrets/kr-proxy.env`（均 root 0600，不进 Git）。
- share-intake 抓 chatgpt.com 的代理已从台湾改为韩国上游（旧值备份 `share-intake.env.bak-tw-*`）；`tw-proxy.env` 保留未删。
- 两份 infra 副本（独立仓库 / monorepo）的唯一事实源仍待决定，见索引待批准第 4 项。
