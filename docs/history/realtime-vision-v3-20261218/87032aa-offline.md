# 87032aa · V3 持续决策与焦点输入离线复核

2026-12-18，Apple Silicon，macOS 27.2，SDK 27.2，Swift 6.4.2。基线 [3827b01](https://github.com/mor765504-gif/Mimi-Superagent/commit/3827b01)，[候选 87032aa](https://github.com/mor765504-gif/Mimi-Superagent/commit/87032aa49071f06106496f3ec4e2489a484e43a4)。[原始失败](fafedab-diagnosis.md)保留。仅验证本地代码，模型响应由夹具提供，输入由记录器代替。本文不授予实机验收结论。

## 与设计的对应关系

- [统一任务](../../architecture/realtime-vision-v3.md)继续由 PersistentTaskContext 持有。保留完整画面、SCStream、预编码、异步 SSE、单模型、None 默认档、S/L/Q、唯一动作队列、V4.5 和人工接管。没有应用名、测试答案、指定颜色、指令正则或强制工具分流。
- [模型](../../../mac/Realtime/Model.swift)分开说明动作可复用条件和语义终态。普通请求保留十二个工具。声明中直接 click 要求给出一次性原因，原坐标响应仍能执行一次，缺原因保持未知。[工具](../../../mac/Realtime/ToolCalls.swift)只公开当前范围可用的绑定字段。没有把 click 自动升级成重复授权。无法保证服务端一定选计划。
- [执行](../../../mac/Realtime/HighLoop.swift)区分排队、尚未发出、部分发送和有时间戳的投递。[窗口检查](../../../mac/Realtime/Surface.swift)在单窗口 typeText 上使用经过核实的完整焦点控件边界。只有其他进程的已知有效可见窗口完全位于编辑区外时才可继续，仍查到绑定窗口并复验焦点。快捷键沿用整窗检查。没有按透明度大小或遮挡百分比放行。真实遮挡者身份在旧日志中缺失，未推断旧问题已消失。
- [诊断核验](../../../tools/realtime/native_trials.py)沿同一请求与任务版本连接注册、节点、绑定、求解、授权、校验、队列、L1 和终包对账。仅报告可关联动作与实例数。独立效果、真实模型自主选择和真实桌面投递必须另验。

## 可复核结果

从仓库根目录执行，D 为新建的空临时目录，以下命令均退出 0。KeyLease 用内存替身，生产路径类型检查有现存 SecKeychainOpen 弃用告警。

1. `swiftc -swift-version 5 -target arm64-apple-macosx12.0 -D MIMI_REALTIME -parse-as-library -typecheck mac/Realtime/*.swift`
2. `export MIMI_AUDIT_FIXTURE="$D/events.json" MIMI_F13_AUDIT_PATH="$D/audit.json"` 后运行 `bash mac/RealtimeTests/run.sh`。9 组无跳过。合成消失间隔前移动不重触发，同一意图 1 次请求、2 个实例、2 条不同求解与 L1。另一用例 3 个动作只有 1 个实例。疑似失效与受阻复核夹具都没有完整跨实例证据。窗口用例覆盖 1×1 pt 边角相交、同进程遮挡、编辑区微小遮挡、后层遮挡、透明度缺失、无效焦点以及所有者错误。
3. 继承上面两个环境变量，`python3 -m unittest tools.realtime.test_native_trials -v`，22 项通过，0 跳过。删除关键阶段、重复回执、伪造显式方法、调换求解或版本、时间戳归零、部分投递均不能组成证据。4 份 Swift 诊断均经 Python 无损读回。另用本地 7 份旧实机导出回放，均得到空关联列表，包括此前三轮普通点击全中的样本。原始会话未上传。
4. 使用本机缓存的 Python 3.12 与 aiohttp 3.14.5，`python -m tools.realtime.pipeline_probe --runs 2`，另分别加 `--paired-tail-ms 0`、`--paired-tail-ms 200`。仅 127.0.0.1，固定 High 传输夹具，与产品默认档分开。2 次持有尾包均观察到请求重叠。0 ms 的 4 次自然收尾均未观察到重叠。200 ms 的 4 次均观察到请求重叠，其中显式独立标记 2 次均有提前输入，普通动作 2 次均无提前输入。10 条记录的 violations 均为空。

回退可撤销代码提交 87032aa，保留原始记录。离线结果不可替代 F15，也不证明端到端速度或通用 GUI 成功率。
