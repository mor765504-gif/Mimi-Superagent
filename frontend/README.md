# Mimi UI integration lab

秘秘 / 工坊的独立 UI 对接工程。范围是原有 **36 项用户功能**：11 项已有能力接线，22 项补充逻辑，3 项新增领域能力；另设 1 条生成式 UI 注入线，共 **26 条施工线**。

## Canonical source and paired exports

This directory is the canonical frontend source in `assisthub`. Historical
`incoming/` snapshots have been retired from the active tree to
[`ARCHIVE_LOCATOR_INDEX.json`](../docs/history/retirement-20261129/ARCHIVE_LOCATOR_INDEX.json) and their pinned origin commits. Historical UI26 guidance below
retains its original evidence scope.

From this directory, source-layout checks select the repository-root backend
explicitly with `UI26_BACKEND=..`. Paired release exports retain the sibling
`../backend` default. The explicit `--backend` argument to `tools/run-ui26.py`
and `tools/run-ui26-model.py` works in both layouts. No backend copy or symlink
is required.

```sh
npm run build
npm test
UI26_BACKEND=.. UI26_PYTHON=/absolute/path/to/python npm run start:fixture
UI26_BACKEND=.. UI26_PYTHON=/absolute/path/to/python \
  PYTHONPATH="$PWD:$PWD/..:$PWD/../core" npm run test:integration
```

Core memory preflight checks every state-directory ancestor. On a group-writable
workspace, use `tools/run-ui26.py --backend .. --state-root /tmp/NEW_PRIVATE_STATE`
with the same explicit factory/test arguments instead of the fixture script's
workspace-local state directory.

The private-state launch below was exercised with Python 3.12.16 and canonical
schema42 using synthetic local bindings.

```sh
UI26_PYTHON=/absolute/path/to/python
ui26_state_root="$(mktemp -d /tmp/mimi-ui26.XXXXXX)"
"$UI26_PYTHON" tools/run-ui26.py --python "$UI26_PYTHON" \
  --backend .. --state-root "$ui26_state_root" \
  --factory tests/integration/ui26/isolated_host.py --test-config --port 18261
```

Use Python 3.11+ with `requirements.txt` installed. For feature checks, select
this frontend with `UI26_U01_ROOT=$PWD UI26_U13_CANDIDATE=$PWD`, and include the
frontend, selected backend and its `core/` in `PYTHONPATH`. D03 checks retain
`D03_BACKEND_ROOT` and `D03_UI_ROOT`. MCP candidate fixtures validate the local
canonical or paired layout and reject external candidate backend overrides.
MCP baseline checks still require `MCP_BACKEND_ROOT` explicitly.

The repository-root paired build/export launcher and lifecycle checker are owned
by the integration package. In particular, `test_join_diagnostic.py` needs
`tools/check_mcp_lifecycle.py` from that package. Frontend build success alone
does not establish paired export, deployment or full product acceptance.

## 当前入口

本批提交预置施工指导、路径归属、固定源引用和 Draft PR。**指导文件准备完成不等于功能实现、接通后端或验收通过。** 本批没有产品实现或生产部署。

1. 施工者读 [AGENTS.md](AGENTS.md)、[施工规则](docs/CONSTRUCTION.md) 和 [架构与接口归属](docs/ARCHITECTURE.md)。
2. 检出下表对应分支，读 `docs/worklines/Uxx/IMPLEMENTATION.md` 和 `task.json`。每条分支已有自己的具体指导，不从头重做全仓调查。
3. 验证用 [验收规则](docs/ACCEPTANCE.md)；提示词在 [prompts](prompts/)。
4. C0 编排规则在 [CONTROL](docs/CONTROL.md)；唯一运行账本位于 [control/ui26 的 STATE.json](https://github.com/mor765504-gif/mimi-ui-integration-lab/blob/control/ui26/work/ui26/STATE.json)。

产品候选集成到 `main`。26 条功能 PR 直接指向 `main`；`control/ui26` 保存编排状态，不作为产品合并中转。

D0.3 长录音增量候选见 [Long audio 277](docs/reports/d03-20261029/LONG-AUDIO-277.md)：实际 App/HTTP/Chrome 自然等待 305 秒后的显式重新获取通过；当前原生材料宿主映射、客户及生产验收另计。固定源码、旧失败和 36 项 Node／5 项 server 回归结果见报告。

## 26 条工作线

| 工作线 | 范围 | 分支 |
|---|---|---|
| U01 | 岗位 @ 与定向发言 | `feat/ui26-u01-target_role` |
| U02 | 自建群与成员管理 | `feat/ui26-u02-groups` |
| U03 | 今天摘要与早报 | `feat/ui26-u03-mimi_today_brief` |
| U04 | 待办列表、完成与续费提醒 | `feat/ui26-u04-mimi_tasks` |
| U05 | 记忆列表、记住与删除 | `feat/ui26-u05-mimi_memory` |
| U06 | Feed 来源与内容详情 | `feat/ui26-u06-mimi_feed_source` |
| U07 | 连接健康与连接操作 | `feat/ui26-u07-connections` |
| U08 | 习惯偏好与界面设置 | `feat/ui26-u08-preferences` |
| U09 | 文件与图片附件 | `feat/ui26-u09-attachments` |
| U10 | 录音输入与持久转写任务 | `feat/ui26-u10-asr` |
| U11 | 等待点头、批准与停止 | `feat/ui26-u11-approval` |
| U12 | 通知排队、投递与回执 | `feat/ui26-u12-notifications` |
| U13 | 生成式 UI 目录与流式渲染 | `feat/ui26-u13-gu_renderer` |
| U14 | 生成式 UI 按钮、应用块与纯文降级 | `feat/ui26-u14-gu_actions` |
| U15 | 正式组织、岗位与权限详情 | `feat/ui26-u15-org_formal` |
| U16 | 实际协作图、30 天调用与建议 | `feat/ui26-u16-org_actual` |
| U17 | 先放着与停止 Worker | `feat/ui26-u17-workshop_hold_stop` |
| U18 | 换思路重派与新尝试 | `feat/ui26-u18-workshop_redo` |
| U19 | 派验收与证据门禁 | `feat/ui26-u19-workshop_accept` |
| U20 | 交付动作与权威回读 | `feat/ui26-u20-workshop_deliver` |
| U21 | 督工疑点、决定与撤销 | `feat/ui26-u21-workshop_flags` |
| U22 | 例程启停、运行记录与花费提醒 | `feat/ui26-u22-routines_guard` |
| U23 | 目标、步骤与推进 | `feat/ui26-u23-mimi_goals` |
| U24 | Feed 已读与有用评价 | `feat/ui26-u24-mimi_feed_state` |
| U25 | 聊天消息赞与踩 | `feat/ui26-u25-chat_feedback` |
| U26 | 生成式 UI 提示注入、目录导出与示例 | `feat/ui26-u26-gu_injection` |

完整固定源见 [source-lock.json](source-lock.json)。前端源为 `research-agent-v2@6f53951`，Core 源为 `assisthub@6c09ec9`；这些是源码引用，不声明现场部署版本。
