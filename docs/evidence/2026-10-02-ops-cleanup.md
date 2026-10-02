# 2026-10-01 晚 – 10-02 运维收尾记录

本地 Claude Code 会话接手 [收敛工程交接](../program/HANDOVER-2026-10-01-convergence.md) 后，在生产机 hk-vps-01（103.69.128.18）上做的全部变更。每项都经用户在会话中批准。私有值（密钥、DSN 密码）不在本文。

## 1. 交接四项

| 项 | 结果 | 时间 (+08) |
|---|---|---|
| 学习窗口 `assisthub-school` | 收敛部署停 Core 时被 `Requires=` 连带停止、退出码 1 → `reset-failed` + `start`，Lark 重连。`deploy/gha/convergence.sh` 已补启动（#135） | 10-01 20:49 |
| PR #134 | 合并，`409ef3e` | 10-01 |
| 影子链 | 读者核查：`assisthub-api` 访问日志不记路径、Caddy 无访问日志，"0 次调用"无依据；仓库与主机内未找到 `/v1/secretary/brief` 的程序调用方（Core 只调 `/v1/attendance` 与 `/health`）。用户决定直接停：`ops_components` 三行 `disabled`，`assisthub-{shadow,strategy}-discovery.timer` 与 `assisthub-shadow-worker@{1,2}` `disable --now`（worker 停前均 idle）。unit、代码、队列（1 条 pending）保留。brief 接口仍返回完整字段 | 10-01 20:52 |
| 私人邮件 provider | 改走 OpenRouter `deepseek/deepseek-v4-flash`（#135，release `159d4592afb1-mail-openrouter`）；Hermes default profile `delegation` 改 `provider: openrouter` 同模型，网关重启 | 10-01 20:55 / 21:03 |

## 2. Moodle 采集器（迁机遗留，五天未进 Core）

- 现象：2026-09-26 16:11Z 起容器日志持续 `moodle_spool_append_failed EACCES mkdir '/spool/moodle'`；drain 显示 moodle `queued 0` 只是因为没有东西写入。
- 原因：迁机时容器 `moodle-collector` 不是由 `compose.yaml` 创建，缺 `group_add: 984`；`/etc/runcaihub/secrets/neon-app.env` 的 DB 主机仍是旧机 `172.17.0.1`（旧容器靠手工传 `172.18.0.1` 运行）。9-30 收尾只构建了 `closeout-6a136fa` 镜像，没有重建容器。
- 处理：`neon-app.env` 主机改 `172.18.0.1`（备份 `.bak-pghost-20261001`，现役只有 Moodle 读它）；`docker compose up -d` 建 `assisthub-moodle`（closeout 镜像、`group_add [984]`）。
- 坑：每换一次容器，`/data/profile/Singleton{Lock,Socket,Cookie}` 会留着上个容器的锁，Chromium 拒绝启动。重建顺序固定为：`docker stop` → 删这三个文件 → `docker compose up -d`。
- 内存：10-01 18:05 旧容器在 1g 上限被 OOM 杀（连续运行数天后）；新容器空闲约 490M、同步峰值约 670M。10-02 上限改 `1536m`（本 PR，`compose.yaml` 备份 `.bak-mem-20261002`）。
- 验证：首次同步 9 门课 / 24 作业，考勤监视 ok（5 目标，第 10 周），spool 写入后被 drain 取走，无 EACCES。
- 旧容器 `moodle-collector`（已停、`restart=no`）与镜像 `pre-closeout-6a136fa` 暂留作回滚；10-02 11:20 新容器已稳定运行近 1 小时（healthy、0 次重启、无 OOM、峰值约 730M / 1.5G），按用户决定删除。

## 3. 磁盘 86% → 45%

| 动作 | 释放 |
|---|---|
| `docker builder prune -af` | 约 2.1G |
| 删镜像 `moodle-collector:before-titles-387f458cf0179310`、`runcaihub-warp:proxy-mode-backup` | 约 1.1G |
| journald `SystemMaxUse=200M`（`/etc/systemd/journald.conf.d/size.conf`），721M → 196M | 约 0.5G |
| 删 `/root/.cache/pip`、`/root/assisthub-closeout-check-*`、`/root/v15stage` | 约 0.23G |
| 废弃微信 PoC：删容器 `woc-wechat-poc`、镜像（4.6G）、`/opt/woc-poc`（含微信登录态）。删除前确认无 unit / cron / Caddy 依赖 | 约 5.8G |

WARP 删除后（§4）为 56%，可用 14G。10-02 11:20 按用户决定再删除 `/var/backups/assisthub-migration`（3.3G，09-26 迁机时旧 Evoxt 主机的快照；删除前确认无任何 unit / 脚本引用；旧主机已停用，这是它的最后一份状态副本）和旧 Moodle 容器、镜像，降到 45%，可用 17G。

## 4. 移除 WARP

- 依据：`runcaihub-netlog` 09-27 至 10-01 每日 `kr_p50` 约 560–590ms、`warp_p50` 约 610–630ms，urltest（容差 150ms）始终选直连；近 7 天 sing-box 日志无经 WARP 出站；10-01 起 WARP 采样全部失败。
- sing-box：删 `WARP`、`KR_DIAL` 出站，`KR_TEST` 去掉 `detour`（直连）。`sing-box check` 通过后重启（无热加载，现有连接断开数秒）。备份 `config.json.pre-warp-removal-20261002`。重启后节点回环自测四项全 ok，AI 节点出口 KR 0.58s。
- 删除容器 `runcaihub-warp`、镜像、`/var/lib/runcaihub-warp`；40001 端口与对应 nft 规则随容器消失。
- 代码（本 PR）：`netlog` 去掉 `kr_warp` 采样与 `warp_*` 报表列；SRE `ops_netlog` 描述与 `vpn-subscription` skill 改读法；runbook 改为"韩国上游只走直连"；删除 `infra/warp/`。三个已部署文件覆盖前与 main 逐字一致。SRE MCP 工具描述在下次 Hermes 网关重启后生效。
- 后果：韩国上游坏了不再有自动兜底。

## 5. 当前运行面（10-02 10:25 +08）

运行中的容器只剩 `assisthub-moodle`（旧 `moodle-collector` 已于 10-02 11:20 删除）。Core、drain、mail-watch、share-intake、school、Hermes 网关、assisthub-api、sing-box 均 active；`systemctl --failed` 为空。Lean `current` → `159d4592afb1-mail-openrouter`。

## 6. 仍未做

- 七天用量基线、价格核实（DeepSeek / OpenRouter 仍 estimated）、C5 早报对账接线、真实 Lark 验收、24 个 OPTIONAL 测试——见交接文档 §5。
- 影子链 unit / 代码删除、`intelligence-production` release 树退役：未批准。
