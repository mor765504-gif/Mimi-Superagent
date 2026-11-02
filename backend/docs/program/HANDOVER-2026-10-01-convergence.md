# 交接：2026-10-01 收敛工程 → 本地接手

写于 2026-10-01 20:40 +08（云端会话）。云端会话没有 SSH，只有 `state/vps` 只读镜像和 GitHub Actions `vps-run` 部署通道；以下凡需主机操作的步骤由本地执行。

## 1. 现在在哪

| 项 | 状态 |
|---|---|
| 代码 | 分支 `claude/fervent-dirac-pdv3fw`，HEAD `7c2aec0`；PR [#134](https://github.com/mor765504-gif/assisthub/pull/134) → main，**未合并**（main 仍 `2e5fda1`） |
| CI | `convergence-tests` 在该分支 run #2–#5 绿；本地非 root 跑 `.github/scripts/run_required_tests.py`：1513 / 1489 pass / 24 OPTIONAL skip / 0 fail |
| 生产 | 2026-10-01 20:28 +08 经 `vps-run` run 36861918444 部署：Lean `current` → `779492620b06-convergence`（上一版 `8600c41e4bec-closeout`），schema 16 不变 |
| 已验证 | Core ping ok；core/drain/mail-watch/share-intake/网关 active；`tools/list`=35（mirror `state/deploy/core-tools.txt` verdict same）；usage bridge v2 运行成功，5 个 Hermes profile + school 均已 baseline；sre collector 新版运行 |
| **回归** | `assisthub-school.service` **failed/failed**（mirror 20:39 仍是）。原因：unit `Requires=assisthub-core`，部署脚本为快照停 Core 时被连带停止，脚本没再启动它 |
| 用户验收 | 未做任何真实 Lark 验收 |

完整包内容与测试见 [交付记录](../evidence/2026-10-01-convergence-delivery.md)；包状态表见 [CONTROL](../plans/2026-10-01-convergence/CONTROL.md)。

## 2. 用户已做的决定（2026-10-01，直接执行，不必再问）

1. 挂起三个订阅写工具 `record_subscription` / `record_subscription_observation` / `manage_subscription_reminder` —— **已部署**。
2. 其余 Hermes profile 与 school 的用量从现在开始计（baseline）—— **已部署**。
3. 影子链按顺序停用：健康行 → `/v1/secretary/brief` 读者 → timer / worker —— **未执行**（见 §3.3）。
4. 私人邮件 provider “先保持现状” —— 未改。注意：现状**不是** OpenRouter，见 §3.4。
5. 部署：用户要求直接部署（已做）；PR 由用户审核合并。

## 3. 待办（按顺序）

### 3.1 恢复学习窗口（最优先）

```sh
journalctl -u assisthub-school --since "2026-10-01 20:27" --no-pager | tail -40   # 先看原因
systemctl reset-failed assisthub-school
systemctl start assisthub-school
systemctl is-active assisthub-school          # 期望 active
journalctl -u assisthub-school --since "-2 min" --no-pager | tail -20   # 看 Lark 连接
```

若启动失败：先看是否与 Core 重启后的 broker socket / ACL 有关（closeout 记录过 `assisthub-school-acl.sh` 与 mask 问题）；不要改 Core 数据。之后请修 `deploy/gha/convergence.sh`：在“restart consumers”与 rollback 里加 `systemctl start assisthub-school`（云端未能提交此修正）。

### 3.2 PR #134

审核后合并到 main。合并后 mirror 里 `assisthub-usage-hermes.service`、`assisthub-usage-school.*`、`sre/state/{collect,publish}.py` 的 DIFFERENT / not in main 会消失。合并不等于部署（已部署的就是这个分支的内容）。

### 3.3 影子链停用（用户已批准顺序，执行前再确认一次读者）

部署时观测：近 14 天 `assisthub-api` 日志里 `/v1/secretary/brief` 0 次（**该接口是否写访问日志未知**，0 不等于无人用）；三条健康行 active；近 7 天入队 27 / 结果 26。

建议步骤：
```sh
# a. 确认读者：看 attendance API 是否记录请求；必要时临时加日志或查调用方配置
grep -rn "secretary/brief" /opt /etc 2>/dev/null | grep -v releases | head
# b. 健康行（与 WhatsApp 相同机制）
psql <ops 库> -c "update ops_components set desired_state='disabled', desired_reason='convergence 2026-10-01 user decision' where component_id in ('shadow-discovery','shadow-workers','strategy-discovery');"
# c. 停新入队，再停 worker（保留 unit 与数据，不删除）
systemctl disable --now assisthub-shadow-discovery.timer assisthub-strategy-discovery.timer
# 等队列排空或确认可暂停后：
systemctl disable --now assisthub-shadow-worker@1 assisthub-shadow-worker@2
# d. 观察：Core overview 中三项应变 grey/desired_disabled；api 的 brief 仍可用（background_intelligence 可能为空）
```
注意：`intelligence-production` release 树**不在范围**——`assisthub-api` 仍从 `c768b34d`/`4f2c3112` 运行。删除 unit/代码是另一项决定（未批准）。

### 3.4 私人邮件 provider —— 需要用户再确认

部署时实测（仅主机名）：mail watcher 与 share-intake 读 `/etc/runcaihub/secrets/attendance-deepseek.env`，`DEEPSEEK_BASE_URL` 主机 **`api.deepseek.com`（DeepSeek 官方 API）**；default profile 的 delegation 子代理 `provider: deepseek`（Hermes 内置 DeepSeek 端点）；五个主 profile 才是 OpenRouter。用户说“保持现状也就是 OpenRouter”，与事实不符——请向用户说明后再决定是否改。未改任何配置。

## 4. 回滚

- Lean：`ln -sfn /opt/assisthub-lean/releases/8600c41e4bec-closeout /opt/assisthub-lean/current.new && mv -T ...current.new ...current`，重启 core / drain / mail-watch / share-intake / 网关，**并 start assisthub-school**。
- 备份：`/root/runcaihub-backups/convergence-20261001T1228Z/`（`counters.json` 旧格式、usage unit、sre state、previous-release）；Core 快照 `/var/lib/assisthub-core/backups/pre-convergence-20261001T1228Z`（schema 未变，一般无需恢复数据）。
- usage：新 v2 `counters.json` 旧代码不可读——回滚代码时同时恢复备份的 `counters.json`，并 `systemctl disable --now assisthub-usage-school.timer`。
- 订阅写工具：若要恢复，把三个名字加回 `core/assisthub_core/tools/__init__.py` 的 `ALLOWED_TOOLS` 与 `core/tests/test_tool_allowlist.py`。

## 5. 仍未覆盖

- 七天测量基线未开始；`unknown_cost_calls` 仍按行计；OpenRouter DeepSeek 价格仍 estimated。
- C5 对账未接线（未改早报 prompt），切换门槛未验证。
- C4 邮件阶段已上线：部署时待处理的邮件会各做一次完整提取；`reanalyze` CLI 无 unit，须以 `assisthub` 用户及同样 env 运行。
- 24 个 OPTIONAL 测试（需真实 Hermes / 私有材料）未跑。
- 主机磁盘 86%（Core `host` degraded）。

## 6. 部署通道说明（如需再用）

`ops/mimi-deploy` 分支被 push 时，`vps-run` 上传 HEAD tarball，以 root 执行 `deploy/gha/$(cat deploy/gha/RUN).sh`。不要 force push；在 `ops/mimi-deploy` 现 HEAD `7794926` 之上快进。
