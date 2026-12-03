# 秘秘仓库导航：功能隔离与轻量默认页

2026-11-04。此页是仓库导航，不是第二份运行台账。新增设计与归属映射为 **DESIGN_DRAFT**；本次没有修改产品代码、部署配置、权限、数据或页面。

## 从哪里开始

| 目的 | 入口 | 边界 |
|---|---|---|
| 当前产品状态与原验收 | [backend/docs/program/NEXT.md](backend/docs/program/NEXT.md) | 沿固定版本和最终回执判断；旧 pending 不覆盖已接受结果 |
| 后端职责与数据权威 | [backend/docs/architecture/LEAN_CORE.md](backend/docs/architecture/LEAN_CORE.md) | Core 继续单写；Hermes 继续执行；不重造框架 |
| 原功能范围 | [backend/docs/architecture/CAPABILITY_COVERAGE.md](backend/docs/architecture/CAPABILITY_COVERAGE.md) | 需求映射不是当前运行绿灯 |
| 前端功能和原 owner | [frontend/docs/worklines/index.json](frontend/docs/worklines/index.json) | 保留 Uxx、I0 和 direct_reuse 标识 |
| 本次隔离与首页方案 | [设计草稿](docs/superpowers/specs/2026-11-04-mcp-isolation-lean-home-design.md) | 推荐方案和验收条件，尚未成为运行实现 |
| 源文件及界面归属 | [功能归属映射](docs/organization/function-map.json) | 文档数据，不被程序读取，不授予权限 |
| 本次核查范围 | [核查说明](docs/organization/VERIFICATION.md) | 文档检查不冒充产品测试 |
| 安装、启动与恢复 | [docs/OPERATIONS.md](docs/OPERATIONS.md) | fixture、可信宿主与生产分开 |
| 公开发布 | [docs/PRIVACY-WITHDRAWAL.md](docs/PRIVACY-WITHDRAWAL.md) | 私有历史继续保留，不因此授权公开 |

## 目录不搬家，先理清职责

`backend/core/` 保留权威状态、权限、任务与回执；`backend/adapters/` 保留各领域适配器；`backend/deploy/hermes/` 保留原生插件和接线；`frontend/server/` 保留可信宿主与功能路由；`frontend/web/features/` 保留界面功能；`frontend/web/shell/` 负责导航、加载和生命周期。

功能隔离按领域、操作、身份与数据范围落实，不以移动文件、创建十九个进程或隐藏按钮代替。不得为每个领域复制 Core 数据库、重复记忆、人设或新的通用 Harness。共享基础能力可以共享实现，但每次调用仍经过原权限边界。

## 与已有工作的关系

- [AssistHub PR #350](https://github.com/mor765504-gif/assisthub/pull/350) 已有五态 MCP 清单生成器。核对 head `7b9fddd16813adc9bcfdd035cac8f5510cde3380` 时仍未合并且有冲突。后续复用其生成逻辑并适配本仓路径，不整体合入旧分支，不把历史配置快照当现网。
- [汇总仓 PR #4](https://github.com/mor765504-gif/Mimi-Superagent/pull/4) 的 head `b0798fd2a2b2e46fc847e3caa81f21700636090b` 是界面与集成设计草稿。本方案补充功能边界和默认加载，不替代其素材、双语和交互工作。该 PR 报告的本地未提交 live-host 改动本次未直接读取。
- [汇总仓 PR #3](https://github.com/mor765504-gif/Mimi-Superagent/pull/3) 是脱敏发布路线；权限、界面和导出分别验收，不再把带历史的私有仓改为公开。
- 本次只新增本页及 `docs/organization/`、具名设计稿，不改两份 README 或 #4 的共享界面文件，以免覆盖在途工作。

## 基线与数量口径

读取基线：汇总仓 `7ed2a2ecfa87fd874e339b324308dfe3127ca04a`；其导入后端 `90d1adc2e885c0a6f62f27a57f31347ccaca0320`、前端 `bb351475eec57a0c4b0c72c74ff41acf2cf87722`。这是源码基线，不是生产版本。

文件名检索得到 27 项，其中 19 项是产品路径下精确名为 `mcp_server.py` 的入口，另 8 项为测试或原生测试支持文件。它不是全部工具数量，也不涵盖外部配置注册的服务器。前端索引有 30 个 `lines` 条目及 11 个 `direct_reuse` 标识，共 41 个唯一标识；原 `feature_count:36`、26 条施工线和运行时实际挂载数是不同口径，本次不改写它们。

后续运行证据继续进入原 owner 的回执及 NEXT；本目录不保存账号、密钥、用户材料、生产配置或第二份进度账本。
