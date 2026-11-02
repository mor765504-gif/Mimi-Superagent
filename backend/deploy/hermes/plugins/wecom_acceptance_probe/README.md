# A9 临时安全审批 probe

仅验证 **owner DM 审批卡 → 已安装的真实回调 → 指定 approval queue entry → 模拟决定回执**。
不是 Binance 模拟单、订单、业务工具或终端执行验收。代码没有执行器；确认和拒绝都只落模拟状态。
施工基线：`47f3ece7bf033366e2e2623d0622c539671f44fc`。

默认关闭：`register(ctx)` 仅在 `ctx.profile_name == 'default'` 且当前
`HERMES_HOME/wecom-acceptance-probe.json` 是有效显式 marker 时启动一次。
无 marker 时不查 runner、不注册 hook、不建 task/thread、不写结果。
其他 profile 连 home 都不读取。仅复用 `sys.modules['gateway.run']._gateway_runner_ref()`、
`runner._authorization_adapter(Platform.WECOM, 'default')` 和已有 `_gateway_loop`；
不创建连接、WebSocket、入站消息或 consumer。

marker 格式只有以下字段（`expires_at` 为 Unix 秒，必须有限且在未来）：

```json
{"run_id":"a9_unique_run_20261019","expires_at":1792400000}
```

以上期限只展示格式，实际必须现场生成。run_id 为 1–128 个 ASCII 字母、数字、下划线、
连字符，首字符为字母或数字。未知字段（命令、chat、输出路径等）一律拒绝。
文件必须是当前进程 euid 所有的单链接常规文件；拒绝 symlink、FIFO、外国 UID、
group/other writable。打开后用 inode 校验和非阻塞锁，并固定为 `0600`。
发送前先持久化回执的 `consumed_run_ids`，再给原 marker 写入 `consumed: true`。
重复注册、force reload、模块重新导入、重启或恢复旧 marker 都不自动重发同一 run。
保留结果文件才能保留跨 run 去重历史；历史达到 64 KiB 时停止，不自动截断。
损坏或不安全的既有回执不重置、不重发，需总控先审计。文件系统 I/O 失败也不自动重发。

owner 必须存在于 default 的 prepared secret scope 中的
`ASSISTHUB_WECOM_OWNER_USERID`。仅有其他 profile/ambient 环境值不够。
加载该 scope 在 off-loop 线程完成，发送和等待在宿主 `_profile_runtime_scope(default_home, secrets)`
及已有 async loop 内进行。主 profile、served default home、连接状态和
`_WECOM_TEMPLATE_CARDS` 标记不符都停止。

独立 session 为 `wecom-acceptance:<run_id>`，request_id 使用新的 UUID。
使用真实 `tools.approval_gateway_wait._ApprovalEntry`，持有 `approval._lock` 时仅添加自己的 entry。
发送真实 `ExecApprovalPrompt`：

- text：`安全审批验收`；command：`模拟审批：不执行交易`。
- description：`仅记录确认或拒绝，不调用交易或终端`；`smart_denied=True`。
- actions：`[('确认','once','primary'), ('拒绝','deny','danger')]`。
- metadata：仅 `_wecom_approval_request_id` 为该 request_id。

不调用 `resolve_gateway_approval`、原有 approval gate、持久授权、session yolo 或任何执行器。
由已安装卡片 callback 验证 owner/token/chat/request 后调用真实 resolver。
发送及等待合计最多 600 秒，并受 marker 期限约束。发送失败、超时、未 resolve、无结果的
event、意外 `session/always` 决定、卸载均为 FAIL。确认或拒绝仅在 send_success 且真实 entry
有对应 `once/deny` 决定时才记协议模拟 PASS。

清理只按 entry identity 和本 probe 的 session/request 移除本地队列 entry、card token、claim；
不清空任何表，不调用 `unregister_gateway_notify`，不停止 adapter、不触碰真实会话。
超时撤销的是本地卡片有效性；手机上可能仍显示旧卡，点击不会匹配后续请求。
卸载可取消等待和 in-flight send；已发送的手机消息不能靠卸载撤回，发送中的取消也不保证远端未收到。

## 本地验收（本 worker 已执行）

```sh
PYTHONDONTWRITEBYTECODE=1 ~/.hermes/hermes-agent/venv/bin/python -B -m unittest discover \
  -s deploy/hermes/plugins/wecom_acceptance_probe/tests -p test_probe.py -v
```

只运行本包测试。默认只读参考快照为
`~/Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017`，可用
`HERMES_PROBE_REFERENCE` 指向等价的受审 Hermes 源码。测试使用真实 snapshot queue、
`_ApprovalEntry`、resolver、`ExecApprovalPrompt` 和 secret-scope getter；gateway runtime scope
与已有 adapter 用离线替身，不连接网络、不执行真实 card callback、不启动宿主。

RED：实现文件缺失时 exit 1；新增“task 第一步前取消”的反例也曾 exit 1，修复完成回调后 GREEN。
GREEN：25 tests，exit 0。涵盖无 marker、错 profile、过期/非法/重复 marker、不安全文件、
错误 owner scope、send failure/exception/in-flight timeout、卸载时序、真实 resolver 的 request
关联、仅伪造 event/result 不计 resolve、loader thread 切入现有 loop、普通队列及同 session
另一 entry 保留、现有 notifier/权限集合不变、无执行器和脱敏回执。
这些是离线协议/隔离证据；生产热加载、手机可见、真实 callback 均尚未验收。

## 总控宿主操作（经独立审查修订；原两次 reload 流程停用）

宿主的 `reload-plugins` 有一个已知观测/生命周期缺口：force unload 后，插件 key 集合不变时不会触发 loaded 通知，返回的 adapters_rewired 只是存活 adapter 数。因此禁止“无 marker enable → arm → 对同一集合再次 reload”。不能以 reloaded=true、计数或相同 PID 代替 handler 恢复证明。

本 probe 的代码保持不变，采用以下窄流程避开触发条件；不修补宿主代码：

1. 只在主/读博网关都经过 native external-drain、fresh MainPID/active_agents=0、外发队列为空时操作。记录当前 default 插件集合、网关 PID、会话库 inode 与 sessions/messages 聚合计数；不读取消息正文。已有工作先自然结束，不强制中断。
2. 将受审的三个运行文件复制到 default home 新建的 `plugins/wecom_acceptance_probe/`。确认此前该 key 未加载、未启用，且没有旧 marker/未完成结果。备份 default config（仅私有服务器备份）。
3. 不调用独立 CLI discover/enable。仅在原 config 的 `plugins.enabled` 追加这个新 key，语义比较确保其他配置不变；然后以 Hermes UID 独占创建 marker，run_id 为新 UUID 前缀，expires_at 为当前 Unix 时间+600。marker 固定0600。
4. 直接调用 `gateway.control_socket.reload_gateway_plugins(home, profile_home=home, timeout=30)` **仅一次**。本轮必须真正增加新 key，因而触发 native loaded 通知与 loop 上的 `_rewire_plugin_handlers`。确认旧插件全部仍加载、probe 新加载、同一网关 PID。
5. 不能相信返回的 adapters_rewired：必须从调用前日志字节偏移后的新日志取得实际 `Re-wired plugin handlers on N adapter(s)` 完成行，且无本轮 re-wire/插件加载错误；再验证现有 default 功能和外发 consumer。失败即保持验收FAIL，按下面受保护清理恢复，不向手机宣称通过。
6. 释放本轮 owned drain，确认恢复接收回合、会话库 inode与聚合计数未被重置。owner 手机看到“模拟审批：不执行交易”卡后点击一次。回读固定 `wecom-acceptance-probe-result.json`：run_id/request_id匹配、send_success=true、resolved=true、choice=once/deny、simulation_only=true、real_executor_called=false、status=PASS，才接受**审批协议模拟**。不能据此接受Binance业务执行。

marker由控制器现场以Hermes UID原子创建，固定格式：

```json
{"run_id":"a9_<new_uuid_hex>","expires_at":<current_unix_seconds_plus_600>}
```

不要让独立CLI在marker存在时加载本插件，否则没有live runner，会消费marker并记录runtime_unavailable。只调用control socket helper，不从独立进程调用register。

## 清理 / rollback（不走第二次全量热 reload）

真实回调终态后（或最多600s超时），只清理本probe。先再次native external-drain并等待现有回合、流及外发自然归零；不得为了清理打断工作。配置仅从plugins.enabled移除本key，其他配置保持，保留固定0600结果及去重历史，移除仅本轮owned marker。

已知“集合未新增key”的热reload不能作为清理路径。用**已验证的原生SIGUSR1 graceful生命周期，在严格空闲排空窗口重新启动主网关**，让普通插件从启动路径完整加载；不强制systemctl restart，不触碰学校/其他独立会话。确认新PID的WeCom/API/专员正常、Feishu仍停用、已停用probe不再加载，最后释放owned drain。既有会话库与未知legacy进程保持不动。若无法证明空闲则等待，不能强行清理。

只有确认本probe没有live任务/entry后，删除或移出本次创建的插件三个文件；不清真实approval队列、adapter全部card状态、用户授权或任何会话。结果文件留作私有证据，勿进Git。首次启动时不启用本probe，因此无需依赖冷启动时runner已就绪。

以上流程修订只关闭“第二次相同集合reload”这一审查触发路径；实际fresh re-wire日志、普通功能连续性、owner手机真实callback仍必须现场取证。上游宿主缺口仍存在，不得写成已经修复。
