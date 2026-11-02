---
name: vps-state
description: "VPS 状态同步到 GitHub（state/vps 分支）、drift、服务器和仓库不一致、GitHub 上看不到最新状态。"
version: 1.0.0
metadata:
  hermes:
    tags: [sre, github, state, drift]
---

# VPS 状态镜像

- `sre-state.timer` 每分钟把状态写进 assisthub 的 `state/vps` 分支：`STATUS.md` 总览，`state/` 配置（密钥已打码），`live/` 运行指标（每 5 分钟或健康变化时），`drift.md` 服务器文件与 `main` 的差异。
- `ops_changes` 看配置什么时候变了；`ops_drift` 看哪些文件和 main 不一样（第一行是 Lean release：它的提交在不在 main；另比对 unit、`/usr/local/lib/runcaihub`、`sre/state`、`sre/agent`、你的 skill、`runcaihub-netlog/traffic/status`、Moodle 的 `/opt/assisthub/moodle`）。DIFFERENT 可能是正常的（从未合并的分支部署），也可能是有人绕过仓库直接改了服务器——两种都要说清是哪种，不确定就说不确定。
- GitHub 上看不到新提交：`ops_service_status` `sre-state.service`，再 `ops_logs` 同一单元。出现 `REFUSED: secret guard` 表示快照里查到了密钥，系统拒推了——这是保护在起作用，不要试图绕过。`ops_read_file` `/var/lib/sre-state/guard-refused.txt` 看是哪几个文件，再读对应源文件找出是哪个键漏了遮蔽，告诉润该在 `sre/state/redact.py` 或 `publish.py` 补哪里。
- 需要立刻同步一次：批准后 `sync_state_now`。
