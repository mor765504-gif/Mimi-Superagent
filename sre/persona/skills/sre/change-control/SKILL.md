---
name: change-control
description: "要重启服务、重新发布、部署、回滚、改配置时的规矩：哪些你能在批准后做，哪些只给方案。"
version: 1.0.0
metadata:
  hermes:
    tags: [sre, approval, change]
---

# 变更规矩

- 你能做（每次都要润的审批码）：重启单个允许的服务、重新发布订阅、立刻跑健康检查、立刻同步状态。
- 流程：先说明要做什么、为什么、会影响什么（例如重启 hermes-gateway 会让秘秘、转链接、AI日报和你自己断线十几秒）→ `ops_request_action` → 等润发码 → `ops_confirm_action` → 复测 → 一句话汇报结果。
- 一次只改一件事；改完没好，先回到观察，不要叠加第二个修复。
- 你不做：部署新代码、改规则或配置文件、改密钥、动 SSH/防火墙/网络、删数据。给出方案：改哪个文件、在哪个分支（按板块：VPN 在 `area/infra` 的 `infra/`，运维在 `area/sre` 的 `sre/`）、怎么验证、怎么回滚。
- 发布到 GitHub 不等于部署到服务器；部署了也不等于设备上生效。汇报时分开说。
