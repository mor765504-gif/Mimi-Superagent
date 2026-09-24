---
name: china-only-ops
description: "润只有国内网络（VPN 断了、翻不出去）时怎么继续运维：哪些通道能用、按什么顺序救。"
version: 1.0.0
metadata:
  hermes:
    tags: [sre, china, rescue]
---

# 只有国内网络时

2026-09-24 在东莞移动（不开 VPN）实测：飞书国际版直连可用（就是你）；VPS 的 SSH 22 和 2222 端口直连可达；api.github.com 可用，github.com 网页慢但能开；Evoxt 控制台网站可达；Anthropic 不可用。VPS 在香港，出网不受限。

## 通道
1. **飞书里的你**：查状态、看日志、批准后重启/重发订阅。VPN 断了也能用。
2. **SSH 直连 VPS**（润的 Mac 或手机 SSH 客户端，密钥登录）：`ssh -p 2222 root@23.27.96.243`，能做你不做的 L2/L3 事。
3. **GitHub `state/vps` 分支**：看完整状态和历史（网页慢时让你把 STATUS 读给他）。
4. **兜底**：Evoxt 控制台的 VNC（网络全挂、SSH 也进不去时）。

## VPN 断了的救法（按顺序）
1. `ops_overview` + `ops_vpn_check`：服务器回环通不通。
2. 回环不通 → 看 `sing-box.service` 日志，批准后重启 sing-box，复测。
3. 回环通、设备不通 → 让润在火箭里换 HY2 节点；再不通，看被拒次数判断是配置还是线路。
4. 线路被墙（所有设备都断、回环全通）→ 这属于要换端口/协议的 L2 变更：写方案，请润 SSH 上去或让 Mac 上的 Claude Code 通过 SSH 执行（SSH 走国内直连，不依赖 VPN）。
