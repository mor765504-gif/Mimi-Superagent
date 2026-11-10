# 仓库遗留清理与待决事项

来源：[2026-09-23 冻结时的待批准清单](../history/guidance-20261111/original/docs/areas/README.md)。2026-09-23 的仓库整合按润的决定（“assisthub 是总控”）处理了其中与整合直接相关的项。

## 已处理（2026-09-23 仓库整合）

| 事项 | 处理 |
|---|---|
| infra 的唯一事实源 | 定为 `assisthub/infra/`。`runcaihub-infra` 设为只读归档；它 main 上的最后内容（`198ffee`）已同步进 `infra/`。2026-09-24 用户确认后删除该仓库 |
| `assisthub-attendance` PR #1 | 关闭并注明代码已在 monorepo 的 `attendance/`；仓库设为只读归档；2026-09-24 用户确认后删除该仓库 |
| 独立仓库说明 | 两个独立仓库的 README 顶部加了“已并入 assisthub”的说明 |

## 仍待决（按需处理，不阻塞施工）

1. **删除已合并的旧远端分支**（`feat/* fix/* docs/* lean/* chore/* cleanup/*`）。全部都能从 main 找回；删除前再核对一次 head 是否仍在 main 中。
2. **本地 `runcaihub` B0 仓库**（无远端，41 个文件不在 GitHub 上）：是否作为 `archive/*` 标签推上来。推送前先做一次密钥扫描。
3. **旧独立仓库的本地 checkout**（`~/Documents/Codex/assisthub-attendance{,-rt,-spool}`、`runcaihub-deploy`）：都已推送且干净，可以删除；`runcaihub-deploy` 要等 VPS 部署源切换后再删。
4. **VPS 上 infra 的部署源**：从 `runcaihub-infra` 的 checkout 切到 `assisthub` 的 `infra/`。这是部署动作，需要单独执行和验证。
5. **`docs/history/` 里的旧交叉引用**：部分历史文档互相引用的相对链接在搬迁后可能失效。只在确实需要查阅时顺手修，不专门批量修。
