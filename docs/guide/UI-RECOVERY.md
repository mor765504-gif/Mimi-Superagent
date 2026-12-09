# 隔离宿主异常重启 / Isolated host abrupt recovery

2026-11-04 · Tested source `6f909a7471c0add9be307967e50212f318c82ba0`.

原 dualhost 的异常重启失败来自隔离 UI 工厂的工坊控制 socket：`WorkshopCandidate → UI26ControlService` 拒绝遗留 `control/c.sock`。该路径使用 `Store + CoreServiceHost`，没有运行 CoreServer socket 回收代码。因此，这条旧失败不能当作生产 CoreServer 恢复缺陷的证据。原 FAIL 与下游 SKIP 保留。

The recorded dualhost failure came from the isolated workshop control socket, not CoreServer's socket recovery path. The factory uses Store + CoreServiceHost. Earlier FAIL/SKIP receipts remain unchanged and do not establish a production CoreServer defect.

修复仅在持有原 P5 独占 writer lock 后，检查该私有目录中确切 socket 的类型、属主和 inode。仅明确连接拒绝时回收；活跃服务、普通文件、符号链接、未知错误及探测期间替换均拒绝且保留。启动失败会释放已获得的 Store、控制服务和原生协议替身资源。通用控制服务及 CoreServer 策略保持原样。

The isolated candidate reclaims only its exact stale socket while holding the existing exclusive writer lock. Live listeners, unsafe nodes, uncertain probe errors and replaced nodes remain refused. Startup failures release acquired resources. Generic control-service and CoreServer policies are unchanged.

总控实际复跑15项定向生命周期/可移植性检查，通过；随后实际执行：创建任务及重复请求 → 完成及重复回执 → 旧版本冲突 → SIGKILL 自己启动的宿主进程组并确认消失 → 同状态目录重启 → 旧 cookie 返回401 → 唯一任务和持久回执读回 → Chrome 打开保留任务详情 → 正常退出和完整清理。全部通过。

The coordinator reran15 focused checks and the real bounded journey: create/replay, complete/replay, stale-version rejection, SIGKILL of the owned host group, same-state restart, old-cookie401, retained task/receipts, Chrome task-details interaction, and graceful cleanup. All passed.

新测试助手只依赖本仓及 Python 标准库，不再加载旧工作目录。运行：

The helper is self-contained in this repository and no longer loads a previous checkout:

```sh
PYTHONPATH=backend:backend/core:frontend:frontend/tests/integration/ui26 python -B -m unittest discover -s frontend/tests/integration/ui26 -p 'test_abrupt*.py'
python -B frontend/tests/integration/ui26/abrupt_journey.py
```

使用具备原项目测试依赖的 Python、支持 WebSocket/fetch 的 Node 和本地 Chrome；可通过 `UI26_PYTHON`、`UI26_NODE`、`CHROME_BIN` 指定。`UI26_EVIDENCE_DIR` 指向独立证据目录；默认创建 `.local`。`UI26_STOP_FILE` 可指定当前任务的停止标志。浏览器使用独立临时 profile 和进程组，禁用背景联网与域名访问；这不是产品网络策略或抓包证明。

Use the existing project test prerequisites. Executables and evidence/stop paths can be selected through the variables above. Chrome uses a separate temporary profile and owned process group; test isolation is not a product network-policy or packet-capture claim.

**边界 / Scope:** 只验收本地隔离宿主和任务面板恢复。该组合页面的会话区域仍显示 HTTP503，聊天未验收；生产 Core/网关、VPS、真实 provider、物理 Mac 恢复，以及旧回执中的其他 SKIP 均未由本包覆盖。No production deployment or provider call occurred. This is not whole-product recovery acceptance.

回退仅撤销上述 fixture 生命周期及测试助手修改；不删除使用中的数据，也不执行生产回退。Rollback reverts this fixture change; it does not alter production data or services.
