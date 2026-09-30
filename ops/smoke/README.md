# Mimi v14 只读冒烟

基线 `e949810`；用户提供的生产 release 为 `513d8b4f4861-mimi`。这里提供检查脚本，未访问生产，也不代表该 release 已通过冒烟。

`mimi_v14.py` 仅依赖 Python 标准库（Python 3.9+）。不导入 Core、Store 或 server，不启动服务、不迁移、不调用模型或外部网络。不需要提供任何凭据。

## 生产运行

由有权读取配置的运维人员在生产本机执行。依据 `deploy/systemd/assisthub-core.service`：服务用户和组均为 **`assisthub-core`**，配置文件是 `/etc/assisthub-core/core.env`。从此文件取得两个路径变量 **`ASSISTHUB_CORE_SOCKET`**、**`ASSISTHUB_DB_PATH`**，放入执行以下命令的 shell；不打印值，也不向脚本传递完整配置或密钥。脚本只使用普通服务组 socket，不读取 host socket。

在单独获准的发布流程中，把 `ops/smoke/` 纳入运行版本后，运行：

```sh
sudo -u assisthub-core -g assisthub-core env \
  PYTHONPATH=/opt/assisthub-lean/current/core:/opt/assisthub-lean/current \
  PYTHONDONTWRITEBYTECODE=1 \
  ASSISTHUB_CORE_SOCKET="$ASSISTHUB_CORE_SOCKET" \
  ASSISTHUB_DB_PATH="$ASSISTHUB_DB_PATH" \
  /usr/bin/python3 /opt/assisthub-lean/current/ops/smoke/mimi_v14.py
```

这是仓库 systemd 模板的用户名和 PYTHONPATH，运行前需由运维人员确认当前服务仍使用它们。脚本本身不需要 PYTHONPATH；命令保留服务配置以便统一操作。当前生产 release 未必已有新脚本；不要仅为检查擅自改 `current`、重启 Core 或赋予更多权限。

也可以通过 `--socket`、`--db` 明确指定这两个路径。`--timeout` 是每次 socket 调用的总截止时间，默认 5 秒，允许范围为大于 0 且不超过 60 秒；无自动重试。缺少配置退出 2，任一检查失败退出 1，全部通过退出 0。逐项打印 `PASS/FAIL 检查名: 简短原因`，不打印数据、行内容、身份、原始异常或服务端错误文本。末尾 NOTE 明确覆盖边界。

## 检查与安全边界

- 唯一发送入口 `ReadOnlyClient.call` 在创建 socket **之前**检查 `authorize_request`。只有显式 `READ_ONLY_OPS`、`READ_ONLY_TOOLS`、`READ_ONLY_OPERATIONS` 和固定参数配方可通过；不根据 `get_`/`read_` 前缀放行。未列入的 op、嵌套 operation、tool、附加参数均拒绝。
- `ping` 验证 wire 版本 `1`、contract `1.0`、schema `14` 和 SQLite 版本字段。ping 表示接口/版本可用，不能证明其他健康项正常。
- 工具白名单：`get_source_health`、`get_system_overview`、`get_ai_cost`、`get_tasks`、`get_waiting`、`get_schedule`、`get_actions`、`get_inbox`、`get_context`、`get_subscriptions`。通过 Core `tool` op 调用 registry；不另启动 MCP 进程。
- 工具 PASS 要求 envelope 匹配工具名及 contract，状态为 `ok` 或有效的 `empty`，无 error、无顶层 coverage gaps。订阅的 gaps 在真实 registry 中移至顶层；资产列表可以为空，覆盖缺口或 unknown 仍 FAIL。列表项 PASS 只证明读接口正常，不保证业务内容完整或及时。
- 健康 PASS 进一步要求 `status=ok`，至少有 attendance/moodle/whatsapp 三类 source，**所有** source 均 green。系统概览还要求 parent 及所有已返回 engineering 项均 green，且白名单工具在 registry 可用。grey/yellow/red 一律 FAIL，包括有意停用的 grey；不会把 `status=ok` 下的 red 误报为健康。不要求未返回的 engineering 项存在，不能据此证明未登记组件健康。
- 学习仅调用 `learning/query_records`，scope 固定为 `secretary-school`，query 为无私密信息的 `v14 smoke`，limit 为 1。不传空 enrollment_ids，实际执行 SELECT 检索；只验证 records/list 与 lexical 返回类型，绝不打印 note。scope 未配置则 FAIL，不能假造空结果。
- 拒绝 attendance/brief/email_thread/moodle_assignments 等可能访问网络的工具，拒绝所有写工具和 subscriptions worker op。research/resources/promotions/travel 的读取也经过 `BEGIN IMMEDIATE` writer 事务，因此整个 op 不在本脚本白名单内。`skills_release` 是 host_only，普通 socket 无只读入口；不尝试 host socket。
- SQLite 使用 `Path.as_uri() + '?mode=ro'`，正确处理文件名中的 `?`、`#`、`%`，不会创建缺失 DB。额外开启 query_only 和 SQL authorizer，禁止 DML/DDL、ATTACH、写 PRAGMA；仅允许读取、只读检查 PRAGMA 及读事务边界。所有 SQL 检查使用同一读 snapshot，不使用会忽略活动 WAL 的 immutable 模式。
- 检查 `schema_meta` 的 schema_version 恰为 14、`PRAGMA integrity_check` 恰为 ok；逐一确认 v9–v14 **33 张**新增表为 table，执行固定 `SELECT 1 ... LIMIT 1`。表为空正常，不读取或输出业务行。

共 48 项：12 个 socket 项，SQLite 打开/schema/integrity 三项与 33 个表查询。v10/v11/v14 由只读 SQL 覆盖 schema/table/query，缺乏纯 reader 列表 op；v13 同样仅 SQL。SQL PASS 不代表调查、资源获取、技能发布、机票候选业务链路可执行或身份配置正确。没有 enrollment、学习模型调用、发布、交易或外部发送验收。

只读仍有成本：`integrity_check` 读取全库，普通 SQLite/WAL reader 会参与锁和共享内存协调，长读 snapshot 可能延缓 checkpoint；应选择低负载时间。`mode=ro` 保证不写数据库业务状态，不是全文件系统不产生任何 SQLite 辅助协调的证明。

## 本地验证

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s ops/smoke -p 'test_*.py' -v
PYTHONDONTWRITEBYTECODE=1 python3 ops/smoke/mimi_v14.py --help
```

测试只创建 `/tmp` 中的临时数据库和假 AF_UNIX Core socket，读取基线 SQL 以构造 v14 fixture。不会启动真实 Core/Store。单个交叉边界测试调用真实的本地 `registry.call_tool(get_subscriptions)`，校验实际 envelope。

沙箱禁止 bind 时，真实 socket 测试原样记录 `AF_UNIX bind: [Errno 1] Operation not permitted` 并跳过；内存 transport double 仍检查分帧协议、完整 CLI、拒绝响应、错误脱敏及 SQL 继续执行，但不替代真实 AF_UNIX 验收。需要在允许 AF_UNIX 的环境重跑同一命令，然后才执行生产只读命令。

回滚：停止运行并从后续交付版本移除 `ops/smoke/`。本包不改变服务配置或数据库，无迁移、重启或数据库回滚步骤。
