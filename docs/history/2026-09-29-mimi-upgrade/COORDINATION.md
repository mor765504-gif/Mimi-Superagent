# 并行施工协调规则（2026-09-30）

用户要求把 CONTROL.md「一个活跃写代码 worker」改为多 worker 并行。本文件说明并行后如何不冲突。

## 1. 隔离：一包一分支一工作树

| 包 | 分支 / 工作树 | 起点 | 独占路径（写） |
|---|---|---|---|
| P1 补丁 | area/mimi-upgrade（集成分支） | d9c22d5 | frugal_ingress 插件、flight-compare SKILL、travel/service.py 错误码、flight_compare/tests |
| P2 | area/mimi-p2 | a71bf3d | adapters/intelligence/** |
| P3 | area/mimi-p3 | 324bbd9 | adapters/public_research/**、core/.../research/** |
| P4 | area/mimi-p4 | 324bbd9 | adapters/ebook_acquire/**、adapters/resources/**、core/.../resources/** |
| P5 | area/mimi-p5 | 324bbd9 | adapters/secretary_school/{service,reader,notes,mcp_server}、core/.../learning/**、deploy/hermes/secretary-school/* |
| P6 | area/mimi-p6 | 324bbd9 | adapters/secretary_school/{skills,publisher}、core/.../skills_release/**、actions.py 追加 |
| P7 | area/mimi-p7 | d9c22d5 | flight_compare/{intelligence,promotions,mcp_server}、tests/test_p7_* |
| P8 | area/mimi-p8 | 324bbd9 | schema_v9、core/.../subscriptions/**、adapters/subscriptions/** |

每个 worker 只有自己工作树的写权限（Codex `workspace-write` 沙箱）。git 对象库共享，但 index 和工作区各自独立，互相看不见未提交改动，不会把别人的改动卷进自己的提交。

## 2. 共享文件只有一个 owner

冲突只会发生在两个包改同一个文件。已知共享点及处理：
- **Core 迁移号**：唯一真相是 `contracts.SCHEMA_VERSION` + 连续的 `schema_vN.sql`。v9 给 P8；P3/P4/P5/P6 不占号，把表写到 `core/assisthub_core/migrations_pending/<包>.sql`，集成时由总控按合入顺序编号为 v10、v11…。这样各分支都能独立做迁移测试，合并时不会出现两个 v9。
- **frugal_ingress 插件**：归 P1。P7 需要的工具白名单改动只写进交付说明，由总控在集成时加。
- **adapters/secretary_school/**：P5 与 P6 按文件切分；`__init__.py` 必须为空，两边同内容新增不冲突。
- **actions.py**：只有 P6 可以改，而且只能追加。
- **P2 执行层**：其他包不 import，只在包内定义端口并用假实现测试；P2 合入后由总控替换成真实实现。依赖关系只在集成时出现一次，不会在施工中互相等待。

## 3. 集成：只有总控合并，按依赖顺序

1. P1（已在集成分支上）→ 部署上线。
2. P2 → 集成分支，然后跑 P2 真实 smoke（OpenRouter）。
3. P8（v9）→ 集成分支。
4. P3、P4、P5、P6、P7 按依赖顺序合入。每合一个：把 pending SQL 编成下一个迁移号，把端口换成 P2 真实实现，只跑该包测试和受影响测试，再做一次跨边界 smoke。
5. P9：集中评审一次。

worker 从不 push、不合并、不改别的分支；提交由各自负责，合并和 push 只由总控做。

## 4. 监工

- 每 10 分钟先采集硬指标：进程是否存活、日志增长字节、日志空闲秒数、提交数、改动文件数、越界文件（按第 1 节的独占路径逐文件核对）。
- 再交给 gpt-6-luna（经本机 Codex 登录，reasoning low）判定 WORKING / STALLED / DONE / DEAD / OFF_SCOPE。只有非 WORKING 才上报。
- 判定依据是指标，不是 worker 的自述；越界是确定性检查，不靠模型判断。
- STALLED / DEAD 的处置：先看 `git status`，确认已落地的部分，再带着“已完成部分 + 剩余任务”重新派发。同一失败两轮没有新证据就停止重试，记为 BLOCKED。

## 5. 启动方式

`codex exec … < /dev/null`。不关闭 stdin 的话，后台 codex 会一直等输入（2026-09-29 三个 worker 因此空转近 4 小时）。
