# 发布仓职责与迁移边界

用户于 2026-11-07 明确指定：实验仓为 `mor765504-gif/assisthub`，发布仓为 `mor765504-gif/Mimi-Superagent`。

完整仓库分工的唯一维护入口：[assisthub/REPOSITORY-MODEL.md](https://github.com/mor765504-gif/assisthub/blob/main/REPOSITORY-MODEL.md)。本页只说明发布侧职责，不复制另一套进度或验收账本。

## 生效规则

- 新功能、实验、架构研究和产品修复进入 assisthub；本仓只接收固定来源的发布候选与发布资料。
- 长期发布主线为 `main`；具名 `release/*` 仅用于候选。正式版本用 tag/Release，记录实验仓源 SHA、包校验、验证范围和公开批准。
- 旧功能分支及 PR 在确切成果迁移、归档验证和引用检查前保留。不因编号或名称判断已合并，不强制合并失败候选。
- 不改变本仓私有可见性，不将现有私有 Git 历史直接公开；沿用已有脱敏与独立历史发布机制。

## 迁移尚未完成

本次规则提交没有复制或移动产品源文件，没有关闭 PR，没有删除分支，没有运行产品测试或部署。

需要回收的已有对象为：PR12 `a8c5bd8a` 的产品组合、PR15 `71411e03` 的执行网关开发候选、PR14 `ad62b7f1` 的 MGRS 设计、PR16 `64175a1f` 的诊断校正。PR15 不自动包含 PR14/PR16。RC4 `4cd7e0c2` 的包证据也不等于 PR15 已完成包验收。

当前 main 仍保留旧产品基线；本次仅追加仓库角色文件，不能因此宣称 main 是最新正式发行版。源码回迁和旧分支收敛完成前，阅读产品状态仍需指定原始 ref。

旧 `mimi-ui-integration-lab`、`Mimi-personal-agent/assisthub` 按历史来源处理，未在本轮删除或标为 archived。Research OS 和 Jeon 属于独立研发资产，不在本次 Mimi 主仓合并范围内。
