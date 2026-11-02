# 历史记录索引

当前状态入口是 [production-state.md](../production-state.md)。以下材料按其执行时间与验证范围解释；旧推断、未发布检查点和回滚门槛不能直接当作当前命令或事实。文件原路径保留，避免破坏已有引用。

## 部署与验收时间线

- [2026-09-19 维护故障记录](../maintenance-2026-09-19.md)：规则加载与下载路径证据。
- [2026-09-19 离线规则实现](../routing-2026-09-19.md)：快照、规则及当次本地测试。
- [2026-09-19 部署记录](../deployment-2026-09-19.md)：原八文件与阶段验收。
- [2026-09-20 客户端 HK-default](../client-hk-default-2026-09-20.md)：覆写前提、旧检查点及当次请求。
- [2026-09-20 V2 仓库验收](../v2-phase1-acceptance-2026-09-20.md)：实现及隔离测试，不自动等于全部代码上线。
- [V2 部署与 2026-09-21 正式发布](../deployment-v2-2026-09-20.md)：保留先试用后发布的时间线；最新发布在文末。
- [完整技术交接](../complete-handoff-2026-09-20.md)：累计历史交接，当前入口优先看生产状态页。
- [原迁移提案](../proposals/2026-09-19-transport-migration.md)：身份迁移已有后续部署；其余内容的完成情况逐项核对，不能整体视为已执行。

## 整理前固定版本

以下链接固定到原仓库提交 `3cad58fdbe9b975b431ec18268277613b26a3cc1`。原仓库 `runcaihub-infra` 已于 2026-09-24 删除，该提交在本仓库历史中对应 `5ab57b4`（导入时哈希改写，文件仍在仓库根路径），链接已改指向它，不受 main 后续修改影响。保留原文用于审计，不把其中过时描述当作当前说明。

- [原 README.md](https://github.com/mor765504-gif/assisthub/blob/5ab57b453ce5e6a828952acb5fd1366e0e8abd6e/README.md)
- [原 docs/architecture.md](https://github.com/mor765504-gif/assisthub/blob/5ab57b453ce5e6a828952acb5fd1366e0e8abd6e/docs/architecture.md)
- [原 docs/runbook.md](https://github.com/mor765504-gif/assisthub/blob/5ab57b453ce5e6a828952acb5fd1366e0e8abd6e/docs/runbook.md)
- [原 docs/handoff.md](https://github.com/mor765504-gif/assisthub/blob/5ab57b453ce5e6a828952acb5fd1366e0e8abd6e/docs/handoff.md)
- [原 docs/decisions.md](https://github.com/mor765504-gif/assisthub/blob/5ab57b453ce5e6a828952acb5fd1366e0e8abd6e/docs/decisions.md)

旧 main 检查点为 `561ccbf63e6b7e0350b477ac75d84fd10be60cdb`（本仓库 `8b02869`）；V2 源码检查点为 `3804d3e4d22172c8d41a8ad9cf04c3003f21d6fa`。保留提交历史，无需重写旧提交或复制生产秘密来建立追溯。
