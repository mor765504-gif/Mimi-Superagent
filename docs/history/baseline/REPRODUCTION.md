# B0 证据重现说明

这些脚本用于本次机器和已确认来源，不是应用组件或部署程序。所有 DB 查询只读；不要为了重现而创建或扩大权限。

## 本地检查

本次工作目录：`/Users/run176504/Documents/Codex/2026-09-06/build-runcaihub-master-blueprint-superpowers-computer`。

Python 3.11.16 隔离环境位于 `work/b0/venv`，依赖见 test-dependencies.txt。实际执行：

```sh
work/b0/venv/bin/python -B work/b0/run_offline.py
```

run_offline.py 的相同内容也保存于本目录。它清空进程环境、拒绝 psycopg 连接和外部 socket、允许本机 HTTP，运行既有 test_*.py，再比较源文件哈希。不会运行 check_api.py / check_authority_transition.py 这两个另需配置的脚本。测试日志和 skip 原因均保存；数据库跳过项不能算通过。

两个 Node 测试文件已先检查其 imports/写入行为，再以 `node --test` 运行：MIRROR/collector/health_state.test.mjs 与 MIRROR/moodle/assignment_titles.test.mjs。前者的 helper 不在当前 WA 容器，详见 REPO_MAP.md。

## 远程检查

SSH 采用既有密钥、`BatchMode=yes`、`StrictHostKeyChecking=yes`、10 秒连接超时和已确认端口。没有更改 known_hosts 或服务配置。

- remote_runtime.py：systemd 状态、入口路径、source hashes、容器健康；不输出 Environment 值。
- remote_database.py：从运行 API 进程取得既有 QUERY_DATABASE_URL，仅在服务器内部使用；新建 REPEATABLE READ / READ ONLY 事务后查 catalog、counts、freshness，核对只读标志后执行，末尾 rollback。
- remote_shadow_metrics.py：用已有 worker 专用角色；先验证与 API 查询连接指向同一 DB，之后只查迁移、聚合和非正文样本 ID。单表权限拒绝保留为 42501/unknown。
- remote_named_read.py：现有认证 token 仅在服务器内用于 loopback brief，明确 `llm=false`；输出状态、字段名、数量，不导出正文或 token。

后两个 DB 脚本用服务器现有 `/opt/assisthub/intelligence-eval/venv/bin/python -` 执行，其余使用 `python3 -`。本地脚本经 SSH stdin 传入，未落盘到服务器。新运行应写到独立的新证据目录，不覆盖已经审阅的快照。

## 失败记录与限制

第一份旧 secret 文件缺少所需 DB key；随后改为读取实际运行 API 的现有查询配置。连接池拒绝 `default_transaction_read_only` startup option；探针改为事务内设置，成功核对 `transaction_read_only=on`。初始组合 count 因权限拒绝中止，拆成 savepoint 内的独立只读查询后保存了可读结果与拒绝项。

这些是探针的访问/兼容性修正；没有因此修改应用代码或 DB grants。所有 raw DB/prompt/消息正文均未作为报告内容导出。catalog 的对象定义和聚合文件在移入 outputs 前经过秘密模式扫描。

单次命名 HTTP 读取时延包含应用和 DB 往返，既不是 DB p95，也不是打开 macOS 应用的计时测试。模型调用数量只在源码/参数层检查，未完成统一 usage-ledger 计量验收。

## 接续门禁

先读 BASELINE_DECISION_PACKET.md 和 B0_LEDGER.json。B0 未通过，设计未批准。不要从文件存在、测试局部通过或 goal 的自动“继续”消息推导出架构实施/部署许可。
