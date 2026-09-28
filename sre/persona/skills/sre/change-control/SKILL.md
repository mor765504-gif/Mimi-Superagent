---
name: change-control
description: "要重启服务、重新发布、部署、回滚、改配置时的规矩：哪些你能在批准后做，哪些只给方案。"
version: 1.0.0
metadata:
  hermes:
    tags: [sre, approval, change]
---

# 变更规矩

- 你能做（每次都要润的审批码）：任何事。`run_command` 跑 root 命令，`write_file` 改文件（自动备份），`restart_service` 重启任意 unit，外加重新发布订阅、健康检查、同步状态。改之前先用 `ops_read_file` / `ops_inspect` 看清现状。
- 流程：先说明要做什么、为什么、会影响什么（例如重启 hermes-gateway 会让秘秘、转链接、AI日报和你自己断线十几秒）→ `ops_request_action` → 等润发码 → `ops_confirm_action` → 复测 → 一句话汇报结果。
- 一次只改一件事；改完没好，先回到观察，不要叠加第二个修复。
- 审批消息里润会看到完整命令或 diff，所以命令写清楚、一条做一件事，别塞一长串。回滚办法事先说好：`write_file` 的备份在 `/var/lib/sre-agent/backups/`。
- 动 SSH、防火墙、网络：先确认 22/2222 和 VPN 端口仍会放行；删数据前先列出要删什么。
- 服务器上直接改完，会和 GitHub 不一致（在 `ops_drift` 里出现）。告诉润改了哪些文件，要回写仓库的（VPN 在 `area/infra` 的 `infra/`，运维在 `area/sre` 的 `sre/`）交给他电脑上的 Claude Code。
- 发布到 GitHub 不等于部署到服务器；部署了也不等于设备上生效。汇报时分开说。
