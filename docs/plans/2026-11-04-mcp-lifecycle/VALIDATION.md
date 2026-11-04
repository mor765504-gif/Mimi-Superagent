# MCP 隔离与首页瘦身：首批源码验收

2026-11-05。交付产品提交：`3e299cb9224da0754cf0441235074059424033c2`；基线是 Mimi main `dd9ae5c0720f8db78ac953ac99a770295de844d6`。本记录是隔离环境源码验收，不是上线验收。后续报告提交不改变这个产品基线。[English](VALIDATION.en.md)

## 与已有工作的关系

PR #4 已合并；其介绍页、双语概览、素材、原型布局保持原字节，PR #6 动效和 PR #7 恢复成果也保留。PR #5 在固定 `e8281d3` 上只有设计，仍为 Draft；本实现没有覆盖该分支。assisthub #350 仍未合并，没有拿它替代当前 registry。席位后续映射仍按用户决定：刷站→ai-daily，文献→default，转链接加入侧栏；不冒充本批已经完成这些接线。

## 本批实现

- 普通首页从启动全部 28 个浏览器模块，改为启动 7 个必要模块：聊天、群/侧聊、GenUI renderer/actions、附件、审批、通知。原有 30 个服务端归属和 41 个含复用别名的索引标识完整可解析；专业入口保留。
- runtime 管理模块依赖、并发首次加载、动作归属、订阅与释放、失败重试、身份失效。其余 25 个旧普通模块明确在首次使用后保留；没有宣称它们全部已能独立卸载。
- 财务是首个专业域。进入时才加载 UI 和对应 enterprise producer；退出时释放视图、watch、viewer、object URL 和定时器。已接单任务/导出回执、聊天 SSE、全局审批和通知不会因关闭财务视图被取消。
- 工具实际调用必须携带宿主签发的当前绑定，校验 principal/profile/account/scope/generation 和精确 domain/operation。绑定不进入浏览器、模型输入或业务参数。发现列表、页面可见性、configured 状态均不授权执行。
- Core registry 读写、原有 writer/memory fence、Hermes tool/utility RPC、财务操作都检查当前权限。财务额外授权与已有客户、文档、版本、typed approval 权限取交集。没有新增业务数据库或把 19 个入口拆成 19 个服务。
- 原生准备命令生成受控代码副本；启动验证受审 handler 和实际加载来源，拒绝原始、漂移、先前缓存及重复 attach。实际 native profile 必须匹配 Core 绑定或显式配置的精确映射，不能用请求正文的角色/profile 代替。
- 首页直接加载真实群/侧聊索引；侧栏、会话菜单、草稿恢复使用权威 SID 映射。迟到恢复不会覆盖用户后来主动选择的会话。

## 实际验证

| 范围 | 观察结果 |
| --- | --- |
| Core required suite | 1692 通过，0 失败、0 跳过；覆盖当前绑定迁移、既有业务、watch 关闭及碎片超时 |
| 前端相关 Node 检查 | 158 通过；含生命周期、41 ID、身份代次、权限投影、会话竞态和原有相关模块 |
| 最后原生缓存/准备修正 | 20 项相关检查通过；独立复核 4 项通过，拒绝路径 entry/RPC=0 |
| 既有 paired application | Python 业务 5/5，UI26 浏览器 15/15，I0 浏览器 44/44；保留介绍、双语、导航和真实重载断言 |
| 产品提交 304f0d8 上的复跑 | 13 项可移植 authority 检查通过；财务联合浏览器、群/侧聊浏览器均退出 0 |
| 基础构建与装配 | paired check、17 项根工具测试、根 HTTP/auth smoke 均通过 |

测试组有交集，不相加成一个“总通过数”。1692 项 Core 检查之后仅修正了原生启动缓存路径，该变化另经 20 项相关检查和独立复核；没有把未重跑的全套测试说成再次通过。原先失败日志保留：首次 Core 回归有 88 处失败/错误，旧 fixture 缺少绑定、26/35 的旧注册/schema 断言等也曾失败，修复后分别回验。

最终同一提交的临时实际 Core/App/MCP/Chrome 旅程验证：

- 普通首页没有 enterprise API/bundle 请求；首页 7 模块、32 个 JS 资源、展开 JS 360,342 字节、CSS 99,103 字节。这是本地技术采样，不是应用打开时间或生产速度承诺。
- 财务真实列表→选择→回答→导出；关闭视图后回读已接受导出回执；挂起 SSE 在视图退出后完成；迟到 watch handle 关闭。
- 财务撤权后直接 HTTP 调用拒绝；同 ID 的客户切换、身份切换和迟到响应隔离。
- 实际 Core MCP 写→读→同键重放仍只有一个任务；真实审批回执、通知 outbox 生命周期完成，外发端是 synthetic ACK。
- 预置群/侧聊在冷启动可见；7 次发送有历史回读，3 次群派发取得现有 P1 dispatcher 的 SUCCEEDED 回执，侧聊历史独立。

## 复现与持续门禁

原 `.github/workflows/paired-source.yml` 保持不变；它已有的 `tools/superagent.py check` 入口现在必跑 `tools/check_mcp_lifecycle.py`，覆盖生命周期、投影、会话准入、可移植 Core authority 和两条候选浏览器旅程。找不到 Chrome 会失败；候选必须使用本仓 backend。日志留在本地，限定摘要/截图在 artifacts/，不复制原始配置或会话库；未增加 workflow 上传步骤。远端 CI 状态另以 PR checks 为准。

从仓库根目录，使用安装了 `requirements-convergence.txt` 的独立 Python：

```sh
node --test frontend/tests/features/mcp_lifecycle/*.test.mjs
PYTHONPATH=frontend:backend:backend/core python -m unittest discover -s frontend/tests/features/mcp_lifecycle -p test_projection_join.py
MCP_PHASE=candidate MCP_OUT=/tmp/NEW-mcp-join python frontend/tests/features/mcp_lifecycle/join_fixture.py
MCP_PHASE=candidate MCP_OUT=/tmp/NEW-mcp-conversations python frontend/tests/features/mcp_lifecycle/conversation_fixture.py
```

输出目录必须不存在。Chrome 支持显式 `CHROME_BIN` 或系统解析。原生测试另需显式 `HERMES_SOURCE_ROOT` 指向固定 `c07501ec411b5364e5b12b7258c25a6a4c758545`，并核对原始 handler SHA。外部源码缺失时，仅该依赖测试可按现有 OPTIONAL 规则跳过，基础 authority 检查仍必跑；本次完整 Core 运行提供了源码且没有跳过。

隔离原生准备/启动入口是 `deploy.mimi_cli.native_prepare --source ... --destination NEW_PATH` 和 `deploy.mimi_cli.native_attach --binding-config PRIVATE_FILE --gateway`。私有配置必须由可信宿主提供现行绑定、prepared_root、audience/profile/scope。无绑定的旧调用不会降级放行；生产激活必须另行规划绑定迁移和回退。

## 尚未覆盖与回退

真实模型/provider、生产 gateway、真实客户和外发、实际生产重启恢复均未验收。财务浏览器链与真实原生 HTTP/profile 测试分别验收；没有宣称浏览器已连到实际生产 Hermes。旧普通 Core task/event 数据仍是整个 Core 的数据集，本批没有把它改成新的多用户行级租户系统。逻辑调用隔离不等于同 UID 任意代码的 OS 沙箱或零访问推理。其余 MCP 域按既有映射继续推进。

没有修改生产配置、重启服务、直接合并或公开仓库。回退当前源码候选可还原本提交及对应测试/配置准备；没有数据库 schema 迁移。本地临时进程已清理。任何生产行为切换须先展示具体计划并等待用户批准。


## 提交与权限限制的处理

原候选 304f0d8a/534e120 因 OAuth 缺少 workflow scope 而推送失败，保留在本地，没有宣称上传成功。交付分支从 dd9 重新建立，保留原 workflow，使用已有检查脚本接入同样门禁；未改凭据、权限或 force-push。

交付与本地功能验收基线 304 的 backend tree 均为 `00b27805f3f2af56996473d4f80bb96458ea76e4`，frontend tree 均为 `96e46835c4adbdb93744ad66f1f8b7def1a1a887`，完整逐树一致。新的检查入口又实际完成：57 项 lifecycle、1 项投影、4 项 fixture、3 项会话准入、13 项 authority、两条浏览器旅程，以及完整 superagent check 和 HTTP smoke；全部退出 0。检查脚本的 14 项相关工具测试也通过。原有 1692/158/44/15 等结果保持各自记录范围，不重复累加。

## 已有调用方与安装门禁修复

后续 canonical CI 暴露旧调用方/夹具没有携带当前绑定，以及 SRE 仍按旧发现协议采集。对应修复在 assisthub `065d6562492ccc41d06d8ef068cb7c8f9c545a8e` 上传，现同步相同 12 个文件到本分支。三个 CLI 增加私有 keyword-only binding_ref 端口；未新增命令行授权或放宽默认拒绝。安装夹具使用实际安装包的授权类和有限权限，保留原始业务断言。SRE 空/无权观察结果为 unknown，不伪造全局工具差异。

本配套源码实际复跑：四个适配器模块及安装简报共226项通过；订阅18、SRE131通过；已验证 Node22.23.3 arm64 的精确五条安装场景通过（Python3.13.18）。第一次安装复跑误用系统旧 Python 导致类型语法失败，日志保留；改为声明的隔离解释器后通过，没有修改产品掩盖错误。未重复不受影响的1692项Core。

Canonical新提交的Linux安装验证已通过：41896832366；其完整convergence和本分支的新CI结果仍分别以对应head的检查为准。原3e299cb9/304基线和此前结果不改写；该补充为后续调用方/探针变更。
