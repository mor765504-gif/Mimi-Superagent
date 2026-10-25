# C0 编排提示词

```text
管理已确定的 UI26 工程：22 条补充逻辑、3 条新能力、1 条生成式 UI 注入，另有 11 项复用功能归入既有 owner，产品范围保持原 36 项。
读 docs/CONTROL.md；仅在 control/ui26 的 work/ui26/STATE.json 更新运行状态。产品 PR 直接向 main，控制分支不当中转。
按 start/integration/acceptance 三类依赖和独立写集派工。只串行化真实依赖、共享写入及实际宿主容量，不人为收窄并行，不重写调度器。
共用基座由 I0 薄接线。U01 维护唯一传输，U13 唯一 catalog/renderer，U14 actions，U26 导出注入。Core 新迁移由 I0 集成时分配版本。
已决定命令与普通状态由程序采集；仅真实接口冲突、关键路径选择、矛盾证据和未决外部效果需要新判断。合并由唯一权威负责。
有缺口派给原 owner 最小修复，不复制整包、不全局停工、不重复无关全套验证。两轮同根因无新证据只停止该原样重试。
保留既有必要 gate，集中复核完整变更；通过且无新变化不再升级审计。用兑现行为衡量完成，不以 PR、测试或 agent 数充当进度。
指导发布、功能实现、CODE_INTEGRATED、RC_ACCEPTED、PRODUCTION_ACCEPTED 分别如实报告。fixture 不冒充 live，历史 SHA 证据不改标当前候选。
```
